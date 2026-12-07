"""Console Reporter para PyPex - Genera reportes formateados para la consola.

Este módulo proporciona un reporter optimizado para mostrar resultados del análisis
de PyPex en la consola con colores, formateo atractivo y diferentes niveles de detalle.
"""

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.metrics.thresholds import ThresholdConfig
from pypex.reporters._quality import (
    HOT_SPOT_METRICS,
    collect_unique_recommendations,
    extract_overall_score,
    get_quality_level,
    rank_hot_spots,
    resolve_quality_reports,
)
from pypex.services.config_service import get_config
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
}
METRIC_LABELS = {
    "advanced_coupling": "Acoplamiento avanzado",
    "cognitive_complexity": "Complejidad cognitiva",
    "comprehension_complexity": "Complejidad de comprehensions",
    "cyclomatic_complexity": "Complejidad ciclomática",
    "design_complexity": "Complejidad de diseño",
    "essential_complexity": "Complejidad esencial",
    "exception_handling_complexity": "Complejidad de manejo de excepciones",
    "fan_in_out": "Fan-in / Fan-out",
    "generator_complexity": "Complejidad de generadores",
    "halstead": "Halstead",
    "lcom4": "Cohesión (LCOM4)",
    "lines_of_code": "Líneas de código",
    "logical_complexity": "Complejidad lógica",
    "nested_comprehension_depth": "Anidamiento de comprehensions",
    "nesting_depth": "Profundidad de anidamiento",
    "parameter_count": "Número de parámetros",
}
LEVEL_LABELS = {"low": "Baja", "medium": "Media", "high": "Alta"}
SEVERITY_LABELS = {
    "critical": "Críticos",
    "error": "Errores",
    "warning": "Advertencias",
    "info": "Informativos",
}


def _metric_label(metric_name: str) -> str:
    return METRIC_LABELS.get(metric_name, metric_name)


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _critical_score_lines(quality_report: dict | None, advanced_report: dict | None) -> list[str]:
    """Puntuación del análisis avanzado, solo cuando también hay análisis básico."""
    if quality_report is None or advanced_report is None:
        return []
    critical_score = advanced_report.get("overall_score")
    if critical_score is None:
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
                f"   ├─ {_metric_label(metric)}: {high} en nivel alto, {medium} en nivel medio"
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
        if isinstance(count, (int, float)) and count > 0:
            entities = _plural(int(count), "entidad problemática", "entidades problemáticas")
            lines.append(f"   ├─ {_metric_label(metric)}: {entities}")
    return lines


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


