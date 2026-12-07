"""Tests para el SARIFReporter (SARIF 2.1.0)."""

import json
import math
from pathlib import Path
from typing import Any

import pytest

import pypex
from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters import ReporterRegistry, SARIFReporter, get_reporter
from pypex.reporters.sarif_reporter import (
    PARSE_ERROR_RULE_ID,
    SARIF_SCHEMA,
    format_metric_value,
)

# Umbrales del perfil normal: complejidad ciclomática low=10, medium=20, high=50


def _entity(
    name: str,
    entity_type: str,
    metrics: dict[str, Any],
    line: Any = 3,
    children: list[EntityAnalysisResult] | None = None,
    line_end: Any = None,
) -> EntityAnalysisResult:
    source_info = {"line_start": line}
    if line_end is not None:
        source_info["line_end"] = line_end
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(name, entity_type, metrics),
        children=children or [],
        source_info=source_info,
    )


def _file(path: str | Path, *entities: EntityAnalysisResult, **kwargs: Any) -> FileAnalysisResult:
    return FileAnalysisResult(
        file_path=Path(path),
        module_name=Path(path).stem,
        file_size=10,
        line_count=50,
        entities=list(entities),
        **kwargs,
    )


def _project(*files: FileAnalysisResult, root: str | Path = "pkg", **kwargs: Any):
    return ProjectAnalysisResult(
        project_name="pkg",
        root_path=Path(root),
        analysis_timestamp="2026-01-01T00:00:00",
        files={str(f.file_path): f for f in files},
        total_files=len(files),
        **kwargs,
    )


def _sarif(project: ProjectAnalysisResult, **kwargs: Any) -> dict[str, Any]:
    return SARIFReporter(**kwargs).build_sarif(project)


def _results(project: ProjectAnalysisResult, **kwargs: Any) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = _sarif(project, **kwargs)["runs"][0]["results"]
    return results


@pytest.fixture
def leveled_project() -> ProjectAnalysisResult:
    """Tres funciones, una por nivel de complejidad ciclomática, y una limpia."""
    return _project(
        _file(
            "pkg/mod.py",
            _entity("very_high", "function", {"cyclomatic_complexity": 55}, line=1),
            _entity("high", "function", {"cyclomatic_complexity": 25}, line=10),
            _entity("medium", "function", {"cyclomatic_complexity": 12}, line=20),
            _entity("low", "function", {"cyclomatic_complexity": 2}, line=30),
        )
    )


class TestDocumentStructure:
    def test_top_level_schema_and_version(self, leveled_project):
        sarif = _sarif(leveled_project)

        assert sarif["$schema"] == SARIF_SCHEMA
        assert sarif["version"] == "2.1.0"
        assert len(sarif["runs"]) == 1

    def test_driver_metadata(self, leveled_project):
        driver = _sarif(leveled_project)["runs"][0]["tool"]["driver"]

        assert driver["name"] == "PyPex"
        assert driver["version"] == pypex.__version__
        assert driver["informationUri"] == "https://github.com/APenalba/pypex"

    def test_one_rule_per_registered_metric_plus_parse_error(self, leveled_project):
        rules = _sarif(leveled_project)["runs"][0]["tool"]["driver"]["rules"]
        metric_names = get_registry().get_available_metrics()

        assert [rule["id"] for rule in rules] == [
            *(f"pypex/{name}" for name in metric_names),
            PARSE_ERROR_RULE_ID,
        ]
        for rule in rules:
            assert rule["name"]
            assert rule["shortDescription"]["text"]

    def test_rule_ids_are_unique(self, leveled_project):
        rules = _sarif(leveled_project)["runs"][0]["tool"]["driver"]["rules"]

        assert len({rule["id"] for rule in rules}) == len(rules)

    def test_result_rule_index_points_to_its_rule(self, leveled_project):
        run = _sarif(leveled_project)["runs"][0]
        rules = run["tool"]["driver"]["rules"]

        for result in run["results"]:
            assert rules[result["ruleIndex"]]["id"] == result["ruleId"]

    def test_successful_invocation_without_notifications(self, leveled_project):
        invocation = _sarif(leveled_project)["runs"][0]["invocations"][0]

        assert invocation == {"executionSuccessful": True}


