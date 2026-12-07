"""Tests para el JUnitReporter (JUnit XML)."""

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.reporters import JUnitReporter, ReporterRegistry, get_reporter
from pypex.reporters.junit_reporter import xml_text
from pypex.services.config_service import get_config

# Umbrales del perfil normal: complejidad ciclomática low=10, medium=20, high=50


@pytest.fixture(autouse=True)
def _clean_state():
    get_config().reset_for_testing()
    yield
    get_config().reset_for_testing()


def _entity(
    name: str,
    metrics: dict[str, Any],
    entity_type: str = "function",
    line: Any = 3,
    children: list[EntityAnalysisResult] | None = None,
) -> EntityAnalysisResult:
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(name, entity_type, metrics),
        children=children or [],
        source_info={"line_start": line},
    )


def _file(path: str, *entities: EntityAnalysisResult, **kwargs: Any) -> FileAnalysisResult:
    return FileAnalysisResult(
        file_path=Path(path),
        module_name=Path(path).stem,
        file_size=10,
        line_count=50,
        entities=list(entities),
        **kwargs,
    )


def _broken(path: str = "pkg/broken.py", *errors: AnalysisError) -> FileAnalysisResult:
    errors = errors or (AnalysisError("invalid syntax", ErrorSeverity.CRITICAL, "parser", path, 7),)
    return _file(path, errors=list(errors))


def _project(*files: FileAnalysisResult, **kwargs: Any) -> ProjectAnalysisResult:
    return ProjectAnalysisResult(
        project_name="pkg",
        root_path=Path("pkg"),
        analysis_timestamp="2026-01-01T00:00:00",
        files={str(f.file_path): f for f in files},
        total_files=len(files),
        **kwargs,
    )


def _parse(project: ProjectAnalysisResult, **kwargs: Any) -> ET.Element:
    pretty = kwargs.pop("pretty_print", True)
    return ET.fromstring(JUnitReporter(**kwargs).to_xml(project, pretty_print=pretty))


def _counters(element: ET.Element) -> tuple[int, int, int]:
    return tuple(int(element.get(name, "-1")) for name in ("tests", "failures", "errors"))  # type: ignore[return-value]


def _case(root: ET.Element, name: str) -> ET.Element:
    matches = [case for case in root.iter("testcase") if case.get("name") == name]
    assert len(matches) == 1, f"{name}: {len(matches)} testcases"
    return matches[0]


@pytest.fixture
def leveled_project() -> ProjectAnalysisResult:
    return _project(
        _file(
            "pkg/mod.py",
            _entity("very_high", {"cyclomatic_complexity": 55}, line=1),
            _entity("high", {"cyclomatic_complexity": 25}, line=10),
            _entity("medium", {"cyclomatic_complexity": 12}, line=20),
            _entity("low", {"cyclomatic_complexity": 2}, line=30),
        ),
        analysis_time_ms=1500.0,
    )


class TestDocumentStructure:
    def test_output_is_valid_xml_with_declaration(self, leveled_project):
        text = JUnitReporter().to_xml(leveled_project)

        assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n')
        assert ET.fromstring(text).tag == "testsuites"

    def test_root_is_named_pypex_with_totals(self, leveled_project):
        root = _parse(leveled_project)

        assert root.get("name") == "PyPex"
        assert _counters(root) == (4, 2, 0)
        assert root.get("time") == "1.500"

    def test_one_suite_per_file_sorted(self):
        root = _parse(_project(_file("pkg/b.py"), _file("pkg/a.py")))

        assert [suite.get("name") for suite in root] == ["pkg/a.py", "pkg/b.py"]

    def test_one_testcase_per_entity_including_children(self):
        cls = _entity(
            "Clase",
            {},
            entity_type="class",
            children=[_entity("metodo", {}, entity_type="method", line=5)],
        )
        root = _parse(_project(_file("pkg/mod.py", cls, _entity("f", {}))))
        suite = root.find("testsuite")
        assert suite is not None

        assert [case.get("name") for case in suite] == ["Clase", "Clase.metodo", "f"]
        method = _case(root, "Clase.metodo")
        assert method.get("classname") == "mod"
        assert method.get("file") == "pkg/mod.py"
        assert method.get("line") == "5"

    def test_suite_counters_and_time(self, leveled_project):
        leveled_project.files["pkg/mod.py"].analysis_time_ms = 250.0
        suite = _parse(leveled_project).find("testsuite")
        assert suite is not None

        assert _counters(suite) == (4, 2, 0)
        assert suite.get("skipped") == "0"
        assert suite.get("time") == "0.250"

    def test_compact_output_has_no_indentation(self, leveled_project):
        text = JUnitReporter().to_xml(leveled_project, pretty_print=False)

        assert "\n  <testsuite" not in text
        assert ET.fromstring(text).tag == "testsuites"


