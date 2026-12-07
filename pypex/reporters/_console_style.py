"""Colores, iconos y criterios de coloreado del reporte de consola."""

import os
from collections.abc import Callable
from typing import TextIO

from pypex.reporters._labels import metric_display_name
from pypex.reporters._quality import get_quality_level, is_finite_number, threshold_band

# Función que aplica un color ANSI a un texto (``ConsoleReporter.colorize``)
Paint = Callable[[str, str], str]


class Colors:
    """Constantes para códigos de color ANSI."""

    # Colores básicos
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"
    GRAY = "\033[90m"

    # Colores brillantes
    BRIGHT_RED = "\033[91;1m"
    BRIGHT_GREEN = "\033[92;1m"
    BRIGHT_YELLOW = "\033[93;1m"
    BRIGHT_BLUE = "\033[94;1m"
    BRIGHT_MAGENTA = "\033[95;1m"
    BRIGHT_CYAN = "\033[96;1m"

    # Formato
    BOLD = "\033[1m"
    DIM = "\033[2m"
    UNDERLINE = "\033[4m"
    RESET = "\033[0m"

    # Fondo
    BG_RED = "\033[101m"
    BG_GREEN = "\033[102m"
    BG_YELLOW = "\033[103m"
    BG_BLUE = "\033[104m"


class Icons:
    """Iconos Unicode para diferentes elementos."""

    # Estados
    SUCCESS = "✅"
    WARNING = "⚠️"
    ERROR = "❌"
    INFO = "ℹ️"

    # Métricas
    COMPLEXITY = "🔄"
    SIZE = "📏"
    COUPLING = "🔗"
    COHESION = "🎯"
    QUALITY = "💎"

    # Elementos
    FILE = "📄"
    FOLDER = "📁"
    FUNCTION = "⚡"
    CLASS = "🏗️"
    METHOD = "🔧"

    # Análisis
    HOT_SPOT = "🔥"
    TREND_UP = "📈"
    TREND_DOWN = "📉"
    CLOCK = "⏱️"
    ROCKET = "🚀"
    TARGET = "🎯"
    CHART = "📊"
    STATS = "📈"


_QUALITY_COLORS = {
    "excellent": Colors.BRIGHT_GREEN,
    "good": Colors.GREEN,
    "fair": Colors.YELLOW,
    "poor": Colors.RED,
    "critical": Colors.BRIGHT_RED,
    "unknown": Colors.GRAY,
}
# Color y estado de cada banda de ``threshold_band``
_BAND_COLORS = (Colors.GREEN, Colors.YELLOW, Colors.RED, Colors.BRIGHT_RED)
_BAND_STATUSES = ("good", "warning", "high", "critical")
# Umbrales usados cuando la configuración no está disponible
_FALLBACK_THRESHOLDS = {"low": 5, "medium": 10, "high": 20}
# Valores por defecto de los umbrales que falten al evaluar el estado de una métrica
_STATUS_DEFAULTS = {"low": 0, "medium": 10, "high": 20}


def metric_label(metric_name: str) -> str:
    """Nombre visible de una métrica (el mismo en consola, JSON y HTML)."""
    return metric_display_name(metric_name)


def plural(count: int, singular: str, plural_form: str) -> str:
    """``count`` seguido de la forma singular o plural."""
    return f"{count} {singular if count == 1 else plural_form}"


def should_use_colors(output: TextIO) -> bool:
    """Detecta si la salida admite colores (``NO_COLOR`` tiene precedencia)."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    # Sin colores si se redirige la salida
    return output.isatty() and _terminal_supports_color()


def _terminal_supports_color() -> bool:
    term = os.environ.get("TERM", "")
    if "color" in term or term in ["xterm", "xterm-256color", "screen"]:
        return True
    # Windows Terminal y VS Code
    return bool(os.environ.get("WT_SESSION") or os.environ.get("VSCODE_INJECTION"))


def quality_color(score: float) -> str:
    """Color de un score de calidad."""
    return _QUALITY_COLORS[get_quality_level(score)]


def complexity_color(complexity: float, metric_name: str = "cyclomatic_complexity") -> str:
    """Color de un valor según los umbrales activos de la métrica (gris si no es finito)."""
    if not is_finite_number(complexity):
        return Colors.GRAY
    try:
        from pypex.metrics.thresholds import get_threshold_config

        thresholds = get_threshold_config().get_thresholds(metric_name)
        return _BAND_COLORS[threshold_band(complexity, thresholds)]
    except Exception:
        return _BAND_COLORS[threshold_band(complexity, _FALLBACK_THRESHOLDS)]


def metric_status(metric_name: str, value: float) -> str:
    """Estado (``good``...``critical`` o ``unknown``) de una métrica según sus umbrales.

    NaN, infinitos y booleanos dan ``unknown``: nunca se clasifican como ``critical``.
    """
    if not is_finite_number(value):
        return "unknown"
    try:
        from pypex.metrics.thresholds import get_threshold_config

        thresholds = get_threshold_config().get_thresholds(metric_name)
        return _BAND_STATUSES[threshold_band(value, {**_STATUS_DEFAULTS, **thresholds})]
    except Exception:
        # Fallback basado en valores típicos
        if metric_name not in ("cyclomatic_complexity", "cognitive_complexity"):
            return "unknown"
        return _BAND_STATUSES[threshold_band(value, _FALLBACK_THRESHOLDS)]
