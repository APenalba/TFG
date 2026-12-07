"""Gráficos SVG inline del resumen del reporte HTML.

Sin dependencias ni recursos externos: cada gráfico es un ``<svg>`` accesible
(``role="img"``, ``aria-label`` y ``<title>``) cuyos colores salen de las variables CSS
del tema, así que se adapta solo al tema claro y al oscuro. Todo texto que procede
del análisis se escapa con :func:`esc`. Los cálculos de geometría toleran proyectos
vacíos y valores no finitos: nunca dividen entre cero ni producen coordenadas NaN.
"""

import math
from dataclasses import dataclass

from pypex.reporters._quality import format_score, is_finite_number

from .html_formatter import LEVEL_LABELS, esc, format_number

# Anillo de la puntuación: lienzo cuadrado y radio del trazo
GAUGE_SIZE = 128
GAUGE_RADIUS = 52
GAUGE_CIRCUMFERENCE = 2 * math.pi * GAUGE_RADIUS

# Gráficos de barras horizontales: ancho del lienzo y zona de las barras
CHART_WIDTH = 360
DIST_LABEL_WIDTH = 72
DIST_BAR_SPACE = 190
DIST_ROW_HEIGHT = 28
HOTSPOT_BAR_SPACE = 272
HOTSPOT_ROW_HEIGHT = 40
HOTSPOT_NAME_CHARS = 46
MAX_HOTSPOT_BARS = 8

LEVEL_ORDER = ("low", "medium", "high", "very_high")


@dataclass(frozen=True)
class HotSpotBar:
    """Una barra del gráfico de puntos críticos."""

    name: str
    anchor: str
    location: str
    level: str | None
    metric: str  # abreviatura de la métrica más severa
    value: float
    severity: float  # valor / umbral alto del perfil (1.0 = en el umbral)


def fraction(value: float, total: float) -> float:
    """``value / total`` acotado a [0, 1]; 0 si el total no es positivo o no es finito."""
    if not (is_finite_number(value) and is_finite_number(total)) or total <= 0:
        return 0.0
    return min(max(value / total, 0.0), 1.0)


def _svg(css_class: str, size: tuple[float, float], label: str, body: str) -> str:
    """Contenedor ``<svg>`` accesible de ``size`` (ancho, alto) con su descripción."""
    text = esc(label)
    return (
        f'<svg class="chart {css_class}" viewBox="0 0 {size[0]:g} {size[1]:g}" '
        f'role="img" aria-label="{text}" preserveAspectRatio="xMinYMin meet">'
        f"<title>{text}</title>{body}</svg>"
    )


def chart_empty(message: str) -> str:
    """Mensaje que sustituye a un gráfico sin datos."""
    return f'<p class="chart-empty">{message}</p>'


def _hbar(origin: tuple[float, float], width: float, height: float, css_class: str) -> str:
    """Barra horizontal desde ``origin`` (x, y); vacía si su ancho es 0."""
    if width <= 0:
        return ""
    x, y = origin
    return (
        f'<rect class="{css_class}" x="{x:.1f}" y="{y:.1f}" width="{max(width, 2.0):.1f}" '
        f'height="{height:g}" rx="3"/>'
    )


# --- Puntuación ---------------------------------------------------------------------------


def score_gauge(score: float, quality_class: str, quality_label: str) -> str:
    """Anillo de progreso con la puntuación 0-100 y el color de su nivel de calidad."""
    center = GAUGE_SIZE / 2
    arc = fraction(score, 100) * GAUGE_CIRCUMFERENCE
    value = (
        f'<circle class="gauge-value {quality_class}" cx="{center:g}" cy="{center:g}" '
        f'r="{GAUGE_RADIUS}" stroke-dasharray="{arc:.2f} {GAUGE_CIRCUMFERENCE:.2f}" '
        f'transform="rotate(-90 {center:g} {center:g})"/>'
        if arc > 0
        else ""
    )
    text = format_score(score)
    body = (
        f'<circle class="gauge-track" cx="{center:g}" cy="{center:g}" r="{GAUGE_RADIUS}"/>'
        f"{value}"
        f'<text class="gauge-score" x="{center:g}" y="{center - 2:g}" text-anchor="middle">{text}</text>'
        f'<text class="gauge-caption" x="{center:g}" y="{center + 18:g}" text-anchor="middle">'
        f"{esc(quality_label)}</text>"
    )
    label = f"Puntuación de calidad: {text} de 100, {quality_label}"
    return _svg("chart-gauge", (GAUGE_SIZE, GAUGE_SIZE), label, body)


# --- Distribución por nivel ---------------------------------------------------------------


