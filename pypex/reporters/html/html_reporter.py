"""Reporter HTML: genera un único archivo autocontenido con el análisis del proyecto."""

import os
from pathlib import Path
from typing import Any

from pypex.core.results import ProjectAnalysisResult
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters._quality import resolve_quality_reports
from pypex.services.config_service import get_config
from pypex.services.logging_service import get_logger

from .html_renderer import HTMLRenderer
from .metrics_documentation import MetricsDocumentationGenerator
from .package_organizer import PackageOrganizer
from .page_layout import PageLayout
from .view_model import ReportModelBuilder

logger = get_logger(__name__)


class HTMLReporter:
    """Genera el reporte HTML: vista de análisis y vista de metodología.

    Orquesta los componentes especializados: ``ReportModelBuilder`` decide qué se
    muestra, ``HTMLRenderer`` pinta la vista de análisis,
    ``MetricsDocumentationGenerator`` la de metodología y ``PageLayout`` ensambla
    el documento con los estilos y scripts incrustados.
    """

    def __init__(self, output_path: str | Path = "reporte_pypex.html"):
        """
        Inicializa el reporter HTML.

        Args:
            output_path: Ruta donde guardar el reporte HTML
        """
        self.output_path = output_path
        self.processor = ResultsProcessor()
        self.renderer = HTMLRenderer()
        self.layout = PageLayout(self.renderer.formatter)
        self.docs = MetricsDocumentationGenerator()
        self.organizer: PackageOrganizer | None = None  # Se establece al generar el reporte
        self.config = get_config()

    def generate_report(self, analysis_results: ProjectAnalysisResult) -> None:
        """
        Genera el reporte HTML completo y lo escribe en ``output_path``.

        Args:
            analysis_results: Resultados del análisis del proyecto

        Raises:
            OSError: Si no se pueden crear los directorios padre o escribir el archivo.
        """
        try:
            self.organizer = PackageOrganizer(analysis_results.root_path)
            html_content = self.build_html(analysis_results)

            Path(self.output_path).parent.mkdir(parents=True, exist_ok=True)
            with open(self.output_path, "w", encoding="utf-8") as f:
                f.write(html_content)

            logger.debug(
                f"Reporte HTML generado exitosamente en: {os.path.abspath(self.output_path)}"
            )
        except OSError as e:
            logger.error(
                f"Error al escribir el reporte HTML en {self.output_path}: {e}", exc_info=True
            )
            raise
        except Exception as e:
            logger.error(f"Error inesperado al generar el reporte HTML: {e}", exc_info=True)
            raise

    def build_html(self, results: ProjectAnalysisResult) -> str:
        """Construye el documento HTML completo del reporte."""
        quality_report, advanced_report = resolve_quality_reports(self.processor, results)
        builder = ReportModelBuilder(self.processor, self.renderer.formatter)
        model = builder.build(results, quality_report, advanced_report)
        return self.layout.render_page(
            model,
            analysis=self.renderer.render_analysis(model),
            methodology=self.docs.generate_metrics_documentation(model.score.profile),
            doc_nav=self.docs.get_navigation(),
        )

    def get_package_statistics(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """
        Obtiene estadísticas de la estructura de packages del proyecto.

        Args:
            results: Resultados del análisis del proyecto

        Returns:
            Diccionario con estadísticas de packages
        """
        if not self.organizer:
            self.organizer = PackageOrganizer(results.root_path)

        root = self.organizer.organize_files_hierarchically(results.files)
        stats: dict[str, Any] = self.organizer.get_package_statistics(root)
        return stats
