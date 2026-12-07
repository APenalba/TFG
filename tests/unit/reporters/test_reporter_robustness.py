"""Robustez de los reporters ante NaN, infinitos, booleanos y ceros.

Ningún valor no finito o booleano debe romper un ``int(...)``, clasificarse como
``critical`` ni producir JSON no estándar; y un 0 es un valor, no una ausencia.
"""

import io
import json
import math
import re
from pathlib import Path

import pytest

from pypex.core.results import (
    EntityAnalysisResult,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters import _json_analysis as analysis
from pypex.reporters import _quality as quality
from pypex.reporters._console_files import (
    analyze_file_issues,
    file_complexity_summary,
    file_metrics_summary,
)
from pypex.reporters._console_sections import (
    quality_lines,
    quiet_line,
    summary_stats_lines,
)
from pypex.reporters._console_style import Colors, complexity_color, metric_status
from pypex.reporters.console_reporter import ConsoleReporter, Icons
from pypex.reporters.html import HTMLFormatter, HTMLReporter, ReportModelBuilder
from pypex.reporters.html.html_formatter import QUALITY_LABELS
from pypex.reporters.json_reporter import JSONReporter
from pypex.services.config_service import get_config

NAN = float("nan")
INF = float("inf")
NON_FINITE = [NAN, INF, -INF]
NOT_NUMBERS = [*NON_FINITE, True, False, None, "7", [1]]


@pytest.fixture(autouse=True)
def _reset_global_config():
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


def _plain(text: str, color: str) -> str:
    return text


def _colored(text: str, color: str) -> str:
    return f"<{color}>{text}</>"


def _entity(name, entity_type="function", line=1, children=(), **metrics):
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(name, entity_type, metrics),
        children=list(children),
        source_info={"line_start": line},
    )


def _file(path, *, entities=(), module_metrics=None, line_count=10):
    p = Path(path)
    return FileAnalysisResult(
        file_path=p,
        module_name=p.stem,
        file_size=10,
        line_count=line_count,
        module_metrics=MetricsResult(p.stem, "module", module_metrics)
        if module_metrics is not None
        else None,
        entities=list(entities),
    )


def _project(*files, project_metrics=None):
    return ProjectAnalysisResult(
        project_name="weird",
        root_path=Path("pkg"),
        analysis_timestamp="2026-01-01T00:00:00",
        project_metrics=MetricsResult("weird", "project", project_metrics)
        if project_metrics is not None
        else None,
        files={str(f.file_path): f for f in files},
        total_files=len(files),
        successful_files=len(files),
        total_lines_of_code=sum(f.line_count for f in files),
    )


def _weird_project():
    """Proyecto con NaN, infinitos y booleanos en métricas de todos los niveles."""
    return _project(
        _file(
            "pkg/weird.py",
            module_metrics={
                "cyclomatic_complexity": NAN,
                "lines_of_code": {"total_sloc": INF, "total_loc": NAN},
                "fan_in_out": {"fan_out": -INF},
            },
            entities=[
                _entity("nan_cc", cyclomatic_complexity=NAN, lines_of_code=5),
                _entity("inf_cog", cyclomatic_complexity=2, cognitive_complexity=INF),
                _entity("bool_cc", cyclomatic_complexity=True, line=True),
                _entity(
                    "Box",
                    "class",
                    lcom4={"lcom4": NAN},
                    advanced_coupling={"cbo": INF},
                    children=[_entity("m", "method", cyclomatic_complexity=-INF)],
                ),
            ],
        ),
        project_metrics={
            "cyclomatic_complexity": NAN,
            "lines_of_code": {"total_sloc": INF},
            "lcom4": True,
        },
    )


def _strict_loads(text: str):
    """``json.loads`` que rechaza ``NaN``/``Infinity`` (JSON estricto RFC 8259)."""

    def reject(constant):
        raise ValueError(f"Constante no estándar en JSON: {constant}")

    return json.loads(text, parse_constant=reject)


