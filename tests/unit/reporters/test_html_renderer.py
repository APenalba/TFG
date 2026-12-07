"""Tests del renderizador HTML: escapado sistemático (XSS) y métricas de proyecto."""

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
from pypex.reporters.html import HTMLRenderer, PackageNode, PackageOrganizer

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


@pytest.fixture
def project(tmp_path):
    return xss_project(tmp_path)


@pytest.fixture
def renderer(project):
    renderer = HTMLRenderer()
    renderer.set_project_root(project.root_path)
    return renderer


class TestEscaping:
    """Todo dato no confiable se escapa antes de interpolarse en el HTML."""

    def test_module_index_escapes_folders_paths_and_module_names(self, renderer, project):
        html = renderer.render_hierarchical_module_index(project)

        assert_no_raw_payload(html)
        assert "&quot;&gt;&lt;img src=x onerror=alert(1)&gt;" in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        # El icono SVG de la carpeta sigue renderizándose como marcado
        assert "<svg" in html

    def test_modules_section_escapes_everything(self, renderer, project):
        html = renderer.render_hierarchical_modules_section(project)

        assert_no_raw_payload(html)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html  # módulo, entidad, error
        assert "&#x27; onclick=&#x27;alert(1)" in html  # método hijo

    def test_file_analysis_escapes_paths_errors_and_basic_ast_data(self, renderer, project):
        for file_path, file_result in project.files.items():
            assert_no_raw_payload(renderer.render_file_analysis(file_path, file_result))

        basic = next(f for f in project.files.values() if f.basic_ast_data)
        html = renderer.render_basic_ast_data(basic.basic_ast_data)
        assert "<td>&lt;script&gt;alert(1)&lt;/script&gt;</td>" in html
        assert "<td>&quot;&gt;&lt;img src=x onerror=alert(1)&gt;</td>" in html

    def test_entity_metrics_escape_names_components_and_values(self, renderer, project):
        entity = next(f for f in project.files.values() if f.entities).entities[0]
        html = renderer.render_entities([entity])

        assert_no_raw_payload(html)
        assert "Class: &lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_render_children_recursively_renders_nested_classes_and_methods(self, renderer):
        nested_method = EntityAnalysisResult(
            name=f"inner_method_{SCRIPT_PAYLOAD}",
            entity_type="method",
            metrics=_metrics("inner_method", "method", {"cyclomatic_complexity": 4}),
        )
        nested_class = EntityAnalysisResult(
            name=f"Inner_{IMG_PAYLOAD}",
            entity_type="class",
            metrics=_metrics("Inner", "class", {"lcom4": 1}),
            children=[nested_method],
        )
        outer_class = EntityAnalysisResult(
            name="Outer",
            entity_type="class",
            metrics=_metrics("Outer", "class", {"lcom4": 1}),
            children=[nested_class],
        )

        html = renderer.render_entities([outer_class])

        assert_no_raw_payload(html)
        assert "Class: Outer" in html
        assert "Class: Inner_&quot;&gt;&lt;img src=x onerror=alert(1)&gt;" in html
        assert "Method: inner_method_&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert html.count("class='children-section'") == 2

    def test_global_errors_are_escaped(self, renderer, project):
        html = renderer.render_global_errors(project.global_errors)

        assert_no_raw_payload(html)
        assert "&#x27; onclick=&#x27;alert(1)" in html

    def test_project_summary_escapes_project_name(self, renderer, project):
        html = renderer.render_project_summary(project, {"total_entities": 1})

        assert_no_raw_payload(html)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_manually_built_package_node_is_escaped(self, renderer):
        root = PackageNode(name="root", full_path="", files=[], children={}, is_root=True)
        root.children[SCRIPT_PAYLOAD] = PackageNode(
            name=SCRIPT_PAYLOAD, full_path=SCRIPT_PAYLOAD, files=[], children={}
        )

        html = renderer._render_package_tree(root, is_root=True)

        assert_no_raw_payload(html)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_quality_section_escapes_recommendations_and_restricts_profile(self, renderer):
        report = {
            "recommendations": list(PAYLOADS),
            "overall_quality_score": 50.0,
            "threshold_profile": '"); alert(1); ("',
            "threshold_level": SCRIPT_PAYLOAD,
            "total_entities": 3,
            "files_with_issues": 1,
            "critical_errors": 0,
        }

        html = renderer.render_quality_section(report)

        assert_no_raw_payload(html)
        assert "alert(1); (" not in html
        assert """onclick='showAnalysisHelp("basic", "normal")'""" in html

    @pytest.mark.parametrize("profile", ["strict", "normal", "permissive"])
    def test_quality_section_keeps_valid_profiles(self, renderer, profile):
        report = {
            "recommendations": [],
            "overall_quality_score": 90.0,
            "threshold_profile": profile,
            "total_entities": 0,
            "files_with_issues": 0,
            "critical_errors": 0,
        }

        html = renderer.render_quality_section(report)

        assert f"""showAnalysisHelp("basic", "{profile}")""" in html

    def test_quality_section_describes_permissive_scale(self, renderer):
        report = {
            "recommendations": [],
            "overall_quality_score": 90.0,
            "threshold_profile": "permissive",
            "threshold_level": "medium",
            "total_entities": 0,
            "files_with_issues": 0,
            "critical_errors": 0,
        }

        html = renderer.render_quality_section(report)

        assert "Detección Permisiva" in html
        assert "Thresholds MEDIUM ×1.5" in html

    def test_advanced_section_escapes_top_problematic_and_recommendations(self, renderer):
        report = {
            "overall_score": 40.0,
            "recommendations": [SCRIPT_PAYLOAD],
            "metrics_analysis": {
                "cyclomatic_complexity": {
                    "high_complexity_entities": 1,
                    "medium_complexity_entities": 0,
                    "top_problematic": [
                        {
                            "entity": SCRIPT_PAYLOAD,
                            "type": IMG_PAYLOAD,
                            "file": f"/tmp/{IMG_PAYLOAD}/{ATTR_PAYLOAD}.py",
                            "value": ATTR_PAYLOAD,
                        }
                    ],
                }
            },
        }

        html = renderer.render_advanced_quality_section(report)

        assert_no_raw_payload(html)
        assert "<code>&lt;script&gt;alert(1)&lt;/script&gt;</code>" in html

    def test_metric_tooltip_is_not_double_escaped(self, renderer):
        metrics = _metrics("f", "function", {"cyclomatic_complexity": 30})

        html = renderer.render_entity_metrics("function", metrics)

        tooltip = renderer.formatter.get_metric_tooltip("cyclomatic_complexity")
        assert f"title='{tooltip} | Nivel actual: " in html
        for double_escaped in ("&amp;quot;", "&amp;#x27;", "&amp;lt;", "&amp;gt;", "&amp;amp;"):
            assert double_escaped not in html


