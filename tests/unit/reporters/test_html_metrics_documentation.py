"""Tests del generador de documentación de métricas del reporte HTML."""

import re

import pytest

from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.parser.ast_parser import ASTParser
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.reporters.html import MetricsDocumentationGenerator
from pypex.reporters.html.metrics_documentation import _format_threshold
from pypex.services.config_service import get_config
from tests.unit.reporters.test_html_renderer import SCRIPT_PAYLOAD, assert_no_raw_payload


@pytest.fixture(autouse=True)
def _reset_global_config():
    """ConfigService y ThresholdConfig son singletons: restaurarlos entre tests."""
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


@pytest.fixture
def generator():
    return MetricsDocumentationGenerator()


def _metric(name: str):
    return get_registry().get_metric(name)


def _ranges(html: str) -> list[str]:
    return re.findall(r"<span class='threshold-range'>([^<]*)</span>", html)


class TestCoverage:
    """Todas las métricas registradas se documentan en su categoría."""

    def test_documents_all_16_metrics(self, generator):
        html = generator.generate_metrics_documentation()

        assert html.count("<details class='metric-card'") == 16
        assert len(get_registry().get_all_metrics_instances()) == 16
        assert "<strong>16 métricas</strong>" in html

    def test_design_category_contains_design_complexity(self, generator):
        categories = generator._organize_metrics_by_category()

        design = [metric.name for metric in categories["🏗️ Diseño"]]
        complexity = [metric.name for metric in categories["🧮 Complejidad"]]
        assert design == ["design_complexity"]
        assert "design_complexity" not in complexity

    def test_every_metric_has_what_is_section(self, generator):
        for metric in get_registry().get_all_metrics_instances():
            doc = generator._extract_metric_documentation(metric)
            assert re.search(r"<h5>❓ ¿Qué (es|son) ", doc), metric.name

    @pytest.mark.parametrize(
        ("metric_name", "heading"),
        [
            ("cyclomatic_complexity", "¿Qué es la Complejidad Ciclomática?"),
            ("halstead", "¿Qué son las métricas de Halstead?"),
        ],
    )
    def test_what_is_heading_is_full_docstring_heading(self, generator, metric_name, heading):
        doc = generator._extract_metric_documentation(_metric(metric_name))

        assert f"<h5>❓ {heading}</h5>" in doc

    def test_how_section_matches_any_como_se_heading(self, generator):
        # Halstead usa "¿Cómo se identifican operadores y operandos?"
        for name in ("cyclomatic_complexity", "halstead"):
            doc = generator._extract_metric_documentation(_metric(name))
            assert "<h5>🔢 Cálculo</h5>" in doc, name


class TestFormatting:
    """Markdown básico, listas agrupadas y escapado previo del texto."""

    def test_bold_is_balanced_without_leftover_asterisks(self, generator):
        html = generator.generate_metrics_documentation()

        assert html.count("<strong>") == html.count("</strong>")
        assert "**" not in html
        assert generator._format_doc_text("a **b** c **d**") == (
            "<p>a <strong>b</strong> c <strong>d</strong></p>"
        )

    def test_consecutive_list_items_share_one_ul(self, generator):
        html = generator._format_doc_text("Intro\n- uno\n- dos\n* tres\n\nTexto\n- cuatro")

        assert html == (
            "<p>Intro</p><ul><li>uno</li><li>dos</li><li>tres</li></ul>"
            "<p>Texto</p><ul><li>cuatro</li></ul>"
        )

    def test_no_ul_wraps_a_single_li_inside_real_docs(self, generator):
        doc = generator._extract_metric_documentation(_metric("cyclomatic_complexity"))

        assert doc.count("<ul>") == doc.count("</ul>")
        assert "</ul><ul>" not in doc
        assert doc.count("<li>") > doc.count("<ul>")

    def test_raw_text_is_escaped_before_markdown(self, generator):
        html = generator._format_doc_text(f"{SCRIPT_PAYLOAD} **a<b** `x > 1`")

        assert_no_raw_payload(html)
        assert "<strong>a&lt;b</strong>" in html
        assert "<code>x &gt; 1</code>" in html

    def test_examples_are_escaped(self, generator):
        html = generator._generate_metric_examples(_metric("halstead"))

        assert "if n &lt;= 0:" in html
        assert "<= 0" not in html

    def test_untrusted_metric_attributes_are_escaped(self, generator):
        class FakeMetric:
            """Docstring.

            ## ¿Qué es <script>alert(1)</script>?
            Texto con <img src=x onerror=alert(1)>.
            """

            name = SCRIPT_PAYLOAD
            description = "<img src=x onerror=alert(1)>"

            def get_default_thresholds(self):
                return {"low": 1, "medium": 2, "high": 3}

        html = generator._generate_metric_documentation(FakeMetric())

        assert_no_raw_payload(html)
        assert "¿Qué es &lt;script&gt;alert(1)&lt;/script&gt;?" in html


