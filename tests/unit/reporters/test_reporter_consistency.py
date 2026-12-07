"""Coherencia entre reporters y correcciones del reporte HTML.

Consola, JSON y HTML deben contar las mismas recomendaciones, llamar igual a cada
métrica y marcar como «con problemas» los mismos archivos.
"""

import io
import re
from pathlib import Path

import pytest

from pypex.core.results import (
    EntityAnalysisResult,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import METRIC_LABELS, ResultsProcessor
from pypex.metrics.base import BaseMetric
from pypex.metrics.registry import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters import _console_sections as console_sections
from pypex.reporters._console_style import metric_label as console_label
from pypex.reporters._labels import (
    METRIC_ABBREVIATIONS,
    humanize,
    metric_abbreviation,
    metric_display_name,
    metric_labels,
)
from pypex.reporters._quality import HOT_SPOT_METRICS, select_recommendations
from pypex.reporters.console_reporter import ConsoleReporter
from pypex.reporters.html import HTMLFormatter, HTMLReporter, MetricsDocumentationGenerator
from pypex.reporters.html import view_model as view_model_module
from pypex.reporters.html.html_renderer import HTMLRenderer
from pypex.reporters.html.html_renderer import metric_label as html_label
from pypex.reporters.html.metrics_documentation import (
    FALLBACK_CATEGORY,
    _category_of,
    _inline,
    metric_anchor,
)
from pypex.reporters.html.view_model import ENTITY_COLUMNS, ReportModelBuilder
from pypex.reporters.json_reporter import JSONReporter
from pypex.services.config_service import get_config


@pytest.fixture(autouse=True)
def _reset_global_config():
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


def _entity(name, entity_type="function", line=1, children=(), **metrics):
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(name, entity_type, metrics),
        children=list(children),
        source_info={"line_start": line},
    )


def _file(path, *entities, line_count=30):
    p = Path(path)
    return FileAnalysisResult(
        file_path=p,
        module_name=p.stem,
        file_size=10,
        line_count=line_count,
        entities=list(entities),
    )


def _project(files: dict[str, FileAnalysisResult], root="pkg"):
    return ProjectAnalysisResult(
        project_name="demo",
        root_path=Path(root),
        analysis_timestamp="2026-01-01T00:00:00",
        files=files,
        total_files=len(files),
        successful_files=len(files),
        total_lines_of_code=sum(f.line_count for f in files.values()),
    )


def _boundary_project():
    """Archivos justo por debajo y justo en el umbral medium de CC (20, perfil normal)."""
    files = [
        _file("pkg/below.py", _entity("calm", cyclomatic_complexity=19)),
        _file("pkg/edge.py", _entity("edgy", cyclomatic_complexity=20)),
        _file(
            "pkg/method.py",
            _entity("Svc", "class", children=[_entity("run", "method", cyclomatic_complexity=60)]),
        ),
        _file("pkg/zero.py", _entity("noop", cyclomatic_complexity=0)),
    ]
    return _project({str(f.file_path): f for f in files})


def _html_model(results):
    processor = ResultsProcessor()
    quality = processor.generate_quality_report(results)
    advanced = processor.generate_detailed_quality_report(results)
    return ReportModelBuilder(processor, HTMLFormatter()).build(results, quality, advanced)


def _console(results, verbosity="normal", reporter=None, **flags):
    output = io.StringIO()
    reporter = reporter or ConsoleReporter(output_stream=output, use_colors=False)
    reporter.output = output
    reporter.generate_report(results, verbosity, **flags)
    return output.getvalue()


# --- Recomendaciones ----------------------------------------------------------------


_BASIC = {
    "overall_quality_score": 70.0,
    "recommendations": [
        "🔄 Prioridad Alta: Refactorizar 2 función(es) con alta complejidad ciclomática.",
        "🔄 Prioridad Alta: Refactorizar 2 función(es) con alta complejidad ciclomática.",
        "📊 Prioridad Media: Reducir anidamiento en 1 función(es).",
    ],
}
# El avanzado repite la misma métrica con otro recuento (umbral high frente a medium)
_ADVANCED = {
    "overall_score": 80.0,
    "recommendations": [
        "🔄 Prioridad Alta: Refactorizar 1 función(es) con alta complejidad ciclomática.",
    ],
}


