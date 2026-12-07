"""Renderizado de las secciones de la vista «Análisis» del reporte HTML.

Recibe un ``ReportModel`` ya calculado y devuelve fragmentos HTML. Todo dato que
procede del análisis se escapa con :func:`esc` antes de interpolarse.
"""

from pathlib import PurePosixPath
from typing import Any

from pypex.reporters._labels import metric_abbreviation, metric_display_name
from pypex.reporters._quality import format_score

from .charts import (
    MAX_HOTSPOT_BARS,
    HotSpotBar,
    hot_spots_chart,
    level_distribution_chart,
    score_gauge,
)
from .html_formatter import (
    LEVEL_LABELS,
    HTMLFormatter,
    esc,
    format_number,
    humanize,
)
from .icons import icon
from .view_model import (
    ENTITY_COLUMNS,
    EntityRow,
    FileRow,
    HotSpot,
    ReportModel,
)

# Fragmentos que delatan métricas internas que no deben mostrarse
_EXCLUDED_METRIC_KEYWORDS = ("debug", "raw", "temp")

# Celda numérica sin valor: la métrica no se aplica a ese tipo de entidad
NOT_APPLICABLE = '<span aria-hidden="true">–</span><span class="visually-hidden">no aplica</span>'

ENTITY_TYPE_LABELS = {"function": "función", "method": "método", "class": "clase"}

STATUS_LABELS = {"ok": "Sin problemas", "issues": "Con problemas", "failed": "Fallido"}

FILE_FILTERS = (("all", "Todos"), ("issues", "Con problemas"), ("ok", "Sin problemas"))

# Columnas ordenables de la tabla de archivos: (clave, etiqueta, título)
FILE_SORT_COLUMNS = (
    ("sloc", "SLOC", "Líneas de código fuente"),
    ("entities", "Entidades", "Funciones, métodos y clases"),
    ("cc", "CC máx.", "Complejidad ciclomática máxima"),
    ("cogc", "CogC máx.", "Complejidad cognitiva máxima"),
    ("issues", "Alertas", "Entidades con alguna métrica en nivel alto"),
)


def metric_label(metric_name: Any) -> str:
    """Nombre en español de una métrica (el mismo en consola, JSON y HTML)."""
    return metric_display_name(metric_name)


def level_pill(level: str | None) -> str:
    """Pastilla con el nivel de una métrica; vacía si no hay nivel (sin alertas)."""
    if level not in LEVEL_LABELS:
        return ""
    return f'<span class="pill lvl-{level.replace("_", "-")}">{LEVEL_LABELS[level]}</span>'


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, (dict, list, tuple, set, str)) and len(value) == 0


def clean_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    """Descarta métricas internas (``debug``/``raw``/``temp``) y valores vacíos."""
    cleaned: dict[str, Any] = {}
    for name, value in metrics.items():
        if any(keyword in str(name).lower() for keyword in _EXCLUDED_METRIC_KEYWORDS):
            continue
        if isinstance(value, dict):
            value = {key: item for key, item in value.items() if not _is_empty(item)}
        if not _is_empty(value):
            cleaned[name] = value
    return cleaned


def breakable(name: str) -> str:
    """Nombre cualificado escapado con puntos de corte tras cada ``.``."""
    return esc(name).replace(".", ".<wbr>")


def _split_path(rel_path: str) -> str:
    """Ruta con el nombre del archivo destacado y cortes de línea tras cada ``/``."""
    path = PurePosixPath(rel_path)
    parent = "" if str(path.parent) == "." else f"{path.parent}/"
    directory = esc(parent).replace("/", "/<wbr>")
    return (
        f'<span class="path-dir">{directory}</span><span class="path-name">{esc(path.name)}</span>'
    )


def plural(count: int, singular: str, plural_form: str) -> str:
    """``count`` (formateado) seguido de la forma singular o plural."""
    return f"{format_number(count)} {singular if count == 1 else plural_form}"


def _section_head(section_id: str, title: str, lede: str, level: int = 2) -> str:
    return (
        f'<header class="section-head"><h{level} id="{section_id}-title">{title}</h{level}>'
        f'<p class="lede">{lede}</p></header>'
    )


def _empty(message: str) -> str:
    return f'<p class="empty-state">{message}</p>'


