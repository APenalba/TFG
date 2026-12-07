"""Tests de los assets estáticos (CSS/JS) del reporter HTML."""

import re
import shutil
import subprocess
from importlib.resources import files

import pytest

from pypex.reporters.html import HTMLReporter, HTMLScripts, HTMLStyles
from pypex.reporters.html.icons import available_icons, icon
from pypex.reporters.html.static_assets import load_static_asset
from tests.unit.core.test_results_processor import _project_with_entities

STATIC_DIR = files("pypex.reporters.html") / "static"
EMOJI_RE = re.compile("[☀-➿\U0001f300-\U0001faff]")


def _css() -> str:
    return load_static_asset("styles.css")


def _js() -> str:
    return load_static_asset("scripts.js")


def _js_function(name: str) -> str:
    """Devuelve el cuerpo de una función de nivel superior de scripts.js."""
    source = _js()
    start = source.index(f"function {name}(")
    end = source.find("\nfunction ", start + 1)
    return source[start:] if end == -1 else source[start:end]


def _media_block(css: str, query: str) -> str:
    """Contenido del primer bloque ``@media`` con esa condición (llaves balanceadas)."""
    start = css.index("{", css.index(query)) + 1
    depth = 1
    for index in range(start, len(css)):
        depth += {"{": 1, "}": -1}.get(css[index], 0)
        if depth == 0:
            return css[start:index]
    raise AssertionError(f"Bloque sin cerrar: {query}")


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
        assert "<style>" not in _css()
        assert "<script>" not in _js()

    @pytest.mark.parametrize(("name", "limit"), [("styles.css", 700), ("scripts.js", 400)])
    def test_assets_stay_small(self, name, limit):
        assert len(load_static_asset(name).splitlines()) <= limit

    @pytest.mark.parametrize("name", ["styles.css", "scripts.js"])
    def test_assets_have_no_emoji(self, name):
        assert not EMOJI_RE.search(load_static_asset(name))


class TestPublicAPI:
    """get_styles/get_scripts siguen devolviendo el bloque inline completo."""

    def test_get_styles_wraps_css(self):
        assert HTMLStyles.get_styles() == f"\n<style>\n{_css()}</style>\n"

    def test_get_scripts_wraps_js(self):
        assert HTMLScripts.get_scripts() == f"\n<script>\n{_js()}</script>\n"


class TestReportIsSelfContained:
    """El reporte generado incrusta el CSS y el JS inline y no carga nada externo."""

    def test_report_embeds_styles_and_scripts(self, tmp_path):
        output = tmp_path / "reporte.html"
        HTMLReporter(str(output)).generate_report(_project_with_entities())
        html = output.read_text(encoding="utf-8")

        assert HTMLStyles.get_styles() in html
        assert HTMLScripts.get_scripts() in html
        assert "<link" not in html
        assert " src=" not in html
        assert "@import" not in html
        assert "<svg" in html


class TestIcons:
    """Un único juego de iconos SVG de trazo 1.5 px."""

    @pytest.mark.parametrize("name", available_icons())
    def test_every_icon_is_a_decorative_stroke_svg(self, name):
        svg = icon(name)

        assert svg.startswith('<svg class="icon"')
        assert 'stroke-width="1.5"' in svg
        assert 'aria-hidden="true"' in svg
        assert 'fill="none"' in svg

    def test_size_and_extra_classes(self):
        svg = icon("chevron", 14, "tree-chevron")

        assert 'class="icon tree-chevron"' in svg
        assert 'width="14" height="14"' in svg

    def test_unknown_icon_raises(self):
        with pytest.raises(KeyError):
            icon("does-not-exist")


class TestThemeScript:
    """El tema se aplica antes del primer pintado y se guarda de forma segura."""

    def test_theme_applies_before_dom_ready(self):
        source = _js()
        first_apply = source.index("applyTheme(safeStorageGet(THEME_KEY)")

        assert first_apply < source.index("document.addEventListener('DOMContentLoaded'")
        # Claro por defecto: solo un 'dark' guardado activa el tema oscuro
        assert "safeStorageGet(THEME_KEY) === 'dark' ? 'dark' : 'light'" in source

    def test_apply_theme_updates_attribute_meta_and_toggle(self):
        apply = _js_function("applyTheme")

        assert "setAttribute('data-theme', theme)" in apply
        assert 'meta[name="theme-color"]' in apply
        assert "aria-pressed" in apply and "aria-label" in apply

    def test_local_storage_wrapped_in_safe_helpers(self):
        source = _js()
        safe_get = _js_function("safeStorageGet")
        safe_set = _js_function("safeStorageSet")

        assert "try {" in safe_get and "catch (e)" in safe_get
        assert "return null;" in safe_get
        assert "try {" in safe_set and "catch (e)" in safe_set
        stripped = source.replace(safe_get, "").replace(safe_set, "")
        assert "localStorage" not in stripped
        assert "safeStorageSet(THEME_KEY, next)" in _js_function("toggleTheme")


