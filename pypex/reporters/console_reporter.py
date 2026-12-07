"""Console Reporter para PyPex - Genera reportes formateados para la consola.

Este módulo proporciona un reporter optimizado para mostrar resultados del análisis
de PyPex en la consola con colores, formateo atractivo y diferentes niveles de detalle.

El contenido de cada sección se genera en ``_console_sections`` (proyecto) y
``_console_files`` (archivos); ``ConsoleReporter`` decide cuáles se imprimen.
"""

import shutil
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TextIO, TypedDict, Unpack

from pypex.core.results import FileAnalysisResult, ProjectAnalysisResult
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters import _console_files as files
from pypex.reporters import _console_sections as sections
from pypex.reporters._console_sections import QualityReports
from pypex.reporters._console_style import (
    Colors,
    Icons,
    complexity_color,
    metric_status,
    quality_color,
    should_use_colors,
)
from pypex.reporters._quality import extract_overall_score, resolve_quality_reports
from pypex.services.config_service import get_config

__all__ = ["Colors", "ConsoleReporter", "Icons", "detect_terminal_width"]

# Límites del ancho auto-detectado: legible en terminales estrechas y sin líneas eternas
MIN_AUTO_WIDTH = 60
MAX_AUTO_WIDTH = 140
DEFAULT_WIDTH = 80


def detect_terminal_width() -> int:
    """Ancho de la terminal (``COLUMNS`` o el del TTY) limitado a ``[60, 140]``.

    Si no hay terminal se usa ``DEFAULT_WIDTH`` antes de aplicar los límites.
    """
    columns = shutil.get_terminal_size((DEFAULT_WIDTH, 24)).columns
    return min(max(columns, MIN_AUTO_WIDTH), MAX_AUTO_WIDTH)


class _NamedFlags(TypedDict, total=False):
    show_files: bool
    show_entities: bool
    show_metrics: bool


@dataclass(frozen=True)
class _DisplayOptions:
    """Indicadores de ``generate_report``; el orden de los campos es el posicional."""

    show_files: bool = True
    show_entities: bool = False
    show_metrics: bool = False


