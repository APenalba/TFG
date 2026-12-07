"""Tests de los assets estáticos (CSS/JS) del reporter HTML."""

import re
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

import pytest

from pypex.metrics.thresholds import ThresholdConfig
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


def _js_function(name: str) -> str:
    """Devuelve el cuerpo de una función de nivel superior de scripts.js."""
    source = load_static_asset("scripts.js")
    start = source.index(f"function {name}(")
    end = source.find("\nfunction ", start + 1)
    return source[start:] if end == -1 else source[start:end]


class TestScriptsSecurity:
    """Comprobaciones estáticas de seguridad y UX sobre scripts.js."""

    def test_highlight_does_not_use_inner_html(self):
        for name in ("highlightSearchTermsInHierarchy", "highlightTextNode"):
            assert "innerHTML" not in _js_function(name)

        highlight = _js_function("highlightTextNode")
        assert "document.createDocumentFragment()" in highlight
        assert "document.createTextNode(" in highlight
        assert "document.createElement('mark')" in highlight
        assert "mark.className = 'search-highlight'" in highlight
        assert "mark.textContent = " in highlight

    def test_highlight_skips_svg_text(self):
        assert "isInsideSvg(node)" in _js_function("highlightSearchTermsInHierarchy")
        assert "closest('svg')" in _js_function("isInsideSvg")

    def test_search_filters_in_place(self):
        source = load_static_asset("scripts.js")

        assert "explorerContent.innerHTML" not in source
        assert "originalContent" not in source
        assert "search-hidden" in _js_function("performHierarchicalSearch")
        assert "savedOpenStates" in _js_function("clearSearchFilter")

    def test_search_checks_title_and_data_tooltip(self):
        matcher = _js_function("elementMatchesQuery")

        assert "getAttribute('title')" in matcher
        assert "getAttribute('data-tooltip')" in matcher

    def test_clear_highlights_restores_text_nodes(self):
        clear = _js_function("clearSearchHighlights")

        assert "replaceChild(document.createTextNode(" in clear
        assert ".normalize()" in clear

    def test_editable_targets_guard(self):
        guard = _js_function("isEditableTarget")
        for token in ("'INPUT'", "'TEXTAREA'", "'SELECT'", "isContentEditable"):
            assert token in guard

        shortcuts = _js_function("initializeKeyboardShortcuts")
        escape_pos = shortcuts.index("e.key === 'Escape'")
        guard_pos = shortcuts.index("isEditableTarget(e.target)")
        # Escape se atiende antes del guard; el resto de atajos después
        assert escape_pos < guard_pos < shortcuts.index("key === 'f'")

    def test_escape_closes_both_modals(self):
        assert ".analysis-help-modal" in _js_function("closeOpenModals")
        assert ".keyboard-help-modal" in _js_function("closeOpenModals")
        assert "closeOpenModals()" in _js_function("initializeKeyboardShortcuts")

    def test_ctrl_a_is_not_hijacked(self):
        shortcuts = _js_function("initializeKeyboardShortcuts")

        assert "e.code === 'KeyA'" in shortcuts
        assert "e.altKey && !hasModifier" in shortcuts

    def test_help_modal_matches_active_shortcuts(self):
        help_text = _js_function("showKeyboardHelp")
        shown = set(re.findall(r">([^<>]+)</kbd>", help_text))

        assert shown == {"Ctrl+F", "Ctrl+B", "Ctrl+1/2/3", "Alt+A", "Ctrl+M", "?", "Esc"}

    def test_search_css_classes_exist(self):
        css = load_static_asset("styles.css")

        assert re.search(r"\.search-hidden\s*\{\s*display:\s*none\s*!important;", css)
        assert ".search-highlight" in css

    def test_local_storage_wrapped_in_safe_helpers(self):
        source = load_static_asset("scripts.js")
        safe_get = _js_function("safeStorageGet")
        safe_set = _js_function("safeStorageSet")

        assert "try {" in safe_get and "catch (e)" in safe_get
        assert "window.localStorage.getItem(key)" in safe_get
        assert "return null;" in safe_get
        assert "try {" in safe_set and "catch (e)" in safe_set
        assert "window.localStorage.setItem(key," in safe_set

        # Ninguna llamada directa a localStorage fuera de los helpers seguros
        stripped = source.replace(safe_get, "").replace(safe_set, "")
        assert "localStorage" not in stripped
        assert "safeStorageGet(" in _js_function("initializeSidebar")
        assert "safeStorageSet(" in _js_function("initializeSidebar")
        assert "safeStorageSet(" in _js_function("switchMainContent")
        assert "safeStorageSet(" in _js_function("toggleSidebar")

    def test_mobile_menu_toggle_and_drawer_behavior(self):
        responsive = _js_function("initializeResponsive")
        toggle = _js_function("toggleMobileSidebar")
        cleanup = _js_function("cleanupMobileSidebar")
        navigation = _js_function("initializeNavigation")

        assert "getElementById('mobile-menu-toggle')" in responsive
        assert "toggleMobileSidebar()" in responsive
        assert ".nav-list a, .module-list a" in responsive
        assert "window.innerWidth <= 768" in responsive

        # Defensivo ante overlay inexistente y sincronización de aria-expanded
        assert "setupMobileSidebar()" in toggle
        assert "if (overlay)" in toggle
        assert "setAttribute('aria-expanded', nextOpen ? 'true' : 'false')" in toggle
        assert "setAttribute('aria-expanded', 'false')" in cleanup

        # Navegación desde el sidebar en móvil cierra el drawer antes de hacer scroll
        assert "window.innerWidth <= 768" in navigation
        assert "toggleMobileSidebar()" in navigation

    def test_mobile_menu_toggle_css_rules(self):
        css = load_static_asset("styles.css")

        # Oculto en escritorio con área táctil mínima de 44x44px
        desktop_match = re.search(r"\.mobile-menu-toggle\s*\{([^}]+)\}", css)
        assert desktop_match
        desktop_body = desktop_match.group(1)
        assert "display: none;" in desktop_body
        assert "min-width: 44px;" in desktop_body
        assert "min-height: 44px;" in desktop_body

        # Visible dentro de @media (max-width: 768px)
        media_pos = css.index("@media (max-width: 768px)")
        assert re.search(
            r"\.mobile-menu-toggle\s*\{\s*display:\s*inline-flex;",
            css[media_pos:],
        )