def _distribution_row(index: int, level: str, count: int, bounds: tuple[int, int]) -> str:
    """Fila de un nivel; ``bounds`` es (nivel más poblado, total de entidades)."""
    peak, total = bounds
    y = index * DIST_ROW_HEIGHT
    width = fraction(count, peak) * DIST_BAR_SPACE
    share = f"{fraction(count, total) * 100:.0f} %"
    level_class = level.replace("_", "-")
    return (
        f'<g class="chart-row"><title>{LEVEL_LABELS[level]}: {format_number(count)} '
        f"({share})</title>"
        f'<text class="chart-label" x="0" y="{y + 18:g}">{LEVEL_LABELS[level]}</text>'
        f'<rect class="bar-track" x="{DIST_LABEL_WIDTH}" y="{y + 7:g}" '
        f'width="{DIST_BAR_SPACE}" height="14" rx="3"/>'
        f"{_hbar((DIST_LABEL_WIDTH, y + 7), width, 14, f'bar bar-{level_class}')}"
        f'<text class="chart-value" x="{DIST_LABEL_WIDTH + DIST_BAR_SPACE + 8}" y="{y + 18:g}">'
        f"{format_number(count)} · {share}</text></g>"
    )


def _level_counts(counts: dict[str, int]) -> dict[str, int]:
    """Recuento de cada nivel en orden; los que faltan o son negativos cuentan 0."""
    return {level: max(int(counts.get(level, 0)), 0) for level in LEVEL_ORDER}


def _distribution_label(values: dict[str, int]) -> str:
    summary = ", ".join(f"{LEVEL_LABELS[level]} {count}" for level, count in values.items())
    return f"Entidades por nivel de complejidad: {summary}"


def _distribution_rows(values: dict[str, int]) -> str:
    """Filas del gráfico; ``values`` tiene al menos un nivel con entidades."""
    bounds = (max(values.values()), sum(values.values()))
    return "".join(
        _distribution_row(index, level, count, bounds)
        for index, (level, count) in enumerate(values.items())
    )


def level_distribution_chart(counts: dict[str, int]) -> str:
    """Barras horizontales con el número de entidades en cada nivel (Baja...Muy alta)."""
    values = _level_counts(counts)
    if not any(values.values()):
        return chart_empty("No hay funciones, métodos ni clases que clasificar.")
    size = (CHART_WIDTH, len(LEVEL_ORDER) * DIST_ROW_HEIGHT)
    return _svg("chart-bars", size, _distribution_label(values), _distribution_rows(values))


# --- Puntos críticos -----------------------------------------------------------------------


def shorten(name: str, limit: int = HOTSPOT_NAME_CHARS) -> str:
    """Recorta un nombre largo por la izquierda: el final (función o método) es lo que importa."""
    return name if len(name) <= limit else "…" + name[-(limit - 1) :]


def _severity_scale(bars: list[HotSpotBar]) -> float:
    """Severidad que ocupa todo el ancho: la mayor, y como mínimo el umbral alto (1.0)."""
    finite = [bar.severity for bar in bars if is_finite_number(bar.severity)]
    return max([1.0, *finite])


def _ratio(severity: float) -> str:
    """Severidad como múltiplo del umbral alto (``1.4× umbral alto``)."""
    if not is_finite_number(severity):
        return "severidad N/D"
    return f"{severity:.1f}× umbral alto"


def _hotspot_row(index: int, bar: HotSpotBar, scale: float) -> str:
    y = index * HOTSPOT_ROW_HEIGHT
    width = fraction(bar.severity, scale) * HOTSPOT_BAR_SPACE
    level_class = (bar.level or "medium").replace("_", "-")
    value = f"{esc(bar.metric)} {esc(format_number(bar.value))}"
    tooltip = f"{esc(bar.name)} · {esc(bar.location)} · {value} ({_ratio(bar.severity)})"
    row = (
        f"<title>{tooltip}</title>"
        f'<text class="chart-label chart-name" x="0" y="{y + 13:g}">{esc(shorten(bar.name))}</text>'
        f'<rect class="bar-track" x="0" y="{y + 20:g}" width="{HOTSPOT_BAR_SPACE}" height="10" rx="3"/>'
        f"{_hbar((0, y + 20), width, 10, f'bar bar-{level_class}')}"
        f'<text class="chart-value" x="{HOTSPOT_BAR_SPACE + 10}" y="{y + 29:g}">{value}</text>'
    )
    if bar.anchor:
        return f'<a class="chart-link" href="#{esc(bar.anchor)}">{row}</a>'
    return f'<g class="chart-row">{row}</g>'


def _threshold_marker(scale: float, rows: int) -> str:
    """Marca discontinua en el umbral alto (severidad 1.0) a la altura de cada barra."""
    x = fraction(1.0, scale) * HOTSPOT_BAR_SPACE
    segments = "".join(f"M{x:.1f} {index * HOTSPOT_ROW_HEIGHT + 17}v16" for index in range(rows))
    return f'<path class="chart-threshold" d="{segments}"/>'


def hot_spots_chart(bars: list[HotSpotBar]) -> str:
    """Barras horizontales con la severidad de los puntos críticos (como mucho 8)."""
    bars = bars[:MAX_HOTSPOT_BARS]
    if not bars:
        return chart_empty("No hay funciones ni métodos con métricas que comparar.")
    scale = _severity_scale(bars)
    rows = "".join(_hotspot_row(index, bar, scale) for index, bar in enumerate(bars))
    label = (
        f"Severidad de los {len(bars)} puntos críticos principales respecto al umbral "
        "alto del perfil (marca discontinua)"
    )
    body = rows + _threshold_marker(scale, len(bars))
    return _svg("chart-bars", (CHART_WIDTH, len(bars) * HOTSPOT_ROW_HEIGHT), label, body)
