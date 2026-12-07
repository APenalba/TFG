"""Tests del renderizador de la vista «Análisis»: escapado (XSS), tablas y estados."""

import re
from pathlib import Path

import pytest

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters._quality import resolve_quality_reports
from pypex.reporters.html import HTMLRenderer, PageLayout, ReportModelBuilder
from pypex.reporters.html.html_renderer import (
    NOT_APPLICABLE,
    _csv_filename,
    clean_metrics,
    toggle_all_controls,
)
from pypex.reporters.html.view_model import ReportModel
from pypex.services.config_service import get_config
from tests.unit.core.test_results_processor import _project_with_entities

SCRIPT_PAYLOAD = "<script>alert(1)</script>"
IMG_PAYLOAD = '"><img src=x onerror=alert(1)>'
ATTR_PAYLOAD = "' onclick='alert(1)"
PAYLOADS = (SCRIPT_PAYLOAD, IMG_PAYLOAD, ATTR_PAYLOAD)

# Fragmentos que solo pueden aparecer si algún payload se interpoló sin escapar
DANGEROUS_FRAGMENTS = ("<script>alert(1)", "<img src=x", "onclick='alert(1)")

# Métricas de proyecto tal y como las produce el analizador
REAL_PROJECT_METRICS = {
    "halstead": {
        "avg_volume": 378.32817490163086,
        "max_volume": 2118.687454799002,
        "total_entities": 141.0,
        "high_volume_entities": 1,
    },
    "fan_in_out": {"avg_coupling": 3.2836879432624113, "total_import_coupling": 71},
    "advanced_coupling": {"avg_instability": 1.0, "avg_cbo": 4.0, "avg_rfc": 20.5},
    "lines_of_code": {
        "total_loc": 4318.0,
        "total_sloc": 3346.0,
        "documentation_ratio": 0.017931858936043037,
    },
}


def assert_no_raw_payload(html: str) -> None:
    """Comprueba que ningún payload XSS aparece sin escapar en el HTML."""
    for fragment in DANGEROUS_FRAGMENTS:
        assert fragment not in html, f"Payload sin escapar en el HTML: {fragment!r}"


def _metrics(name: str, entity_type: str, metrics: dict) -> MetricsResult:
    return MetricsResult(entity_name=name, entity_type=entity_type, metrics=metrics)


def xss_project(root: Path) -> ProjectAnalysisResult:
    """Proyecto cuyos datos no confiables contienen payloads XSS en todos los campos."""
    folder = root / IMG_PAYLOAD
    child = EntityAnalysisResult(
        name=ATTR_PAYLOAD,
        entity_type="method",
        metrics=_metrics(ATTR_PAYLOAD, "method", {"cyclomatic_complexity": 3}),
    )
    entity = EntityAnalysisResult(
        name=SCRIPT_PAYLOAD,
        entity_type="class",
        metrics=_metrics(
            SCRIPT_PAYLOAD,
            "class",
            {
                "cyclomatic_complexity": 12,
                SCRIPT_PAYLOAD: 5,
                "halstead": {IMG_PAYLOAD: 1.5, "volume": SCRIPT_PAYLOAD},
            },
        ),
        children=[child],
    )
    detailed = FileAnalysisResult(
        file_path=folder / "detailed.py",
        module_name=SCRIPT_PAYLOAD,
        file_size=10,
        line_count=3,
        module_metrics=_metrics("detailed", "module", {"lines_of_code": 3}),
        entities=[entity],
        errors=[
            AnalysisError(
                message=SCRIPT_PAYLOAD,
                severity=ErrorSeverity.ERROR,
                component=IMG_PAYLOAD,
                file_path=ATTR_PAYLOAD,
            )
        ],
    )
    basic = FileAnalysisResult(
        file_path=folder / "basic.py",
        module_name=IMG_PAYLOAD,
        file_size=5,
        line_count=1,
        basic_ast_data={SCRIPT_PAYLOAD: IMG_PAYLOAD, "functions": ATTR_PAYLOAD},
    )
    return ProjectAnalysisResult(
        project_name=SCRIPT_PAYLOAD,
        root_path=root,
        analysis_timestamp=IMG_PAYLOAD,
        project_metrics=_metrics(
            "project", "project", {**REAL_PROJECT_METRICS, "lines_of_code_raw": {"x": 1}}
        ),
        files={str(detailed.file_path): detailed, str(basic.file_path): basic},
        global_errors=[
            AnalysisError(
                message=ATTR_PAYLOAD, severity=ErrorSeverity.CRITICAL, component=SCRIPT_PAYLOAD
            )
        ],
    )