class TestFailures:
    def test_default_min_level_is_high(self, leveled_project):
        root = _parse(leveled_project)

        assert JUnitReporter().min_level == "high"
        assert _case(root, "very_high").find("failure") is not None
        assert _case(root, "high").find("failure") is not None
        assert _case(root, "medium").find("failure") is None
        assert _case(root, "low").find("failure") is None

    @pytest.mark.parametrize(
        ("min_level", "failing"),
        [
            ("medium", {"very_high", "high", "medium"}),
            ("high", {"very_high", "high"}),
            ("very_high", {"very_high"}),
        ],
    )
    def test_min_level_filters_failures(self, leveled_project, min_level, failing):
        root = _parse(leveled_project, min_level=min_level)

        failed = {
            case.get("name") for case in root.iter("testcase") if case.find("failure") is not None
        }
        assert failed == failing
        assert int(root.get("failures", "-1")) == len(failing)

    def test_invalid_min_level_is_rejected(self):
        with pytest.raises(ValueError, match="Nivel mínimo no válido"):
            JUnitReporter(min_level="low")

    def test_failure_message_type_and_details(self, leveled_project):
        failure = _case(_parse(leveled_project), "very_high").find("failure")
        assert failure is not None

        assert failure.get("type") == "complexity"
        assert failure.get("message") == (
            "function 'very_high': 1 métrica(s) alcanzan el nivel alta o superior"
        )
        assert failure.text == "Complejidad ciclomática = 55 (nivel muy alta)"

    def test_failure_lists_every_offending_metric(self):
        entity = _entity("f", {"cyclomatic_complexity": 60, "nesting_depth": 9})
        root = _parse(_project(_file("pkg/mod.py", entity)), min_level="medium")
        failure = _case(root, "f").find("failure")
        assert failure is not None

        assert "2 métrica(s)" in failure.get("message", "")
        assert len((failure.text or "").splitlines()) == 2

    def test_nan_and_infinite_metrics_never_fail_or_leak(self):
        entity = _entity("f", {"cyclomatic_complexity": math.nan, "nesting_depth": math.inf})
        text = JUnitReporter(min_level="medium").to_xml(_project(_file("pkg/mod.py", entity)))

        assert _case(ET.fromstring(text), "f").find("failure") is None
        assert "nan" not in text.lower() and "inf" not in text.lower()

    def test_non_finite_times_and_lines_are_sanitized(self):
        entity = _entity("f", {}, line=math.nan)
        file_result = _file("pkg/mod.py", entity, analysis_time_ms=math.inf)
        root = _parse(_project(file_result, analysis_time_ms=math.nan))

        assert root.get("time") == "0.000"
        assert root[0].get("time") == "0.000"
        assert _case(root, "f").get("line") == "1"


class TestErrors:
    def test_failed_file_becomes_parse_error(self):
        root = _parse(_project(_broken()))
        suite = root.find("testsuite")
        assert suite is not None

        assert _counters(suite) == (1, 0, 1)
        case = _case(root, "parse")
        assert case.get("classname") == "broken"
        assert case.get("line") == "7"
        error = case.find("error")
        assert error is not None
        assert error.get("type") == "parse_error"
        assert error.get("message") == "[parser] invalid syntax"

    def test_all_serious_errors_are_listed_warnings_skipped(self):
        broken = _broken(
            "pkg/broken.py",
            AnalysisError("fallback", ErrorSeverity.WARNING, "parser"),
            AnalysisError("uno", ErrorSeverity.ERROR, "parser"),
            AnalysisError("dos", ErrorSeverity.CRITICAL, "analyzer"),
        )
        error = _case(_parse(_project(broken)), "parse").find("error")
        assert error is not None

        assert error.get("message") == "[parser] uno"
        assert error.text == "[parser] uno\n[analyzer] dos"

    def test_global_errors_get_their_own_suite(self):
        project = _project(
            _file("pkg/mod.py"),
            global_errors=[
                AnalysisError("sin permisos", ErrorSeverity.ERROR, "discovery"),
                AnalysisError("aviso", ErrorSeverity.WARNING, "discovery"),
            ],
        )
        root = _parse(project)

        suites = {suite.get("name"): suite for suite in root}
        global_suite = suites["PyPex (análisis)"]
        assert _counters(global_suite) == (1, 0, 1)
        error = _case(root, "discovery-1").find("error")
        assert error is not None
        assert error.get("type") == "analysis_error"
        assert error.get("message") == "[discovery] sin permisos"
        assert _counters(root) == (1, 0, 1)

    def test_warning_only_global_errors_add_no_suite(self):
        project = _project(
            global_errors=[AnalysisError("aviso", ErrorSeverity.WARNING, "discovery")]
        )
        assert len(_parse(project)) == 0

    def test_mixed_project_totals(self, leveled_project):
        leveled_project.files["pkg/broken.py"] = _broken()
        assert _counters(_parse(leveled_project)) == (5, 2, 1)