def toggle_all_controls(selector: str, what: str) -> str:
    """Botones «Expandir todo» / «Contraer todo» para los ``<details>`` de ``selector``."""
    buttons = "".join(
        f'<button type="button" class="text-button" data-details="{esc(selector)}" '
        f'data-open="{state}" aria-label="{label}: {esc(what)}">{label}</button>'
        for state, label in (("true", "Expandir todo"), ("false", "Contraer todo"))
    )
    return f'<div class="toggle-all" role="group" aria-label="{esc(what).capitalize()}">{buttons}</div>'


def _hot_spot_bars(spots: list[HotSpot]) -> list[HotSpotBar]:
    """Datos del gráfico de puntos críticos: la métrica más severa de cada uno."""
    bars = []
    for spot in spots[:MAX_HOTSPOT_BARS]:
        metric, value = next(iter(spot.metrics.items()), ("", 0.0))
        line = f":{spot.line}" if isinstance(spot.line, int) else ""
        bars.append(
            HotSpotBar(
                name=spot.name,
                anchor=spot.anchor,
                location=f"{spot.rel_path}{line}",
                level=spot.level,
                metric=metric_abbreviation(metric) if metric else "",
                value=value,
                severity=spot.severity,
            )
        )
    return bars


def _csv_filename(project_name: str) -> str:
    """Nombre del CSV exportado: ``pypex-<proyecto>-archivos.csv`` sin caracteres raros."""
    slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in project_name).strip("-")
    return f"pypex-{slug or 'proyecto'}-archivos.csv"