class ConsoleReporter:
    """Reporter para generar reportes de análisis en consola con formato avanzado.

    Esta clase genera reportes formateados para la consola con soporte para colores,
    iconos Unicode, múltiples niveles de verbosidad y presentación estructurada.

    Attributes:
        output: Stream de salida (default: sys.stdout)
        width: Ancho de la consola en caracteres
        use_colors: Si usar colores en la salida
        processor: Procesador de resultados para análisis
        config: Configuración del sistema

    Responsibilities:
        - Formateo de output para consola
        - Colorización y iconos
        - Múltiples niveles de verbosidad (quiet, normal, verbose, debug)
        - Análisis de archivos problemáticos
        - Generación de resúmenes de calidad
        - Estadísticas de rendimiento

    Note:
        Esta clase tiene múltiples responsabilidades que podrían beneficiarse
        de refactoring futuro:
        - ConsoleFormatter: Para formateo y colores
        - ReportGenerator: Para lógica de generación
        - QualityAnalyzer: Para análisis de calidad
        - PerformanceReporter: Para estadísticas de rendimiento
    """

    def __init__(
        self,
        output_stream: TextIO | None = None,
        use_colors: bool | None = None,
        width: int = 80,
    ):
        """
        Inicializa el reporter de consola.

        Args:
            output_stream: Stream de salida (default: sys.stdout)
            use_colors: Si usar colores (auto-detecta si None)
            width: Ancho de la consola en caracteres
        """
        self.output = output_stream or sys.stdout
        self.width = width
        self.processor = ResultsProcessor()
        self.config = get_config()

        # Auto-detectar soporte de colores
        if use_colors is None:
            self.use_colors = self._should_use_colors()
        else:
            self.use_colors = use_colors

    def _should_use_colors(self) -> bool:
        """Detecta si la terminal soporta colores."""
        # Estándares NO_COLOR / FORCE_COLOR (NO_COLOR tiene precedencia)
        if os.environ.get("NO_COLOR"):
            return False
        if os.environ.get("FORCE_COLOR"):
            return True

        # Desactivar colores si se redirige la salida
        if not self.output.isatty():
            return False

        # Verificar variables de entorno
        term = os.environ.get("TERM", "")
        if "color" in term or term in ["xterm", "xterm-256color", "screen"]:
            return True

        # Windows Terminal y VS Code
        if os.environ.get("WT_SESSION") or os.environ.get("VSCODE_INJECTION"):
            return True

        return False

    def colorize(self, text: str, color: str) -> str:
        """Aplica color al texto si está habilitado."""
        if not self.use_colors:
            return text
        return f"{color}{text}{Colors.RESET}"

    def generate_report(
        self,
        analysis_results: ProjectAnalysisResult,
        verbosity: str = "normal",
        show_files: bool = True,
        show_entities: bool = False,
        show_metrics: bool = False,
    ) -> None:
        """
        Genera el reporte completo en consola.

        Args:
            analysis_results: Resultados del análisis del proyecto
            verbosity: Nivel de detalle ("quiet", "normal", "verbose", "debug")
            show_files: Si mostrar información de archivos
            show_entities: Si mostrar entidades individuales
            show_metrics: Si mostrar métricas detalladas
        """
        try:
            reports = self._resolve_quality_report(analysis_results)
            if verbosity == "quiet":
                self._generate_quiet_report(analysis_results, reports)
            elif verbosity == "verbose":
                self._generate_verbose_report(analysis_results, show_files, show_entities, reports)
            elif verbosity == "debug":
                self._generate_debug_report(
                    analysis_results, show_files, show_entities, show_metrics, reports
                )
            else:  # normal
                self._generate_normal_report(analysis_results, show_files, reports)

        except Exception as e:
            self.print_error(f"No se pudo generar el reporte de consola: {e}")
            raise

    def _generate_quiet_report(
        self, results: ProjectAnalysisResult, reports: QualityReports | None = None
    ) -> None:
        """Genera un reporte mínimo (solo estadísticas esenciales)."""
        stats = results.get_summary_stats()

        # Score de calidad si está disponible
        score = self._get_overall_quality_score(results, reports)

        # Línea única con información esencial
        status_icon = Icons.SUCCESS if stats["success_rate"] >= 90 else Icons.WARNING
        quality_color = self._get_quality_color(score)

        self.print(
            f"{status_icon} {results.project_name}: "
            f"{stats['successful_files']}/{stats['total_files']} archivos, "
            f"{stats['total_lines_of_code']} LOC, "
            f"Calidad: {self.colorize(f'{score:.1f}/100', quality_color)}"
        )

    def _resolve_quality_report(self, results: ProjectAnalysisResult):
        return resolve_quality_reports(self.processor, results)

    def _get_overall_quality_score(
        self,
        results: ProjectAnalysisResult,
        reports: tuple[dict | None, dict | None] | None = None,
    ) -> float:
        quality_report, advanced_report = reports or self._resolve_quality_report(results)
        return extract_overall_score(quality_report, advanced_report)

    def _generate_normal_report(
        self,
        results: ProjectAnalysisResult,
        show_files: bool,
        reports: QualityReports | None = None,
    ) -> None:
        """Genera un reporte normal con información balanceada."""
        self._print_header(results)
        self._print_summary_stats(results)
        self._print_quality_assessment(results, reports=reports)
        self._print_project_overview(results)
        self._print_hot_spots(results, limit=5)

        if show_files:
            self._print_files_summary_enhanced(results)

        self._print_recommendations_summary(results, reports)
        self._print_performance_info(results)
        self._print_footer(results)

    def _generate_verbose_report(
        self,
        results: ProjectAnalysisResult,
        show_files: bool,
        show_entities: bool,
        reports: QualityReports | None = None,
    ) -> None:
        """Genera un reporte detallado."""
        self._print_header(results)
        self._print_summary_stats(results)
        self._print_quality_assessment(results, detailed=True, reports=reports)
        self._print_project_statistics(results)
        self._print_metrics_overview(results)
        self._print_hot_spots(results, limit=10)
        self._print_error_analysis(results)

        if show_files:
            self._print_files_detailed_enhanced(results, show_entities)

        self._print_recommendations(results, reports)
        self._print_performance_info(results)
        self._print_footer(results)

    def _generate_debug_report(
        self,
        results: ProjectAnalysisResult,
        show_files: bool,
        show_entities: bool,
        show_metrics: bool,
        reports: QualityReports | None = None,
    ) -> None:
        """Genera un reporte completo con toda la información."""
        self._print_header(results)
        self._print_summary_stats(results)
        self._print_quality_assessment(results, detailed=True, reports=reports)
        self._print_project_statistics(results)
        self._print_metrics_overview(results)

        if show_metrics and results.project_metrics:
            self._print_project_metrics_detailed(results.project_metrics)

        self._print_hot_spots(results, limit=15)
        self._print_error_analysis(results, detailed=True)

        if show_files:
            self._print_files_detailed_enhanced(results, show_entities, debug=True)

        self._print_recommendations(results, reports)
        self._print_performance_info(results, detailed=True)
        self._print_configuration_info(results)
        self._print_footer(results)

    def _print_header(self, results: ProjectAnalysisResult) -> None:
        """Imprime el encabezado del reporte."""
        separator = "═" * self.width
        title = f"🔍 Reporte de análisis PyPex - {results.project_name}"

        self.print(self.colorize(separator, Colors.CYAN))
        self.print(self.colorize(title.center(self.width), Colors.BRIGHT_CYAN + Colors.BOLD))
        self.print(self.colorize(separator, Colors.CYAN))
        self.print()

    def _print_summary_stats(self, results: ProjectAnalysisResult) -> None:
        """Imprime estadísticas de resumen."""
        stats = results.get_summary_stats()

        self.print(self.colorize("📊 Resumen:", Colors.BOLD))

        # Primera fila de estadísticas
        success_color = (
            Colors.GREEN
            if stats["success_rate"] >= 90
            else Colors.YELLOW
            if stats["success_rate"] >= 70
            else Colors.RED
        )

        self.print(
            f"   Archivos analizados: {self.colorize(str(stats['total_files']), Colors.CYAN)} "
            f"| Correctos: {self.colorize(str(stats['successful_files']), Colors.GREEN)} "
            f"| Fallidos: {self.colorize(str(stats['failed_files']), Colors.RED if stats['failed_files'] > 0 else Colors.GREEN)} "
            f"| Tasa de éxito: {self.colorize(f'{stats["success_rate"]:.1f}%', success_color)}"
        )

        # Segunda fila
        self.print(
            f"   Total LOC: {self.colorize(f'{stats["total_lines_of_code"]:,}', Colors.CYAN)} "
            f"| Tiempo de análisis: {self.colorize(f'{stats["analysis_time_seconds"]:,.2f}s', Colors.YELLOW)}"
        )

        self.print()

    def _print_quality_assessment(
        self,
        results: ProjectAnalysisResult,
        detailed: bool = False,
        reports: QualityReports | None = None,
    ) -> None:
        """Imprime evaluación de calidad."""
        quality_report, advanced_quality_report = reports or self._resolve_quality_report(results)

        # Usar el reporte disponible
        report = quality_report if quality_report is not None else advanced_quality_report
        if not report:
            return

        score = extract_overall_score(quality_report, advanced_quality_report)
        quality_level = self._get_quality_level(score)
        quality_color = self._get_quality_color(score)

        self.print(
            self.colorize(
                f"{Icons.QUALITY} Puntuación de calidad: {score:.1f}/100 ({quality_level})",
                Colors.BOLD + quality_color,
            )
        )

        if detailed:
            self._print_quality_breakdown(quality_report, advanced_quality_report)

        self.print()

    def _print_quality_breakdown(
        self, quality_report: dict | None, advanced_report: dict | None
    ) -> None:
        """Imprime el desglose por métrica de la evaluación de calidad."""
        lines = [
            *_critical_score_lines(quality_report, advanced_report),
            *_complexity_level_lines(advanced_report),
            *_problematic_entity_lines(quality_report),
        ]
        if not lines:
            return
        self.print("   Desglose:")
        for line in lines:
            self.print(line)

    def _print_project_overview(self, results: ProjectAnalysisResult) -> None:
        """Imprime una vista general del proyecto (para modo normal)."""
        self.print(self.colorize(f"{Icons.CHART} Vista general del proyecto:", Colors.BOLD))

        # Estadísticas básicas de distribución
        try:
            project_report = self.processor.create_project_report(results)

            # Distribución de archivos por tamaño
            size_distribution = project_report.get("file_size_distribution", {})
            if size_distribution:
                small = size_distribution.get("small", 0)
                medium = size_distribution.get("medium", 0)
                large = size_distribution.get("large", 0)
                self.print(
                    f"   📏 Tamaño de archivos: {self.colorize(str(small), Colors.GREEN)} pequeños, "
                    f"{self.colorize(str(medium), Colors.YELLOW)} medianos, "
                    f"{self.colorize(str(large), Colors.RED)} grandes"
                )

            # Totales del proyecto
            totals = project_report.get("totals", {})
            cc_total = totals.get("cyclomatic_complexity", 0)
            cog_total = totals.get("cognitive_complexity", 0)
            loc_total = totals.get("lines_of_code", 0)

            cc_color = self._get_complexity_color(cc_total / max(len(results.files), 1))
            cog_color = self._get_complexity_color(
                cog_total / max(len(results.files), 1), metric_name="cognitive_complexity"
            )

            self.print(
                f"   🔄 Complejidad total: CC {self.colorize(f'{cc_total:.0f}', cc_color)}, "
                f"Cognitiva {self.colorize(f'{cog_total:.0f}', cog_color)}"
            )
            self.print(
                f"   📊 Volumen de código: {self.colorize(f'{loc_total:,}', Colors.CYAN)} líneas"
            )

        except Exception as e:
            logger.debug(f"Error en project overview: {e}")

        self.print()

    def _print_project_statistics(self, results: ProjectAnalysisResult) -> None:
        """Imprime estadísticas detalladas del proyecto (para modo verbose)."""
        self.print(self.colorize(f"{Icons.STATS} Estadísticas del proyecto:", Colors.BOLD))

        try:
            project_report = self.processor.create_project_report(results)

            # Distribución de archivos
            size_dist = project_report.get("file_size_distribution", {})
            if size_dist:
                self.print("   📏 Distribución por tamaño de archivo:")
                self.print(
                    f"      Pequeños (<100 LOC): {self.colorize(str(size_dist.get('small', 0)), Colors.GREEN)}"
                )
                self.print(
                    f"      Medianos (100-500 LOC): {self.colorize(str(size_dist.get('medium', 0)), Colors.YELLOW)}"
                )
                self.print(
                    f"      Grandes (>500 LOC): {self.colorize(str(size_dist.get('large', 0)), Colors.RED)}"
                )

            # Distribución de complejidad
            complexity_dist = project_report.get("complexity_distribution", {})
            if complexity_dist:
                self.print("   🔄 Distribución de complejidad:")
                for level, count in complexity_dist.items():
                    color = {
                        "low": Colors.GREEN,
                        "medium": Colors.YELLOW,
                        "high": Colors.RED,
                    }.get(level, Colors.GRAY)
                    self.print(
                        f"      {LEVEL_LABELS.get(level, level)}: {self.colorize(str(count), color)}"
                    )

            # Totales del proyecto
            self.print("   📊 Métricas clave:")
            for metric_name, value in project_report.get("totals", {}).items():
                self.print(
                    f"      {_metric_label(metric_name)}: "
                    f"{self.colorize(f'{value:,}', Colors.CYAN)}"
                )

        except Exception as e:
            logger.debug(f"Error en project statistics: {e}")

        self.print()

    _METRIC_SCALAR_KEYS: dict[str, tuple[str, ...]] = {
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
    _DEFAULT_SCALAR_KEYS: tuple[str, ...] = ("total", "sum")

    @classmethod
    def _extract_scalar_from_metric(
        cls,
        metric_name: str,
        value: Any,
        *,
        keys_override: tuple[str, ...] | None = None,
    ) -> float | None:
        """Extrae un escalar representativo cuando una métrica es escalar o dict."""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if isinstance(value, dict):
            candidate_keys = keys_override or cls._METRIC_SCALAR_KEYS.get(
                metric_name, cls._DEFAULT_SCALAR_KEYS
            )
            for key in candidate_keys:
                comp = value.get(key)
                if isinstance(comp, (int, float)) and not isinstance(comp, bool):
                    return float(comp)
        return None

    def _print_metrics_overview(self, results: ProjectAnalysisResult) -> None:
        """Imprime resumen de métricas principales."""
        if not results.project_metrics:
            return

        self.print(self.colorize("📈 Resumen de métricas:", Colors.BOLD))

        # Métricas principales para mostrar
        key_metrics = {
            "cyclomatic_complexity": (Icons.COMPLEXITY, "Complejidad ciclomática"),
            "cognitive_complexity": (Icons.COMPLEXITY, "Complejidad cognitiva"),
            "lines_of_code": (Icons.SIZE, "Líneas de código"),
            "parameter_count": (Icons.SIZE, "Parámetros"),
            "fan_in_out": (Icons.COUPLING, "Acoplamiento"),
            "lcom4": (Icons.COHESION, "Cohesión"),
        }

        for metric_name, (icon, display_name) in key_metrics.items():
            if metric_name in results.project_metrics.metrics:
                value = results.project_metrics.metrics[metric_name]
                scalar = self._extract_scalar_from_metric(metric_name, value)

                if scalar is not None:
                    display_value = f"{scalar:.1f}"
                    status = self._get_metric_status(metric_name, scalar)
                elif isinstance(value, dict):
                    display_value = "Compuesto"
                    status = "unknown"
                else:
                    display_value = str(value)
                    status = "unknown"

                status_color = {
                    "good": Colors.GREEN,
                    "warning": Colors.YELLOW,
                    "high": Colors.RED,
                    "critical": Colors.BRIGHT_RED,
                }.get(status, Colors.CYAN)
                self.print(
                    f"   {icon} {display_name}: {self.colorize(display_value, status_color)}"
                )

        self.print()

    def _print_hot_spots(self, results: ProjectAnalysisResult, limit: int = 5) -> None:
        """Imprime los hot spots del código (una línea por entidad)."""
        try:
            hot_spots = rank_hot_spots(self.processor, results, limit)
            if not hot_spots:
                return

            self.print(
                self.colorize(
                    f"{Icons.HOT_SPOT} Puntos críticos (Top {len(hot_spots)}):",
                    Colors.BOLD,
                )
            )

            for i, spot in enumerate(hot_spots, 1):
                values = ", ".join(
                    f"{HOT_SPOT_METRICS.get(metric_name, metric_name)}: "
                    + self.colorize(
                        f"{value:.0f}", self._get_complexity_color(value, metric_name=metric_name)
                    )
                    for metric_name, value in spot["metrics"].items()
                )
                file_display = Path(spot["file_path"]).name if spot["file_path"] else "desconocido"
                line_info = f":{spot['line_start']}" if spot.get("line_start") else ""
                location_info = f"📍 {file_display}{line_info}"

                self.print(
                    f"   {i}. {spot['entity_name']}() - {values} "
                    f"{self.colorize(location_info, Colors.GRAY)}"
                )

            self.print()

        except Exception as e:
            logger.warning(f"Error al generar hot spots: {e}")

    @staticmethod
    def _display_path(file_result: FileAnalysisResult, root_path: Path | None) -> str:
        """Ruta relativa a la raíz del proyecto (fallback: ruta o nombre de módulo)."""
        path = Path(file_result.file_path)
        if root_path is not None:
            try:
                return path.relative_to(root_path).as_posix()
            except ValueError:
                pass
        return path.as_posix() if str(path) not in ("", ".") else file_result.module_name

    def _print_files_summary_enhanced(self, results: ProjectAnalysisResult) -> None:
        """Imprime resumen de archivos mejorado con indicadores de problema."""
        if not results.files:
            return

        self.print(self.colorize("📁 Resumen de archivos:", Colors.BOLD))
        root = results.root_path

        # Categorizar archivos por estado
        successful_files = [f for f in results.files.values() if f.was_successful]
        failed_files = [f for f in results.files.values() if not f.was_successful]

        # Clasificar archivos exitosos por complejidad
        files_with_issues = []
        good_files = []

        for file_result in successful_files:
            issues = self._analyze_file_issues(file_result)
            if issues:
                files_with_issues.append((file_result, issues))
            else:
                good_files.append(file_result)

        # Mostrar archivos problemáticos primero
        self._print_problem_files(files_with_issues, root)
        self._print_clean_files(good_files, root)
        self._print_failed_files(failed_files, root)
        self.print()

    def _print_problem_files(
        self,
        files_with_issues: list[tuple[FileAnalysisResult, list[str]]],
        root: Path | None,
    ) -> None:
        """Lista los primeros archivos con problemas."""
        if not files_with_issues:
            return
        self.print(f"   ⚠️ Archivos con problemas ({len(files_with_issues)}):")
        for file_result, issues in files_with_issues[:3]:  # Mostrar solo los primeros 3
            issue_text = ", ".join(issues)
            self.print(
                f"     • {self.colorize(self._display_path(file_result, root), Colors.YELLOW)} - {issue_text}"
            )

        if len(files_with_issues) > 3:
            self.print(f"     ... y {len(files_with_issues) - 3} más con problemas")

    def _print_clean_files(self, good_files: list[FileAnalysisResult], root: Path | None) -> None:
        """Lista los primeros archivos sin problemas."""
        if not good_files:
            return
        self.print(f"   ✅ Archivos sin problemas ({len(good_files)}):")
        for file_result in good_files[:3]:  # Mostrar solo los primeros 3
            entities_count = len(file_result.entities)
            complexity_info = self._get_file_complexity_summary(file_result)

            self.print(
                f"     • {self._display_path(file_result, root)} "
                f"({file_result.line_count} LOC, "
                f"{_plural(entities_count, 'entidad', 'entidades')}{complexity_info})"
            )

        if len(good_files) > 3:
            self.print(f"     ... y {len(good_files) - 3} más sin problemas")

    def _print_failed_files(
        self, failed_files: list[FileAnalysisResult], root: Path | None
    ) -> None:
        """Lista todos los archivos que no se pudieron analizar."""
        if not failed_files:
            return
        self.print(f"   ❌ Archivos fallidos ({len(failed_files)}):")
        for file_result in failed_files:
            error_info = (
                f" ({_plural(len(file_result.errors), 'error', 'errores')})"
                if file_result.errors
                else ""
            )
            self.print(
                f"     • {self.colorize(self._display_path(file_result, root) + error_info, Colors.RED)}"
            )

    def _print_files_detailed_enhanced(
        self,
        results: ProjectAnalysisResult,
        show_entities: bool,
        debug: bool = False,
    ) -> None:
        """Imprime información detallada de archivos con análisis de problemas."""
        if not results.files:
            return

        self.print(self.colorize("📄 Análisis detallado de archivos:", Colors.BOLD))

        for file_path, file_result in results.files.items():
            self._print_file_detail(file_path, file_result, show_entities)
            if debug:
                self.print(f"      Tiempo de análisis: {file_result.analysis_time_ms:.1f}ms")
            self.print()

    def _print_file_detail(
        self, file_path: str | Path, file_result: FileAnalysisResult, show_entities: bool
    ) -> None:
        """Imprime la ficha de un archivo: estado, tamaño y análisis o errores."""
        successful = file_result.was_successful
        issues = self._analyze_file_issues(file_result) if successful else []
        if not successful:
            status_icon, status_color = Icons.ERROR, Colors.RED
        elif issues:
            status_icon, status_color = Icons.WARNING, Colors.YELLOW
        else:
            status_icon, status_color = Icons.SUCCESS, Colors.GREEN

        self.print(f"   {status_icon} {self.colorize(Path(file_path).name, status_color)}")
        self.print(f"      Ruta: {self.colorize(str(file_result.file_path), Colors.GRAY)}")
        self.print(
            f"      Tamaño: {file_result.file_size:,} bytes | Líneas: {file_result.line_count}"
        )

        if not successful:
            self._print_file_errors(file_result)
            return

        self._print_file_findings(file_result, issues)
        if show_entities:
            self._print_file_entities(file_result.entities)

    def _print_file_findings(self, file_result: FileAnalysisResult, issues: list[str]) -> None:
        """Imprime los problemas y las métricas principales de un archivo."""
        if issues:
            self.print(f"      Problemas: {self.colorize(', '.join(issues), Colors.YELLOW)}")

        if file_result.module_metrics:
            complexity_summary = self._get_file_metrics_summary(file_result)
            if complexity_summary:
                self.print(f"      Métricas: {complexity_summary}")

    def _print_file_entities(self, entities: list[EntityAnalysisResult]) -> None:
        """Imprime las primeras entidades de un archivo con su complejidad."""
        if not entities:
            return
        self.print(f"      Entidades ({len(entities)}):")
        for entity in entities[:3]:  # Mostrar solo las primeras 3
            entity_icon = Icons.CLASS if entity.entity_type == "class" else Icons.FUNCTION
            complexity = entity.metrics.get_metric_value("cyclomatic_complexity")
            suffix = ""
            if complexity:
                suffix = self.colorize(
                    f" (CC: {complexity:.0f})", self._get_complexity_color(complexity)
                )
            self.print(f"        {entity_icon} {entity.name}{suffix}")

        if len(entities) > 3:
            self.print(f"        ... y {len(entities) - 3} más")

    def _print_file_errors(self, file_result: FileAnalysisResult) -> None:
        """Imprime los errores de un archivo que no se pudo analizar."""
        if not file_result.errors:
            return
        self.print("      Errores:")
        for error in file_result.errors:
            self.print(f"        {Icons.ERROR} {error.message}")

    def _print_error_analysis(self, results: ProjectAnalysisResult, detailed: bool = False) -> None:
        """Imprime análisis de errores."""
        all_errors = results.get_all_errors()
        if not all_errors:
            return

        self.print(
            self.colorize(f"⚠️ Análisis de errores ({len(all_errors)} en total):", Colors.BOLD)
        )

        # Agrupar por severidad
        by_severity: dict[str, list[AnalysisError]] = {}
        for error in all_errors:
            severity = error.severity.value
            if severity not in by_severity:
                by_severity[severity] = []
            by_severity[severity].append(error)

        for severity, errors in by_severity.items():
            severity_color = {
                "critical": Colors.BRIGHT_RED,
                "error": Colors.RED,
                "warning": Colors.YELLOW,
            }.get(severity, Colors.GRAY)

            icon = {
                "critical": Icons.ERROR,
                "error": Icons.ERROR,
                "warning": Icons.WARNING,
            }.get(severity, Icons.INFO)

            label = SEVERITY_LABELS.get(severity, severity)
            self.print(f"   {icon} {self.colorize(f'{label}: {len(errors)}', severity_color)}")

            if detailed:
                for error in errors[:3]:  # Mostrar solo los primeros 3
                    file_info = f" en {Path(error.file_path).name}" if error.file_path else ""
                    self.print(f"      • {error.message}{file_info}")

                if len(errors) > 3:
                    self.print(f"      ... y {len(errors) - 3} más")

        self.print()

    def _print_recommendations_summary(
        self, results: ProjectAnalysisResult, reports: QualityReports | None = None
    ) -> None:
        """Imprime un resumen de recomendaciones (para modo normal)."""
        quality_report, advanced_quality_report = reports or self._resolve_quality_report(results)
        unique_recommendations = collect_unique_recommendations(
            quality_report, advanced_quality_report
        )

        if not unique_recommendations:
            self.print(
                self.colorize(
                    f"{Icons.SUCCESS} ¡Excelente! No hay recomendaciones.",
                    Colors.GREEN + Colors.BOLD,
                )
            )
            self.print()
            return

        # Mostrar solo las top 3 en modo normal
        self.print(self.colorize("💡 Principales recomendaciones:", Colors.BOLD))

        for i, rec in enumerate(unique_recommendations[:3], 1):
            self.print(f"   {i}. {rec}")

        if len(unique_recommendations) > 3:
            self.print(
                f"   ... y {len(unique_recommendations) - 3} más (use --verbosity verbose para ver el detalle)"
            )

        self.print()

    def _print_recommendations(
        self, results: ProjectAnalysisResult, reports: QualityReports | None = None
    ) -> None:
        """Imprime recomendaciones completas."""
        quality_report, advanced_quality_report = reports or self._resolve_quality_report(results)
        unique_recommendations = collect_unique_recommendations(
            quality_report, advanced_quality_report
        )

        if not unique_recommendations:
            self.print(
                self.colorize(
                    f"{Icons.SUCCESS} ¡Excelente! No hay recomendaciones.",
                    Colors.GREEN + Colors.BOLD,
                )
            )
            self.print()
            return

        self.print(self.colorize("💡 Recomendaciones:", Colors.BOLD))

        for i, rec in enumerate(unique_recommendations[:5], 1):  # Mostrar solo las primeras 5
            self.print(f"   {i}. {rec}")

        if len(unique_recommendations) > 5:
            self.print(f"   ... y {len(unique_recommendations) - 5} más")

        self.print()

    def _print_performance_info(
        self, results: ProjectAnalysisResult, detailed: bool = False
    ) -> None:
        """Imprime información de rendimiento."""
        try:
            performance_report = self.processor.create_performance_report(results)

            self.print(self.colorize(f"{Icons.ROCKET} Rendimiento:", Colors.BOLD))

            perf = performance_report.get("analysis_performance", {})
            file_stats = performance_report.get("file_statistics", {})
            total_time_ms = perf.get("total_analysis_time_ms", results.analysis_time_ms)
            total_files = perf.get("total_files_processed", results.total_files)
            analysis_time = total_time_ms / 1000
            files_per_second = total_files / analysis_time if analysis_time > 0 else 0.0
            avg_file_time = perf.get(
                "average_time_per_file_ms",
                total_time_ms / total_files if total_files > 0 else 0.0,
            )

            self.print(
                f"   {Icons.CLOCK} Tiempo de análisis: {self.colorize(f'{analysis_time:.2f}s', Colors.CYAN)}"
            )
            self.print(
                f"   {Icons.TREND_UP} Velocidad: {self.colorize(f'{files_per_second:.1f} archivos/s', Colors.CYAN)}"
            )

            if detailed:
                self.print(
                    f"   ⚡ Tiempo medio por archivo: {self.colorize(f'{avg_file_time:.1f}ms', Colors.CYAN)}"
                )
                total_lines = perf.get("total_lines_processed", results.total_lines_of_code)
                throughput = total_lines / analysis_time if analysis_time > 0 else 0.0
                self.print(
                    f"   📈 Procesamiento: {self.colorize(f'{throughput:.1f} LOC/s', Colors.CYAN)}"
                )
                self.print(
                    f"   📄 Archivo más grande: {file_stats.get('largest_file_lines', 0)} líneas"
                )
                self.print(
                    f"   📏 Tamaño medio de archivo: {file_stats.get('average_file_size_lines', 0):.1f} líneas"
                )

            self.print()

        except Exception as e:
            logger.warning(f"Error al generar información de rendimiento: {e}")

    @staticmethod
    def _format_metric_detail_value(value: Any) -> str:
        """Formatea un valor numérico o no numérico de forma segura."""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f"{value:.2f}"
        return str(value)

    def _print_project_metrics_detailed(self, project_metrics: MetricsResult) -> None:
        """Imprime métricas de proyecto detalladas."""
        self.print(self.colorize("🔬 Métricas del proyecto (detalle):", Colors.BOLD))

        for metric_name, value in project_metrics.metrics.items():
            if isinstance(value, dict):
                self.print(f"   {metric_name}:")
                for component, component_value in value.items():
                    formatted = self._format_metric_detail_value(component_value)
                    self.print(f"     • {component}: {self.colorize(formatted, Colors.CYAN)}")
            else:
                formatted = self._format_metric_detail_value(value)
                self.print(f"   {metric_name}: {self.colorize(formatted, Colors.CYAN)}")

        self.print()

    def _print_configuration_info(self, results: ProjectAnalysisResult) -> None:
        """Imprime información de configuración (solo en modo debug)."""
        self.print(self.colorize("⚙️ Configuración:", Colors.BOLD))
        self.print(f"   Raíz del proyecto: {self.colorize(str(results.root_path), Colors.GRAY)}")
        self.print(
            f"   Fecha del análisis: {self.colorize(results.analysis_timestamp, Colors.GRAY)}"
        )

        # Información de thresholds si está disponible
        try:
            from pypex.metrics.thresholds import get_threshold_config

            threshold_config = get_threshold_config()
            profile = getattr(threshold_config, "_active_profile", "desconocido")
            self.print(f"   Perfil de umbrales: {self.colorize(profile, Colors.GRAY)}")
        except Exception:
            pass

        self.print()

    def _print_footer(self, results: ProjectAnalysisResult) -> None:
        """Imprime el pie del reporte."""
        separator = "═" * self.width
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        footer_text = f"Generado por PyPex © {datetime.now().year} | {timestamp}"

        self.print(self.colorize(separator, Colors.CYAN))
        self.print(self.colorize(footer_text.center(self.width), Colors.GRAY))
        self.print()

    # Métodos de utilidad y análisis

    def _analyze_file_issues(self, file_result: FileAnalysisResult) -> list[str]:
        """Analiza los problemas específicos de un archivo."""
        issues: list[str] = []

        try:
            from pypex.metrics.thresholds import get_threshold_config

            threshold_config = get_threshold_config()
            if file_result.module_metrics:
                self._collect_module_issues(file_result.module_metrics, threshold_config, issues)
            self._collect_entity_issues(file_result.entities, threshold_config, issues)

        except Exception as e:
            logger.debug(f"Error analizando problemas del archivo {file_result.file_path}: {e}")

        return issues

    def _collect_module_issues(
        self, metrics: MetricsResult, threshold_config: ThresholdConfig, issues: list[str]
    ) -> None:
        """Añade a ``issues`` los problemas detectados en las métricas del módulo."""
        loc = self._extract_scalar_from_metric(
            "lines_of_code", metrics.metrics.get("lines_of_code")
        )
        if loc is not None and loc > 500:
            issues.append("archivo grande")

        for metric_name, value, issue in (
            (
                "cyclomatic_complexity",
                metrics.get_metric_value("cyclomatic_complexity"),
                "alta complejidad",
            ),
            ("fan_in_out", self._extract_fan_out(metrics), "alto acoplamiento"),
            ("lcom4", metrics.get_metric_value("lcom4"), "baja cohesión"),
        ):
            if value is not None and value > threshold_config.get_thresholds(metric_name)["high"]:
                issues.append(issue)

    @staticmethod
    def _collect_entity_issues(
        entities: list[EntityAnalysisResult],
        threshold_config: ThresholdConfig,
        issues: list[str],
    ) -> None:
        """Añade a ``issues`` el número de entidades con complejidad por encima de lo bajo."""
        threshold = threshold_config.get_thresholds("cyclomatic_complexity")["low"]
        complex_count = 0
        for entity in entities:
            entity_cc = entity.metrics.get_metric_value("cyclomatic_complexity")
            if entity_cc is not None and entity_cc > threshold:
                complex_count += 1

        if complex_count > 0:
            issues.append(_plural(complex_count, "función compleja", "funciones complejas"))

    def _extract_fan_out(self, metrics: MetricsResult) -> float | None:
        """Escalar de acoplamiento saliente de las métricas de un módulo."""
        return self._extract_scalar_from_metric(
            "fan_in_out",
            metrics.metrics.get("fan_in_out"),
            keys_override=("fan_out", "max_fan_out", "avg_coupling", "avg_fan_out", "avg_calls"),
        )

    def _get_file_metrics_summary(self, file_result: FileAnalysisResult) -> str:
        """Obtiene un resumen de métricas del archivo."""
        if not file_result.module_metrics:
            return ""

        summary_parts = []

        try:
            # Complejidad ciclomática
            cc = file_result.module_metrics.get_metric_value("cyclomatic_complexity")
            if cc:
                cc_color = self._get_complexity_color(cc)
                summary_parts.append(f"CC: {self.colorize(f'{cc:.0f}', cc_color)}")

            # Complejidad cognitiva
            cog = file_result.module_metrics.get_metric_value("cognitive_complexity")
            if cog:
                cog_color = self._get_complexity_color(cog, metric_name="cognitive_complexity")
                summary_parts.append(f"Cog: {self.colorize(f'{cog:.0f}', cog_color)}")

            # Acoplamiento
            fan_out = self._extract_fan_out(file_result.module_metrics)
            if fan_out is not None:
                coupling_color = self._get_complexity_color(fan_out, metric_name="fan_in_out")
                summary_parts.append(
                    f"Acoplamiento: {self.colorize(f'{fan_out:.0f}', coupling_color)}"
                )

        except Exception as e:
            logger.debug(f"Error obteniendo resumen de métricas: {e}")

        return ", ".join(summary_parts) if summary_parts else ""

    def _get_complexity_color(
        self, complexity: float, metric_name: str = "cyclomatic_complexity"
    ) -> str:
        """Obtiene el color apropiado para un valor de complejidad."""
        try:
            from pypex.metrics.thresholds import get_threshold_config

            thresholds = get_threshold_config().get_thresholds(metric_name)
            if complexity < thresholds["low"]:
                return Colors.GREEN
            if complexity < thresholds["medium"]:
                return Colors.YELLOW
            if complexity < thresholds["high"]:
                return Colors.RED
            return Colors.BRIGHT_RED
        except Exception:
            if complexity < 5:
                return Colors.GREEN
            if complexity < 10:
                return Colors.YELLOW
            if complexity < 20:
                return Colors.RED
            return Colors.BRIGHT_RED

    def _get_metric_status(self, metric_name: str, value: float) -> str:
        """Determina el estado de una métrica basado en thresholds."""
        try:
            from pypex.metrics.thresholds import get_threshold_config

            threshold_config = get_threshold_config()
            thresholds = threshold_config.get_thresholds(metric_name)

            if value < thresholds.get("low", 0):
                return "good"
            elif value < thresholds.get("medium", 10):
                return "warning"
            elif value < thresholds.get("high", 20):
                return "high"
            else:
                return "critical"
        except Exception:
            # Fallback basado en valores típicos
            if metric_name in [
                "cyclomatic_complexity",
                "cognitive_complexity",
            ]:
                if value < 5:
                    return "good"
                elif value < 10:
                    return "warning"
                elif value < 20:
                    return "high"
                else:
                    return "critical"

            return "unknown"

    # Métodos de utilidad existentes

    def _get_quality_level(self, score: float) -> str:
        """Convierte un score numérico a nivel de calidad."""
        return QUALITY_LEVEL_LABELS[get_quality_level(score)]

    def _get_quality_color(self, score: float) -> str:
        """Obtiene el color apropiado para un score de calidad."""
        if score >= 80:
            return Colors.BRIGHT_GREEN
        elif score >= 60:
            return Colors.GREEN
        elif score >= 40:
            return Colors.YELLOW
        elif score >= 20:
            return Colors.RED
        else:
            return Colors.BRIGHT_RED

    def _get_file_complexity_summary(self, file_result: FileAnalysisResult) -> str:
        """Obtiene un resumen de la complejidad del archivo."""
        if not file_result.entities:
            return ""

        complexities = []
        for entity in file_result.entities:
            complexity = entity.metrics.get_metric_value("cyclomatic_complexity")
            if complexity:
                complexities.append(complexity)

            # Incluir métodos
            for child in entity.children:
                child_complexity = child.metrics.get_metric_value("cyclomatic_complexity")
                if child_complexity:
                    complexities.append(child_complexity)

        if complexities:
            avg_complexity = sum(complexities) / len(complexities)
            max_complexity = max(complexities)
            return f", CC media: {avg_complexity:.1f}, CC máx.: {max_complexity:.0f}"

        return ""

    # Métodos de salida

    def print(self, text: str = "") -> None:
        """Imprime texto en el stream de salida."""
        print(text, file=self.output)

    def print_success(self, message: str) -> None:
        """Imprime un mensaje de éxito."""
        self.print(f"{Icons.SUCCESS} {self.colorize(message, Colors.GREEN)}")

    def print_warning(self, message: str) -> None:
        """Imprime un mensaje de advertencia."""
        self.print(f"{Icons.WARNING} {self.colorize(message, Colors.YELLOW)}")

    def print_error(self, message: str) -> None:
        """Imprime un mensaje de error."""
        self.print(f"{Icons.ERROR} {self.colorize(message, Colors.RED)}")

    def print_info(self, message: str) -> None:
        """Imprime un mensaje informativo."""
        self.print(f"{Icons.INFO} {self.colorize(message, Colors.BLUE)}")

    # Métodos de conveniencia

    def quick_summary(self, results: ProjectAnalysisResult) -> str:
        """Genera un resumen rápido en una línea."""
        stats = results.get_summary_stats()
        score = self._get_overall_quality_score(results)

        return (
            f"{results.project_name}: {stats['successful_files']}/{stats['total_files']} archivos, "
            f"{stats['total_lines_of_code']} LOC, Calidad: {score:.1f}/100"
        )

    def print_separator(self, char: str = "─", color: str = Colors.GRAY) -> None:
        """Imprime una línea separadora."""
        self.print(self.colorize(char * self.width, color))

    def print_section_header(self, title: str, icon: str = "") -> None:
        """Imprime un encabezado de sección."""
        header = f"{icon} {title}" if icon else title
        self.print(self.colorize(header, Colors.BOLD + Colors.CYAN))
        self.print_separator("─", Colors.CYAN)
