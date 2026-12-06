"""Tests de los assets estáticos (CSS/JS) del reporter HTML."""

import re
from importlib.resources import files
from pathlib import Path

import pytest

from pypex.reporters.html import HTMLReporter, HTMLScripts, HTMLStyles, SVGIconManager, svg_icons
from pypex.reporters.html.static_assets import load_static_asset
from tests.unit.core.test_results_processor import _project_with_entities

STATIC_DIR = files("pypex.reporters.html") / "static"


class TestStaticAssetFiles:
    """Los ficheros estáticos existen como recursos del paquete y no están vacíos."""

    @pytest.mark.parametrize("name", ["styles.css", "scripts.js"])
    def test_asset_is_package_resource(self, name):
        resource = STATIC_DIR / name
        assert resource.is_file()
        assert resource.read_text(encoding="utf-8").strip()

    @pytest.mark.parametrize("name", ["styles.css", "scripts.js"])
    def test_load_static_asset_matches_file(self, name):
        assert load_static_asset(name) == (STATIC_DIR / name).read_text(encoding="utf-8")

    def test_unknown_asset_raises(self):
        with pytest.raises(FileNotFoundError):
            load_static_asset("no_existe.css")

    def test_assets_have_no_wrapping_tags(self):
        assert "<style>" not in load_static_asset("styles.css")
        assert "<script>" not in load_static_asset("scripts.js")


class TestPublicAPI:
    """get_styles/get_scripts siguen devolviendo el bloque inline completo."""

    def test_get_styles_wraps_css(self):
        styles = HTMLStyles.get_styles()
        assert styles == f"\n<style>\n{load_static_asset('styles.css')}</style>\n"
        assert "--color-primary: #1a365d;" in styles

    def test_get_scripts_wraps_js(self):
        scripts = HTMLScripts.get_scripts()
        assert scripts == f"\n<script>\n{load_static_asset('scripts.js')}</script>\n"
        assert "document.addEventListener('DOMContentLoaded'" in scripts

    def test_regex_escape_is_preserved(self):
        # En el string Python original era '\\\\$&'; en JS debe quedar '\\$&'
        assert r"/[.*+?^${}()|[\]\\]/g, '\\$&'" in HTMLScripts.get_scripts()


class TestReportIsSelfContained:
    """El reporte generado incrusta el CSS y el JS inline."""

    def test_report_embeds_styles_and_scripts(self, tmp_path):
        output = tmp_path / "reporte.html"
        HTMLReporter(str(output)).generate_report(_project_with_entities())
        html = output.read_text(encoding="utf-8")

        assert html.count("<style>") == 1
        assert html.count("<script>") == 1
        assert HTMLStyles.get_styles() in html
        assert HTMLScripts.get_scripts() in html
        assert "<link" not in html
        assert "<script src" not in html


ASSETS_DIR = Path(svg_icons.__file__).parent.parent.parent / "assets"


def _asset_names() -> set[str]:
    return {path.stem for path in ASSETS_DIR.glob("*.svg")}


def _expand_opened(names: set[str]) -> set[str]:
    """Añade la variante ``_opened`` de cada icono de carpeta."""
    folders = {name for name in names if name.startswith("folder_type_")}
    return names | {f"{name.removesuffix('_opened')}_opened" for name in folders}


class TestSVGIcons:
    """Correspondencia 1:1 entre pypex/assets/*.svg y svg_icons.py."""

    def test_assets_are_the_expected_18_icons(self):
        names = _asset_names()

        assert len(names) == 18
        assert "file_type_pythowo" not in names
        assert "file_type_config" not in names
        assert "file_type_view" not in names

    def test_code_references_match_assets_exactly(self):
        code = Path(svg_icons.__file__).read_text(encoding="utf-8")
        body = code.split('"""', 2)[2]  # sin el docstring del módulo
        referenced = set(re.findall(r"\"((?:file|folder)_type_[a-z_]+)\"", body))

        assert _expand_opened(referenced) == _asset_names()

    def test_docstring_matches_assets_exactly(self):
        documented = set(re.findall(r"((?:file|folder)_type_[a-z_]+)\.svg", svg_icons.__doc__))

        assert _expand_opened(documented) == _asset_names()

    def test_every_asset_loads(self):
        manager = SVGIconManager()

        assert set(manager.get_available_icons()) == _asset_names()

    @pytest.mark.parametrize(
        ("folder", "icon"),
        [
            ("tests", "folder_type_pytest"),
            ("pypex", "folder_type_python"),
            ("docs", "folder_type_docs"),
            ("utils", "folder_type_tools"),
            ("tools", "folder_type_tools"),
            ("services", "folder_type_services"),
            ("views", "folder_type_view"),
            ("api", "folder_type_api"),
            ("config", "folder_type_config"),
        ],
    )
    def test_folder_icons_resolve_to_existing_svgs(self, folder, icon):
        manager = SVGIconManager()

        for is_open in (False, True):
            name = f"{icon}_opened" if is_open else icon
            svg = manager.get_python_folder_icon(folder, is_open=is_open)
            assert svg.startswith("<svg")
            assert f"<title>{name}</title>" in svg

    def test_unknown_folder_falls_back_to_emoji(self):
        assert SVGIconManager().get_python_folder_icon("metrics") == "📁"

    def test_svg_ids_are_unique_and_references_resolve(self):
        manager = SVGIconManager()
        first = manager.get_svg_icon("folder_type_services")
        second = manager.get_svg_icon("folder_type_services")
        assert first and second

        first_ids = set(re.findall(r'id="([^"]+)"', first))
        second_ids = set(re.findall(r'id="([^"]+)"', second))
        assert first_ids and first_ids.isdisjoint(second_ids)

        for svg, ids in ((first, first_ids), (second, second_ids)):
            refs = re.findall(r'href="#([^"]+)"', svg) + re.findall(r"url\(#([^)]+)\)", svg)
            assert refs
            assert set(refs) <= ids