class TestQualityHelpers:
    @pytest.mark.parametrize("value", NOT_NUMBERS)
    def test_non_finite_or_bool_scores_are_unknown_not_critical(self, value):
        assert quality.get_quality_level(value) == "unknown"

    @pytest.mark.parametrize(
        ("score", "level"),
        [(0, "critical"), (19.9, "critical"), (20, "poor"), (40, "fair"), (60, "good")],
    )
    def test_finite_scores_keep_their_levels(self, score, level):
        assert quality.get_quality_level(score) == level

    @pytest.mark.parametrize("value", [*NON_FINITE, True, "80"])
    def test_extract_overall_score_marks_unusable_scores_as_nan(self, value):
        score = quality.extract_overall_score({"overall_quality_score": value}, None)

        assert math.isnan(score)
        assert quality.format_score(score) == "N/D"

    def test_extract_overall_score_keeps_valid_and_missing_values(self):
        assert quality.extract_overall_score({"overall_quality_score": 75}, None) == 75.0
        assert quality.extract_overall_score(None, {"overall_score": 0}) == 0.0
        assert quality.extract_overall_score(None, None) == 0.0
        assert quality.format_score(75) == "75.0"

    @pytest.mark.parametrize("value", NOT_NUMBERS)
    def test_as_int_never_crashes(self, value):
        assert quality.as_int(value, default=-1) == -1

    def test_as_int_and_finite_or_none_on_numbers(self):
        assert quality.as_int(3.9) == 3
        assert quality.as_int(0) == 0
        assert quality.finite_or_none(0) == 0
        assert quality.finite_or_none(NAN) is None
        assert quality.finite_or_none(True) is None

    def test_metric_scalar_skips_non_finite_and_bool_components(self):
        keys = ("total", "sum", "max")
        assert quality.metric_scalar({"total": NAN, "sum": True, "max": 4}, keys) == 4
        assert quality.metric_scalar({"total": INF}, keys) is None
        assert quality.metric_scalar(NAN, keys) is None
        assert quality.metric_scalar(False, keys) is None
        assert quality.metric_scalar(0, keys) == 0

    def test_rank_hot_spots_ignores_non_finite_values(self):
        spots = quality.rank_hot_spots(ResultsProcessor(), _weird_project(), limit=10)

        for spot in spots:
            assert quality.is_finite_number(spot["value"])
            assert all(quality.is_finite_number(v) for v in spot["metrics"].values())


class TestStrictJSON:
    @pytest.mark.parametrize("level", ["summary", "detailed", "full"])
    def test_report_with_nan_and_inf_is_strict_json(self, tmp_path, level):
        output = tmp_path / f"{level}.json"
        JSONReporter(output).generate_report(_weird_project(), detail_level=level)

        text = output.read_text(encoding="utf-8")
        data = _strict_loads(text)
        assert "NaN" not in text and "Infinity" not in text
        assert data["pypex_report"]["level"] == level

    def test_non_finite_values_become_null(self, tmp_path):
        output = tmp_path / "detailed.json"
        JSONReporter(output).generate_report(_weird_project(), detail_level="detailed")

        data = _strict_loads(output.read_text(encoding="utf-8"))
        module = data["files"]["pkg/weird.py"]["module_metrics"]["metrics"]
        assert module["cyclomatic_complexity"] is None
        assert module["lines_of_code"] == {"total_sloc": None, "total_loc": None}
        assert module["fan_in_out"] == {"fan_out": None}
        # Los booleanos son JSON válido y se conservan
        assert data["project"]["project_metrics"]["metrics"]["lcom4"] is True

    def test_strict_json_sanitizes_nested_containers(self):
        value = {"a": [NAN, (INF, 1.5)], "b": {"c": -INF}, "d": {2.0}, "e": True}

        assert analysis.strict_json(value) == {
            "a": [None, [None, 1.5]],
            "b": {"c": None},
            "d": [2.0],
            "e": True,
        }

    def test_to_json_is_strict_and_uses_serializer(self):
        class Holder:
            def __init__(self):
                self.score = NAN
                self.path = Path("x.py")

        text = JSONReporter.to_json(
            {"v": INF, "p": Path("a/b.py"), "s": {NAN}, "o": Holder()}, pretty_print=False
        )

        assert _strict_loads(text) == {
            "v": None,
            "p": "a/b.py",
            "s": [None],
            "o": {"score": None, "path": "x.py"},
        }

    def test_write_json_uses_allow_nan_false(self, monkeypatch, tmp_path):
        captured = {}
        original = json.dump

        def spy(obj, fp, **kwargs):
            captured.update(kwargs)
            return original(obj, fp, **kwargs)

        monkeypatch.setattr(json, "dump", spy)
        JSONReporter(tmp_path / "r.json").generate_report(_weird_project(), "summary")

        assert captured["allow_nan"] is False

    def test_generate_summary_returns_sanitized_data(self, tmp_path, monkeypatch):
        reporter = JSONReporter()
        monkeypatch.setattr(
            reporter.processor,
            "generate_quality_report",
            lambda r: {"overall_quality_score": NAN, "recommendations": []},
        )
        target = tmp_path / "summary.json"
        summary = reporter.generate_summary(_weird_project(), target)

        assert summary["quality_assessment"]["overall_score"] is None
        assert summary["quality_assessment"]["quality_level"] == "unknown"
        assert _strict_loads(target.read_text(encoding="utf-8")) == summary

    def test_json_default_sanitizes_objects_and_sets(self):
        class Obj:
            def __init__(self):
                self.x = INF

        assert analysis.json_default(Obj()) == {"x": None}
        assert analysis.json_default({NAN}) == [None]
        assert analysis.json_default(Path("p.py")) == "p.py"


