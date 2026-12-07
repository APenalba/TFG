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

    @pytest.mark.parametrize(("name", "limit"), [("styles.css", 700), ("scripts.js", 520)])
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
        first_apply = source.index("applyTheme(preferredTheme());")

        assert first_apply < source.index("document.addEventListener('DOMContentLoaded'")
        # Una preferencia guardada manda; sin ella se sigue la del sistema
        assert "stored === 'dark' || stored === 'light' ? stored : null" in _js_function(
            "storedTheme"
        )
        assert "DARK_QUERY.matches ? 'dark' : 'light'" in _js_function("preferredTheme")
        assert "window.matchMedia('(prefers-color-scheme: dark)')" in source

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

    def test_tabs_support_arrow_home_and_end_keys(self):
        keys = _js_function("tabKeyTarget")

        for key in ("ArrowRight", "ArrowLeft", "Home", "End"):
            assert f"key === '{key}'" in keys
        assert "tabKeyTarget(e.key, index, tabs.length)" in _js_function("initViewTabs")
        assert "tab.tabIndex = active ? 0 : -1" in _js_function("setView")

    def test_history_calls_are_wrapped_in_try_catch(self):
        source = _js()
        safe = _js_function("safeHistory")

        assert "try {" in safe and "catch (e)" in safe
        stripped = source.replace(safe, "")
        assert "history.pushState(" not in stripped
        assert "history.replaceState(" not in stripped
        assert "safeHistory('pushState', hash)" in _js_function("navigateTo")
        assert "safeHistory('replaceState'" in _js_function("switchView")

    def test_scroll_spy_guards_missing_links_and_handles_page_bottom(self):
        spy = _js_function("initScrollSpy")

        assert "byId.get(entry.target.id).setAttribute" not in spy
        assert "if (!current) return;" in spy
        assert "window.innerHeight + window.scrollY" in spy
        assert "passive: true" in spy

    def test_slash_shortcut_syncs_url_when_switching_view(self):
        shortcuts = _js_function("initKeyboardShortcuts")

        assert "if (activeView() !== 'analysis') switchView('analysis');" in shortcuts

    def test_search_inputs_are_debounced(self):
        assert "const SEARCH_DELAY_MS = 120;" in _js()
        assert "debounce(() => filterTree(input.value), SEARCH_DELAY_MS)" in _js_function(
            "initTreeSearch"
        )
        assert "SEARCH_DELAY_MS" in _js_function("initFilesTable")

    def test_files_table_sorts_on_init_to_match_aria_sort(self):
        table = _js_function("initFilesTable")

        assert "state = { filter: 'all', query: '', key: 'path', dir: 'asc' }" in table
        assert table.rindex("applySort();") > table.index("function applySort()")
        assert "plural(rows.length, 'archivo', 'archivos')" in table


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


# --- Comportamiento real de scripts.js en Node (DOM mínimo simulado) ------------------

_NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [scriptPath, scenario] = process.argv.slice(2);
const opts = JSON.parse(scenario);

function makeElement(id, extra) {
  const attrs = {};
  const listeners = {};
  return Object.assign({
    id,
    dataset: {},
    hidden: false,
    parentElement: null,
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return k in attrs ? attrs[k] : null; },
    removeAttribute(k) { delete attrs[k]; },
    hasAttribute(k) { return k in attrs; },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    dispatch(type, event) { (listeners[type] || []).forEach((fn) => fn(event)); },
    closest() { return null; },
    scrollIntoView() {},
    focus() {},
    select() {},
    attrs,
  }, extra || {});
}