class TestPaths:
    def test_absolute_paths_under_cwd_become_relative(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        file_result = _file(str(tmp_path / "pkg" / "mod.py"), _entity("f", {}))
        root = _parse(_project(file_result))

        assert root[0].get("name") == "pkg/mod.py"
        assert _case(root, "f").get("file") == "pkg/mod.py"

    def test_paths_outside_cwd_are_kept(self, tmp_path, monkeypatch):
        work = tmp_path / "work"
        work.mkdir()
        monkeypatch.chdir(work)
        outside = str(tmp_path / "other" / "mod.py")
        root = _parse(_project(_file(outside, _entity("f", {}))))

        assert root[0].get("name") == outside
        assert _case(root, "f").get("file") == outside


class TestEdgeCases:
    def test_empty_project(self):
        root = _parse(_project())

        assert root.get("name") == "PyPex"
        assert _counters(root) == (0, 0, 0)
        assert root.get("time") == "0.000"
        assert len(root) == 0

    def test_file_without_entities_is_an_empty_suite(self):
        suite = _parse(_project(_file("pkg/empty.py"))).find("testsuite")
        assert suite is not None
        assert _counters(suite) == (0, 0, 0)

    def test_special_xml_characters_are_escaped(self):
        entity = _entity("f<&>\"'", {"cyclomatic_complexity": 60})
        file_result = _file('pkg/a&b <"c">.py', entity)
        broken = _broken(
            "pkg/x.py",
            AnalysisError('token "<" & ">" inesperado', ErrorSeverity.ERROR, "parser"),
        )
        text = JUnitReporter().to_xml(_project(file_result, broken))
        root = ET.fromstring(text)

        assert {suite.get("name") for suite in root} == {'pkg/a&b <"c">.py', "pkg/x.py"}
        failure = _case(root, "f<&>\"'").find("failure")
        assert failure is not None
        assert "'f<&>\"''" in failure.get("message", "")
        error = _case(root, "parse").find("error")
        assert error is not None
        assert error.get("message") == '[parser] token "<" & ">" inesperado'

    def test_control_characters_are_replaced(self):
        entity = _entity("f\x00\x1bg", {"cyclomatic_complexity": 60})
        broken = _broken(
            "pkg/x.py", AnalysisError("bad\x0bbyte\ud800", ErrorSeverity.ERROR, "parser")
        )
        root = _parse(_project(_file("pkg/mod.py", entity), broken))

        assert _case(root, "f��g").find("failure") is not None
        error = _case(root, "parse").find("error")
        assert error is not None
        assert error.get("message") == "[parser] bad�byte�"

    def test_xml_text_keeps_valid_whitespace_and_unicode(self):
        assert xml_text("a\tb\nc\rd ñ 🐍") == "a\tb\nc\rd ñ 🐍"
        assert xml_text(42) == "42"

    def test_empty_error_message_gets_placeholder(self):
        broken = _broken("pkg/x.py", AnalysisError("  ", ErrorSeverity.ERROR, "parser"))
        error = _case(_parse(_project(broken)), "parse").find("error")
        assert error is not None
        assert error.get("message") == "[parser] Error sin descripción"

    def test_module_name_fallback_to_file_stem(self):
        file_result = _file("pkg/mod.py", _entity("f", {}))
        file_result.module_name = ""
        assert _case(_parse(_project(file_result)), "f").get("classname") == "mod"


class TestGenerateReport:
    def test_writes_file_creating_parent_dirs(self, tmp_path, leveled_project):
        output = tmp_path / "reports" / "nested" / "junit.xml"
        JUnitReporter(output_path=output).generate_report(leveled_project)

        root = ET.parse(output).getroot()
        assert root.tag == "testsuites"
        assert _counters(root) == (4, 2, 0)

    def test_output_is_utf8(self, tmp_path):
        output = tmp_path / "junit.xml"
        entity = _entity("función_ñ", {"cyclomatic_complexity": 60})
        JUnitReporter(output_path=output).generate_report(_project(_file("pkg/m.py", entity)))

        assert "función_ñ" in output.read_bytes().decode("utf-8")

    def test_write_errors_propagate(self, tmp_path, leveled_project):
        blocker = tmp_path / "blocker"
        blocker.write_text("x")
        with pytest.raises(OSError):
            JUnitReporter(output_path=blocker / "junit.xml").generate_report(leveled_project)


class TestRegistry:
    def test_registered_as_junit(self):
        assert ReporterRegistry.get_reporter("junit") is JUnitReporter
        assert "junit" in ReporterRegistry.get_available_reporters()

    def test_get_reporter_builds_instance_with_kwargs(self, tmp_path):
        reporter = get_reporter("junit", output_path=tmp_path / "r.xml", min_level="medium")

        assert isinstance(reporter, JUnitReporter)
        assert reporter.output_path == tmp_path / "r.xml"
        assert reporter.min_level == "medium"
