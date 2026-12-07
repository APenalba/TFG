"""Tests del HTMLReporter: render completo, escritura del fichero y escapado."""

import re
from pathlib import Path

import pytest

from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters import ReporterRegistry
from pypex.reporters.html import HTMLReporter
from pypex.services.config_service import get_config
from tests.unit.core.test_results_processor import _project_with_entities
from tests.unit.reporters.test_html_renderer import (
    ATTR_PAYLOAD,
    IMG_PAYLOAD,
    SCRIPT_PAYLOAD,
    assert_no_raw_payload,
    xss_project,
)

EMOJI_RE = re.compile("[☀-➿\U0001f300-\U0001faff]")


@pytest.fixture(autouse=True)
def _reset_global_config():
    """ConfigService y ThresholdConfig son singletons: restaurarlos entre tests."""
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


def _use_profile(profile: str) -> None:
    get_config().set("thresholds_profile", profile)
    get_threshold_config().set_active_profile(profile)


def _render(tmp_path: Path) -> str:
    output = tmp_path / "reporte.html"
    HTMLReporter(output).generate_report(_project_with_entities())
    return output.read_text(encoding="utf-8")


class TestFullRender:
    """El reporte completo se genera en los tres perfiles de umbrales."""

    @pytest.mark.parametrize(
        ("profile", "analysis"),
        [("strict", "advanced"), ("normal", "basic"), ("permissive", "basic")],
    )
    def test_render_by_profile(self, tmp_path, profile, analysis):
        _use_profile(profile)

        html = _render(tmp_path)

        assert html.startswith("<!DOCTYPE html>")
        assert html.rstrip().endswith("</html>")
        assert "<title>Reporte PyPex - pkg</title>" in html
        assert (
            f'<span class="profile-pill mono" title="Perfil de umbrales">{profile}</span>' in html
        )
        for section in ("summary", "hotspots", "files", "recommendations"):
            assert f'<section class="section" id="{section}"' in html
        assert 'id="view-methodology"' in html
        expected = "Cada entidad pesa 1" if analysis == "advanced" else "sin ninguna métrica"
        assert expected in html

    def test_accepts_str_and_path(self, tmp_path):
        for output in (str(tmp_path / "a.html"), tmp_path / "b.html"):
            HTMLReporter(output).generate_report(_project_with_entities())
            assert Path(output).is_file()

    def test_registered_as_html_reporter(self):
        assert ReporterRegistry.get_reporter("html") is HTMLReporter

    def test_score_badge_uses_formatter_quality_class(self, tmp_path):
        output = tmp_path / "reporte.html"
        reporter = HTMLReporter(output)
        reporter.generate_report(_project_with_entities())

        match = re.search(
            r'<a class="score-badge (quality-\w+)"[^>]*><span class="score-value">([\d.]+)</span>',
            output.read_text(encoding="utf-8"),
        )

        assert match
        assert match.group(1) == reporter.renderer.formatter.get_quality_class(
            float(match.group(2))
        )

    def test_no_emoji_anywhere(self, tmp_path):
        assert not EMOJI_RE.search(_render(tmp_path))