EMOJI_RE = re.compile("[\u2600-\u27bf\U0001f300-\U0001faff]")


@pytest.fixture(autouse=True)
def _reset_global_config():
    """ConfigService y ThresholdConfig son singletons: restaurarlos entre tests."""
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


def build_model(results: ProjectAnalysisResult) -> ReportModel:
    processor = ResultsProcessor()
    quality, advanced = resolve_quality_reports(processor, results)
    return ReportModelBuilder(processor, HTMLRenderer().formatter).build(results, quality, advanced)


def complex_project(root: Path) -> ProjectAnalysisResult:
    """Proyecto con una función muy compleja (CC y complejidad esencial altísimas)."""
    function = EntityAnalysisResult(
        name="tangled",
        entity_type="function",
        metrics=_metrics(
            "tangled", "function", {"cyclomatic_complexity": 200, "essential_complexity": 90}
        ),
        source_info={"line_start": 3},
    )
    file_result = FileAnalysisResult(
        file_path=root / "mod.py",
        module_name="mod",
        file_size=10,
        line_count=3,
        entities=[function],
    )
    return ProjectAnalysisResult(
        project_name="p",
        root_path=root,
        analysis_timestamp="2026-01-01T00:00:00",
        files={str(file_result.file_path): file_result},
    )


@pytest.fixture
def project(tmp_path):
    return xss_project(tmp_path)


@pytest.fixture
def model(project):
    return build_model(project)


@pytest.fixture
def renderer():
    return HTMLRenderer()


class TestEscaping:
    """Todo dato no confiable se escapa antes de interpolarse en el HTML."""

    def test_analysis_view_escapes_everything(self, renderer, model):
        html = renderer.render_analysis(model)

        assert_no_raw_payload(html)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_global_errors_are_escaped(self, renderer, model):
        html = renderer.render_global_errors(model.global_errors)

        assert_no_raw_payload(html)
        assert "callout-danger" in html
        assert "&#x27; onclick=&#x27;alert(1)" in html

    def test_file_detail_escapes_paths_errors_and_basic_ast_data(self, renderer, model):
        html = "".join(renderer.render_file_detail(row) for row in model.files)

        assert_no_raw_payload(html)
        assert "&quot;&gt;&lt;img src=x onerror=alert(1)&gt;/" in html
        assert "Datos estructurales" in html

    def test_entity_names_are_escaped(self, renderer, model):
        detailed = next(row for row in model.files if row.entities)
        html = renderer.render_entities(detailed)

        assert_no_raw_payload(html)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "&#x27; onclick=&#x27;alert(1)" in html

    def test_metric_groups_escape_names_and_values(self, renderer):
        html = renderer.render_metric_groups({SCRIPT_PAYLOAD: {IMG_PAYLOAD: ATTR_PAYLOAD}})

        assert_no_raw_payload(html)

    def test_recommendations_are_escaped(self, renderer, model):
        model.recommendations = {"Alta": [SCRIPT_PAYLOAD], "General": [ATTR_PAYLOAD]}

        html = renderer.render_recommendations(model)

        assert_no_raw_payload(html)
        assert "<li>&lt;script&gt;alert(1)&lt;/script&gt;</li>" in html

    def test_layout_tree_and_header_are_escaped(self, model):
        layout = PageLayout()
        html = layout.render_topbar(model) + layout.render_tree(model)

        assert_no_raw_payload(html)
        assert 'class="tree-dir"' in html

    def test_project_name_in_summary_is_escaped(self, renderer, model):
        html = renderer.render_summary(model)

        assert_no_raw_payload(html)
        assert '<span class="mono">&lt;script&gt;alert(1)&lt;/script&gt;</span>' in html


