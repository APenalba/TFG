"""Secciones de nivel de proyecto del reporte de consola.

Cada función ``*_lines`` devuelve las líneas de una sección; ``ConsoleReporter`` decide cuáles
imprime según la verbosidad.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pypex.core.results import AnalysisError, MetricsResult, ProjectAnalysisResult
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters._console_style import (
    Colors,
    Icons,
    Paint,
    complexity_color,
    metric_label,
    metric_status,
    plural,
    quality_color,
)
from pypex.reporters._labels import metric_abbreviation
from pypex.reporters._quality import (
    extract_overall_score,
    format_score,
    get_quality_level,
    is_finite_number,
    metric_scalar,
    rank_hot_spots,
    select_recommendations,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

QualityReports = tuple[dict | None, dict | None]

# Textos en español para los identificadores internos que se muestran en el reporte
QUALITY_LEVEL_LABELS = {
    "excellent": "Excelente",
    "good": "Bueno",
    "fair": "Aceptable",
    "poor": "Deficiente",
    "critical": "Crítico",
    "unknown": "Sin datos",
}
LEVEL_LABELS = {"low": "Baja", "medium": "Media", "high": "Alta"}
SEVERITY_LABELS = {
    "critical": "Críticos",
    "error": "Errores",
    "warning": "Advertencias",
    "info": "Informativos",
}

# Métricas del resumen y su icono (el nombre visible sale de ``metric_label``)
_OVERVIEW_METRICS = {
    "cyclomatic_complexity": Icons.COMPLEXITY,
    "cognitive_complexity": Icons.COMPLEXITY,
    "lines_of_code": Icons.SIZE,
    "parameter_count": Icons.SIZE,
    "fan_in_out": Icons.COUPLING,
    "lcom4": Icons.COHESION,
}
# Componentes que representan a cada métrica compuesta en el resumen
_OVERVIEW_SCALAR_KEYS: dict[str, tuple[str, ...]] = {
    "lines_of_code": ("total_sloc", "total", "sum", "total_loc"),
    "fan_in_out": (
        "total",
        "sum",
        "avg_coupling",
        "max_fan_out",
        "fan_out",
        "avg_fan_out",
        "avg_calls",
    ),
    "parameter_count": ("avg_parameters", "total", "sum", "max_parameters"),
}
_STATUS_COLORS = {
    "good": Colors.GREEN,
    "warning": Colors.YELLOW,
    "high": Colors.RED,
    "critical": Colors.BRIGHT_RED,
}
_DISTRIBUTION_COLORS = {"low": Colors.GREEN, "medium": Colors.YELLOW, "high": Colors.RED}
# Severidad de un error -> (color, icono)
_SEVERITY_STYLES = {
    "critical": (Colors.BRIGHT_RED, Icons.ERROR),
    "error": (Colors.RED, Icons.ERROR),
    "warning": (Colors.YELLOW, Icons.WARNING),
}


@dataclass(frozen=True)
class RecommendationStyle:
    """Cómo se listan las recomendaciones según el nivel de detalle."""

    title: str
    limit: int
    hint: str = ""  # acompaña al recuento de las omitidas


SUMMARY_RECOMMENDATIONS = RecommendationStyle(
    "💡 Principales recomendaciones:", 3, " (use --verbosity verbose para ver el detalle)"
)
FULL_RECOMMENDATIONS = RecommendationStyle("💡 Recomendaciones:", 5)


def quality_level_label(score: float) -> str:
    """Nivel de calidad visible de un score."""
    return QUALITY_LEVEL_LABELS[get_quality_level(score)]


def quiet_line(results: ProjectAnalysisResult, score: float, paint: Paint) -> str:
    """Línea única del modo silencioso."""
    stats = results.get_summary_stats()
    if not stats["total_files"]:
        status_icon = Icons.INFO  # Proyecto vacío: no hay tasa de éxito que evaluar
    else:
        status_icon = Icons.SUCCESS if stats["success_rate"] >= 90 else Icons.WARNING
    return (
        f"{status_icon} {results.project_name}: "
        f"{stats['successful_files']}/{stats['total_files']} archivos, "
        f"{stats['total_lines_of_code']} LOC, "
        f"Calidad: {paint(f'{format_score(score)}/100', quality_color(score))}"
    )


def header_lines(results: ProjectAnalysisResult, width: int, paint: Paint) -> list[str]:
    """Encabezado del reporte."""
    separator = paint("═" * width, Colors.CYAN)
    title = f"🔍 Reporte de análisis PyPex - {results.project_name}"
    return [
        separator,
        paint(title.center(width), Colors.BRIGHT_CYAN + Colors.BOLD),
        separator,
        "",
    ]


def footer_lines(now: datetime, width: int, paint: Paint) -> list[str]:
    """Pie del reporte."""
    footer_text = f"Generado por PyPex © {now.year} | {now.strftime('%Y-%m-%d %H:%M:%S')}"
    return [
        paint("═" * width, Colors.CYAN),
        paint(footer_text.center(width), Colors.GRAY),
        "",
    ]


def summary_stats_lines(results: ProjectAnalysisResult, paint: Paint) -> list[str]:
    """Estadísticas de resumen."""
    stats = results.get_summary_stats()
    success_text, success_color = _success_rate_display(stats)
    failed_color = Colors.RED if stats["failed_files"] > 0 else Colors.GREEN

    return [
        paint("📊 Resumen:", Colors.BOLD),
        (
            f"   Archivos analizados: {paint(str(stats['total_files']), Colors.CYAN)} "
            f"| Correctos: {paint(str(stats['successful_files']), Colors.GREEN)} "
            f"| Fallidos: {paint(str(stats['failed_files']), failed_color)} "
            f"| Tasa de éxito: {paint(success_text, success_color)}"
        ),
        (
            f"   Total LOC: {paint(f'{stats["total_lines_of_code"]:,}', Colors.CYAN)} "
            f"| Tiempo de análisis: {paint(f'{stats["analysis_time_seconds"]:,.2f}s', Colors.YELLOW)}"
        ),
        "",
    ]


def _success_rate_display(stats: dict[str, Any]) -> tuple[str, str]:
    """(texto, color) de la tasa de éxito; ``N/D`` en gris si no hay archivos."""
    rate = stats["success_rate"]
    if not stats["total_files"] or not is_finite_number(rate):
        return "N/D", Colors.GRAY
    if rate >= 90:
        return f"{rate:.1f}%", Colors.GREEN
    return f"{rate:.1f}%", Colors.YELLOW if rate >= 70 else Colors.RED


def quality_lines(reports: QualityReports, paint: Paint, *, detailed: bool) -> list[str]:
    """Evaluación de calidad, con el desglose por métrica si ``detailed``."""
    quality_report, advanced_report = reports

    # Usar el reporte disponible
    report = quality_report if quality_report is not None else advanced_report
    if not report:
        return []

    score = extract_overall_score(quality_report, advanced_report)
    headline = paint(
        f"{Icons.QUALITY} Puntuación de calidad: {format_score(score)}/100 "
        f"({quality_level_label(score)})",
        Colors.BOLD + quality_color(score),
    )
    breakdown = _breakdown_lines(quality_report, advanced_report) if detailed else []
    return [headline, *breakdown, ""]


def _breakdown_lines(quality_report: dict | None, advanced_report: dict | None) -> list[str]:
    """Desglose por métrica de la evaluación de calidad."""
    lines = [
        *_critical_score_lines(quality_report, advanced_report),
        *_complexity_level_lines(advanced_report),
        *_problematic_entity_lines(quality_report),
    ]
    return ["   Desglose:", *lines] if lines else []


def _critical_score_lines(quality_report: dict | None, advanced_report: dict | None) -> list[str]:
    """Puntuación del análisis avanzado, solo cuando también hay análisis básico."""
    if quality_report is None or advanced_report is None:
        return []
    critical_score = advanced_report.get("overall_score")
    if not is_finite_number(critical_score):
        return []
    return [f"   ├─ Puntuación crítica: {critical_score:.1f}/100"]


def _complexity_level_lines(advanced_report: dict | None) -> list[str]:
    """Entidades en nivel alto y medio por métrica."""
    if advanced_report is None:
        return []
    lines = []
    for metric, values in advanced_report.get("metrics_analysis", {}).items():
        if not isinstance(values, dict):
            continue
        high = values.get("high_complexity_entities", 0)
        medium = values.get("medium_complexity_entities", 0)
        if high or medium:
            lines.append(
                f"   ├─ {metric_label(metric)}: {high} en nivel alto, {medium} en nivel medio"
            )
    return lines


def _problematic_entity_lines(quality_report: dict | None) -> list[str]:
    """Número de entidades problemáticas por métrica."""
    if quality_report is None:
        return []
    problematic = quality_report.get("problematic_entities", {})
    if not isinstance(problematic, dict):
        return []
    lines = []
    for metric, count in problematic.items():
        if isinstance(count, dict):
            count = count.get("count", 0)
        if is_finite_number(count) and count > 0:
            entities = plural(int(count), "entidad problemática", "entidades problemáticas")
            lines.append(f"   ├─ {metric_label(metric)}: {entities}")
    return lines


def overview_lines(
    processor: ResultsProcessor, results: ProjectAnalysisResult, paint: Paint
) -> list[str]:
    """Vista general del proyecto (modo normal)."""
    lines = [paint(f"{Icons.CHART} Vista general del proyecto:", Colors.BOLD)]

    try:
        project_report = processor.create_project_report(results)
        lines.extend(_size_summary_lines(project_report, paint))
        lines.extend(_totals_summary_lines(project_report, len(results.files), paint))
    except Exception as e:
        logger.debug(f"Error en project overview: {e}")

    return [*lines, ""]


def _size_summary_lines(project_report: dict[str, Any], paint: Paint) -> list[str]:
    """Distribución de archivos por tamaño en una línea."""
    sizes = project_report.get("file_size_distribution", {})
    if not sizes:
        return []
    return [
        f"   📏 Tamaño de archivos: {paint(str(sizes.get('small', 0)), Colors.GREEN)} pequeños, "
        f"{paint(str(sizes.get('medium', 0)), Colors.YELLOW)} medianos, "
        f"{paint(str(sizes.get('large', 0)), Colors.RED)} grandes"
    ]


def _totals_summary_lines(
    project_report: dict[str, Any], file_count: int, paint: Paint
) -> list[str]:
    """Complejidad y volumen totales del proyecto."""
    totals = project_report.get("totals", {})
    cc_total = totals.get("cyclomatic_complexity", 0)
    cog_total = totals.get("cognitive_complexity", 0)
    loc_total = totals.get("lines_of_code", 0)

    cc_color = complexity_color(cc_total / max(file_count, 1))
    cog_color = complexity_color(cog_total / max(file_count, 1), "cognitive_complexity")

    return [
        f"   🔄 Complejidad total: CC {paint(f'{cc_total:.0f}', cc_color)}, "
        f"Cognitiva {paint(f'{cog_total:.0f}', cog_color)}",
        f"   📊 Volumen de código: {paint(f'{loc_total:,}', Colors.CYAN)} líneas",
    ]


def statistics_lines(
    processor: ResultsProcessor, results: ProjectAnalysisResult, paint: Paint
) -> list[str]:
    """Estadísticas detalladas del proyecto (modos verbose y debug)."""
    lines = [paint(f"{Icons.STATS} Estadísticas del proyecto:", Colors.BOLD)]

    try:
        project_report = processor.create_project_report(results)
        lines.extend(_size_distribution_lines(project_report, paint))
        lines.extend(_complexity_distribution_lines(project_report, paint))

        lines.append("   📊 Métricas clave:")
        for metric_name, value in project_report.get("totals", {}).items():
            lines.append(f"      {metric_label(metric_name)}: {paint(f'{value:,}', Colors.CYAN)}")

    except Exception as e:
        logger.debug(f"Error en project statistics: {e}")

    return [*lines, ""]


def _size_distribution_lines(project_report: dict[str, Any], paint: Paint) -> list[str]:
    sizes = project_report.get("file_size_distribution", {})
    if not sizes:
        return []
    return [
        "   📏 Distribución por tamaño de archivo:",
        f"      Pequeños (<100 LOC): {paint(str(sizes.get('small', 0)), Colors.GREEN)}",
        f"      Medianos (100-500 LOC): {paint(str(sizes.get('medium', 0)), Colors.YELLOW)}",
        f"      Grandes (>500 LOC): {paint(str(sizes.get('large', 0)), Colors.RED)}",
    ]


def _complexity_distribution_lines(project_report: dict[str, Any], paint: Paint) -> list[str]:
    distribution = project_report.get("complexity_distribution", {})
    if not distribution:
        return []
    lines = ["   🔄 Distribución de complejidad:"]
    for level, count in distribution.items():
        color = _DISTRIBUTION_COLORS.get(level, Colors.GRAY)
        lines.append(f"      {LEVEL_LABELS.get(level, level)}: {paint(str(count), color)}")
    return lines


def metrics_overview_lines(results: ProjectAnalysisResult, paint: Paint) -> list[str]:
    """Resumen de las métricas principales."""
    if not results.project_metrics:
        return []

    lines = [paint("📈 Resumen de métricas:", Colors.BOLD)]
    metrics = results.project_metrics.metrics
    for metric_name, icon in _OVERVIEW_METRICS.items():
        if metric_name in metrics:
            display_value, status = _overview_value(metric_name, metrics[metric_name])
            color = _STATUS_COLORS.get(status, Colors.CYAN)
            lines.append(f"   {icon} {metric_label(metric_name)}: {paint(display_value, color)}")

    return [*lines, ""]


def _overview_value(metric_name: str, value: Any) -> tuple[str, str]:
    """(texto, estado) de una métrica escalar o compuesta."""
    keys = _OVERVIEW_SCALAR_KEYS.get(metric_name, ("total", "sum"))
    scalar = metric_scalar(value, keys)
    if scalar is None:
        if isinstance(value, dict):
            return "Compuesto", "unknown"
        return ("N/D" if isinstance(value, float) else str(value)), "unknown"
    return f"{float(scalar):.1f}", metric_status(metric_name, float(scalar))


def project_metrics_lines(project_metrics: MetricsResult, paint: Paint) -> list[str]:
    """Todas las métricas de proyecto, componente a componente."""
    lines = [paint("🔬 Métricas del proyecto (detalle):", Colors.BOLD)]

    for metric_name, value in project_metrics.metrics.items():
        if isinstance(value, dict):
            lines.append(f"   {metric_name}:")
            lines.extend(
                f"     • {component}: {paint(_format_value(item), Colors.CYAN)}"
                for component, item in value.items()
            )
        else:
            lines.append(f"   {metric_name}: {paint(_format_value(value), Colors.CYAN)}")

    return [*lines, ""]


def _format_value(value: Any) -> str:
    """Formatea un valor numérico o no numérico de forma segura."""
    if is_finite_number(value):
        return f"{value:.2f}"
    return "N/D" if isinstance(value, float) else str(value)


def hot_spot_lines(
    processor: ResultsProcessor, results: ProjectAnalysisResult, limit: int, paint: Paint
) -> list[str]:
    """Puntos críticos del código, una línea por entidad."""
    lines: list[str] = []
    try:
        hot_spots = rank_hot_spots(processor, results, limit)
        if hot_spots:
            title = f"{Icons.HOT_SPOT} Puntos críticos (Top {len(hot_spots)}):"
            lines.append(paint(title, Colors.BOLD))
            for position, spot in enumerate(hot_spots, 1):
                lines.append(_hot_spot_line(position, spot, paint))
            lines.append("")
    except Exception as e:
        logger.warning(f"Error al generar hot spots: {e}")
    return lines


def _hot_spot_line(position: int, spot: dict[str, Any], paint: Paint) -> str:
    values = ", ".join(
        f"{metric_abbreviation(metric_name)}: "
        + paint(f"{value:.0f}", complexity_color(value, metric_name))
        for metric_name, value in spot["metrics"].items()
    )
    file_display = Path(spot["file_path"]).name if spot["file_path"] else "desconocido"
    line_info = f":{spot['line_start']}" if spot.get("line_start") else ""
    location = paint(f"📍 {file_display}{line_info}", Colors.GRAY)
    return f"   {position}. {spot['entity_name']}() - {values} {location}"


def error_lines(
    results: ProjectAnalysisResult, paint: Paint, *, detailed: bool = False
) -> list[str]:
    """Errores agrupados por severidad."""
    all_errors = results.get_all_errors()
    if not all_errors:
        return []

    by_severity: dict[str, list[AnalysisError]] = {}
    for error in all_errors:
        by_severity.setdefault(error.severity.value, []).append(error)

    lines = [paint(f"⚠️ Análisis de errores ({len(all_errors)} en total):", Colors.BOLD)]
    for severity, errors in by_severity.items():
        color, icon = _SEVERITY_STYLES.get(severity, (Colors.GRAY, Icons.INFO))
        label = SEVERITY_LABELS.get(severity, severity)
        lines.append(f"   {icon} {paint(f'{label}: {len(errors)}', color)}")
        if detailed:
            lines.extend(_error_detail_lines(errors))

    return [*lines, ""]


def _error_detail_lines(errors: list[AnalysisError]) -> list[str]:
    """Primeros errores de un grupo."""
    lines = []
    for error in errors[:3]:
        file_info = f" en {Path(error.file_path).name}" if error.file_path else ""
        lines.append(f"      • {error.message}{file_info}")

    if len(errors) > 3:
        lines.append(f"      ... y {len(errors) - 3} más")
    return lines


def recommendation_lines(
    reports: QualityReports, style: RecommendationStyle, paint: Paint
) -> list[str]:
    """Primeras recomendaciones del reporte que da la puntuación (igual que JSON y HTML)."""
    recommendations = select_recommendations(*reports)

    if not recommendations:
        praise = f"{Icons.SUCCESS} ¡Excelente! No hay recomendaciones."
        return [paint(praise, Colors.GREEN + Colors.BOLD), ""]

    lines = [paint(style.title, Colors.BOLD)]
    lines.extend(
        f"   {position}. {recommendation}"
        for position, recommendation in enumerate(recommendations[: style.limit], 1)
    )
    if len(recommendations) > style.limit:
        lines.append(f"   ... y {len(recommendations) - style.limit} más{style.hint}")

    return [*lines, ""]


def performance_lines(
    processor: ResultsProcessor,
    results: ProjectAnalysisResult,
    paint: Paint,
    *,
    detailed: bool = False,
) -> list[str]:
    """Información de rendimiento."""
    lines: list[str] = []
    try:
        report = processor.create_performance_report(results)

        lines.append(paint(f"{Icons.ROCKET} Rendimiento:", Colors.BOLD))

        perf = report.get("analysis_performance", {})
        total_time_ms = perf.get("total_analysis_time_ms", results.analysis_time_ms)
        total_files = perf.get("total_files_processed", results.total_files)
        analysis_time = total_time_ms / 1000
        files_per_second = total_files / analysis_time if analysis_time > 0 else 0.0

        time_text = paint(f"{analysis_time:.2f}s", Colors.CYAN)
        lines.append(f"   {Icons.CLOCK} Tiempo de análisis: {time_text}")
        speed_text = paint(f"{files_per_second:.1f} archivos/s", Colors.CYAN)
        lines.append(f"   {Icons.TREND_UP} Velocidad: {speed_text}")

        if detailed:
            lines.extend(_performance_detail_lines(report, results, paint))

        lines.append("")

    except Exception as e:
        logger.warning(f"Error al generar información de rendimiento: {e}")
    return lines


def _performance_detail_lines(
    report: dict[str, Any], results: ProjectAnalysisResult, paint: Paint
) -> list[str]:
    perf = report.get("analysis_performance", {})
    file_stats = report.get("file_statistics", {})
    total_files = perf.get("total_files_processed", results.total_files)
    total_time_ms = perf.get("total_analysis_time_ms", results.analysis_time_ms)
    avg_file_time = perf.get(
        "average_time_per_file_ms", total_time_ms / total_files if total_files > 0 else 0.0
    )
    analysis_time = total_time_ms / 1000
    total_lines = perf.get("total_lines_processed", results.total_lines_of_code)
    throughput = total_lines / analysis_time if analysis_time > 0 else 0.0

    return [
        f"   ⚡ Tiempo medio por archivo: {paint(f'{avg_file_time:.1f}ms', Colors.CYAN)}",
        f"   📈 Procesamiento: {paint(f'{throughput:.1f} LOC/s', Colors.CYAN)}",
        f"   📄 Archivo más grande: {file_stats.get('largest_file_lines', 0)} líneas",
        f"   📏 Tamaño medio de archivo: {file_stats.get('average_file_size_lines', 0):.1f} líneas",
    ]


def configuration_lines(results: ProjectAnalysisResult, paint: Paint) -> list[str]:
    """Información de configuración (solo en modo debug)."""
    lines = [
        paint("⚙️ Configuración:", Colors.BOLD),
        f"   Raíz del proyecto: {paint(str(results.root_path), Colors.GRAY)}",
        f"   Fecha del análisis: {paint(results.analysis_timestamp, Colors.GRAY)}",
    ]

    # Información de thresholds si está disponible
    try:
        from pypex.metrics.thresholds import get_threshold_config

        profile = getattr(get_threshold_config(), "_active_profile", "desconocido")
        lines.append(f"   Perfil de umbrales: {paint(profile, Colors.GRAY)}")
    except Exception:
        pass

    return [*lines, ""]
