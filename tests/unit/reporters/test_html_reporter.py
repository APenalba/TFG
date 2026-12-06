"""Tests del HTMLReporter: render completo, escritura del fichero y escapado."""

import re
from pathlib import Path

import pytest

from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters.html import HTMLReporter
from pypex.reporters.html.static_assets import load_static_asset
from pypex.services.config_service import get_config
from tests.unit.core.test_results_processor import _project_with_entities
from tests.unit.reporters.test_html_renderer import (
    ATTR_PAYLOAD,
    IMG_PAYLOAD,
    SCRIPT_PAYLOAD,
    assert_no_raw_payload,
    xss_project,
)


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


class TestFullRender:
    """El reporte completo se genera en los tres perfiles de umbrales."""

    @pytest.mark.parametrize(
        ("profile", "has_basic", "has_advanced"),
        [("strict", False, True), ("normal", True, True), ("permissive", True, False)],
    )
    def test_render_by_profile(self, tmp_path, profile, has_basic, has_advanced):
        _use_profile(profile)
        output = tmp_path / "reporte.html"

        HTMLReporter(output).generate_report(_project_with_entities())

        html = output.read_text(encoding="utf-8")
        assert html.lstrip().startswith("<!DOCTYPE html>")
        assert html.rstrip().endswith("</html>")
        assert "<title>Reporte PyPex - pkg</title>" in html
        assert ("id='quality'" in html) is has_basic
        assert ("id='advanced-quality'" in html) is has_advanced
        assert "id='content-metrics-docs'" in html
        assert "id='modules'" in html

    def test_accepts_str_and_path(self, tmp_path):
        for output in (str(tmp_path / "a.html"), tmp_path / "b.html"):
            HTMLReporter(output).generate_report(_project_with_entities())
            assert Path(output).is_file()

    def test_header_uses_formatter_quality_class(self, tmp_path):
        output = tmp_path / "reporte.html"
        reporter = HTMLReporter(output)

        reporter.generate_report(_project_with_entities())

        match = re.search(
            r"<span class='quality-score (quality-\w+)'>\s*Score: ([\d.]+)/100",
            output.read_text(encoding="utf-8"),
        )
        assert match
        assert match.group(1) == reporter.renderer.formatter.get_quality_class(
            float(match.group(2))
        )

    def test_header_contains_accessible_mobile_menu_toggle_and_sidebar_id(self, tmp_path):
        output = tmp_path / "reporte.html"
        HTMLReporter(output).generate_report(_project_with_entities())

        html = output.read_text(encoding="utf-8")
        assert "id='mobile-menu-toggle'" in html
        assert "class='mobile-menu-toggle'" in html
        assert "aria-expanded='false'" in html
        assert "aria-controls='sidebar'" in html
        assert "<nav class='sidebar' id='sidebar'>" in html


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


class TestXSS:
    """Ningún dato no confiable llega sin escapar al HTML final."""

    def test_full_report_escapes_all_untrusted_data(self, tmp_path):
        output = tmp_path / "out" / "reporte.html"

        HTMLReporter(output).generate_report(xss_project(tmp_path / "project"))

        html = output.read_text(encoding="utf-8")
        assert_no_raw_payload(html)
        assert "<title>Reporte PyPex - &lt;script&gt;alert(1)&lt;/script&gt;</title>" in html
        assert "📅 &quot;&gt;&lt;img src=x onerror=alert(1)&gt; |" in html
        assert html.count("<script>") == 1

    def test_recommendations_are_escaped(self, tmp_path, monkeypatch):
        reporter = HTMLReporter(tmp_path / "reporte.html")
        processor = reporter.processor
        original_basic = processor.generate_quality_report
        original_advanced = processor.generate_detailed_quality_report

        def basic(results):
            report = original_basic(results)
            report["recommendations"] = [SCRIPT_PAYLOAD, IMG_PAYLOAD]
            return report

        def advanced(results):
            report = original_advanced(results)
            report["recommendations"] = [ATTR_PAYLOAD]
            return report

        monkeypatch.setattr(processor, "generate_quality_report", basic)
        monkeypatch.setattr(processor, "generate_detailed_quality_report", advanced)

        reporter.generate_report(_project_with_entities())

        html = (tmp_path / "reporte.html").read_text(encoding="utf-8")
        assert_no_raw_payload(html)
        assert "<li>&lt;script&gt;alert(1)&lt;/script&gt;</li>" in html
        assert "<li>&#x27; onclick=&#x27;alert(1)</li>" in html


class TestQuickStats:
    """Las estadísticas rápidas solo usan variables CSS definidas en styles.css."""

    def test_quick_stats_use_defined_css_variables(self):
        html = HTMLReporter()._build_quick_stats(_project_with_entities())

        used = set(re.findall(r"var\((--[\w-]+)\)", html))
        defined = set(re.findall(r"(--[\w-]+)\s*:", load_static_asset("styles.css")))

        assert used == {
            "--sidebar-border",
            "--sidebar-text-muted",
            "--sidebar-text",
            "--color-success",
            "--color-error",
        }
        assert used <= defined


class TestDeadCodeRemoved:
    """El código duplicado y muerto ya no existe."""

    @pytest.mark.parametrize("name", ["_build_body_content", "_get_quality_class"])
    def test_method_removed(self, name):
        assert not hasattr(HTMLReporter, name)