class TestProjectMetrics:
    """Las métricas reales del proyecto se muestran (antes siempre quedaba vacío)."""

    def test_real_project_metrics_render_populated_table(self, renderer):
        html = renderer.render_project_metrics(_metrics("project", "project", REAL_PROJECT_METRICS))

        assert "project-metrics-card" in html
        assert html.count("<th class='tooltip'") == len(REAL_PROJECT_METRICS)
        for display_name in ("Halstead", "Fan In Out", "Advanced Coupling", "Lines Of Code"):
            assert f">{display_name}</th>" in html

    def test_floats_are_formatted_legibly(self, renderer):
        html = renderer.render_project_metrics(_metrics("project", "project", REAL_PROJECT_METRICS))

        assert "avg_volume: 378.33" in html
        assert "total_loc: 4318<" in html
        assert "documentation_ratio: 0.018" in html
        assert "378.32817" not in html

    def test_filter_excludes_debug_and_empty_values(self, renderer):
        metrics = {
            **REAL_PROJECT_METRICS,
            "debug_info": {"x": 1},
            "halstead_raw": {"x": 1},
            "temp_values": 3,
            "empty": {},
            "none_value": None,
            "partially_empty": {"a": None, "b": 2.0},
        }

        filtered = renderer._filter_project_metrics(metrics)

        assert set(filtered) == {*REAL_PROJECT_METRICS, "partially_empty"}
        assert filtered["partially_empty"] == {"b": 2.0}

    def test_only_internal_metrics_render_nothing(self, renderer):
        metrics = _metrics("project", "project", {"debug_x": 1, "empty": None})

        assert renderer.render_project_metrics(metrics) == ""

    def test_project_metric_names_and_values_are_escaped(self, renderer):
        metrics = _metrics("project", "project", {"halstead": {SCRIPT_PAYLOAD: IMG_PAYLOAD}})

        html = renderer.render_project_metrics(metrics)

        assert_no_raw_payload(html)


class TestPackageOrganizerNodes:
    """Los nodos guardan el nombre en texto plano y el icono aparte."""

    def test_names_are_plain_text_and_icons_are_separate(self, tmp_path):
        files = {
            str(tmp_path / "tests" / "test_mod.py"): FileAnalysisResult(
                file_path=tmp_path / "tests" / "test_mod.py",
                module_name="tests.test_mod",
                file_size=0,
                line_count=0,
            )
        }

        root = PackageOrganizer(tmp_path).organize_files_hierarchically(files)

        assert root.name == tmp_path.name
        assert root.icon  # icono (SVG o emoji) separado del nombre
        node = root.children["tests"]
        assert node.name == "tests"
        assert node.icon.startswith("<svg")
        assert "<svg" not in node.name


def test_safe_id_is_collision_free():
    from pypex.reporters.html.html_formatter import HTMLFormatter

    fmt = HTMLFormatter()
    assert fmt.safe_id("a/b.py") != fmt.safe_id("a_b.py")
    assert fmt.safe_id("a/b.py") == fmt.safe_id("a/b.py")
