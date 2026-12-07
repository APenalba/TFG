"""Tests del generador de documentación de métricas del reporte HTML."""

import re

import pytest

from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.parser.ast_parser import ASTParser
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.reporters.html import MetricsDocumentationGenerator
from pypex.reporters.html.metrics_documentation import _format_threshold, _inline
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
    return re.findall(r'<span class="threshold-range">([^<]*)</span>', html)


class TestCoverage:
    """Todas las métricas registradas se documentan en su categoría."""

    def test_documents_all_18_metrics(self, generator):
        html = generator.generate_metrics_documentation()

        assert html.count('<section class="doc-metric"') == 18
        assert len(get_registry().get_all_metrics_instances()) == 18
        assert "<strong>18 métricas</strong>" in html

    def test_design_category_contains_design_metrics(self, generator):
        categories = generator._organize_metrics_by_category()

        design = [metric.name for metric in categories["Diseño"]]
        complexity = [metric.name for metric in categories["Complejidad"]]
        assert design == ["design_complexity", "inheritance_depth"]
        assert "design_complexity" not in complexity

    def test_size_category_contains_abc_metric(self, generator):
        categories = generator._organize_metrics_by_category()

        size = [metric.name for metric in categories["Tamaño"]]
        assert size == ["lines_of_code", "parameter_count", "abc_metric"]
        assert "abc_metric" in generator._METRIC_EXAMPLES

    def test_every_metric_has_what_is_section(self, generator):
        for metric in get_registry().get_all_metrics_instances():
            doc = generator._extract_metric_documentation(metric)
            assert re.search(r"<h4>¿Qué (es|son) ", doc), metric.name

    @pytest.mark.parametrize(
        ("metric_name", "heading"),
        [
            ("cyclomatic_complexity", "¿Qué es la Complejidad Ciclomática?"),
            ("halstead", "¿Qué son las métricas de Halstead?"),
        ],
    )
    def test_what_is_heading_is_full_docstring_heading(self, generator, metric_name, heading):
        doc = generator._extract_metric_documentation(_metric(metric_name))

        assert f"<h4>{heading}</h4>" in doc

    def test_how_section_matches_any_como_se_heading(self, generator):
        # Halstead usa "¿Cómo se identifican operadores y operandos?"
        for name in ("cyclomatic_complexity", "halstead"):
            doc = generator._extract_metric_documentation(_metric(name))
            assert "<h4>Cálculo</h4>" in doc, name