class TestLevels:
    def test_levels_map_to_sarif_levels(self, leveled_project):
        by_name = {
            r["locations"][0]["logicalLocations"][0]["name"]: r["level"]
            for r in _results(leveled_project)
        }

        assert by_name == {"very_high": "error", "high": "warning", "medium": "note"}

    @pytest.mark.parametrize(
        ("min_level", "expected"),
        [
            ("medium", {"very_high", "high", "medium"}),
            ("high", {"very_high", "high"}),
            ("very_high", {"very_high"}),
        ],
    )
    def test_min_level_filters_results(self, leveled_project, min_level, expected):
        names = {
            r["locations"][0]["logicalLocations"][0]["name"]
            for r in _results(leveled_project, min_level=min_level)
        }

        assert names == expected

    def test_invalid_min_level_is_rejected(self):
        with pytest.raises(ValueError, match="Nivel mínimo no válido"):
            SARIFReporter(min_level="low")

    def test_value_equal_to_threshold_reaches_level(self):
        project = _project(
            _file("pkg/m.py", _entity("edge", "function", {"cyclomatic_complexity": 50}))
        )

        assert [r["level"] for r in _results(project)] == ["error"]

    def test_levels_follow_active_threshold_profile(self):
        project = _project(
            _file("pkg/m.py", _entity("f", "function", {"cyclomatic_complexity": 25}))
        )
        assert [r["level"] for r in _results(project)] == ["warning"]

        get_threshold_config().set_active_profile("permissive")  # umbrales x1.5

        assert [r["level"] for r in _results(project)] == ["note"]

    def test_class_only_evaluated_with_class_level_metrics(self):
        method = _entity("run", "method", {"cyclomatic_complexity": 55}, line=5)
        cls = _entity("Service", "class", {"cyclomatic_complexity": 55}, line=1, children=[method])
        project = _project(_file("pkg/svc.py", cls))

        results = _results(project)

        assert len(results) == 1
        assert results[0]["locations"][0]["logicalLocations"][0]["name"] == "run"

    def test_method_message_uses_qualified_name(self):
        method = _entity("run", "method", {"cyclomatic_complexity": 55}, line=5)
        cls = _entity("Service", "class", {}, line=1, children=[method])

        result = _results(_project(_file("pkg/svc.py", cls)))[0]

        assert "'Service.run'" in result["message"]["text"]
        logical = result["locations"][0]["logicalLocations"][0]
        assert logical["fullyQualifiedName"] == "svc.Service.run"
        assert logical["kind"] == "member"

    def test_one_result_per_metric_of_an_entity(self):
        entity = _entity("f", "function", {"cyclomatic_complexity": 55, "cognitive_complexity": 60})

        rule_ids = [r["ruleId"] for r in _results(_project(_file("pkg/m.py", entity)))]

        assert rule_ids == ["pypex/cognitive_complexity", "pypex/cyclomatic_complexity"]

    def test_result_properties_and_message(self):
        result = _results(
            _project(_file("pkg/m.py", _entity("f", "function", {"cyclomatic_complexity": 25})))
        )[0]

        assert result["ruleId"] == "pypex/cyclomatic_complexity"
        assert result["message"]["text"].startswith("Complejidad ciclomática = 25 en la función")
        assert result["properties"] == {
            "metric": "cyclomatic_complexity",
            "value": 25.0,
            "pypexLevel": "high",
            "entityType": "function",
        }

    def test_clean_project_has_no_results(self):
        project = _project(
            _file("pkg/m.py", _entity("f", "function", {"cyclomatic_complexity": 1}))
        )

        assert _results(project) == []