class TestJSONAnalysisGuards:
    @pytest.mark.parametrize("value", [*NON_FINITE, True])
    def test_classify_complexity_never_marks_non_finite_as_very_high(self, value):
        assert analysis.classify_complexity(value) == "unknown"

    def test_numeric_ignores_bool_and_non_finite(self):
        assert analysis._numeric(True) == 0
        assert analysis._numeric(NAN) == 0
        assert analysis._numeric(INF) == 0
        assert analysis._numeric(0) == 0
        assert analysis._numeric(3.5) == 3.5

    def test_zero_complexity_is_counted_and_non_finite_ignored(self):
        file_result = _file(
            "pkg/z.py",
            entities=[
                _entity("zero", cyclomatic_complexity=0),
                _entity("two", cyclomatic_complexity=2),
                _entity("nan", cyclomatic_complexity=NAN),
                _entity("flag", cyclomatic_complexity=True),
            ],
        )

        stats = analysis.extended_file_metrics(file_result)["complexity_stats"]
        assert stats == {"average": 1.0, "max": 2, "min": 0, "total": 2}
        assert sum(analysis.complexity_distribution(file_result).values()) == 2

    def test_dependency_analysis_ignores_non_finite_coupling(self):
        report = analysis.dependency_analysis(
            _project(
                _file(
                    "pkg/a.py",
                    module_metrics={"advanced_coupling": {"ce": NAN, "ca": True}},
                ),
                _file("pkg/b.py", module_metrics={"advanced_coupling": {"ce": 2, "ca": 1}}),
            )
        )

        assert report["coupling_totals"]["ce"] == 2
        assert report["coupling_totals"]["ca"] == 1

    def test_pattern_analysis_tolerates_non_finite_class_metrics(self):
        patterns = analysis.pattern_analysis(_weird_project())

        assert patterns["god_classes"] == []


class TestConsoleGuards:
    @pytest.mark.parametrize("value", [*NON_FINITE, True])
    def test_metric_status_never_critical_for_non_finite(self, value):
        assert metric_status("cyclomatic_complexity", value) == "unknown"

    @pytest.mark.parametrize("value", NON_FINITE)
    def test_complexity_color_is_neutral_for_non_finite(self, value):
        assert complexity_color(value) == Colors.GRAY

    def test_nan_score_is_shown_as_unknown_not_critical(self):
        reports = ({"overall_quality_score": NAN}, None)
        line = quality_lines(reports, _colored, detailed=False)[0]

        assert "Puntuación de calidad: N/D/100 (Sin datos)" in line
        assert Colors.BRIGHT_RED not in line
        assert Colors.GRAY in line

    def test_breakdown_tolerates_non_finite_counts_and_scores(self):
        reports = (
            {
                "overall_quality_score": 50,
                "problematic_entities": {"a": INF, "b": True, "c": NAN, "d": 2},
            },
            {"overall_score": NAN},
        )
        lines = quality_lines(reports, _plain, detailed=True)

        text = "\n".join(lines)
        assert "D: 2 entidades problemáticas" in text
        assert "A:" not in text and "B:" not in text and "C:" not in text
        assert "Puntuación crítica" not in text

    def test_full_report_with_weird_values_does_not_crash(self):
        project = _weird_project()
        for verbosity in ("quiet", "normal", "verbose", "debug"):
            output = io.StringIO()
            ConsoleReporter(output_stream=output, use_colors=False).generate_report(
                project, verbosity, True, True, True
            )
            assert "weird" in output.getvalue()

    def test_zero_values_are_shown(self):
        file_result = _file(
            "pkg/zero.py",
            module_metrics={"cyclomatic_complexity": 0, "cognitive_complexity": 0},
            entities=[_entity("noop", cyclomatic_complexity=0)],
        )

        assert file_metrics_summary(file_result, _plain) == "CC: 0, CogC: 0"
        assert file_complexity_summary(file_result) == ", CC media: 0.0, CC máx.: 0"

    def test_zero_entity_complexity_is_listed(self):
        output = io.StringIO()
        ConsoleReporter(output_stream=output, use_colors=False).generate_report(
            _project(_file("pkg/a.py", entities=[_entity("noop", cyclomatic_complexity=0)])),
            "verbose",
            show_entities=True,
        )

        assert "noop (CC: 0)" in output.getvalue()

    def test_file_issues_ignore_non_finite_values(self):
        assert analyze_file_issues(_weird_project().files["pkg/weird.py"]) == []