class TestThresholds:
    """Los umbrales reflejan el perfil activo y los umbrales personalizados."""

    def test_normal_profile_uses_default_thresholds(self, generator):
        metric = _metric("cyclomatic_complexity")
        thresholds = metric.get_default_thresholds()
        low, medium, high = (f"{float(thresholds[k]):g}" for k in ("low", "medium", "high"))

        html = generator._get_metric_thresholds(metric)

        assert _ranges(html) == [
            f"&lt; {low}",
            f"{low} - {medium}",
            f"{medium} - {high}",
            f"≥ {high}",
        ]

    @pytest.mark.parametrize("profile", ["strict", "permissive"])
    def test_ranges_follow_active_profile(self, generator, profile):
        metric = _metric("cyclomatic_complexity")
        normal = generator._get_metric_thresholds(metric)

        get_threshold_config().set_active_profile(profile)
        html = generator._get_metric_thresholds(metric)

        expected = get_threshold_config().get_thresholds(metric.name)
        assert html != normal
        assert _ranges(html) == [
            f"&lt; {_format_threshold(expected['low'])}",
            f"{_format_threshold(expected['low'])} - {_format_threshold(expected['medium'])}",
            f"{_format_threshold(expected['medium'])} - {_format_threshold(expected['high'])}",
            f"≥ {_format_threshold(expected['high'])}",
        ]

    def test_custom_thresholds_are_used(self, generator):
        get_threshold_config().set_thresholds(
            "cyclomatic_complexity", {"low": 3, "medium": 7, "high": 42}
        )

        html = generator._get_metric_thresholds(_metric("cyclomatic_complexity"))

        assert _ranges(html) == ["&lt; 3", "3 - 7", "7 - 42", "≥ 42"]

    def test_falls_back_to_metric_defaults(self, generator, monkeypatch):
        config = get_threshold_config()

        def broken(*_args, **_kwargs):
            raise RuntimeError("sin configuración")

        monkeypatch.setattr(config, "get_thresholds", broken)

        class Metric:
            name = "fake"

            def get_default_thresholds(self):
                return {"low": 1.5, "medium": 2, "high": 9}

        assert _ranges(generator._get_metric_thresholds(Metric())) == [
            "&lt; 1.5",
            "1.5 - 2",
            "2 - 9",
            "≥ 9",
        ]


class TestDocumentedExamplesMatchActualMetrics:
    """Los scores documentados en los ejemplos coinciden con el cálculo real de PyPex."""

    @pytest.mark.parametrize(
        ("metric_name", "example_type"),
        [
            (metric_name, example_type)
            for metric_name, cases in MetricsDocumentationGenerator._METRIC_EXAMPLES.items()
            for example_type in cases
        ],
    )
    def test_example_score_matches_pypex_calculation(
        self, tmp_path, generator, metric_name, example_type
    ):
        example = generator._METRIC_EXAMPLES[metric_name][example_type]
        snippet_file = tmp_path / f"{metric_name}_{example_type}.py"
        snippet_file.write_text(example["code"] + "\n", encoding="utf-8")

        astroid_module = ASTParser().parse_with_astroid(snippet_file)
        module_entity = AstroidNodeVisitor(astroid_module, str(snippet_file)).analyze()
        assert len(module_entity.functions) == 1

        metric = _metric(metric_name)
        calculated = metric.calculate_function(module_entity.functions[0])

        if metric_name == "halstead":
            assert isinstance(calculated, dict)
            expected_score = (
                f"V={calculated['volume']:.1f}, "
                f"D={calculated['difficulty']:.1f}, "
                f"E={calculated['effort']:.1f}"
            )
            assert example["score"] == expected_score
        else:
            assert float(example["score"]) == float(calculated)

        rendered = generator._generate_metric_examples(metric)
        assert f"<strong>Resultado:</strong> {example['score']}<br>" in rendered