class TestNonFiniteValues:
    @pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
    def test_non_finite_metric_values_produce_no_result(self, value):
        project = _project(
            _file("pkg/m.py", _entity("f", "function", {"cyclomatic_complexity": value}))
        )

        assert _results(project) == []

    def test_output_is_strict_json(self, tmp_path):
        entity = _entity(
            "f",
            "function",
            {"cyclomatic_complexity": 55, "halstead": {"volume": math.nan, "effort": math.inf}},
            line=math.nan,
            line_end=math.inf,
        )
        project = _project(_file("pkg/m.py", entity), analysis_time_ms=math.nan)
        output = tmp_path / "out" / "report.sarif"

        SARIFReporter(output).generate_report(project)
        text = output.read_text(encoding="utf-8")

        def reject(token: str) -> None:
            raise AssertionError(f"Constante no estándar en el SARIF: {token}")

        parsed = json.loads(text, parse_constant=reject)
        region = parsed["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]
        assert region == {"startLine": 1}

    def test_to_json_compact(self, leveled_project):
        text = SARIFReporter().to_json(leveled_project, pretty_print=False)

        assert "\n" not in text
        assert json.loads(text)["version"] == "2.1.0"


class TestLocations:
    @pytest.mark.parametrize(
        ("line_start", "expected"),
        [(0, 1), (-3, 1), (None, 1), (True, 1), ("7", 1), (12, 12), (4.0, 4)],
    )
    def test_start_line_is_always_positive(self, line_start, expected):
        project = _project(
            _file(
                "pkg/m.py", _entity("f", "function", {"cyclomatic_complexity": 55}, line=line_start)
            )
        )

        region = _results(project)[0]["locations"][0]["physicalLocation"]["region"]

        assert region["startLine"] == expected

    def test_end_line_included_when_valid(self):
        entity = _entity("f", "function", {"cyclomatic_complexity": 55}, line=3, line_end=9)

        region = _results(_project(_file("pkg/m.py", entity)))[0]["locations"][0][
            "physicalLocation"
        ]["region"]

        assert region == {"startLine": 3, "endLine": 9}

    def test_end_line_before_start_is_dropped(self):
        entity = _entity("f", "function", {"cyclomatic_complexity": 55}, line=9, line_end=3)

        region = _results(_project(_file("pkg/m.py", entity)))[0]["locations"][0][
            "physicalLocation"
        ]["region"]

        assert region == {"startLine": 9}

    def test_absolute_paths_are_relative_posix_to_base(self, tmp_path):
        source = tmp_path / "src" / "pkg" / "mod.py"
        project = _project(
            _file(source, _entity("f", "function", {"cyclomatic_complexity": 55})),
            root=tmp_path / "src",
        )

        sarif = _sarif(project, base_path=tmp_path)
        run = sarif["runs"][0]
        artifact = run["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]

        assert artifact == {"uri": "src/pkg/mod.py", "uriBaseId": "%SRCROOT%"}
        assert run["originalUriBaseIds"]["%SRCROOT%"]["uri"] == tmp_path.resolve().as_uri() + "/"

    def test_base_defaults_to_working_directory(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        source = tmp_path / "pkg" / "mod.py"
        project = _project(_file(source, _entity("f", "function", {"cyclomatic_complexity": 55})))

        artifact = _results(project)[0]["locations"][0]["physicalLocation"]["artifactLocation"]

        assert artifact["uri"] == "pkg/mod.py"

    def test_paths_outside_base_use_file_uri(self, tmp_path):
        source = tmp_path / "elsewhere" / "mod.py"
        project = _project(_file(source, _entity("f", "function", {"cyclomatic_complexity": 55})))

        artifact = _results(project, base_path=tmp_path / "repo")[0]["locations"][0][
            "physicalLocation"
        ]["artifactLocation"]

        assert artifact == {"uri": source.resolve().as_uri()}

    def test_relative_paths_are_kept_and_uri_escaped(self):
        project = _project(
            _file("./my pkg/mód#1.py", _entity("f", "function", {"cyclomatic_complexity": 55}))
        )

        artifact = _results(project)[0]["locations"][0]["physicalLocation"]["artifactLocation"]

        assert artifact["uri"] == "my%20pkg/m%C3%B3d%231.py"
        assert artifact["uriBaseId"] == "%SRCROOT%"

    def test_results_sorted_by_file_and_line(self):
        project = _project(
            _file("pkg/b.py", _entity("b", "function", {"cyclomatic_complexity": 55}, line=1)),
            _file(
                "pkg/a.py",
                _entity("a2", "function", {"cyclomatic_complexity": 55}, line=20),
                _entity("a1", "function", {"cyclomatic_complexity": 55}, line=2),
            ),
        )

        names = [r["locations"][0]["logicalLocations"][0]["name"] for r in _results(project)]

        assert names == ["a1", "a2", "b"]


class TestParseErrors:
    def test_failed_file_is_reported_as_error_result(self):
        failed = _file(
            "pkg/broken.py",
            errors=[
                AnalysisError(
                    message="invalid syntax",
                    severity=ErrorSeverity.ERROR,
                    component="parser",
                    file_path="pkg/broken.py",
                    line_number=7,
                )
            ],
        )

        results = _results(_project(failed))

        assert len(results) == 1
        result = results[0]
        assert result["ruleId"] == PARSE_ERROR_RULE_ID
        assert result["level"] == "error"
        assert "invalid syntax" in result["message"]["text"]
        location = result["locations"][0]["physicalLocation"]
        assert location["artifactLocation"]["uri"] == "pkg/broken.py"
        assert location["region"] == {"startLine": 7}

    def test_parse_error_without_line_uses_line_one(self):
        failed = _file(
            "pkg/broken.py",
            errors=[AnalysisError("boom", ErrorSeverity.CRITICAL, "parser", line_number=None)],
        )

        region = _results(_project(failed))[0]["locations"][0]["physicalLocation"]["region"]

        assert region == {"startLine": 1}

    def test_warnings_do_not_make_a_file_fail(self):
        recovered = _file(
            "pkg/ok.py",
            _entity("f", "function", {"cyclomatic_complexity": 1}),
            errors=[AnalysisError("astroid falló", ErrorSeverity.WARNING, "parser")],
        )

        assert _results(_project(recovered)) == []

    def test_entities_of_failed_files_are_ignored(self):
        failed = _file(
            "pkg/broken.py",
            _entity("f", "function", {"cyclomatic_complexity": 55}),
            errors=[AnalysisError("invalid syntax", ErrorSeverity.ERROR, "parser")],
        )

        assert [r["ruleId"] for r in _results(_project(failed))] == [PARSE_ERROR_RULE_ID]

    def test_global_errors_become_invocation_notifications(self):
        project = _project(
            global_errors=[AnalysisError("ruta inexistente", ErrorSeverity.CRITICAL, "analyzer")]
        )

        invocation = _sarif(project)["runs"][0]["invocations"][0]

        assert invocation["executionSuccessful"] is False
        assert invocation["toolExecutionNotifications"][0]["level"] == "error"
        assert "ruta inexistente" in invocation["toolExecutionNotifications"][0]["message"]["text"]


class TestRegistrationAndOutput:
    def test_registered_in_reporter_registry(self, tmp_path):
        assert ReporterRegistry.get_reporter("sarif") is SARIFReporter
        reporter = get_reporter("sarif", output_path=tmp_path / "r.sarif", min_level="high")

        assert isinstance(reporter, SARIFReporter)
        assert reporter.min_level == "high"

    def test_generate_report_creates_parent_directories(self, tmp_path, leveled_project):
        output = tmp_path / "a" / "b" / "report.sarif"

        SARIFReporter(output).generate_report(leveled_project)

        assert json.loads(output.read_text(encoding="utf-8"))["version"] == "2.1.0"

    def test_empty_project(self):
        sarif = _sarif(_project())

        assert sarif["runs"][0]["results"] == []


@pytest.mark.parametrize(
    ("value", "expected"), [(25.0, "25"), (3, "3"), (12.345, "12.35"), (0.5, "0.5"), (2.10, "2.1")]
)
def test_format_metric_value(value, expected):
    assert format_metric_value(value) == expected
