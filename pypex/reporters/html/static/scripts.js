/* PyPex: interacción del reporte HTML. Sin dependencias; se ejecuta en <head> para
   aplicar el tema antes del primer pintado y el resto se inicializa con el DOM listo. */
'use strict';

const THEME_KEY = 'pypex-theme';
const THEME_COLORS = { light: '#ffffff', dark: '#0d1117' };
const METHODOLOGY_HASHES = ['#metric-', '#category-', '#levels', '#methodology'];
const DRAWER_QUERY = window.matchMedia('(max-width: 959.98px)');
const REDUCED_MOTION = window.matchMedia('(prefers-reduced-motion: reduce)');
const collator = new Intl.Collator('es', { numeric: true, sensitivity: 'base' });

function safeStorageGet(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (e) {
    return null;
  }
}

function safeStorageSet(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (e) {
    /* Almacenamiento no disponible (modo privado, file:// bloqueado...): el tema no se recuerda. */
  }
}

function $(selector, scope) {
  return (scope || document).querySelector(selector);
}

function $$(selector, scope) {
  return Array.from((scope || document).querySelectorAll(selector));
}

/* --- Tema --------------------------------------------------------------------------- */

function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  const meta = $('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', THEME_COLORS[theme]);
  const toggle = document.getElementById('theme-toggle');
  if (toggle) {
    toggle.setAttribute('aria-pressed', theme === 'dark' ? 'true' : 'false');
    toggle.setAttribute('aria-label', theme === 'dark' ? 'Activar tema claro' : 'Activar tema oscuro');
  }
}

function currentTheme() {
  return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
}

function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  safeStorageSet(THEME_KEY, next);
}

applyTheme(safeStorageGet(THEME_KEY) === 'dark' ? 'dark' : 'light');

/* --- Vistas y navegación ------------------------------------------------------------ */

function isEditableTarget(el) {
  if (!el) return false;
  const tag = el.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
}

function viewForHash(hash) {
  return METHODOLOGY_HASHES.some((prefix) => hash.startsWith(prefix)) ? 'methodology' : 'analysis';
}

function setView(view, focusTab) {
  $$('.view-tab').forEach((tab) => {
    const active = tab.dataset.view === view;
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
    tab.tabIndex = active ? 0 : -1;
    if (active && focusTab) tab.focus();
  });
  $$('.view').forEach((panel) => {
    panel.hidden = panel.id !== `view-${view}`;
  });
  $$('[data-view-group]').forEach((group) => {
    group.hidden = group.dataset.viewGroup !== view;
  });
}

function activeView() {
  const tab = $('.view-tab[aria-selected="true"]');
  return tab ? tab.dataset.view : 'analysis';
}

function revealTarget(hash) {
  if (!hash || hash.length < 2) return null;
  let target = null;
  try {
    target = document.getElementById(decodeURIComponent(hash.slice(1)));
  } catch (e) {
    return null;
  }
  if (!target) return null;
  setView(viewForHash(hash) === 'methodology' || target.closest('#view-methodology') ? 'methodology' : 'analysis');
  for (let node = target; node; node = node.parentElement) {
    if (node.tagName === 'DETAILS') node.open = true;
  }
  return target;
}

function navigateTo(hash, smooth) {
  const target = revealTarget(hash);
  if (!target) return false;
  if (location.hash !== hash) history.pushState(null, '', hash);
  setDrawer(false, false);
  target.scrollIntoView({ behavior: smooth && !REDUCED_MOTION.matches ? 'smooth' : 'auto', block: 'start' });
  return true;
}

function initViewTabs() {
  const tabs = $$('.view-tab');
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => {
      if (tab.dataset.view === activeView()) return;
      setView(tab.dataset.view);
      history.replaceState(null, '', tab.dataset.view === 'methodology' ? '#methodology' : location.pathname + location.search);
      window.scrollTo(0, 0);
    });
    tab.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      e.preventDefault();
      const next = tabs[(index + (e.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length];
      next.click();
      next.focus();
    });
  });
}

function initLinks() {
  document.addEventListener('click', (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const link = e.target.closest('a[href^="#"]');
    // e.detail es 0 cuando el clic viene del teclado: entonces el salto es instantáneo
    if (link) {
      if (navigateTo(link.getAttribute('href'), e.detail > 0)) e.preventDefault();
      return;
    }
    const row = e.target.closest('tr[data-href]');
    if (row && !e.target.closest('a, button') && !String(window.getSelection())) {
      navigateTo(row.dataset.href, true);
    }
  });
  window.addEventListener('popstate', () => {
    const target = revealTarget(location.hash);
    if (target) target.scrollIntoView({ block: 'start' });
    else setView('analysis');
  });
}

/* --- Cajón lateral (móvil) ---------------------------------------------------------- */

function setDrawer(open, restoreFocus, instant) {
  const toggle = document.getElementById('menu-toggle');
  const isOpen = document.body.classList.contains('drawer-open');
  if (!toggle || open === isOpen) return;
  document.body.classList.toggle('drawer-instant', Boolean(instant));
  document.body.classList.toggle('drawer-open', open);
  toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  toggle.setAttribute('aria-label', open ? 'Cerrar navegación' : 'Abrir navegación');
  ['main', 'topbar'].forEach((id) => {
    const el = id === 'main' ? document.getElementById('main') : $('.topbar');
    if (el) el.inert = open;
  });
  if (open && !instant) document.getElementById('sidebar').focus();
  if (!open && restoreFocus) toggle.focus();
}

function initDrawer() {
  const toggle = document.getElementById('menu-toggle');
  if (!toggle) return;
  toggle.addEventListener('click', () => setDrawer(true));
  $('#sidebar-close').addEventListener('click', () => setDrawer(false, true));
  $('#backdrop').addEventListener('click', () => setDrawer(false, true));
  DRAWER_QUERY.addEventListener('change', () => setDrawer(false, false, true));
}