class HTMLRenderer:
    """Pinta las secciones de la vista «Análisis» a partir de un ``ReportModel``."""

    def __init__(self):
        self.formatter = HTMLFormatter()

    def render_analysis(self, model: ReportModel) -> str:
        """Vista completa de análisis: resumen, puntos críticos, archivos y recomendaciones."""
        return "".join(
            (
                self.render_summary(model),
                self.render_hot_spots(model),
                self.render_files(model),
                self.render_recommendations(model),
            )
        )

    # --- Resumen ---------------------------------------------------------------------

    def render_summary(self, model: ReportModel) -> str:
        """Resumen: errores globales, franja de indicadores y notas desplegables."""
        lede = (
            f'Proyecto <span class="mono">{esc(model.project_name)}</span> · {esc(model.timestamp)}'
        )
        return (
            '<section class="section" id="summary" aria-labelledby="summary-title">'
            f"{_section_head('summary', 'Resumen', lede, level=1)}"
            f"{self.render_global_errors(model.global_errors)}"
            f"{self.render_stats(model)}"
            f"{self.render_charts(model)}"
            f"{self.render_score_note(model)}"
            f"{self.render_project_metrics(model.project_metrics)}"
            "</section>"
        )

    def render_global_errors(self, errors: list[str]) -> str:
        """Errores del análisis en un aviso destacado."""
        if not errors:
            return ""
        items = "".join(f"<li>{esc(error)}</li>" for error in errors)
        return (
            '<div class="callout callout-danger">'
            f'<p class="callout-title">{icon("alert")}Errores del análisis</p>'
            f'<ul class="callout-list">{items}</ul></div>'
        )

    def render_stats(self, model: ReportModel) -> str:
        """Franja horizontal con los indicadores clave del análisis."""
        score = model.score
        quality = self.formatter.get_quality_class(score.value)
        high, very_high = model.issue_counts()
        seconds = model.analysis_time_ms / 1000
        stats = (
            (
                "Calidad",
                f'<span class="stat-value">{format_score(score.value)}</span><span class="stat-unit">/100</span>',
                f'<span class="pill {quality}">{self.formatter.get_quality_label(score.value)}</span>',
            ),
            (
                "Archivos",
                f'<span class="stat-value">{model.total_files}</span>',
                f"{plural(model.successful_files, 'correcto', 'correctos')} · "
                f"{plural(model.failed_files, 'fallido', 'fallidos')}",
            ),
            (
                "SLOC",
                f'<span class="stat-value">{format_number(model.sloc)}</span>',
                "líneas de código fuente",
            ),
            (
                "Entidades",
                f'<span class="stat-value">{format_number(score.total_entities)}</span>',
                f"{high + very_high} con alertas",
            ),
            (
                "Tiempo",
                f'<span class="stat-value">{seconds:.2f}</span><span class="stat-unit">s</span>',
                "de análisis",
            ),
            (
                "Perfil",
                f'<span class="stat-value stat-text">{esc(score.profile)}</span>',
                f"umbrales ×{score.multiplier:g}",
            ),
        )
        items = "".join(
            f'<div class="stat"><dt>{label}</dt><dd>{value}</dd><dd class="stat-note">{note}</dd></div>'
            for label, value, note in stats
        )
        return f'<dl class="stats">{items}</dl>'

    def render_charts(self, model: ReportModel) -> str:
        """Gráficos del resumen: puntuación, entidades por nivel y puntos críticos."""
        score = model.score.value
        cards = (
            (
                "chart-card-gauge",
                "Puntuación de calidad",
                score_gauge(
                    score,
                    self.formatter.get_quality_class(score),
                    self.formatter.get_quality_label(score),
                ),
            ),
            (
                "chart-card-levels",
                "Entidades por nivel",
                level_distribution_chart(model.level_distribution()),
            ),
            (
                "chart-card-hotspots",
                f"Puntos críticos (top {MAX_HOTSPOT_BARS})",
                hot_spots_chart(_hot_spot_bars(model.hot_spots)),
            ),
        )
        figures = "".join(
            f'<figure class="chart-card {css_class}"><figcaption class="chart-title">{title}'
            f"</figcaption>{chart}</figure>"
            for css_class, title, chart in cards
        )
        return f'<div class="charts">{figures}</div>'

    def render_score_note(self, model: ReportModel) -> str:
        """Explicación desplegable de cómo se calcula la puntuación con el perfil activo."""
        score = model.score
        high, very_high = model.issue_counts()
        profile = f"<code>{esc(score.profile)}</code>"
        if score.analysis == "basic":
            formula = (
                "<p>Porcentaje de funciones, métodos y clases sin ninguna métrica en nivel "
                f"alto: valor igual o superior al umbral <code>medium</code> del perfil {profile} "
                f"(umbrales por defecto ×{score.multiplier:g}). Una entidad con varias métricas "
                "altas cuenta una sola vez.</p>"
            )
        else:
            formula = (
                "<p>Cada entidad pesa 1 si alguna métrica alcanza el umbral <code>high</code> y "
                f"0.5 si solo alcanza el <code>medium</code> del perfil {profile} (umbrales por "
                f"defecto ×{score.multiplier:g}). La puntuación es 100 menos el porcentaje "
                "ponderado de entidades con problemas.</p>"
            )
        return (
            '<details class="disclosure" id="score-details">'
            f"<summary>{icon('chevron', 14, 'disclosure-icon')}Cómo se calcula la puntuación</summary>"
            f'<div class="disclosure-body prose">{formula}'
            "<p>Cada error crítico del análisis resta 10 puntos (como máximo 50). Las clases solo "
            "se evalúan con sus métricas propias (LCOM4, acoplamiento avanzado y tamaño).</p>"
            f'<dl class="kv kv-inline">'
            f'<div><dt>Entidades evaluadas</dt><dd class="num">{format_number(score.total_entities)}</dd></div>'
            f'<div><dt>En nivel alto</dt><dd class="num">{high}</dd></div>'
            f'<div><dt>En nivel muy alto</dt><dd class="num">{very_high}</dd></div>'
            f'<div><dt>Errores críticos</dt><dd class="num">{score.critical_errors}</dd></div>'
            "</dl></div></details>"
        )

    def render_project_metrics(self, metrics: dict[str, Any]) -> str:
        """Métricas agregadas del proyecto en un desplegable."""
        cleaned = clean_metrics(metrics)
        if not cleaned:
            return ""
        return (
            '<details class="disclosure" id="project-metrics">'
            f"<summary>{icon('chevron', 14, 'disclosure-icon')}Métricas del proyecto</summary>"
            f'<div class="disclosure-body">{self.render_metric_groups(cleaned)}</div></details>'
        )

    def render_metric_groups(self, metrics: dict[str, Any]) -> str:
        """Rejilla clave-valor con los componentes de cada métrica."""
        groups = []
        for name, value in metrics.items():
            rows = value.items() if isinstance(value, dict) else (("valor", value),)
            items = "".join(
                f'<div><dt>{esc(humanize(key))}</dt><dd class="num">{esc(format_number(item))}</dd></div>'
                for key, item in rows
            )
            groups.append(
                f'<div class="kv-group"><p class="kv-title" title="{self.formatter.get_metric_tooltip(str(name))}">'
                f'{esc(metric_label(name))}</p><dl class="kv">{items}</dl></div>'
            )
        return f'<div class="kv-groups">{"".join(groups)}</div>'

    # --- Puntos críticos ---------------------------------------------------------------

    def render_hot_spots(self, model: ReportModel) -> str:
        """Tabla de funciones y métodos más problemáticos y alertas por métrica."""
        lede = (
            "Funciones y métodos con los valores más altos de complejidad ciclomática (CC), "
            "cognitiva (CogC) y tamaño (SLOC), ordenados por su distancia al umbral alto del perfil."
        )
        if model.hot_spots:
            rows = "".join(self._hot_spot_row(spot) for spot in model.hot_spots)
            table = (
                '<div class="table-wrap"><table class="data-table hotspots-table">'
                '<thead><tr><th scope="col">Entidad</th><th scope="col">Archivo</th>'
                '<th scope="col">Nivel</th><th scope="col">Métricas</th></tr></thead>'
                f"<tbody>{rows}</tbody></table></div>"
            )
        else:
            table = _empty("El proyecto no tiene funciones ni métodos con métricas que comparar.")
        return (
            '<section class="section" id="hotspots" aria-labelledby="hotspots-title">'
            f"{_section_head('hotspots', 'Puntos críticos', lede)}{table}"
            f"{self.render_alerts_by_metric(model)}</section>"
        )

    def _hot_spot_row(self, spot: HotSpot) -> str:
        line = f":{spot.line}" if isinstance(spot.line, int) else ""
        metrics = " ".join(
            f'<span class="metric-chip"><abbr title="{esc(metric_label(name))}">'
            f"{esc(metric_abbreviation(name))}</abbr> {esc(format_number(value))}</span>"
            for name, value in spot.metrics.items()
        )
        target = f' data-href="#{spot.anchor}"' if spot.anchor else ""
        label = breakable(spot.name)
        name = (
            f'<a class="mono" href="#{spot.anchor}">{label}</a>'
            if spot.anchor
            else f'<span class="mono">{label}</span>'
        )
        kind = ENTITY_TYPE_LABELS.get(spot.entity_type, spot.entity_type)
        return (
            f'<tr class="row-link"{target}><th scope="row">{name}'
            f'<span class="cell-note">{esc(kind)}</span></th>'
            f'<td class="mono muted path-cell">{esc(spot.rel_path)}{line}</td>'
            f"<td>{level_pill(spot.level)}</td><td>{metrics}</td></tr>"
        )

    def render_alerts_by_metric(self, model: ReportModel) -> str:
        """Número de entidades en nivel alto y muy alto por métrica."""
        alerts = model.alerts_by_metric()
        if not alerts:
            return ""
        rows = "".join(
            f'<tr><th scope="row" title="{self.formatter.get_metric_tooltip(name)}">'
            f'{esc(metric_label(name))}</th><td class="num">{high}</td>'
            f'<td class="num">{very_high}</td></tr>'
            for name, high, very_high in alerts
        )
        return (
            '<h3 class="subhead">Alertas por métrica</h3>'
            '<div class="table-wrap table-narrow"><table class="data-table">'
            '<thead><tr><th scope="col">Métrica</th><th scope="col" class="num">Alta</th>'
            '<th scope="col" class="num">Muy alta</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></div>"
        )

    # --- Archivos ------------------------------------------------------------------------

    def render_files(self, model: ReportModel) -> str:
        """Tabla filtrable y ordenable de archivos y el detalle de cada uno."""
        lede = (
            "Filtra por estado o ruta y ordena por cualquier columna. "
            "Selecciona un archivo para ver sus entidades y métricas."
        )
        details = "".join(self.render_file_detail(row) for row in model.files)
        if not model.files:
            body = _empty("No se ha analizado ningún archivo.")
        else:
            body = (
                f"{self._files_toolbar(model.files, _csv_filename(model.project_name))}"
                f"{self._files_table(model.files)}"
                '<div class="list-head"><h3 class="subhead">Detalle por archivo</h3>'
                f"{toggle_all_controls('#file-list > details', 'detalles de archivo')}</div>"
                f'<div class="file-list" id="file-list">{details}</div>'
            )
        return (
            '<section class="section" id="files" aria-labelledby="files-title">'
            f"{_section_head('files', 'Archivos', lede)}{body}</section>"
        )

    def _files_toolbar(self, files: list[FileRow], csv_filename: str = "pypex-archivos.csv") -> str:
        counts = {"all": len(files)}
        for row in files:
            counts[row.status] = counts.get(row.status, 0) + 1
        filters = list(FILE_FILTERS)
        if counts.get("failed"):
            filters.append(("failed", "Fallidos"))
        buttons = "".join(
            f'<button type="button" class="segment" data-filter="{key}" '
            f'aria-pressed="{"true" if key == "all" else "false"}">{label}'
            f'<span class="segment-count">{counts.get(key, 0)}</span></button>'
            for key, label in filters
        )
        return (
            '<div class="toolbar">'
            f'<div class="segmented" role="group" aria-label="Filtrar por estado">{buttons}</div>'
            f'<label class="search-field">{icon("search", 16)}'
            '<span class="visually-hidden">Filtrar archivos por ruta</span>'
            '<input type="search" id="file-filter" placeholder="Filtrar por ruta" '
            'autocomplete="off" spellcheck="false" enterkeyhint="search"></label>'
            '<button type="button" class="button" data-action="export-csv" '
            f'data-table="files-table" data-filename="{esc(csv_filename)}" '
            'title="Descarga las filas visibles, con el filtro y el orden actuales">'
            f"{icon('download', 16)}Exportar CSV</button></div>"
        )

    def _files_table(self, files: list[FileRow]) -> str:
        sortable = "".join(
            f'<th scope="col" class="num" aria-sort="none" title="{title}">'
            f'<button type="button" class="sort-button" data-sort="{key}">{label}'
            f"{icon('sort', 14, 'sort-icon')}</button></th>"
            for key, label, title in FILE_SORT_COLUMNS
        )
        rows = "".join(self._file_row(row) for row in files)
        return (
            '<div class="table-wrap"><table class="data-table files-table" id="files-table">'
            '<thead><tr><th scope="col" aria-sort="ascending">'
            '<button type="button" class="sort-button" data-sort="path">Archivo'
            f'{icon("sort", 14, "sort-icon")}</button></th><th scope="col">Estado</th>'
            f"{sortable}</tr></thead><tbody>{rows}</tbody></table></div>"
            '<p class="table-status" id="files-status" aria-live="polite"></p>'
            '<div class="empty-state" id="files-empty" hidden><p>Ningún archivo coincide con el '
            'filtro.</p><button type="button" class="button" data-action="reset-filters">'
            "Quitar filtros</button></div>"
        )

    def _file_row(self, row: FileRow) -> str:
        values = {
            "sloc": row.sloc,
            "entities": len(row.entities),
            "cc": row.max_value("cyclomatic_complexity"),
            "cogc": row.max_value("cognitive_complexity"),
            "issues": row.issue_count,
        }
        data = " ".join(f'data-{key}="{value:g}"' for key, value in values.items())
        cells = "".join(
            f'<td class="num">{format_number(values[key])}</td>' for key, _, _ in FILE_SORT_COLUMNS
        )
        return (
            f'<tr class="row-link" data-href="#{row.anchor}" data-path="{esc(row.rel_path)}" '
            f'data-status="{row.status}" {data}>'
            f'<th scope="row"><a class="mono path" href="#{row.anchor}">{_split_path(row.rel_path)}</a></th>'
            f'<td><span class="pill status-{row.status}">{STATUS_LABELS[row.status]}</span></td>'
            f"{cells}</tr>"
        )

    def render_file_detail(self, row: FileRow) -> str:
        """Desplegable con el detalle de un archivo: errores, entidades y métricas."""
        meta = (
            f"{format_number(row.sloc)} SLOC · {plural(len(row.entities), 'entidad', 'entidades')}"
        )
        if row.issue_count:
            meta += f" · {row.issue_count} con alertas"
        return (
            f'<details class="file" id="{row.anchor}" data-status="{row.status}">'
            f'<summary class="file-summary">{icon("chevron", 14, "disclosure-icon")}'
            f'<span class="mono path">{_split_path(row.rel_path)}</span>'
            f'<span class="pill status-{row.status}">{STATUS_LABELS[row.status]}</span>'
            f'<span class="file-meta">{meta}</span></summary>'
            f'<div class="file-body">{self._file_errors(row)}{self.render_entities(row)}'
            f"{self._module_metrics(row)}{self._basic_ast_data(row)}</div></details>"
        )

    def _file_errors(self, row: FileRow) -> str:
        if not row.errors:
            return ""
        items = "".join(f"<li>{esc(error)}</li>" for error in row.errors)
        return (
            '<div class="callout callout-danger">'
            f'<p class="callout-title">{icon("alert")}Errores</p>'
            f'<ul class="callout-list">{items}</ul></div>'
        )

    def render_entities(self, row: FileRow) -> str:
        """Tabla de funciones, clases y métodos de un archivo con sus métricas clave."""
        if not row.entities:
            message = (
                "Este archivo no define funciones ni clases."
                if row.successful
                else "No se pudieron calcular métricas de este archivo."
            )
            return _empty(message)
        headers = "".join(
            f'<th scope="col" class="num"><abbr title="{esc(metric_label(name))}">{label}</abbr></th>'
            for name, label in ENTITY_COLUMNS
        )
        rows = "".join(self._entity_row(entity) for entity in row.entities)
        return (
            '<div class="table-wrap"><table class="data-table entity-table">'
            '<thead><tr><th scope="col">Entidad</th><th scope="col">Tipo</th>'
            f'<th scope="col" class="num">Línea</th>{headers}<th scope="col">Nivel</th>'
            f'<th scope="col">Otras alertas</th></tr></thead><tbody>{rows}</tbody></table></div>'
        )

    def _entity_row(self, entity: EntityRow) -> str:
        display = entity.name.rsplit(".", 1)[-1] if entity.depth else entity.name
        cells = "".join(self._metric_cell(entity, name) for name, _ in ENTITY_COLUMNS)
        shown = {name for name, _ in ENTITY_COLUMNS}
        others = ", ".join(
            f"{esc(metric_label(name))} {esc(format_number(value))}"
            for name, (value, _) in entity.issues.items()
            if name not in shown
        )
        line = entity.line if entity.line is not None else NOT_APPLICABLE
        return (
            f'<tr class="depth-{entity.depth}"><th scope="row" class="mono" title="{esc(entity.name)}">'
            f"{esc(display)}</th><td>{ENTITY_TYPE_LABELS.get(entity.entity_type, esc(entity.entity_type))}</td>"
            f'<td class="num muted">{line}</td>{cells}<td>{level_pill(entity.level)}</td>'
            f'<td class="alerts-cell">{others}</td></tr>'
        )

    @staticmethod
    def _metric_cell(entity: EntityRow, metric_name: str) -> str:
        value = entity.values.get(metric_name)
        if value is None:
            return f'<td class="num muted">{NOT_APPLICABLE}</td>'
        issue = entity.issues.get(metric_name)
        level_class = f" cell-{issue[1].replace('_', '-')}" if issue else ""
        return f'<td class="num{level_class}">{esc(format_number(value))}</td>'

    def _module_metrics(self, row: FileRow) -> str:
        cleaned = clean_metrics(row.module_metrics)
        if not cleaned:
            return ""
        return (
            '<details class="disclosure">'
            f"<summary>{icon('chevron', 14, 'disclosure-icon')}Métricas del módulo</summary>"
            f'<div class="disclosure-body">{self.render_metric_groups(cleaned)}</div></details>'
        )

    def _basic_ast_data(self, row: FileRow) -> str:
        if not row.basic_ast_data or row.entities:
            return ""
        items = "".join(
            f"<div><dt>{esc(humanize(key))}</dt><dd>{esc(value)}</dd></div>"
            for key, value in row.basic_ast_data.items()
        )
        return f'<h4 class="minor-head">Datos estructurales</h4><dl class="kv">{items}</dl>'

    # --- Recomendaciones -----------------------------------------------------------------

    def render_recommendations(self, model: ReportModel) -> str:
        """Recomendaciones agrupadas por prioridad."""
        profile = f"<code>{esc(model.score.profile)}</code>"
        lede = f"Generadas a partir de las métricas que superan los umbrales del perfil {profile}."
        if model.recommendations:
            body = "".join(
                f'<div class="rec-group"><h3 class="rec-title">'
                f'<span class="prio prio-{priority.lower()}"></span>'
                f"{'Prioridad ' + priority.lower() if priority != 'General' else 'General'}"
                f'<span class="count">{len(items)}</span></h3><ul class="rec-list">'
                f"{''.join(f'<li>{esc(item)}</li>' for item in items)}</ul></div>"
                for priority, items in model.recommendations.items()
            )
        else:
            body = _empty(
                f"Ninguna métrica supera los umbrales del perfil {profile}: no hay nada que recomendar."
            )
        return (
            '<section class="section" id="recommendations" aria-labelledby="recommendations-title">'
            f"{_section_head('recommendations', 'Recomendaciones', lede)}{body}</section>"
        )