class TestNoEmoji:
    """La interfaz no usa emojis como iconos: solo SVG de trazo."""

    def test_analysis_and_layout_have_no_emoji(self, renderer):
        model = build_model(_project_with_entities())
        layout = PageLayout()
        html = renderer.render_analysis(model) + layout.render_topbar(model)
        html += layout.render_sidebar(model, [])

        assert not EMOJI_RE.search(html)
        assert 'stroke-width="1.5"' in html


class TestSummary:
    def test_stats_strip_shows_key_indicators(self, renderer):
        model = build_model(_project_with_entities())

        html = renderer.render_stats(model)

        assert html.startswith('<dl class="stats">')
        for label in ("Calidad", "Archivos", "SLOC", "Entidades", "Tiempo", "Perfil"):
            assert f"<dt>{label}</dt>" in html
        assert f"{model.score.value:.1f}" in html

    def test_score_note_is_inline_disclosure(self, renderer):
        model = build_model(_project_with_entities())

        html = renderer.render_score_note(model)

        assert html.startswith('<details class="disclosure" id="score-details">')
        assert "Cómo se calcula la puntuación" in html
        assert "sin ninguna métrica en nivel alto" in html

    def test_score_note_describes_weighted_score_in_strict(self, renderer):
        get_config().set("thresholds_profile", "strict")
        get_threshold_config().set_active_profile("strict")
        model = build_model(_project_with_entities())

        html = renderer.render_score_note(model)

        assert model.score.analysis == "advanced"
        assert "Cada entidad pesa 1" in html
        assert "×0.7" in html


class TestFilesTable:
    def test_rows_expose_sort_and_filter_data(self, renderer, model):
        html = renderer.render_files(model)

        for row in model.files:
            assert f'data-href="#{row.anchor}"' in html
            assert f'data-status="{row.status}"' in html
        for key in ("sloc", "entities", "cc", "cogc", "issues"):
            assert f'data-sort="{key}"' in html
            assert f"data-{key}=" in html
        assert '<th scope="col" aria-sort="ascending">' in html
        assert 'id="file-filter"' in html

    def test_failed_filter_appears_only_with_failed_files(self, renderer, model):
        assert {row.status for row in model.files} == {"failed", "ok"}
        assert 'data-filter="failed"' in renderer.render_files(model)

        clean = build_model(_project_with_entities())
        assert 'data-filter="failed"' not in renderer.render_files(clean)

    def test_empty_project_shows_empty_state(self, renderer, tmp_path):
        empty = build_model(ProjectAnalysisResult("p", tmp_path, "2026-01-01T00:00:00"))

        html = renderer.render_files(empty)

        assert "No se ha analizado ningún archivo." in html
        assert 'id="files-table"' not in html


class TestEntities:
    def test_class_rows_only_show_class_level_columns(self, renderer, model):
        detailed = next(row for row in model.files if row.entities)

        html = renderer.render_entities(detailed)

        class_row = html.split('<tr class="depth-0">', 1)[1].split("</tr>", 1)[0]
        assert NOT_APPLICABLE in class_row
        assert '<tr class="depth-1">' in html

    def test_cells_over_threshold_are_highlighted(self, renderer, tmp_path):
        model = build_model(complex_project(tmp_path))
        (row,) = model.files

        html = renderer.render_entities(row)

        assert row.status == "issues"
        assert '<td class="num cell-very-high">200</td>' in html
        assert '<span class="pill lvl-very-high">Muy alta</span>' in html
        assert "Complejidad esencial 90" in html  # alerta fuera de las columnas clave


class TestHotSpots:
    def test_rows_link_to_their_file(self, renderer):
        model = build_model(_project_with_entities())

        html = renderer.render_hot_spots(model)

        assert model.hot_spots
        for spot in model.hot_spots:
            assert f'href="#{spot.anchor}"' in html
        assert "<abbr" in html


class TestRecommendations:
    def test_groups_render_in_priority_order(self, renderer, model):
        model.recommendations = {"Alta": ["a"], "Media": ["b"], "General": ["c"]}

        html = renderer.render_recommendations(model)

        assert html.index("Prioridad alta") < html.index("Prioridad media") < html.index("General")

    def test_empty_recommendations_explain_why(self, renderer, model):
        model.recommendations = {}

        html = renderer.render_recommendations(model)

        assert "no hay nada que recomendar" in html