class TestSelectRecommendations:
    def test_prefers_scoring_report_and_deduplicates(self):
        assert select_recommendations(_BASIC, _ADVANCED) == _BASIC["recommendations"][1:]

    def test_falls_back_to_advanced_report(self):
        assert select_recommendations(None, _ADVANCED) == _ADVANCED["recommendations"]

    @pytest.mark.parametrize(
        "report",
        [None, {}, {"recommendations": None}, {"recommendations": "texto"}, {"x": 1}],
    )
    def test_missing_or_invalid_recommendations(self, report):
        assert select_recommendations(report, None) == []

    def test_empty_basic_report_does_not_borrow_advanced_recommendations(self):
        assert select_recommendations({"recommendations": []}, _ADVANCED) == []


class TestRecommendationsMatchAcrossReporters:
    @pytest.fixture
    def patched(self, monkeypatch):
        processor_cls = ResultsProcessor
        monkeypatch.setattr(processor_cls, "generate_quality_report", lambda self, r: _BASIC)
        monkeypatch.setattr(
            processor_cls, "generate_detailed_quality_report", lambda self, r: _ADVANCED
        )
        return _boundary_project()

    def test_json_summary_count_matches_detailed_list(self, patched, tmp_path):
        reporter = JSONReporter()
        summary = reporter._generate_summary_report(patched)
        detailed = reporter._generate_detailed_report(patched)

        expected = select_recommendations(_BASIC, _ADVANCED)
        assert detailed["recommendations"] == expected
        assert detailed["recommendations_count"] == len(expected)
        assert summary["quality_assessment"]["recommendations_count"] == len(expected)

    def test_full_report_keeps_the_same_recommendations(self, patched):
        full = JSONReporter()._generate_full_report(patched)

        assert full["recommendations"] == select_recommendations(_BASIC, _ADVANCED)
        assert full["recommendations_count"] == len(full["recommendations"])

    def test_console_lists_the_same_recommendations(self, patched):
        out = _console(patched, "verbose")
        lines = [line for line in out.splitlines() if re.match(r"\s+\d+\. .*Prioridad", line)]

        assert len(lines) == len(select_recommendations(_BASIC, _ADVANCED))
        assert not any("Refactorizar 1 función" in line for line in lines)

    def test_html_lists_the_same_recommendations(self, patched):
        model = _html_model(patched)

        assert sum(len(items) for items in model.recommendations.values()) == 2
        html = HTMLReporter().build_html(patched)
        assert html.count("Refactorizar 2 función(es)") == 1
        assert "Refactorizar 1 función(es)" not in html


# --- Nombres de las métricas --------------------------------------------------------


class TestSharedMetricLabels:
    @pytest.mark.parametrize("metric_name", sorted(METRIC_LABELS))
    def test_console_html_docs_and_json_use_the_same_name(self, metric_name):
        name = metric_display_name(metric_name)

        assert console_label(metric_name) == name
        assert html_label(metric_name) == name
        metric = get_registry().get_metric(metric_name)
        assert MetricsDocumentationGenerator()._get_metric_display_name(metric) == name
        assert metric_labels([metric_name]) == {metric_name: name}

    def test_unknown_metrics_are_humanized_everywhere(self):
        assert console_label("avg_sloc_ratio") == humanize("avg_sloc_ratio") == "Avg SLOC ratio"
        assert html_label("avg_sloc_ratio") == "Avg SLOC ratio"

    def test_json_reports_expose_the_shared_labels(self):
        results = _boundary_project()
        reporter = JSONReporter()

        for report in (
            reporter._generate_summary_report(results),
            reporter._generate_detailed_report(results),
        ):
            labels = report["metric_labels"]
            assert labels["cyclomatic_complexity"] == metric_display_name("cyclomatic_complexity")
            assert labels["lcom4"] == METRIC_LABELS["lcom4"]

    def test_abbreviations_are_shared(self):
        assert dict(ENTITY_COLUMNS) == {
            name: METRIC_ABBREVIATIONS[name] for name, _ in ENTITY_COLUMNS
        }
        assert metric_abbreviation("lines_of_code") == "SLOC"
        assert metric_abbreviation("halstead") == metric_display_name("halstead")
        assert set(HOT_SPOT_METRICS) <= set(METRIC_ABBREVIATIONS)

    def test_hot_spot_abbreviations_match_in_console_and_html(self):
        results = _project({"pkg/a.py": _file("pkg/a.py", _entity("big", lines_of_code=400))})

        console = _console(results)
        html = HTMLReporter().build_html(results)
        assert "big() - SLOC: 400" in console
        assert ">SLOC</abbr> 400" in html

    def test_console_overview_uses_shared_names(self):
        results = _boundary_project()
        results.project_metrics = MetricsResult("demo", "project", {"lcom4": 2.0})

        assert "Cohesión (LCOM4): 2.0" in "\n".join(
            console_sections.metrics_overview_lines(results, lambda text, color: text)
        )


