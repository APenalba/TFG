"""Composición del documento HTML a partir de los resultados del análisis."""

from pypex.core.results import ProjectAnalysisResult
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters._quality import resolve_quality_reports

from .html_formatter import HTMLFormatter
from .html_renderer import HTMLRenderer
from .metrics_documentation import MetricsDocumentationGenerator
from .page_layout import PageLayout
from .view_model import ReportModel, ReportModelBuilder


def build_model(
    results: ProjectAnalysisResult, processor: ResultsProcessor, formatter: HTMLFormatter
) -> ReportModel:
    """Calcula los reportes de calidad y construye el modelo que se va a pintar."""
    quality_report, advanced_report = resolve_quality_reports(processor, results)
    builder = ReportModelBuilder(processor, formatter)
    return builder.build(results, quality_report, advanced_report)


def assemble_document(
    model: ReportModel,
    renderer: HTMLRenderer,
    layout: PageLayout,
    docs: MetricsDocumentationGenerator,
) -> str:
    """Une la vista de análisis y la de metodología en el documento final."""
    return layout.render_page(
        model,
        analysis=renderer.render_analysis(model),
        methodology=docs.generate_metrics_documentation(model.score.profile),
        doc_nav=docs.get_navigation(),
    )