class TestEmptyProjectConsole:
    def test_empty_project_success_rate_is_neutral(self):
        lines = summary_stats_lines(_project(), _colored)

        rate_line = lines[1]
        assert "Tasa de éxito: <" + Colors.GRAY + ">N/D</>" in rate_line
        assert Colors.RED + ">0.0%" not in rate_line
        assert "0.0%" not in rate_line

    def test_empty_project_quiet_line_is_informative_not_a_warning(self):
        line = quiet_line(_project(), 0.0, _plain)

        assert line.startswith(Icons.INFO)
        assert Icons.WARNING not in line

    def test_non_empty_project_keeps_rate_colors(self):
        lines = summary_stats_lines(_project(_file("pkg/a.py")), _colored)

        assert f"<{Colors.GREEN}>100.0%</>" in lines[1]


class TestHTMLGuards:
    def _model(self, results, quality_report=None, advanced=None):
        builder = ReportModelBuilder(ResultsProcessor(), HTMLFormatter())
        return builder.build(results, quality_report, advanced)

    def test_entity_values_drop_non_finite_and_bool(self):
        model = self._model(_weird_project())
        rows = {entity.name: entity for row in model.files for entity in row.entities}

        assert rows["nan_cc"].values["cyclomatic_complexity"] is None
        assert rows["inf_cog"].values["cognitive_complexity"] is None
        assert rows["bool_cc"].values["cyclomatic_complexity"] is None
        assert rows["bool_cc"].line is None  # line_start=True no es una línea
        assert rows["Box.m"].values["cyclomatic_complexity"] is None

    def test_module_and_project_sloc_fall_back_on_non_finite(self):
        model = self._model(_weird_project())

        assert model.files[0].sloc == 10  # line_count, no int(inf)
        assert model.sloc == 10

    @pytest.mark.parametrize("value", [*NON_FINITE, True])
    def test_score_and_entity_count_never_crash(self, value):
        model = self._model(
            _weird_project(),
            {"overall_quality_score": value, "total_entities": value, "recommendations": []},
        )

        assert math.isnan(model.score.value)
        assert model.score.total_entities == 0

    def test_unknown_score_renders_as_unavailable(self, tmp_path, monkeypatch):
        reporter = HTMLReporter(tmp_path / "r.html")
        monkeypatch.setattr(
            reporter.processor,
            "generate_quality_report",
            lambda r: {"overall_quality_score": NAN, "total_entities": INF},
        )
        html = reporter.build_html(_weird_project())

        assert not re.search(r"\bnan\b", html.lower().replace("nan_cc", ""))
        assert "nan/100" not in html.lower()
        assert "N/D" in html
        assert QUALITY_LABELS["unknown"] in html
        assert "quality-unknown" in html
        assert 'class="score-badge quality-unknown"' in html
        assert 'class="pill quality-critical"' not in html

    @pytest.mark.parametrize("value", [*NON_FINITE, True])
    def test_interpret_level_is_none_for_non_finite(self, value):
        assert HTMLFormatter().interpret_level("cyclomatic_complexity", value, "function") is None

    def test_file_rows_have_finite_sort_attributes(self):
        html = HTMLReporter().build_html(_weird_project())

        assert 'data-cc="nan"' not in html and 'data-cc="inf"' not in html
