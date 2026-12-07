"""Estructura de la página del reporte: cabecera, barra lateral y árbol de archivos."""

from pathlib import PurePosixPath

from pypex import __version__
from pypex.reporters._quality import format_score

from .html_formatter import HTMLFormatter, esc
from .html_renderer import STATUS_LABELS, toggle_all_controls
from .html_scripts import HTMLScripts
from .html_styles import HTMLStyles
from .icons import icon
from .package_organizer import PackageNode
from .view_model import FileRow, ReportModel

# Índice de la documentación: (categoría, id, [(id de métrica, nombre)])
DocNavigation = list[tuple[str, str, list[tuple[str, str]]]]

# Profundidad hasta la que las carpetas del árbol empiezan abiertas
_OPEN_TREE_DEPTH = 1


def _tree_sort_key(item: tuple[str, object]) -> tuple[int, str]:
    name = PurePosixPath(item[0]).name
    return (0 if name == "__init__.py" else 1, name.lower())


def _count_badge(count: str) -> str:
    return f'<span class="side-count">{count}</span>' if count else ""


class PageLayout:
    """Ensambla el documento HTML completo alrededor de las vistas ya renderizadas."""

    def __init__(self, formatter: HTMLFormatter | None = None):
        self.formatter = formatter or HTMLFormatter()

    def render_page(
        self, model: ReportModel, analysis: str, methodology: str, doc_nav: DocNavigation
    ) -> str:
        """Documento HTML autocontenido con las vistas de análisis y metodología."""
        title = esc(model.project_name)
        return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#ffffff">
<meta name="generator" content="PyPex {esc(__version__)}">
<title>Reporte PyPex - {title}</title>
{HTMLStyles.get_styles()}{HTMLScripts.get_scripts()}</head>
<body>
<a class="skip-link" href="#main">Saltar al contenido</a>
{self.render_topbar(model)}
<div class="shell">
{self.render_sidebar(model, doc_nav)}
<div class="backdrop" id="backdrop"></div>
<main class="main" id="main" tabindex="-1">
<div class="view" id="view-analysis" role="tabpanel" aria-labelledby="tab-analysis">{analysis}</div>
<div class="view" id="view-methodology" role="tabpanel" aria-labelledby="tab-methodology" hidden>{methodology}</div>
<footer class="footer">Generado por PyPex {esc(__version__)} · {esc(model.timestamp)}</footer>
</main>
</div>
</body>
</html>
"""

    def render_topbar(self, model: ReportModel) -> str:
        """Cabecera fija: menú, marca, selector de vista, perfil, puntuación y tema."""
        score = model.score.value
        quality = self.formatter.get_quality_class(score)
        label = self.formatter.get_quality_label(score)
        return f"""<header class="topbar">
<button type="button" class="icon-button menu-button" id="menu-toggle" aria-label="Abrir navegación" aria-expanded="false" aria-controls="sidebar">{icon("menu", 18)}</button>
<a class="brand" href="#summary"><span class="wordmark">PyPex</span><span class="brand-project mono" title="{esc(model.project_name)}">{esc(model.project_name)}</span></a>
<div class="view-tabs" role="tablist" aria-label="Vista del reporte">
<button type="button" role="tab" class="view-tab" id="tab-analysis" data-view="analysis" aria-controls="view-analysis" aria-selected="true">Análisis</button>
<button type="button" role="tab" class="view-tab" id="tab-methodology" data-view="methodology" aria-controls="view-methodology" aria-selected="false" tabindex="-1">Metodología</button>
</div>
<div class="topbar-end">
<span class="profile-pill mono" title="Perfil de umbrales">{esc(model.score.profile)}</span>
<a class="score-badge {quality}" href="#score-details" title="Puntuación de calidad: {label}" aria-label="Puntuación de calidad {format_score(score)} de 100, {label}"><span class="score-value">{format_score(score)}</span><span class="score-max">/100</span></a>
<button type="button" class="icon-button theme-toggle" id="theme-toggle" aria-label="Activar tema oscuro" aria-pressed="false">{icon("moon", 18, "icon-moon")}{icon("sun", 18, "icon-sun")}</button>
</div>
</header>"""

    def render_sidebar(self, model: ReportModel, doc_nav: DocNavigation) -> str:
        """Barra lateral (cajón en móvil) con la navegación de cada vista."""
        return f"""<aside class="sidebar" id="sidebar" aria-label="Navegación del reporte" tabindex="-1">