# --- Archivos con problemas ---------------------------------------------------------


class TestFilesWithIssuesMatch:
    def test_console_and_html_flag_the_same_files(self):
        results = _boundary_project()
        model = _html_model(results)
        html_issues = sorted(
            Path(row.rel_path).name for row in model.files if row.status == "issues"
        )

        out = _console(results)
        section = out.split("Archivos con problemas", 1)[1].split("Archivos sin problemas", 1)[0]
        console_issues = sorted(re.findall(r"• (\w+\.py)", section))

        # CC 20 alcanza el umbral medium (>=); 19 no; los métodos también cuentan
        assert html_issues == console_issues == ["edge.py", "method.py"]
        assert f"Archivos con problemas ({len(html_issues)})" in out

    def test_issue_count_text_uses_singular_and_plural(self):
        files = {
            "pkg/a.py": _file(
                "pkg/a.py",
                _entity("one", cyclomatic_complexity=25),
                _entity("two", cyclomatic_complexity=30),
            )
        }
        out = _console(_project(files))

        assert "Complejidad ciclomática alta en 2 entidades" in out


# --- Reporte HTML: anclas, organizador y puntos críticos ------------------------------


class TestHTMLAnchors:
    def test_outside_files_with_same_basename_get_distinct_anchors(self, tmp_path):
        root = tmp_path / "project"
        outside_a = tmp_path / "vendor_a" / "util.py"
        outside_b = tmp_path / "vendor_b" / "util.py"
        inside = root / "util.py"
        files = {
            str(path): _file(path, _entity(f"f{index}", cyclomatic_complexity=1))
            for index, path in enumerate((inside, outside_a, outside_b))
        }
        results = _project(files, root=root)

        model = _html_model(results)
        anchors = [row.anchor for row in model.files]
        assert len(set(anchors)) == 3
        by_key = {row.key: row for row in model.files}
        assert by_key[str(inside)].rel_path == "util.py"
        assert by_key[str(inside)].in_tree is True
        assert by_key[str(outside_a)].rel_path == outside_a.as_posix()
        assert by_key[str(outside_a)].in_tree is False

        html = HTMLReporter().build_html(results)
        ids = re.findall(r'\sid="([^"]+)"', html)
        assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]

    def test_outside_file_cannot_hijack_tree_entry(self, tmp_path):
        root = tmp_path / "pkg"
        inside = root / "other" / "a.py"
        # Ruta relativa externa con el mismo texto que la ruta relativa interna
        outside = Path("other") / "a.py"
        files = {
            str(inside): _file(inside, _entity("inner", cyclomatic_complexity=1)),
            str(outside): _file(outside, _entity("outer", cyclomatic_complexity=1)),
        }
        model = _html_model(_project(files, root=root))
        rows = {row.key: row for row in model.files}

        assert rows[str(inside)].anchor != rows[str(outside)].anchor
        assert rows[str(inside)].in_tree and not rows[str(outside)].in_tree
        tree_html = HTMLReporter().layout.render_tree(model)
        assert f'href="#{rows[str(inside)].anchor}"' in tree_html
        assert f'href="#{rows[str(outside)].anchor}"' not in tree_html

    @pytest.mark.parametrize("form", ["absolute", "relative"])
    def test_hot_spot_anchor_resolves_relative_and_absolute_paths(
        self, tmp_path, monkeypatch, form
    ):
        root = tmp_path / "pkg"
        path = root / "core" / "mod.py"
        results = _project(
            {str(path): _file(path, _entity("tangled", cyclomatic_complexity=80))}, root=root
        )
        spot_path = str(path) if form == "absolute" else "core/mod.py"

        def fake_rank(processor, results, limit=5):
            return [
                {
                    "entity_name": "tangled",
                    "entity_type": "function",
                    "file_path": spot_path,
                    "line_start": 1,
                    "metric": "cyclomatic_complexity",
                    "value": 80,
                    "metrics": {"cyclomatic_complexity": 80},
                }
            ]

        monkeypatch.setattr(view_model_module, "rank_hot_spots", fake_rank)
        model = _html_model(results)

        assert model.hot_spots[0].anchor == model.files[0].anchor
        assert model.hot_spots[0].rel_path == "core/mod.py"

    def test_hot_spot_with_unknown_file_has_no_anchor(self, monkeypatch):
        def fake_rank(processor, results, limit=5):
            return [
                {
                    "entity_name": "ghost",
                    "entity_type": "function",
                    "file_path": None,
                    "line_start": True,
                    "metric": "cyclomatic_complexity",
                    "value": 5,
                    "metrics": {"cyclomatic_complexity": 5},
                }
            ]

        monkeypatch.setattr(view_model_module, "rank_hot_spots", fake_rank)
        spot = _html_model(_boundary_project()).hot_spots[0]

        assert spot.anchor == "" and spot.rel_path == "" and spot.line is None