const elements = {};
const docListeners = {};
const winListeners = {};
const docEl = makeElement('html', { scrollHeight: 1000 });
const document = {
  documentElement: docEl,
  body: { classList: { contains: () => false, toggle() {} } },
  getElementById: (id) => elements[id] || null,
  querySelector: (sel) => opts.query && opts.query[sel] ? elements[opts.query[sel]] : null,
  querySelectorAll: () => [],
  addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); },
  createDocumentFragment() { return { appendChild() {} }; },
};
const historyCalls = [];
const history = {
  pushState(state, title, url) {
    if (opts.historyThrows) throw new Error('SecurityError');
    historyCalls.push(['push', url]);
  },
  replaceState(state, title, url) {
    if (opts.historyThrows) throw new Error('SecurityError');
    historyCalls.push(['replace', url]);
  },
};
const storage = {
  getItem(k) {
    if (opts.storageThrows) throw new Error('denied');
    return opts.stored === undefined ? null : opts.stored;
  },
  setItem() {},
};
const context = {
  console,
  document,
  history,
  location: { hash: '', pathname: '/r.html', search: '' },
  Intl,
  setTimeout,
  clearTimeout,
  innerHeight: 800,
  scrollY: 0,
  matchMedia: (q) => ({
    matches: q.includes('prefers-color-scheme: dark') ? Boolean(opts.prefersDark) : false,
    addEventListener() {},
  }),
  addEventListener(type, fn) { (winListeners[type] = winListeners[type] || []).push(fn); },
  scrollTo() {},
  getSelection: () => '',
};
Object.defineProperty(context, 'localStorage', { get: () => storage });
context.window = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(scriptPath, 'utf8'), context);

const run = (code) => vm.runInContext(code, context);
const result = { theme: docEl.getAttribute('data-theme') };

result.plural = [run("plural(1, 'archivo', 'archivos')"), run("plural(0, 'archivo', 'archivos')"),
  run("plural(1, 'entidad', 'entidades')"), run("plural(2, 'entidad', 'entidades')")];
result.tabKeys = ['Home', 'End', 'ArrowRight', 'ArrowLeft', 'a'].map(
  (key) => run(`tabKeyTarget(${JSON.stringify(key)}, 1, 3)`));

let historyError = null;
try { run("safeHistory('pushState', '#x'); safeHistory('replaceState', '/r.html');"); }
catch (e) { historyError = String(e); }
result.historyError = historyError;

// navigateTo con un destino real no debe lanzar aunque history falle
elements.target = makeElement('target');
let navError = null;
try { result.navigated = run("navigateTo('#target', false)"); }
catch (e) { navError = String(e); }
result.navError = navError;
result.historyCalls = historyCalls.slice();

// ScrollSpy: secciones sin enlace no rompen el observador
let observerCallback = null;
context.IntersectionObserver = function (cb) { observerCallback = cb; this.observe = () => {}; };
let spyError = null;
try {
  run('initScrollSpy()');
  observerCallback([{ isIntersecting: true, target: { id: 'no-link-for-this' } }]);
} catch (e) { spyError = String(e); }
result.spyError = spyError;