<div class="sidebar-head"><span class="sidebar-title">Navegación</span><button type="button" class="icon-button" id="sidebar-close" aria-label="Cerrar navegación">{icon("close", 18)}</button></div>
<div class="sidebar-scroll">
<div class="side-group" data-view-group="analysis">{self._analysis_nav(model)}{self.render_tree(model)}</div>
<div class="side-group" data-view-group="methodology" hidden>{self._doc_nav(doc_nav)}</div>
</div>
</aside>"""

    @staticmethod
    def _analysis_nav(model: ReportModel) -> str:
        recommendations = sum(len(items) for items in model.recommendations.values())
        links = (
            ("summary", "gauge", "Resumen", ""),
            ("hotspots", "activity", "Puntos críticos", str(len(model.hot_spots))),
            ("files", "file", "Archivos", str(len(model.files))),
            ("recommendations", "list", "Recomendaciones", str(recommendations)),
        )
        items = "".join(
            f'<a class="side-link" href="#{target}">{icon(name)}<span>{label}</span>'
            f"{_count_badge(count)}</a>"
            for target, name, label, count in links
        )
        return f'<nav class="side-nav" aria-label="Secciones del análisis">{items}</nav>'

    @staticmethod
    def _doc_nav(doc_nav: DocNavigation) -> str:
        groups = "".join(
            f'<p class="side-label"><a href="#{category_id}">{esc(category)}</a></p>'
            + "".join(
                f'<a class="side-link side-link-sub" href="#{esc(metric_id)}">{esc(name)}</a>'
                for metric_id, name in metrics
            )
            for category, category_id, metrics in doc_nav
        )
        return (
            '<nav class="side-nav" aria-label="Métricas">'
            f'<a class="side-link" href="#levels">{icon("book")}<span>Cómo leer los niveles</span></a>'
            f"{groups}</nav>"
        )

    def render_tree(self, model: ReportModel) -> str:
        """Árbol de carpetas y archivos con buscador."""
        # Solo los archivos del árbol: uno de fuera de la raíz no debe suplantar a otro
        files_by_path = {row.rel_path: row for row in model.files if row.in_tree}
        tree = self._tree_items(model.tree, files_by_path, 0)
        return (
            '<div class="side-section"><div class="side-head"><p class="side-label">Explorador</p>'
            f"{toggle_all_controls('#file-tree details', 'carpetas del explorador')}</div>"
            f'<label class="search-field tree-search">{icon("search", 16)}'
            '<span class="visually-hidden">Buscar archivos</span>'
            '<input type="search" id="tree-search" placeholder="Buscar archivos" '
            'autocomplete="off" spellcheck="false" enterkeyhint="search">'
            '<kbd class="kbd" aria-hidden="true">/</kbd></label>'
            f'<ul class="tree" id="file-tree">{tree}</ul>'
            '<p class="tree-empty" id="tree-empty" hidden>Ningún archivo coincide.</p></div>'
        )

    def _tree_items(self, node: PackageNode, files_by_path: dict[str, FileRow], depth: int) -> str:
        directories = "".join(
            self._tree_directory(child, files_by_path, depth)
            for _, child in sorted(node.children.items(), key=lambda item: item[0].lower())
        )
        files = "".join(
            self._tree_file(rel_path, files_by_path.get(rel_path))
            for rel_path, _ in sorted(node.files, key=_tree_sort_key)
        )
        return directories + files

    def _tree_directory(
        self, node: PackageNode, files_by_path: dict[str, FileRow], depth: int
    ) -> str:
        is_open = " open" if depth < _OPEN_TREE_DEPTH else ""
        children = self._tree_items(node, files_by_path, depth + 1)
        return (
            f'<li class="tree-dir"><details{is_open}><summary class="tree-row">'
            f"{icon('chevron', 14, 'tree-chevron')}{icon('folder', 16)}"
            f'<span class="tree-name">{esc(node.name)}</span></summary>'
            f"<ul>{children}</ul></details></li>"
        )

    @staticmethod
    def _tree_file(rel_path: str, row: FileRow | None) -> str:
        name = esc(PurePosixPath(rel_path).name)
        if row is None:
            return f'<li class="tree-file" data-path="{esc(rel_path)}"><span class="tree-row">{icon("file", 16)}<span class="tree-name">{name}</span></span></li>'
        dot = (
            f'<span class="dot dot-{row.status}" aria-hidden="true"></span>'
            f'<span class="visually-hidden">{STATUS_LABELS[row.status]}</span>'
            if row.status != "ok"
            else ""
        )
        return (
            f'<li class="tree-file" data-path="{esc(rel_path)}"><a class="tree-row" '
            f'href="#{row.anchor}" title="{esc(rel_path)}">{icon("file", 16)}'
            f'<span class="tree-name">{name}</span>{dot}</a></li>'
        )