class TestResponsiveLayout:
    """Regresiones de maquetación detectadas al probar el reporte en un navegador."""

    @staticmethod
    def _mobile_css() -> str:
        css = load_static_asset("styles.css")
        return css[css.index("@media (max-width: 768px)") :]

    def test_mobile_grid_column_cannot_grow_or_collapse(self):
        # El colapso guardado en escritorio dejaba la columna móvil a 0px
        assert re.search(
            r"\.container,\s*\.container\.sidebar-collapsed\s*\{[^}]*"
            r"grid-template-columns:\s*minmax\(0, 1fr\);",
            self._mobile_css(),
        )

    def test_long_names_wrap_instead_of_being_clipped_on_mobile(self):
        assert re.search(
            r"\.file-icon-name,\s*\.file-path,\s*\.metric-id\s*\{\s*"
            r"white-space:\s*normal;\s*overflow-wrap:\s*anywhere;",
            self._mobile_css(),
        )

    def test_anchor_targets_clear_sticky_header(self):
        css = load_static_asset("styles.css")

        assert "scroll-padding-top: var(--header-height);" in css

    def test_wide_grid_tracks_never_exceed_their_container(self):
        css = load_static_asset("styles.css")

        assert not re.findall(r"minmax\((?:[3-9]\d\d)px", css)

    def test_keyboard_help_scrolls_on_short_screens(self):
        assert "max-height: 90vh; overflow-y: auto;" in _js_function("showKeyboardHelp")


class TestProfileHelp:
    """La ayuda contextual describe los perfiles tal y como se calculan."""

    @pytest.mark.parametrize("profile", ["strict", "permissive"])
    def test_help_shows_real_multipliers(self, profile):
        multiplier = ThresholdConfig().get_profile_multiplier(profile)

        assert f"×{multiplier}" in _js_function("showAnalysisHelp")

    def test_help_does_not_claim_low_thresholds(self):
        assert "Thresholds LOW" not in _js_function("showAnalysisHelp")


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
def test_scripts_syntax_is_valid():
    result = subprocess.run(
        ["node", "--check", str(STATIC_DIR / "scripts.js")],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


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