// Debounce: tres llamadas seguidas producen una sola ejecución pasados 120 ms
context.__calls = 0;
run('globalThis.__debounced = debounce(() => { __calls += 1; }, SEARCH_DELAY_MS);');
run('__debounced(); __debounced(); __debounced();');
setTimeout(() => {
  result.debounceEarly = context.__calls;
  setTimeout(() => {
    result.debounceCalls = context.__calls;
    process.stdout.write(JSON.stringify(result));
  }, 120);
}, 60);
"""


def _run_scripts(tmp_path, **scenario):
    import json

    harness = tmp_path / "harness.js"
    harness.write_text(_NODE_HARNESS, encoding="utf-8")
    result = subprocess.run(
        ["node", str(harness), str(STATIC_DIR / "scripts.js"), json.dumps(scenario)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
class TestScriptsBehaviourInNode:
    """Ejecuta scripts.js en Node con un DOM mínimo para comprobar su comportamiento."""

    @pytest.mark.parametrize(
        ("scenario", "theme"),
        [
            ({"prefersDark": True}, "dark"),
            ({"prefersDark": False}, "light"),
            ({"prefersDark": True, "stored": "light"}, "light"),
            ({"prefersDark": False, "stored": "dark"}, "dark"),
            ({"prefersDark": True, "stored": "bogus"}, "dark"),
            ({"prefersDark": True, "storageThrows": True}, "dark"),
        ],
    )
    def test_initial_theme_respects_storage_then_system_preference(self, tmp_path, scenario, theme):
        assert _run_scripts(tmp_path, **scenario)["theme"] == theme

    def test_history_security_errors_are_swallowed(self, tmp_path):
        result = _run_scripts(tmp_path, historyThrows=True)

        assert result["historyError"] is None
        assert result["navError"] is None
        assert result["navigated"] is True
        assert result["historyCalls"] == []

    def test_history_is_updated_when_allowed(self, tmp_path):
        result = _run_scripts(tmp_path)

        assert ["push", "#x"] in result["historyCalls"]
        assert ["replace", "/r.html"] in result["historyCalls"]
        assert ["push", "#target"] in result["historyCalls"]

    def test_singular_and_plural_texts(self, tmp_path):
        assert _run_scripts(tmp_path)["plural"] == [
            "1 archivo",
            "0 archivos",
            "1 entidad",
            "2 entidades",
        ]

    def test_tab_keyboard_targets(self, tmp_path):
        # Home -> primera, End -> última, flechas con vuelta, otras teclas se ignoran
        assert _run_scripts(tmp_path)["tabKeys"] == [0, 2, 2, 0, -1]

    def test_scroll_spy_ignores_sections_without_link(self, tmp_path):
        assert _run_scripts(tmp_path)["spyError"] is None

    def test_search_debounce_runs_once_after_delay(self, tmp_path):
        result = _run_scripts(tmp_path)

        assert result["debounceEarly"] == 0
        assert result["debounceCalls"] == 1


class TestStylesFixes:
    """Columna fija, impresión en tema claro y foco visible en alto contraste."""

    def test_entity_table_first_header_is_sticky_like_row_headers(self):
        css = _css()

        assert re.search(
            r"\.entity-table thead th:first-child\s*\{[^}]*position: sticky;[^}]*left: 0;", css
        )
        assert re.search(r"\.entity-table tbody th\s*\{[^}]*position: sticky;", css)

    def test_print_forces_light_tokens_and_no_horizontal_scroll(self):
        css = _css()
        printing = _media_block(css, "@media print")
        light = _media_block(css, ":root")

        assert ':root, :root[data-theme="dark"]' in printing
        assert "color-scheme: light;" in printing
        for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", light):
            if value.strip().startswith(("#", "rgb")):
                assert f"{name}: {value.strip()};" in printing, name
        assert re.search(r"\.table-wrap\s*\{[^}]*overflow: visible;", printing)
        assert "overflow-x: auto" not in printing

    def test_forced_colors_keeps_visible_focus(self):
        forced = _media_block(_css(), "@media (forced-colors: active)")

        assert ":focus-visible" in forced and "outline: 2px solid Highlight" in forced
        assert ".search-field input:focus" in forced


# --- Expandir/contraer todo y exportar CSV en Node (DOM mínimo simulado) -------------

_NODE_UX_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [scriptPath] = process.argv.slice(2);

function makeElement(extra) {
  const listeners = {};
  return Object.assign({
    dataset: {},
    hidden: false,
    attrs: {},
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    click() { (listeners.click || []).forEach((fn) => fn({})); },
    querySelector() { return null; },
  }, extra || {});
}

const details = (open, wasOpen) => {
  const d = makeElement({ open });
  if (wasOpen !== undefined) d.dataset.wasOpen = wasOpen;
  return d;
};
const treeDetails = [details(true), details(false, '1'), details(false)];
const fileDetails = [details(true), details(true), details(false)];
const button = (selector, open) => makeElement({ dataset: { details: selector, open } });
const toggles = [
  button('#file-tree details', 'true'), button('#file-tree details', 'false'),
  button('#file-list > details', 'true'), button('#file-list > details', 'false'),
];

const sortButton = (key) => makeElement({ dataset: { sort: key } });
const head = (text, key) => makeElement({
  textContent: `  ${text}  `,
  querySelector: (sel) => (sel === '[data-sort]' && key ? sortButton(key) : null),
});
const heads = [head('Archivo', 'path'), head('Estado'), head('SLOC', 'sloc'), head('Alertas', 'issues')];
const row = (path, status, sloc, issues, hidden) => makeElement({
  hidden,
  dataset: { path, status, sloc: String(sloc), issues: String(issues) },
  cells: [path, status === 'ok' ? 'Sin problemas' : 'Con problemas', 'x', 'y'].map(
    (text) => ({ textContent: ` ${text} ` })),
});
const rows = [
  row('pkg/b.py', 'issues', 12345, 2, false),
  row('pkg/oculto.py', 'ok', 1, 0, true),
  row('pkg/"raro", nombre.py', 'ok', 7, 0, false),
  row('=cmd|calc.py', 'ok', 3, 0, false),
];
const table = makeElement({
  querySelectorAll: (sel) => (sel === 'thead th' ? heads : []),
  tBodies: [{ rows }],
});
const exportButton = makeElement({ dataset: { action: 'export-csv', table: 'files-table', filename: 'pypex-p-archivos.csv' } });
const missingTableButton = makeElement({ dataset: { action: 'export-csv', table: 'nope' } });

const selectors = {
  '#file-tree details': treeDetails,
  '#file-list > details': fileDetails,
  '[data-details]': toggles,
  '[data-action="export-csv"]': [exportButton, missingTableButton],
};
const appended = [];
const removed = [];
const created = [];
const revoked = [];
const blobs = [];
const docEl = makeElement();
const document = {
  documentElement: docEl,
  body: { appendChild: (el) => appended.push(el), removeChild: (el) => removed.push(el) },
  getElementById: (id) => (id === 'files-table' ? table : null),
  querySelector: () => null,
  querySelectorAll: (sel) => selectors[sel] || [],
  addEventListener() {},
  createElement: (tag) => {
    const el = makeElement({ tag, clicks: 0 });
    el.click = () => { el.clicks += 1; };
    created.push(el);
    return el;
  },
};
const context = {
  console,
  document,
  Intl,
  setTimeout,
  clearTimeout,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  addEventListener() {},
  Blob: function Blob(parts, options) { this.parts = parts; this.type = options.type; blobs.push(this); },
  URL: { createObjectURL: () => 'blob:pypex/1', revokeObjectURL: (url) => revoked.push(url) },
};
Object.defineProperty(context, 'localStorage', { get: () => ({ getItem: () => null, setItem() {} }) });
context.window = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(scriptPath, 'utf8'), context);
const run = (code) => vm.runInContext(code, context);

const result = {};
const openState = (items) => items.map((d) => d.open);
run('initToggleAll()');
toggles[0].click();
result.treeExpanded = openState(treeDetails);
result.treeWasOpen = treeDetails.map((d) => (d.dataset.wasOpen === undefined ? null : d.dataset.wasOpen));
toggles[1].click();
result.treeCollapsed = openState(treeDetails);
result.treeWasOpenAfterCollapse = treeDetails[1].dataset.wasOpen;
toggles[3].click();
result.filesCollapsed = openState(fileDetails);
toggles[2].click();
result.filesExpanded = openState(fileDetails);
result.count = run("setDetailsOpen('#file-tree details', true)");
result.countMissing = run("setDetailsOpen('#nothing details', true)");

result.cells = run(`[
  csvCell('simple'), csvCell('a,b'), csvCell('di "hola"'), csvCell('línea\\nnueva'), csvCell('cr\\rx'),
  csvCell(null), csvCell(undefined), csvCell(3.5), csvCell(0), csvCell('-3'), csvCell('+1'),
  csvCell('=SUM(A1:A2)'), csvCell('@cmd'), csvCell('-x'), csvCell('+x'), csvCell('\\tx'), csvCell(' '),
  csvCell('=1,2')
]`);
result.csv = run("toCsv([['a', 'b,c'], ['1', '\"q\"']])");
result.tableCsv = run('tableCsv(document.getElementById("files-table"))');

run('initCsvExport()');
exportButton.click();
missingTableButton.click();
result.blobCount = blobs.length;
result.blobType = blobs[0] && blobs[0].type;
result.blobBom = blobs[0] && blobs[0].parts[0] === '﻿';
result.blobText = blobs[0] && blobs[0].parts.slice(1).join('');
result.link = created[0] && {
  tag: created[0].tag, href: created[0].href, download: created[0].download,
  hidden: created[0].hidden, clicks: created[0].clicks,
};
result.appendedThenRemoved = appended.length === 1 && removed.length === 1 && appended[0] === removed[0];
setTimeout(() => {
  result.revoked = revoked;
  process.stdout.write(JSON.stringify(result));
}, 20);
"""