class TestFormatting:
    """Markdown básico, listas agrupadas y escapado previo del texto."""

    def test_bold_is_balanced_without_leftover_asterisks(self, generator):
        html = generator.generate_metrics_documentation()

        assert html.count("<strong>") == html.count("</strong>")
        # Solo quedan ``**`` literales (el operador potencia, ``**kwargs``), nunca negritas
        assert not re.search(r"\*\*[A-Za-zÁÉÍÓÚáéíóú][^*<]*\*\*", html)
        assert generator._format_doc_text("a **b** c **d**") == (
            "<p>a <strong>b</strong> c <strong>d</strong></p>"
        )

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("usa ``@property``", "usa <code>@property</code>"),
            ("``a`b`` y `c`", "<code>a`b</code> y <code>c</code>"),
            ("``f(**kw)`` y **negrita**", "<code>f(**kw)</code> y <strong>negrita</strong>"),
            ("``x`` y ``y``", "<code>x</code> y <code>y</code>"),
        ],
    )
    def test_rst_double_backticks_render_as_single_code(self, text, expected):
        html = _inline(text)

        assert html == expected
        assert "<code><code>" not in html and "<code></code>" not in html

    def test_rst_double_backticks_in_docstring_text(self, generator):
        html = generator._format_doc_text("Las ``@property`` no cuentan.")

        assert html == "<p>Las <code>@property</code> no cuentan.</p>"

    def test_consecutive_list_items_share_one_ul(self, generator):
        html = generator._format_doc_text("Intro\n- uno\n- dos\n* tres\n\nTexto\n- cuatro")

        assert html == (
            "<p>Intro</p><ul><li>uno</li><li>dos</li><li>tres</li></ul>"
            "<p>Texto</p><ul><li>cuatro</li></ul>"
        )

    def test_numbered_steps_become_an_ordered_list(self, generator):
        html = generator._format_doc_text("Pasos:\n1. Uno\n2. **Dos**\n3. `tres`\n\nFin")

        assert html == (
            '<p>Pasos:</p><ol class="doc-steps"><li>Uno</li><li><strong>Dos</strong></li>'
            "<li><code>tres</code></li></ol><p>Fin</p>"
        )

    def test_steps_not_starting_at_one_keep_their_number(self, generator):
        html = generator._format_doc_text("4. Cuatro\n5. Cinco")

        assert html == '<ol class="doc-steps" start="4"><li>Cuatro</li><li>Cinco</li></ol>'

    def test_indented_items_nest_inside_their_step(self, generator):
        html = generator._format_doc_text("1. Uno\n2. Dos:\n   - a\n   - b\n3. Tres\n- suelto")

        assert html == (
            '<ol class="doc-steps"><li>Uno</li><li>Dos:<ul><li>a</li><li>b</li></ul></li>'
            "<li>Tres</li></ol><ul><li>suelto</li></ul>"
        )

    def test_text_or_heading_closes_the_step_list(self, generator):
        html = generator._format_doc_text("1. Uno\nTexto\n### Sub\n1. Otro")

        assert html == (
            '<ol class="doc-steps"><li>Uno</li></ol><p>Texto</p>'
            '<p class="doc-subhead">Sub</p><ol class="doc-steps"><li>Otro</li></ol>'
        )

    def test_steps_are_escaped(self, generator):
        html = generator._format_doc_text(f"1. {SCRIPT_PAYLOAD}")

        assert_no_raw_payload(html)
        assert "<li>&lt;script&gt;" in html

    def test_real_docs_render_steps_as_ol_never_as_paragraphs(self, generator):
        html = generator.generate_metrics_documentation()

        assert not re.search(r"<p>\d+\.\s", html)
        assert html.count("<ol") == html.count("</ol>") > 0
        lcom4 = generator._extract_metric_documentation(_metric("lcom4"))
        # Las viñetas sangradas bajo «2. Para cada par de métodos» quedan dentro del paso
        assert re.search(r"<li>Para cada par de métodos \(m1, m2\):<ul><li>", lcom4)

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
            f"{low} – &lt; {medium}",
            f"{medium} – &lt; {high}",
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
            f"{_format_threshold(expected['low'])} – &lt; {_format_threshold(expected['medium'])}",
            f"{_format_threshold(expected['medium'])} – &lt; {_format_threshold(expected['high'])}",
            f"≥ {_format_threshold(expected['high'])}",
        ]

    def test_custom_thresholds_are_used(self, generator):
        get_threshold_config().set_thresholds(
            "cyclomatic_complexity", {"low": 3, "medium": 7, "high": 42}
        )

        html = generator._get_metric_thresholds(_metric("cyclomatic_complexity"))

        assert _ranges(html) == ["&lt; 3", "3 – &lt; 7", "7 – &lt; 42", "≥ 42"]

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
            "1.5 – &lt; 2",
            "2 – &lt; 9",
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
        metric = _metric(metric_name)
        if example.get("entity") == "class":
            assert len(module_entity.classes) == 1
            calculated = metric.calculate_class(module_entity.classes[0])
        else:
            assert len(module_entity.functions) == 1
            calculated = metric.calculate_function(module_entity.functions[0])

        if "components" in example:
            expected_score = ", ".join(
                f"{label}={calculated[key]:g}" for key, label in example["components"]
            )
            assert example["score"] == expected_score
        elif "component" in example:
            assert float(example["score"]) == float(calculated[example["component"]])
        elif metric_name == "halstead":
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
        assert (
            f'<strong>Resultado:</strong> <span class="mono">{example["score"]}</span>.' in rendered
        )


class TestReadableDocumentation:
    """La vista de metodología es prosa limpia: sin emojis y con índice navegable."""

    def test_documentation_has_no_emoji(self, generator):
        html = generator.generate_metrics_documentation()

        assert not re.search("[\u2600-\u27bf\U0001f300-\U0001faff]", html)

    def test_docstring_markers_become_plain_labels(self, generator):
        html = generator._format_doc_text("**✅ FUNCIONES**: sí\n\n**❌ MÓDULOS y PROYECTOS**: no")

        assert html == (
            "<p><strong>Funciones</strong>: sí</p><p><strong>Módulos y proyectos</strong>: no</p>"
        )

    def test_navigation_follows_reading_order_and_links_every_metric(self, generator):
        navigation = generator.get_navigation()
        html = generator.generate_metrics_documentation()

        assert [category for category, _, _ in navigation] == [
            "Complejidad",
            "Cohesión",
            "Acoplamiento",
            "Diseño",
            "Tamaño",
        ]
        assert navigation[1][1] == "category-cohesion"
        metric_ids = [metric_id for _, _, metrics in navigation for metric_id, _ in metrics]
        assert len(metric_ids) == 18
        for metric_id in metric_ids:
            assert f'id="{metric_id}"' in html

    def test_mentions_the_report_profile(self, generator):
        assert "perfil <code>strict</code>" in generator.generate_metrics_documentation("strict")
        assert "perfil <code>normal</code>" in generator.generate_metrics_documentation()

    def test_threshold_levels_use_metric_level_pills(self, generator):
        html = generator._get_metric_thresholds(_metric("cyclomatic_complexity"))

        for css, label in (
            ("low", "Baja"),
            ("medium", "Media"),
            ("high", "Alta"),
            ("very-high", "Muy alta"),
        ):
            assert f'<span class="pill lvl-{css}">{label}</span>' in html

    def test_subsections_stay_inside_their_section(self, generator):
        doc = generator._extract_metric_documentation(_metric("halstead"))
        calculation = doc.split("<h4>Cálculo</h4>", 1)[1]

        assert '<p class="doc-subhead">Operadores típicos en Python:</p>' in calculation
        assert "<p></p>" not in doc