class ConsoleReporter:
    """Reporter para generar reportes de análisis en consola con formato avanzado.

    Esta clase genera reportes formateados para la consola con soporte para colores,
    iconos Unicode, múltiples niveles de verbosidad y presentación estructurada.

    Attributes:
        output: Stream de salida (default: sys.stdout)
        width: Ancho de la consola en caracteres (auto-detectado si se pasa None)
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
    """

    def __init__(
        self,
        output_stream: TextIO | None = None,
        use_colors: bool | None = None,
        width: int | None = DEFAULT_WIDTH,
    ):
        """
        Inicializa el reporter de consola.

        Args:
            output_stream: Stream de salida (default: sys.stdout)
            use_colors: Si usar colores (auto-detecta si None)
            width: Ancho de la consola en caracteres; con ``None`` se detecta el de la
                terminal (ver ``detect_terminal_width``)
        """
        self.output = output_stream or sys.stdout
        self.width = detect_terminal_width() if width is None else width
        self.processor = ResultsProcessor()
        self.config = get_config()

        # Auto-detectar soporte de colores
        if use_colors is None:
            self.use_colors = self._should_use_colors()
        else:
            self.use_colors = use_colors

    def _should_use_colors(self) -> bool:
        """Detecta si la terminal soporta colores."""
        return should_use_colors(self.output)

    def colorize(self, text: str, color: str) -> str:
        """Aplica color al texto si está habilitado."""
        if not self.use_colors:
            return text
        return f"{color}{text}{Colors.RESET}"

    def generate_report(
        self,
        analysis_results: ProjectAnalysisResult,
        verbosity: str = "normal",
        *flags: bool,
        **named_flags: Unpack[_NamedFlags],
    ) -> None:
        """
        Genera el reporte completo en consola.

        Args:
            analysis_results: Resultados del análisis del proyecto
            verbosity: Nivel de detalle ("quiet", "normal", "verbose", "debug").
                Cualquier otro valor se trata como "normal": el CLI ya restringe los
                valores válidos y un nivel desconocido no debe impedir ver el reporte.
            *flags, **named_flags: Indicadores, por posición o por nombre y en este
                orden: ``show_files`` (información de archivos, True),
                ``show_entities`` (entidades individuales, False) y
                ``show_metrics`` (métricas detalladas, False)
        """
        options = _DisplayOptions(*flags, **named_flags)
        try:
            reports = self._resolve_quality_report(analysis_results)
            if verbosity == "quiet":
                self._generate_quiet_report(analysis_results, reports)
            elif verbosity == "verbose":
                self._generate_verbose_report(analysis_results, options, reports)
            elif verbosity == "debug":
                self._generate_debug_report(analysis_results, options, reports)
            else:  # normal
                self._generate_normal_report(analysis_results, options, reports)

        except Exception as e:
            self.print_error(f"No se pudo generar el reporte de consola: {e}")
            raise

    def _generate_quiet_report(
        self, results: ProjectAnalysisResult, reports: QualityReports
    ) -> None:
        """Genera un reporte mínimo (solo estadísticas esenciales)."""
        score = self._get_overall_quality_score(results, reports)
        self.print(sections.quiet_line(results, score, self.colorize))

    def _resolve_quality_report(self, results: ProjectAnalysisResult) -> QualityReports:
        return resolve_quality_reports(self.processor, results)

    def _get_overall_quality_score(
        self, results: ProjectAnalysisResult, reports: QualityReports | None = None
    ) -> float:
        return extract_overall_score(*(reports or self._resolve_quality_report(results)))

    def _generate_normal_report(
        self, results: ProjectAnalysisResult, options: _DisplayOptions, reports: QualityReports
    ) -> None:
        """Genera un reporte normal con información balanceada."""
        self._print_header(results)
        self._print_quality_assessment(results, reports=reports)
        self._print_project_overview(results)
        self._print_hot_spots(results, limit=5)

        if options.show_files:
            self._emit(files.summary_lines(results, self.colorize))

        self._print_recommendations(reports, sections.SUMMARY_RECOMMENDATIONS)
        self._emit(sections.performance_lines(self.processor, results, self.colorize))
        self._print_footer()

    def _generate_verbose_report(
        self, results: ProjectAnalysisResult, options: _DisplayOptions, reports: QualityReports
    ) -> None:
        """Genera un reporte detallado."""
        self._print_detailed_overview(results, reports)
        self._print_hot_spots(results, limit=10)
        self._emit(sections.error_lines(results, self.colorize))

        if options.show_files:
            self._print_file_details(results, options)

        self._print_recommendations(reports)
        self._emit(sections.performance_lines(self.processor, results, self.colorize))
        self._print_footer()

    def _generate_debug_report(
        self, results: ProjectAnalysisResult, options: _DisplayOptions, reports: QualityReports
    ) -> None:
        """Genera un reporte completo con toda la información."""
        self._print_detailed_overview(results, reports, show_metrics=options.show_metrics)
        self._print_hot_spots(results, limit=15)
        self._emit(sections.error_lines(results, self.colorize, detailed=True))

        if options.show_files:
            self._print_file_details(results, options, debug=True)

        self._print_recommendations(reports)
        self._emit(
            sections.performance_lines(self.processor, results, self.colorize, detailed=True)
        )
        self._emit(sections.configuration_lines(results, self.colorize))
        self._print_footer()

    # Secciones

    def _emit(self, lines: Iterable[str]) -> None:
        """Imprime las líneas de una sección."""
        for line in lines:
            self.print(line)

    def _print_header(self, results: ProjectAnalysisResult) -> None:
        """Imprime el encabezado y las estadísticas de resumen."""
        self._emit(sections.header_lines(results, self.width, self.colorize))
        self._emit(sections.summary_stats_lines(results, self.colorize))

    def _print_detailed_overview(
        self, results: ProjectAnalysisResult, reports: QualityReports, show_metrics: bool = False
    ) -> None:
        """Bloque inicial común a los modos verbose y debug."""
        self._print_header(results)
        self._print_quality_assessment(results, detailed=True, reports=reports)
        self._print_project_statistics(results)
        self._emit(sections.metrics_overview_lines(results, self.colorize))
        if show_metrics and results.project_metrics:
            self._emit(sections.project_metrics_lines(results.project_metrics, self.colorize))

    def _print_quality_assessment(
        self,
        results: ProjectAnalysisResult,
        detailed: bool = False,
        reports: QualityReports | None = None,
    ) -> None:
        """Imprime evaluación de calidad."""
        reports = reports or self._resolve_quality_report(results)
        self._emit(sections.quality_lines(reports, self.colorize, detailed=detailed))

    def _print_project_overview(self, results: ProjectAnalysisResult) -> None:
        """Imprime una vista general del proyecto (para modo normal)."""
        self._emit(sections.overview_lines(self.processor, results, self.colorize))

    def _print_project_statistics(self, results: ProjectAnalysisResult) -> None:
        """Imprime estadísticas detalladas del proyecto (para modo verbose)."""
        self._emit(sections.statistics_lines(self.processor, results, self.colorize))

    def _print_hot_spots(self, results: ProjectAnalysisResult, limit: int) -> None:
        """Imprime los puntos críticos del código."""
        self._emit(sections.hot_spot_lines(self.processor, results, limit, self.colorize))

    def _print_file_details(
        self, results: ProjectAnalysisResult, options: _DisplayOptions, debug: bool = False
    ) -> None:
        """Imprime el análisis detallado de cada archivo."""
        self._emit(
            files.detail_lines(
                results, self.colorize, show_entities=options.show_entities, debug=debug
            )
        )

    def _print_recommendations(
        self,
        reports: QualityReports,
        style: sections.RecommendationStyle = sections.FULL_RECOMMENDATIONS,
    ) -> None:
        """Imprime las recomendaciones."""
        self._emit(sections.recommendation_lines(reports, style, self.colorize))

    def _print_footer(self) -> None:
        """Imprime el pie del reporte."""
        self._emit(sections.footer_lines(datetime.now(), self.width, self.colorize))

    # Métodos de utilidad y análisis

    _analyze_file_issues = staticmethod(files.analyze_file_issues)
    _get_file_complexity_summary = staticmethod(files.file_complexity_summary)
    _get_complexity_color = staticmethod(complexity_color)
    _get_metric_status = staticmethod(metric_status)
    _get_quality_level = staticmethod(sections.quality_level_label)
    _get_quality_color = staticmethod(quality_color)

    def _get_file_metrics_summary(self, file_result: FileAnalysisResult) -> str:
        """Obtiene un resumen de métricas del archivo."""
        return files.file_metrics_summary(file_result, self.colorize)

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