class TestPackageStatisticsCache:
    def test_statistics_follow_the_results_root(self, tmp_path):
        reporter = HTMLReporter(tmp_path / "r.html")
        first_root = tmp_path / "first"
        second_root = tmp_path / "second"
        first = _project({str(first_root / "a.py"): _file(first_root / "a.py")}, root=first_root)
        second = _project(
            {
                str(second_root / "x" / "b.py"): _file(second_root / "x" / "b.py"),
                str(second_root / "c.py"): _file(second_root / "c.py"),
            },
            root=second_root,
        )

        reporter.generate_report(first)
        assert reporter.get_package_statistics(first)["total_files"] == 1
        stats = reporter.get_package_statistics(second)

        assert stats["total_files"] == 2
        assert stats["total_packages"] == 1
        assert reporter.organizer is not None
        assert reporter.organizer.matches_root(second_root)


class TestHTMLPlurals:
    def test_file_detail_and_stats_use_singular(self):
        results = _project({"pkg/a.py": _file("pkg/a.py", _entity("only"))})
        renderer = HTMLRenderer()
        model = _html_model(results)

        assert "· 1 entidad</span>" in renderer.render_file_detail(model.files[0])
        assert "1 correcto · 0 fallidos" in renderer.render_stats(model)

    def test_file_detail_uses_plural(self):
        results = _project({"pkg/a.py": _file("pkg/a.py", _entity("a"), _entity("b"))})
        model = _html_model(results)

        assert "· 2 entidades</span>" in HTMLRenderer().render_file_detail(model.files[0])


# --- Documentación de métricas -------------------------------------------------------


class _WeirdMetric(BaseMetric):
    def __init__(self):
        super().__init__('custom "metric" <x>', "Métrica personalizada de prueba")


class TestMetricsDocumentation:
    def test_metric_anchor_is_a_safe_unique_id(self):
        anchor = metric_anchor('a "b" <c>')

        assert anchor.startswith("metric-")
        assert re.fullmatch(r"metric-[A-Za-z0-9_-]+", anchor)
        assert metric_anchor("a/b") != metric_anchor("a_b")

    def test_custom_metric_is_documented_in_fallback_category(self):
        metric = _WeirdMetric()
        get_registry().register_metric(metric)
        generator = MetricsDocumentationGenerator()

        categories = generator._organize_metrics_by_category()
        html = generator.generate_metrics_documentation()
        navigation = generator.get_navigation()

        assert metric in categories[FALLBACK_CATEGORY]
        assert f'id="{metric_anchor(metric.name)}"' in html
        assert 'id="metric-custom "' not in html
        assert '<section class="doc-metric" id="metric-custom' in html
        assert navigation[-1][0] == FALLBACK_CATEGORY
        assert navigation[-1][2] == [(metric_anchor(metric.name), humanize(metric.name))]
        assert "<strong>18 métricas</strong>" in html

    def test_unknown_names_fall_back_instead_of_being_dropped(self):
        assert _category_of("totally_custom") == FALLBACK_CATEGORY
        assert _category_of("design_complexity") == "Diseño"

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("`f(**kwargs)` y **negrita**", "<code>f(**kwargs)</code> y <strong>negrita</strong>"),
            ("`**no**` **sí**", "<code>**no**</code> <strong>sí</strong>"),
            ("**a `b` c**", "<strong>a <code>b</code> c</strong>"),
            ("x ** 2 y **kwargs", "x ** 2 y **kwargs"),
            ("`a` `b`", "<code>a</code> <code>b</code>"),
        ],
    )
    def test_inline_protects_code_spans_before_bold(self, text, expected):
        assert _inline(text) == expected

    def test_every_registered_metric_has_examples(self):
        generator = MetricsDocumentationGenerator()
        names = get_registry().get_available_metrics()

        missing = [name for name in names if name not in generator._METRIC_EXAMPLES]
        assert missing == []
        for name in names:
            rendered = generator._generate_metric_examples(get_registry().get_metric(name))
            assert rendered.startswith("<h4>Ejemplos</h4>"), name