/* --- Árbol de archivos -------------------------------------------------------------- */

function filterTree(query) {
  const tree = document.getElementById('file-tree');
  if (!tree) return;
  const needle = query.trim().toLowerCase();
  if (needle && !tree.dataset.savedOpen) {
    $$('details', tree).forEach((d) => { d.dataset.wasOpen = d.open ? '1' : '0'; });
    tree.dataset.savedOpen = '1';
  }
  let matches = 0;
  $$('.tree-file', tree).forEach((item) => {
    const visible = !needle || item.dataset.path.toLowerCase().includes(needle);
    item.hidden = !visible;
    if (visible) matches += 1;
  });
  $$('.tree-dir', tree).reverse().forEach((dir) => {
    const visible = !needle || Boolean($('.tree-file:not([hidden])', dir));
    dir.hidden = !visible;
    if (needle && visible) dir.firstElementChild.open = true;
  });
  if (!needle && tree.dataset.savedOpen) {
    $$('details', tree).forEach((d) => { d.open = d.dataset.wasOpen === '1'; });
    delete tree.dataset.savedOpen;
  }
  $('#tree-empty').hidden = !needle || matches > 0;
}

function initTreeSearch() {
  const input = document.getElementById('tree-search');
  if (!input) return;
  input.addEventListener('input', () => filterTree(input.value));
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && input.value) {
      e.stopPropagation();
      input.value = '';
      filterTree('');
    }
  });
}

/* --- Tabla de archivos -------------------------------------------------------------- */

function initFilesTable() {
  const table = document.getElementById('files-table');
  if (!table) return;
  const tbody = table.tBodies[0];
  const rows = Array.from(tbody.rows);
  const input = document.getElementById('file-filter');
  const segments = $$('.segment[data-filter]');
  const state = { filter: 'all', query: '', key: 'path', dir: 'asc' };

  function apply() {
    const needle = state.query.trim().toLowerCase();
    let visible = 0;
    rows.forEach((row) => {
      const show = (state.filter === 'all' || row.dataset.status === state.filter)
        && (!needle || row.dataset.path.toLowerCase().includes(needle));
      row.hidden = !show;
      if (show) visible += 1;
    });
    $('#files-status').textContent = visible === rows.length
      ? `${rows.length} archivos`
      : `${visible} de ${rows.length} archivos`;
    $('#files-empty').hidden = visible > 0;
  }

  function setFilter(filter) {
    state.filter = filter;
    segments.forEach((s) => s.setAttribute('aria-pressed', s.dataset.filter === filter ? 'true' : 'false'));
    apply();
  }

  function sortBy(key) {
    if (state.key === key) {
      state.dir = state.dir === 'asc' ? 'desc' : 'asc';
    } else {
      state.key = key;
      state.dir = key === 'path' ? 'asc' : 'desc';
    }
    const factor = state.dir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const diff = key === 'path'
        ? collator.compare(a.dataset.path, b.dataset.path)
        : Number(a.dataset[key]) - Number(b.dataset[key]);
      return diff * factor || collator.compare(a.dataset.path, b.dataset.path);
    });
    const fragment = document.createDocumentFragment();
    rows.forEach((row) => fragment.appendChild(row));
    tbody.appendChild(fragment);
    $$('th[aria-sort]', table).forEach((th) => {
      const active = $('[data-sort]', th).dataset.sort === key;
      th.setAttribute('aria-sort', active ? (state.dir === 'asc' ? 'ascending' : 'descending') : 'none');
    });
  }

  segments.forEach((s) => s.addEventListener('click', () => setFilter(s.dataset.filter)));
  $$('[data-sort]', table).forEach((button) => button.addEventListener('click', () => sortBy(button.dataset.sort)));
  if (input) {
    input.addEventListener('input', () => { state.query = input.value; apply(); });
  }
  $$('[data-action="reset-filters"]').forEach((button) => button.addEventListener('click', () => {
    if (input) input.value = '';
    state.query = '';
    setFilter('all');
  }));
  apply();
}

/* --- Sección activa en la barra lateral -------------------------------------------- */

function initScrollSpy() {
  if (!('IntersectionObserver' in window)) return;
  const links = $$('.side-link[href^="#"]');
  const byId = new Map(links.map((link) => [link.getAttribute('href').slice(1), link]));
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      links.forEach((link) => link.removeAttribute('aria-current'));
      byId.get(entry.target.id).setAttribute('aria-current', 'location');
    });
  }, { rootMargin: '-15% 0px -75% 0px' });
  byId.forEach((_, id) => {
    const section = document.getElementById(id);
    if (section) observer.observe(section);
  });
}

/* --- Atajos de teclado (sin animación) ---------------------------------------------- */

function initKeyboardShortcuts() {
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && document.body.classList.contains('drawer-open')) {
      setDrawer(false, true);
      return;
    }
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || isEditableTarget(e.target)) return;
    const input = document.getElementById('tree-search');
    if (!input) return;
    e.preventDefault();
    setView('analysis');
    if (DRAWER_QUERY.matches) setDrawer(true, false, true);
    input.focus();
    input.select();
  });
}

document.addEventListener('DOMContentLoaded', () => {
  applyTheme(currentTheme());
  const themeToggle = document.getElementById('theme-toggle');
  if (themeToggle) themeToggle.addEventListener('click', toggleTheme);
  initViewTabs();
  initLinks();
  initDrawer();
  initTreeSearch();
  initFilesTable();
  initScrollSpy();
  initKeyboardShortcuts();
  if (location.hash) {
    const target = revealTarget(location.hash);
    if (target) target.scrollIntoView({ block: 'start' });
  }
});