class TestProjectMetrics:
    """Las métricas reales del proyecto se muestran como rejilla clave-valor."""

    def test_real_project_metrics_render_groups(self, renderer):
        html = renderer.render_project_metrics(REAL_PROJECT_METRICS)

        assert 'id="project-metrics"' in html
        assert html.count('class="kv-group"') == len(REAL_PROJECT_METRICS)
        for label in ("Halstead", "Fan-in / Fan-out", "Acoplamiento avanzado", "Líneas de código"):
            assert f">{label}</p>" in html

    def test_floats_are_formatted_legibly(self, renderer):
        html = renderer.render_project_metrics(REAL_PROJECT_METRICS)

        assert ">378.33<" in html
        assert ">4318<" in html
        assert ">0.018<" in html
        assert "378.32817" not in html

    def test_filter_excludes_debug_and_empty_values(self):
        metrics = {
            **REAL_PROJECT_METRICS,
            "debug_info": {"x": 1},
            "halstead_raw": {"x": 1},
            "temp_values": 3,
            "empty": {},
            "none_value": None,
            "partially_empty": {"a": None, "b": 2.0},
        }

        filtered = clean_metrics(metrics)

        assert set(filtered) == {*REAL_PROJECT_METRICS, "partially_empty"}
        assert filtered["partially_empty"] == {"b": 2.0}

    def test_only_internal_metrics_render_nothing(self, renderer):
        assert renderer.render_project_metrics({"debug_x": 1, "empty": None}) == ""


class TestUXControls:
    """Expandir/contraer todo y exportar CSV."""

    def test_files_toolbar_has_csv_export_button(self, renderer):
        model = build_model(_project_with_entities())
        html = renderer.render_files(model)

        button = re.search(r'<button[^>]*data-action="export-csv"[^>]*>', html)
        assert button is not None
        assert 'data-table="files-table"' in button.group(0)
        assert 'type="button"' in button.group(0)
        assert "Exportar CSV</button>" in html
        # El botón vive en la barra de herramientas (oculta al imprimir)
        toolbar = html.split('<div class="toolbar">', 1)[1].split('<div class="table-wrap">', 1)[0]
        assert 'data-action="export-csv"' in toolbar

    def test_csv_filename_is_a_safe_slug(self, renderer, model):
        html = renderer.render_files(model)

        filename = re.search(r'data-filename="([^"]*)"', html)
        assert filename is not None
        assert re.fullmatch(r"pypex-[\w-]+-archivos\.csv", filename.group(1))
        assert _csv_filename("") == "pypex-proyecto-archivos.csv"
        assert _csv_filename("mi proyecto/v2") == "pypex-mi-proyecto-v2-archivos.csv"

    def test_file_detail_list_has_expand_and_collapse_all(self, renderer, model):
        html = renderer.render_files(model)

        assert 'id="file-list"' in html
        assert 'data-details="#file-list &gt; details" data-open="true"' in html
        assert 'data-details="#file-list &gt; details" data-open="false"' in html
        assert ">Expandir todo</button>" in html and ">Contraer todo</button>" in html

    def test_empty_project_has_no_controls(self, renderer, tmp_path):
        empty = build_model(ProjectAnalysisResult("p", tmp_path, "2026-01-01T00:00:00"))
        html = renderer.render_files(empty)

        assert "export-csv" not in html
        assert "data-details" not in html

    def test_sidebar_tree_has_expand_and_collapse_all(self, model):
        html = PageLayout().render_tree(model)

        assert 'data-details="#file-tree details" data-open="true"' in html
        assert 'data-details="#file-tree details" data-open="false"' in html
        assert html.index("data-details") < html.index('id="file-tree"')

    def test_toggle_controls_have_accessible_names(self):
        html = toggle_all_controls("#x details", SCRIPT_PAYLOAD)

        assert_no_raw_payload(html)
        assert 'role="group"' in html
        assert html.count('type="button"') == 2
        # El nombre accesible incluye el texto visible (WCAG 2.5.3)
        assert 'aria-label="Expandir todo: ' in html
        assert 'aria-label="Contraer todo: ' in html