class TestShell:
    """Cabecera, cajón lateral, selector de vista y tema."""

    def test_mobile_menu_toggle_controls_sidebar(self, tmp_path):
        html = _render(tmp_path)

        assert re.search(
            r'<button type="button" class="icon-button menu-button" id="menu-toggle" '
            r'aria-label="Abrir navegación" aria-expanded="false" aria-controls="sidebar">',
            html,
        )
        assert '<aside class="sidebar" id="sidebar"' in html
        assert 'id="sidebar-close" aria-label="Cerrar navegación"' in html
        assert '<div class="backdrop" id="backdrop"></div>' in html

    def test_view_switcher_is_an_accessible_tablist(self, tmp_path):
        html = _render(tmp_path)

        assert 'role="tablist" aria-label="Vista del reporte"' in html
        assert (
            'id="tab-analysis" data-view="analysis" aria-controls="view-analysis" aria-selected="true"'
            in html
        )
        assert (
            'id="tab-methodology" data-view="methodology" aria-controls="view-methodology" aria-selected="false" tabindex="-1"'
            in html
        )
        assert (
            '<div class="view" id="view-methodology" role="tabpanel" aria-labelledby="tab-methodology" hidden>'
            in html
        )

    def test_theme_toggle_and_theme_color(self, tmp_path):
        html = _render(tmp_path)

        assert 'id="theme-toggle" aria-label="Activar tema oscuro" aria-pressed="false"' in html
        assert '<meta name="theme-color" content="#ffffff">' in html
        assert "viewport-fit=cover" in html
        assert "user-scalable" not in html and "maximum-scale" not in html

    def test_sidebar_has_tree_search_and_both_navigations(self, tmp_path):
        html = _render(tmp_path)

        assert 'id="tree-search"' in html
        assert '<kbd class="kbd" aria-hidden="true">/</kbd>' in html
        assert 'data-view-group="analysis"' in html
        assert 'data-view-group="methodology" hidden' in html
        for target in ("#summary", "#hotspots", "#files", "#recommendations", "#levels"):
            assert f'href="{target}"' in html

    def test_single_style_and_script_block_in_head(self, tmp_path):
        html = _render(tmp_path)

        head = html.split("</head>", 1)[0]
        assert head.count("<style>") == 1 and head.count("<script>") == 1
        assert html.count("<script>") == 1


class TestFileWriting:
    """Creación de directorios padre y propagación de errores de E/S."""

    def test_creates_parent_directories(self, tmp_path):
        output = tmp_path / "a" / "b" / "c" / "reporte.html"

        HTMLReporter(output).generate_report(_project_with_entities())

        assert output.is_file()

    def test_propagates_error_when_parent_is_a_file(self, tmp_path):
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")

        with pytest.raises(OSError):
            HTMLReporter(blocker / "reporte.html").generate_report(_project_with_entities())

    def test_propagates_error_when_output_is_a_directory(self, tmp_path):
        with pytest.raises(OSError):
            HTMLReporter(tmp_path).generate_report(_project_with_entities())

    def test_unexpected_errors_are_propagated(self, tmp_path, monkeypatch):
        reporter = HTMLReporter(tmp_path / "reporte.html")
        monkeypatch.setattr(reporter, "build_html", lambda _results: 1 / 0)

        with pytest.raises(ZeroDivisionError):
            reporter.generate_report(_project_with_entities())


class TestXSS:
    """Ningún dato no confiable llega sin escapar al HTML final."""

    def test_full_report_escapes_all_untrusted_data(self, tmp_path):
        output = tmp_path / "out" / "reporte.html"

        HTMLReporter(output).generate_report(xss_project(tmp_path / "project"))

        html = output.read_text(encoding="utf-8")
        assert_no_raw_payload(html)
        assert "<title>Reporte PyPex - &lt;script&gt;alert(1)&lt;/script&gt;</title>" in html
        assert "· &quot;&gt;&lt;img src=x onerror=alert(1)&gt;</footer>" in html
        assert html.count("<script>") == 1

    def test_recommendations_are_escaped(self, tmp_path, monkeypatch):
        reporter = HTMLReporter(tmp_path / "reporte.html")
        processor = reporter.processor
        original = processor.generate_quality_report

        def basic(results):
            report = original(results)
            report["recommendations"] = [SCRIPT_PAYLOAD, IMG_PAYLOAD, ATTR_PAYLOAD]
            return report

        monkeypatch.setattr(processor, "generate_quality_report", basic)

        reporter.generate_report(_project_with_entities())

        html = (tmp_path / "reporte.html").read_text(encoding="utf-8")
        assert_no_raw_payload(html)
        assert "<li>&lt;script&gt;alert(1)&lt;/script&gt;</li>" in html
        assert "<li>&#x27; onclick=&#x27;alert(1)</li>" in html


class TestPackageStatistics:
    def test_statistics_use_the_project_tree(self):
        stats = HTMLReporter().get_package_statistics(_project_with_entities())

        assert stats["total_files"] == len(_project_with_entities().files)