class TestBehaviourScript:
    """Comprobaciones estáticas de seguridad y UX sobre scripts.js."""

    def test_never_uses_inner_html(self):
        assert "innerHTML" not in _js()
        assert "insertAdjacentHTML" not in _js()

    def test_slash_shortcut_respects_editable_targets_and_modifiers(self):
        guard = _js_function("isEditableTarget")
        for token in ("'INPUT'", "'TEXTAREA'", "'SELECT'", "isContentEditable"):
            assert token in guard

        shortcuts = _js_function("initKeyboardShortcuts")
        assert (
            "e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || isEditableTarget(e.target)"
            in shortcuts
        )
        # El atajo de teclado abre el cajón sin animación
        assert "setDrawer(true, false, true)" in shortcuts

    def test_escape_closes_drawer_before_anything_else(self):
        shortcuts = _js_function("initKeyboardShortcuts")

        assert shortcuts.index("e.key === 'Escape'") < shortcuts.index("e.key !== '/'")
        assert "setDrawer(false, true)" in shortcuts

    def test_drawer_syncs_aria_and_inerts_the_page(self):
        drawer = _js_function("setDrawer")

        assert "setAttribute('aria-expanded', open ? 'true' : 'false')" in drawer
        assert "el.inert = open" in drawer
        assert "drawer-instant" in drawer
        assert "toggle.focus()" in drawer
        init = _js_function("initDrawer")
        for target in ("#sidebar-close", "#backdrop", "DRAWER_QUERY.addEventListener('change'"):
            assert target in init

    def test_tree_search_filters_in_place_and_restores_folders(self):
        tree = _js_function("filterTree")

        assert "item.hidden = !visible" in tree
        assert "dataset.wasOpen" in tree
        assert "$('#tree-empty').hidden" in tree
        assert "e.key === 'Escape' && input.value" in _js_function("initTreeSearch")

    def test_files_table_sorts_and_filters_by_data_attributes(self):
        table = _js_function("initFilesTable")

        assert "row.dataset.status === state.filter" in table
        assert "row.dataset.path.toLowerCase().includes(needle)" in table
        assert "Number(a.dataset[key]) - Number(b.dataset[key])" in table
        assert "setAttribute('aria-sort'" in table
        assert "aria-pressed" in table
        assert "#files-empty" in table and "#files-status" in table

    def test_keyboard_navigation_is_never_animated(self):
        links = _js_function("initLinks")

        assert "navigateTo(link.getAttribute('href'), e.detail > 0)" in links
        assert "REDUCED_MOTION.matches" in _js_function("navigateTo")

    def test_methodology_hashes_switch_view(self):
        assert "'#metric-'" in _js() and "'#category-'" in _js()
        assert "node.open = true" in _js_function("revealTarget")

    def test_tabs_support_arrow_keys(self):
        tabs = _js_function("initViewTabs")

        assert "ArrowRight" in tabs and "ArrowLeft" in tabs
        assert "tab.tabIndex = active ? 0 : -1" in _js_function("setView")


class TestStyles:
    """Reglas de oficio: sin trucos de «AI slop» y con superficies del navegador cuidadas."""

    def test_no_banned_patterns(self):
        css = _css()

        assert "transition: all" not in css
        assert not re.search(r"border-left:\s*[2-9]px", css)
        assert "background-clip: text" not in css
        assert "backdrop-filter" not in css
        assert not re.search(r"box-shadow:\s*\d+px \d+px 0[ ;]", css)

    def test_hover_rules_live_inside_fine_pointer_query(self):
        css = _css()
        block = _media_block(css, "@media (hover: hover) and (pointer: fine)")

        assert ":hover" in block
        assert css.count(":hover") == block.count(":hover")

    def test_browser_surfaces_are_themed(self):
        css = _css()

        for token in (
            "::selection",
            ":focus-visible",
            "scrollbar-color",
            "text-underline-offset",
            "font-variant-numeric: tabular-nums",
            "-webkit-tap-highlight-color: transparent",
            "caret-color",
        ):
            assert token in css

    def test_motion_respects_reduced_motion_and_uses_custom_easing(self):
        css = _css()

        assert "@media (prefers-reduced-motion: reduce)" in css
        assert "--ease-out: cubic-bezier(0.23, 1, 0.32, 1);" in css
        assert re.search(r":active[^{]*\{\s*transform: scale\(0\.97\);", css)

    def test_dark_theme_redefines_every_color_token(self):
        css = _css()
        light = _media_block(css, ":root")
        dark = _media_block(css, ':root[data-theme="dark"]')

        def colors(block: str) -> set[str]:
            return {
                name
                for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)
                if value.strip().startswith(("#", "rgb"))
            }

        assert colors(light) and colors(light) == colors(dark)

    def test_every_used_variable_is_defined(self):
        css = _css()

        used = set(re.findall(r"var\((--[\w-]+)", css))
        defined = set(re.findall(r"(--[\w-]+)\s*:", css))
        assert used <= defined

    def test_hidden_attribute_always_wins(self):
        assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important;", _css())

    def test_mobile_drawer_and_menu_button(self):
        css = _css()
        mobile = _media_block(css, "@media (max-width: 959.98px)")

        assert re.search(r"\.menu-button\s*\{\s*display:\s*none;", css)
        assert ".menu-button { display: inline-grid; }" in mobile
        assert "transform: translateX(-100%)" in mobile
        assert ".drawer-open .sidebar" in mobile
        assert "100dvh" in mobile

    def test_touch_targets_and_input_zoom_on_coarse_pointers(self):
        coarse = _media_block(_css(), "@media (pointer: coarse)")

        assert "width: 44px; height: 44px;" in coarse
        assert "font-size: 16px" in coarse

    def test_anchor_targets_clear_sticky_header(self):
        assert "scroll-padding-top: calc(var(--topbar-h) + 16px);" in _css()


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
def test_scripts_syntax_is_valid():
    result = subprocess.run(
        ["node", "--check", str(STATIC_DIR / "scripts.js")],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