def _run_ux_scripts(tmp_path):
    import json

    harness = tmp_path / "ux_harness.js"
    harness.write_text(_NODE_UX_HARNESS, encoding="utf-8")
    result = subprocess.run(
        ["node", str(harness), str(STATIC_DIR / "scripts.js")],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def ux_result(tmp_path_factory):
    if shutil.which("node") is None:
        pytest.skip("node no está instalado")
    return _run_ux_scripts(tmp_path_factory.mktemp("ux"))


EXPECTED_TABLE_CSV = (
    "Archivo,Estado,SLOC,Alertas\r\n"
    "pkg/b.py,Con problemas,12345,2\r\n"
    '"pkg/""raro"", nombre.py",Sin problemas,7,0\r\n'
    "'=cmd|calc.py,Sin problemas,3,0\r\n"
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
class TestToggleAllInNode:
    """«Expandir todo» / «Contraer todo» abre y cierra los <details> de su selector."""

    def test_expand_and_collapse_tree(self, ux_result):
        assert ux_result["treeExpanded"] == [True, True, True]
        assert ux_result["treeCollapsed"] == [False, False, False]

    def test_saved_search_state_follows_the_toggle(self, ux_result):
        # Solo se toca dataset.wasOpen donde una búsqueda lo guardó
        assert ux_result["treeWasOpen"] == [None, "1", None]
        assert ux_result["treeWasOpenAfterCollapse"] == "0"

    def test_expand_and_collapse_file_details(self, ux_result):
        assert ux_result["filesCollapsed"] == [False, False, False]
        assert ux_result["filesExpanded"] == [True, True, True]

    def test_returns_number_of_toggled_items(self, ux_result):
        assert ux_result["count"] == 3
        assert ux_result["countMissing"] == 0


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
class TestCsvExportInNode:
    """El CSV sigue RFC 4180 y solo incluye las filas visibles en su orden."""

    def test_cells_are_quoted_and_escaped(self, ux_result):
        assert ux_result["cells"] == [
            "simple",
            '"a,b"',
            '"di ""hola"""',
            '"línea\nnueva"',
            '"cr\rx"',
            "",
            "",
            "3.5",
            "0",
            "-3",
            "+1",
            "'=SUM(A1:A2)",
            "'@cmd",
            "'-x",
            "'+x",
            "'\tx",
            " ",
            '"\'=1,2"',
        ]

    def test_rows_are_joined_with_crlf(self, ux_result):
        assert ux_result["csv"] == 'a,"b,c"\r\n1,"""q"""\r\n'

    def test_table_exports_visible_rows_with_raw_values(self, ux_result):
        assert ux_result["tableCsv"] == EXPECTED_TABLE_CSV

    def test_download_uses_blob_and_temporary_link(self, ux_result):
        assert ux_result["blobCount"] == 1  # el botón sin tabla no descarga nada
        assert ux_result["blobType"] == "text/csv;charset=utf-8"
        assert ux_result["blobBom"] is True
        assert ux_result["blobText"] == EXPECTED_TABLE_CSV
        assert ux_result["link"] == {
            "tag": "a",
            "href": "blob:pypex/1",
            "download": "pypex-p-archivos.csv",
            "hidden": True,
            "clicks": 1,
        }
        assert ux_result["appendedThenRemoved"] is True
        assert ux_result["revoked"] == ["blob:pypex/1"]


class TestUXStatic:
    """Cableado de los nuevos controles y estilos de los gráficos."""

    def test_new_controls_are_initialised_on_dom_ready(self):
        ready = _js()[_js().index("document.addEventListener('DOMContentLoaded'") :]

        assert "initToggleAll();" in ready
        assert "initCsvExport();" in ready

    def test_csv_export_never_uses_inner_html_or_data_urls(self):
        source = _js_function("downloadText")

        assert "URL.createObjectURL(new Blob(" in source
        assert "URL.revokeObjectURL(url)" in source
        assert "data:" not in source

    def test_chart_colors_come_from_theme_tokens(self):
        css = _css()

        for selector in (".bar-low", ".bar-medium", ".bar-high", ".bar-very-high", ".gauge-track"):
            rule = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
            assert rule is not None, selector
            assert "var(--" in rule.group(1) and "#" not in rule.group(1), selector
        assert re.search(r"\.gauge-value\s*\{[^}]*stroke: currentColor;", css)

    def test_charts_collapse_to_one_column_on_small_screens(self):
        mobile = _media_block(_css(), "@media (max-width: 720px)")

        assert ".charts { grid-template-columns: minmax(0, 1fr); }" in mobile

    def test_toggle_controls_are_hidden_when_printing(self):
        assert ".toggle-all" in _media_block(_css(), "@media print")
