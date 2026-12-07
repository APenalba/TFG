"""Renderizador de secciones HTML para el reporte PyPex.

Todo dato procedente del análisis (nombres, rutas, errores, recomendaciones,
valores de métricas...) se considera no confiable y se escapa con
:func:`html.escape` antes de interpolarlo en el HTML.
"""

import html
import math
from pathlib import Path
from typing import Any

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.metrics import MetricNotFoundError, get_registry

from .html_formatter import HTMLFormatter
from .metrics_documentation import MetricsDocumentationGenerator
from .package_organizer import PackageNode, PackageOrganizer

# Perfiles de umbrales que acepta ``showAnalysisHelp`` en el JavaScript del reporte
_VALID_THRESHOLD_PROFILES = frozenset({"strict", "normal", "permissive"})

# Fragmentos que delatan métricas internas que no deben mostrarse en el reporte
_EXCLUDED_PROJECT_METRIC_KEYWORDS = ("debug", "raw", "temp")


def _esc(value: Any) -> str:
    """Escapa cualquier valor para interpolarlo de forma segura en HTML (texto o atributo)."""
    return html.escape(str(value), quote=True)


def _format_metric_value(value: Any) -> str:
    """Formatea un valor de métrica de forma legible (sin escapar)."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        if value.is_integer():
            return str(int(value))
        return f"{value:.3f}" if abs(value) < 1 else f"{value:.2f}"
    return str(value)


def _is_empty_metric_value(value: Any) -> bool:
    """Indica si un valor de métrica está vacío y no merece mostrarse."""
    if value is None:
        return True
    if isinstance(value, (dict, list, tuple, set, str)):
        return len(value) == 0
    return False


def _has_metric_problems(analysis: dict[str, Any]) -> bool:
    """Indica si el análisis de una métrica tiene entidades en nivel alto o medio."""
    return bool(
        analysis.get("high_complexity_entities", 0) > 0
        or analysis.get("medium_complexity_entities", 0) > 0
    )


def _count_analyzed_metrics(metrics_analysis: dict[str, Any]) -> int:
    """Número de métricas analizadas sin error (no solo las problemáticas)."""
    return sum(
        1
        for analysis in metrics_analysis.values()
        if isinstance(analysis, dict) and not analysis.get("error")
    )


def _advanced_section_header(threshold_profile: str | None) -> tuple[str, str]:
    """Título y descripción del algoritmo de la sección avanzada según el perfil."""
    if threshold_profile == "strict":
        return (
            "🔍 Análisis de Calidad (perfil estricto) - Detección Crítica",
            "Umbrales del perfil estricto; cada entidad pesa 1 (≥ high) o 0.5 (≥ medium)",
        )
    return (
        "🔍 Análisis Avanzado de Calidad - Detección Crítica",
        "Cada entidad pesa 1 (≥ high) o 0.5 (≥ medium)",
    )


def _render_advanced_recommendations(recommendations: list[str] | None) -> str:
    """Renderiza la lista de recomendaciones críticas del análisis avanzado."""
    if not recommendations:
        return ""
    rec_items = [f"<li>{_esc(rec)}</li>" for rec in recommendations]
    return f"""
    <div class='advanced-recommendations-list'>
        <h4>💡 Recomendaciones Críticas</h4>
        <ul>{"".join(rec_items)}</ul>
    </div>
    """


def _file_sort_key(entry: tuple[str, FileAnalysisResult]) -> tuple[int, int, str]:
    """Orden del índice: ``__init__.py`` primero, tests al final y alfabético."""
    rel_path = entry[0]
    return (
        0 if rel_path.endswith("__init__.py") else 1,
        1 if Path(rel_path).name.startswith("test_") else 0,
        rel_path.lower(),
    )


class HTMLRenderer:
    """Renderiza las diferentes secciones del reporte HTML."""

    def __init__(self):
        self.metric_registry = get_registry()
        self.formatter = HTMLFormatter()
        self.organizer = None  # Se establece al generar el reporte
        self.metrics_doc_generator = MetricsDocumentationGenerator()

    def set_project_root(self, project_root: str | Path) -> None:
        """Establece la raíz del proyecto para las rutas relativas."""
        self.organizer = PackageOrganizer(project_root)

    def render_hierarchical_module_index(self, results: ProjectAnalysisResult) -> str:
        """Renderiza el índice de módulos con estructura jerárquica."""
        if not results.files:
            return "<ul><li>No hay módulos</li></ul>"

        if not self.organizer:
            self.organizer = PackageOrganizer(results.root_path)

        root = self.organizer.organize_files_hierarchically(results.files)
        return self._render_package_tree(root, is_root=True)

    def _render_package_tree(self, node: PackageNode, is_root: bool = False, depth: int = 0) -> str:
        """Renderiza un árbol de packages de forma recursiva."""
        # Renderizar sub-packages primero (directorios)
        html_parts = [
            self._render_package_group(child_node, depth)
            for _, child_node in sorted(node.children.items())
        ]

        # Renderizar archivos en este nivel
        if node.files:
            html_parts.append(self._render_file_list(node, is_root, depth))

        tree_html = "".join(html_parts)
        return f'<div class="package-tree">{tree_html}</div>' if is_root else tree_html

    def _render_package_group(self, node: PackageNode, depth: int) -> str:
        """Renderiza un sub-package plegable; ``depth`` es la profundidad de su padre."""
        # Aplicar padding basado en la profundidad usando CSS classes o inline styles
        indent_style = f"padding-left: {(depth + 1) * 16}px" if depth > 0 else ""

        header = f"""
            <details class='package-group'>
                <summary class='package-header' style='{indent_style}'>
                    <span class='folder-content'>{node.icon} {_esc(node.name)}</span>
                </summary>
                <div class="package-contents">
            """
        return f"{header}{self._render_package_tree(node, False, depth + 1)}</div></details>"

    def _render_file_list(self, node: PackageNode, is_root: bool, depth: int) -> str:
        """Renderiza los archivos de un nivel, separados si además hay subcarpetas."""
        links = "".join(
            self._render_file_link(rel_path, file_result, depth)
            for rel_path, file_result in sorted(node.files, key=_file_sort_key)
        )
        file_list = f'<ul class="module-list">{links}</ul>'

        if not is_root and node.children:
            return f'<div class="files-in-directory">{file_list}</div>'
        return file_list

    def _render_file_link(self, rel_path: str, file_result: FileAnalysisResult, depth: int) -> str:
        """Renderiza el enlace del índice a un archivo."""
        module_name = _esc(file_result.module_name)
        file_id = self.formatter.safe_id(rel_path)
        file_icon = self.organizer._get_file_icon(file_result) if self.organizer else "🐍"

        # Aplicar indentación basada en la profundidad para archivos
        file_indent_style = f"padding-left: {(depth + 1) * 16 + 32}px" if depth > 0 else ""

        return f'<li><a href="#file_{file_id}" title="{_esc(rel_path)}" style="{file_indent_style}">{file_icon} {module_name}</a></li>'

    def render_global_errors(self, errors: list[AnalysisError]) -> str:
        """Renderiza errores globales del proyecto."""
        error_items = []
        for error in errors:
            severity_class = _esc(f"error-{error.severity.value}")
            error_items.append(f'<li class="{severity_class}">{_esc(error)}</li>')

        return f"""
        <div class='card error-card'>
            <h2>⚠️ Errores del Análisis</h2>
            <ul class='error-list'>
                {"".join(error_items)}
            </ul>
        </div>
        """

    def render_project_summary(
        self, results: ProjectAnalysisResult, quality_report: dict[str, Any]
    ) -> str:
        """Renderiza el resumen del proyecto."""
        summary_stats = results.get_summary_stats()

        # Determinar qué campos usar según el tipo de reporte
        if quality_report and "total_entities" in quality_report:
            # Es un quality_report básico
            total_entities = quality_report["total_entities"]
            critical_errors = quality_report.get("critical_errors", 0)
        elif quality_report and "total_entities_analyzed" in quality_report:
            # Es un advanced_quality_report
            total_entities = quality_report.get("total_entities_analyzed", 0)
            critical_errors = quality_report.get("total_problems", 0)
        else:
            # Fallback si no hay datos de calidad
            total_entities = 0
            critical_errors = 0

        return f"""
        <div class='card summary-card' id='summary'>
            <h2>📊 Resumen del Proyecto</h2>
            <div class='stats-grid'>
                <div class='stat-item'>
                    <span class='stat-label'>Nombre</span>
                    <span class='stat-value'>{_esc(results.project_name)}</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Archivos Totales</span>
                    <span class='stat-value'>{summary_stats["total_files"]}</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Archivos Exitosos</span>
                    <span class='stat-value success'>{summary_stats["successful_files"]}</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Archivos Fallidos</span>
                    <span class='stat-value error'>{summary_stats["failed_files"]}</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Líneas de Código</span>
                    <span class='stat-value'>{summary_stats["total_lines_of_code"]:,}</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Tasa de Éxito</span>
                    <span class='stat-value'>{summary_stats["success_rate"]:.1f}%</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Entidades Totales</span>
                    <span class='stat-value'>{total_entities}</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Errores Críticos</span>
                    <span class='stat-value error'>{critical_errors}</span>
                </div>
            </div>
        </div>
        """

    def render_quality_section(self, quality_report: dict[str, Any]) -> str:
        """Renderiza la sección de calidad."""
        recommendations_html = ""
        if quality_report["recommendations"]:
            rec_items = [f"<li>{_esc(rec)}</li>" for rec in quality_report["recommendations"]]
            recommendations_html = f"<ul class='recommendations-list'>{''.join(rec_items)}</ul>"
        else:
            recommendations_html = (
                "<p class='no-recommendations'>¡Excelente! No hay recomendaciones.</p>"
            )

        quality_class = self.formatter.get_quality_class(quality_report["overall_quality_score"])

        # Obtener información del threshold profile
        # Restringir el perfil a valores conocidos: se interpola en un argumento JS
        threshold_profile = quality_report.get("threshold_profile", "normal")
        if threshold_profile not in _VALID_THRESHOLD_PROFILES:
            threshold_profile = "normal"
        threshold_level = _esc(str(quality_report.get("threshold_level", "medium")).upper())

        # Determinar título y descripción según el profile
        if threshold_profile == "strict":
            title = "🎯 Análisis de Calidad - Detección Estricta"
            profile_description = f"Thresholds {threshold_level} (detección estricta de problemas)"
        elif threshold_profile == "permissive":
            title = "🎯 Análisis de Calidad - Detección Permisiva"
            profile_description = f"Thresholds {threshold_level} ×1.5 (detección permisiva)"
        else:  # normal
            title = "🎯 Análisis de Calidad - Detección Balanceada"
            profile_description = f"Thresholds {threshold_level} (detección balanceada)"

        return f"""
        <div class='card quality-card' id='quality'>
            <h2>
                {title}
                <button class='help-button' onclick='showAnalysisHelp("basic", "{threshold_profile}")' title='¿Qué es este análisis?'>
                    <span class='help-icon'>?</span>
                </button>
            </h2>
            <div class='quality-overview'>
                <div class='quality-score-large {quality_class}'>
                    {quality_report["overall_quality_score"]:.1f}
                    <span class='score-label'>Score {threshold_profile.title()}</span>
                </div>
                <div class='quality-details'>
                    <div class='quality-item'>
                        <span class='label'>Algoritmo:</span>
                        <span class='value'>{profile_description}</span>
                    </div>
                    <div class='quality-item'>
                        <span class='label'>Entidades Analizadas:</span>
                        <span class='value'>{_esc(quality_report["total_entities"])}</span>
                    </div>
                    <div class='quality-item'>
                        <span class='label'>Archivos con Problemas:</span>
                        <span class='value'>{_esc(quality_report["files_with_issues"])}</span>
                    </div>
                    <div class='quality-item'>
                        <span class='label'>Errores Críticos:</span>
                        <span class='value error'>{_esc(quality_report["critical_errors"])}</span>
                    </div>
                </div>
            </div>

            <h3>💡 Recomendaciones</h3>
            {recommendations_html}
        </div>
        """

    def render_performance_section(self, performance_report: dict[str, Any]) -> str:
        """Renderiza la sección de rendimiento."""
        perf_data = performance_report["analysis_performance"]
        file_stats = performance_report["file_statistics"]

        return f"""
        <div class='card performance-card' id='performance'>
            <h2>⚡ Rendimiento del Análisis</h2>
            <div class='perf-grid'>
                <div class='perf-item'>
                    <span class='perf-label'>Tiempo Total</span>
                    <span class='perf-value'>{perf_data["total_analysis_time_ms"]:.0f} ms</span>
                </div>
                <div class='perf-item'>
                    <span class='perf-label'>Tiempo por Archivo</span>
                    <span class='perf-value'>{perf_data["average_time_per_file_ms"]:.1f} ms</span>
                </div>
                <div class='perf-item'>
                    <span class='perf-label'>Tasa de Éxito</span>
                    <span class='perf-value'>{perf_data["success_rate_percent"]:.1f}%</span>
                </div>
                <div class='perf-item'>
                    <span class='perf-label'>Archivo Más Grande</span>
                    <span class='perf-value'>{file_stats["largest_file_lines"]} líneas</span>
                </div>
                <div class='perf-item'>
                    <span class='perf-label'>Promedio por Archivo</span>
                    <span class='perf-value'>{file_stats["average_file_size_lines"]:.0f} líneas</span>
                </div>
                <div class='perf-item'>
                    <span class='perf-label'>Archivos con Errores</span>
                    <span class='perf-value error'>{file_stats["files_with_errors"]}</span>
                </div>
            </div>
        </div>
        """

    def render_project_metrics(self, project_metrics: MetricsResult) -> str:
        """Renderiza las métricas del proyecto."""
        if not project_metrics.metrics:
            return ""

        # Filtrar métricas internas o vacías
        clean_metrics = self._filter_project_metrics(project_metrics.metrics)

        if not clean_metrics:
            return ""

        metrics_rows = []
        for metric_name, metric_value in clean_metrics.items():
            # get_metric_tooltip ya devuelve texto escapado
            tooltip = self.formatter.get_metric_tooltip(metric_name)
            enhanced_tooltip = f"{tooltip} | Métrica de proyecto"
            readable_metric = metric_name.replace("_", " ").title()

            if isinstance(metric_value, dict):
                components_html = "<ul class='metric-components'>"
                for comp_name, comp_value in metric_value.items():
                    comp_class = self.formatter.get_metric_color_class(
                        f"{metric_name}.{comp_name}", comp_value
                    )
                    formatted_value = _format_metric_value(comp_value)
                    comp_tooltip = _esc(
                        f"Proyecto - {readable_metric}: "
                        f"{str(comp_name).replace('_', ' ').title()} = {formatted_value}"
                    )
                    components_html += (
                        f"<li class='{comp_class}' title='{comp_tooltip}'>"
                        f"{_esc(comp_name)}: {_esc(formatted_value)}</li>"
                    )
                components_html += "</ul>"
                value_cell = components_html
            else:
                color_class = self.formatter.get_metric_color_class(metric_name, metric_value)
                value_cell = (
                    f"<span class='{color_class}'>{_esc(_format_metric_value(metric_value))}</span>"
                )

            display_name = _esc(
                metric_name.replace("_summary", " (Resumen)").replace("_", " ").title()
            )
            metrics_rows.append(
                f"""
            <tr>
                <th class='tooltip' title='{enhanced_tooltip}'>{display_name}</th>
                <td>{value_cell}</td>
            </tr>
            """
            )

        return f"""
        <div class='card project-metrics-card'>
            <h2>📈 Métricas del Proyecto</h2>
            <table class='metrics-table'>
                <thead>
                    <tr>
                        <th>Métrica</th>
                        <th>Valor</th>
                    </tr>
                </thead>
                <tbody>
                    {"".join(metrics_rows)}
                </tbody>
            </table>
        </div>
        """

    def _filter_project_metrics(self, metrics: dict[str, Any]) -> dict[str, Any]:
        """Filtra las métricas de proyecto descartando las internas y las vacías.

        Las claves reales de ``ProjectAnalysisResult.project_metrics.metrics`` son los
        nombres de las métricas (``halstead``, ``fan_in_out``, ``advanced_coupling``,
        ``lines_of_code``...), por lo que se conservan todas salvo las de depuración
        (``debug``/``raw``/``temp`` en el nombre) y las que no tienen valores.
        """
        filtered: dict[str, Any] = {}

        for metric_name, metric_value in metrics.items():
            metric_lower = str(metric_name).lower()
            if any(exclude in metric_lower for exclude in _EXCLUDED_PROJECT_METRIC_KEYWORDS):
                continue

            if isinstance(metric_value, dict):
                metric_value = {
                    comp: value
                    for comp, value in metric_value.items()
                    if not _is_empty_metric_value(value)
                }

            if _is_empty_metric_value(metric_value):
                continue

            filtered[metric_name] = metric_value

        return filtered

    def render_hierarchical_modules_section(self, results: ProjectAnalysisResult) -> str:
        """Renderiza la sección de módulos con estructura jerárquica mejorada."""
        if not results.files:
            return """
            <div class='card modules-card' id='modules'>
                <h2>📁 Análisis por Módulo</h2>
                <p>No hay módulos para mostrar.</p>
            </div>
            """

        if not self.organizer:
            self.organizer = PackageOrganizer(results.root_path)

        root = self.organizer.organize_files_hierarchically(results.files)
        modules_html = self._render_package_modules(root, is_root=True)

        return f"""
        <div class='card modules-card' id='modules'>
            <h2>📁 Análisis por Módulo</h2>
            <div class='modules-hierarchy'>
                {modules_html}
            </div>
        </div>
        """

    def _render_package_modules(
        self, node: PackageNode, is_root: bool = False, depth: int = 0
    ) -> str:
        """Renderiza módulos organizados jerárquicamente."""
        html_parts = []

        # Renderizar sub-packages primero
        for _, child_node in sorted(node.children.items()):
            html_parts.append(
                f"""
            <div class='package-section' style='margin-left: {depth * 20}px'>
                <h3 class='package-title'>{child_node.icon} {_esc(child_node.name)}</h3>
                <div class='package-modules'>
            """
            )
            html_parts.append(self._render_package_modules(child_node, False, depth + 1))
            html_parts.append("</div></div>")

        # Renderizar archivos en este nivel
        if node.files:
            for rel_path, file_result in sorted(node.files, key=lambda x: x[0]):
                html_parts.append(self.render_file_analysis(rel_path, file_result))

        return "".join(html_parts)

    def render_file_analysis(self, file_path: str, file_result: FileAnalysisResult) -> str:
        """Renderiza el análisis de un archivo individual."""
        file_id = self.formatter.safe_id(file_path)

        # Indicadores de estado
        status_class = "success" if file_result.was_successful else "error"
        file_icon = self.organizer._get_file_icon(file_result) if self.organizer else "🐍"
        error_indicator = "❌" if not file_result.was_successful else ""

        content = f"""
        <details class='file-analysis {status_class}' id='file_{file_id}'>
            <summary class='file-header {status_class}'>
                <div class="file-header-content">
                    <div class="file-info">
                        <span class="expand-arrow"></span>
                        <span class="file-icon-name">{file_icon} {_esc(file_result.module_name)} {error_indicator}</span>
                        <span class='file-path' title="{_esc(file_result.file_path)}">{_esc(file_path)}</span>
                    </div>
                    <div class='file-stats'>
                        <span class='stat'>{_esc(file_result.line_count)} líneas</span>
                        <span class='stat'>{_esc(file_result.file_size)} bytes</span>
                        {'<span class="stat error-stat">Con Errores</span>' if not file_result.was_successful else ""}
                    </div>
                </div>
            </summary>
            <div class='file-content'>
        """

        # Errores si existen
        if file_result.errors:
            error_items = [f"<li>{_esc(error)}</li>" for error in file_result.errors]
            content += f"""
            <div class='file-errors'>
                <h5>❌ Errores</h5>
                <ul class='error-list'>
                    {"".join(error_items)}
                </ul>
            </div>
            """

        # Métricas del módulo
        if file_result.module_metrics:
            content += self.render_entity_metrics("Módulo", file_result.module_metrics)

        # Entidades (funciones y clases)
        if file_result.entities:
            content += self.render_entities(file_result.entities)

        # Datos AST básicos si están disponibles
        if file_result.basic_ast_data and not file_result.has_detailed_metrics:
            content += self.render_basic_ast_data(file_result.basic_ast_data)

        content += """
            </div>
        </details>
        """

        return content

    def render_entities(self, entities: list[EntityAnalysisResult]) -> str:
        """Renderiza las entidades de código."""
        entities_html = []

        for entity in entities:
            # Determinar la clase de métrica para la entidad
            metric_class = self._get_metric_class_from_entity(entity)

            entities_html.append(
                f"""
            <details class='entity-container {metric_class}'>
                <summary>
                    <span class="entity-header">{_esc(entity.entity_type.title())}: {_esc(entity.name)}</span>
                </summary>
                <div class='entity-content'>
                    {self.render_entity_metrics(entity.entity_type, entity.metrics)}
                    {self.render_children(entity.children)}
                </div>
            </details>
            """
            )

        return f"""
        <div class='entities-section'>
            <h5>Entidades de Código</h5>
            {"".join(entities_html)}
        </div>
        """

    def _get_metric_class_from_entity(self, entity: EntityAnalysisResult) -> str:
        """Determina la clase de métrica basada en los resultados de la entidad."""
        if not entity.metrics or not entity.metrics.metrics:
            return "metric-unknown"

        metrics = entity.metrics.metrics

        # Priorizar métricas en este orden para entidades
        priority_metrics = [
            "cognitive_complexity",
            "cyclomatic_complexity",
            "maintainability_index",
            "code_smells",
            "lines_of_code",
        ]

        for metric_name in priority_metrics:
            if metric_name in metrics:
                value = metrics[metric_name]
                if isinstance(value, (int, float)):
                    return self.formatter.get_metric_color_class(metric_name, value)

        return "metric-unknown"

    def render_children(self, children: list[EntityAnalysisResult]) -> str:
        """Renderiza entidades hijas (métodos de clase y clases anidadas)."""
        if not children:
            return ""

        children_html = []
        for child in children:
            children_html.append(
                f"""
            <div class='child-entity'>
                <h6>{_esc(child.entity_type.title())}: {_esc(child.name)}</h6>
                {self.render_entity_metrics(child.entity_type, child.metrics, is_child=True)}
                {self.render_children(child.children)}
            </div>
            """
            )

        return f"""
        <div class='children-section'>
            <h6>Métodos</h6>
            {"".join(children_html)}
        </div>
        """

    def render_entity_metrics(
        self, entity_type: str, metrics: MetricsResult, is_child: bool = False
    ) -> str:
        """Renderiza las métricas de una entidad con interpretaciones basadas en thresholds."""
        if not metrics.metrics:
            return "<p class='no-metrics'>No hay métricas disponibles.</p>"

        metrics_rows = []
        for metric_name, metric_value in metrics.metrics.items():
            # get_metric_tooltip ya devuelve texto escapado: no volver a escaparlo
            tooltip = self.formatter.get_metric_tooltip(metric_name)
            color_class = self.formatter.get_metric_color_class(metric_name, metric_value)

            # Obtener interpretación basada en thresholds
            interpretation = self._get_metric_interpretation(metric_name, metric_value)

            # Mejorar tooltip con información adicional si está disponible
            if interpretation:
                enhanced_tooltip = f"{tooltip} | Nivel actual: {_esc(interpretation)}"
            else:
                enhanced_tooltip = tooltip

            if isinstance(metric_value, dict):
                components_html = "<ul class='metric-components'>"
                for comp_name, comp_value in metric_value.items():
                    comp_class = self.formatter.get_metric_color_class(
                        f"{metric_name}.{comp_name}", comp_value
                    )
                    comp_interpretation = self._get_metric_interpretation(
                        f"{metric_name}.{comp_name}", comp_value
                    )
                    comp_badge = (
                        f"<span class='metric-badge {comp_class}'>{_esc(comp_interpretation)}</span>"
                        if comp_interpretation
                        else ""
                    )
                    # Tooltip para componentes individuales
                    comp_tooltip = _esc(
                        f"{metric_name.replace('_', ' ').title()} - "
                        f"{str(comp_name).replace('_', ' ').title()}: {_format_metric_value(comp_value)}"
                    )
                    components_html += (
                        f"<li class='{comp_class}' title='{comp_tooltip}'>"
                        f"{_esc(comp_name)}: {_esc(_format_metric_value(comp_value))} {comp_badge}</li>"
                    )
                components_html += "</ul>"
                value_cell = components_html
            else:
                interpretation_badge = (
                    f"<span class='metric-badge {color_class}'>{_esc(interpretation)}</span>"
                    if interpretation
                    else ""
                )
                value_cell = f"<span class='{color_class}'>{_esc(_format_metric_value(metric_value))}</span> {interpretation_badge}"

            # Formatear nombre de métrica de forma más legible
            display_name = _esc(metric_name.replace("_", " ").title())

            metrics_rows.append(
                f"""
            <tr>
                <td class='tooltip metric-name' title='{enhanced_tooltip}'>{display_name}</td>
                <td class='metric-value'>{value_cell}</td>
            </tr>
            """
            )

        table_class = "child-metrics-table" if is_child else "entity-metrics-table"

        return f"""
        <table class='metrics-table {table_class}'>
            <tbody>
                {"".join(metrics_rows)}
            </tbody>
        </table>
        """

    def _get_metric_interpretation(self, metric_name: str, value: Any) -> str:
        """Obtiene la interpretación de una métrica basada en thresholds."""
        try:
            if not isinstance(value, (int, float)):
                return ""

            base_metric, _, component = metric_name.partition(".")
            metric = self.metric_registry.get_metric(base_metric)
            return metric.interpret(float(value), component or None)
        except (MetricNotFoundError, Exception):
            return ""

    def render_basic_ast_data(self, ast_data: dict[str, Any]) -> str:
        """Renderiza datos AST básicos como fallback."""
        if not ast_data:
            return ""

        data_rows = []
        for key, value in ast_data.items():
            data_rows.append(
                f"""
            <tr>
                <td>{_esc(key)}</td>
                <td>{_esc(value)}</td>
            </tr>
            """
            )

        return f"""
        <div class='basic-ast-section'>
            <h5>Métricas AST Básicas</h5>
            <table class='basic-ast-table'>
                <tbody>
                    {"".join(data_rows)}
                </tbody>
            </table>
        </div>
        """

    def render_advanced_quality_section(self, advanced_report: dict[str, Any]) -> str:
        """Renderiza la sección de análisis avanzado de calidad."""
        adv_title, adv_description = _advanced_section_header(
            advanced_report.get("threshold_profile")
        )
        metrics_analysis = advanced_report.get("metrics_analysis") or {}

        return f"""
        <div class='card advanced-quality-card' id='advanced-quality'>
            <h2>
                {adv_title}
                <button class='help-button help-button-light' onclick='showAnalysisHelp("advanced")' title='¿Qué es este análisis?'>
                    <span class='help-icon'>?</span>
                </button>
            </h2>
            {self._render_advanced_overview(advanced_report, adv_description)}

            <h3>📊 Análisis Detallado por Métrica</h3>
            {self._render_metrics_analysis_grid(metrics_analysis)}

            {_render_advanced_recommendations(advanced_report.get("recommendations"))}
        </div>
        """

    def _render_advanced_overview(self, advanced_report: dict[str, Any], description: str) -> str:
        """Renderiza el score crítico y el resumen del análisis avanzado."""
        overall_score = advanced_report.get("overall_score", 0)
        quality_class = self.formatter.get_quality_class(overall_score)
        total_metrics_analyzed = _count_analyzed_metrics(
            advanced_report.get("metrics_analysis") or {}
        )

        return f"""
        <div class='advanced-quality-overview'>
            <div class='quality-score-large {quality_class}'>
                {overall_score:.1f}
                <span class='score-label'>Score Crítico</span>
            </div>
            <div class='advanced-quality-details'>
                <div class='quality-item quality-item-light'>
                    <span class='label'>Algoritmo:</span>
                    <span class='value'>{description}</span>
                </div>
                <div class='quality-item quality-item-light'>
                    <span class='label'>Entidades Analizadas:</span>
                    <span class='value'>{_esc(advanced_report.get("total_entities_analyzed", 0))}</span>
                </div>
                <div class='quality-item quality-item-light'>
                    <span class='label'>Métricas Evaluadas:</span>
                    <span class='value'>{total_metrics_analyzed}</span>
                </div>
                <div class='quality-item quality-item-light'>
                    <span class='label'>Problemas Críticos:</span>
                    <span class='value error'>{_esc(advanced_report.get("total_problems", 0))}</span>
                </div>
            </div>
        </div>
        """

    def _render_metrics_analysis_grid(self, metrics_analysis: dict[str, Any]) -> str:
        """Renderiza las tarjetas por métrica, de más a menos entidades problemáticas.

        Las métricas sin problemas (y sin error) solo se muestran si hay menos de 5
        métricas con problemas.
        """
        # Ordenar por complejidad alta (descendente), luego por complejidad media (descendente)
        sorted_metrics = sorted(
            metrics_analysis.items(),
            key=lambda x: (
                x[1].get("high_complexity_entities", 0),
                x[1].get("medium_complexity_entities", 0),
            ),
            reverse=True,
        )
        show_clean_metrics = (
            sum(1 for _, analysis in sorted_metrics if _has_metric_problems(analysis)) < 5
        )
        analysis_items = [
            self._render_metric_analysis(metric_name, analysis)
            for metric_name, analysis in sorted_metrics
            if _has_metric_problems(analysis)
            or (show_clean_metrics and isinstance(analysis, dict) and not analysis.get("error"))
        ]
        if not analysis_items:
            return ""

        return f"""
        <div class='metrics-analysis-grid'>
            {"".join(analysis_items)}
        </div>
        """

    def _render_metric_analysis(self, metric_name: str, analysis: dict[str, Any]) -> str:
        """Renderiza el análisis de una métrica específica."""
        metric_display_name = _esc(metric_name.replace("_", " ").title())

        top_problematic_html = ""
        if analysis.get("top_problematic"):
            rows = []
            for item in analysis["top_problematic"][:5]:  # Top 5
                # Obtener el nombre del archivo correctamente
                file_path = item.get("file", "")
                if file_path and file_path != "N/A":
                    # Si es una ruta completa, obtener solo el nombre del archivo
                    file_name = Path(str(file_path)).name
                    # Mostrar tanto el nombre como un tooltip con la ruta completa
                    file_display = f'<span title="{_esc(file_path)}">{_esc(file_name)}</span>'
                else:
                    file_display = "N/A"

                rows.append(
                    f"""
                <tr>
                    <td><code>{_esc(item.get("entity", "N/A"))}</code></td>
                    <td>{_esc(item.get("type", "N/A"))}</td>
                    <td>{file_display}</td>
                    <td class='metric-value'>{_esc(item.get("value", "N/A"))}</td>
                </tr>
                """
                )

            top_problematic_html = (
                f"""
            <div class='table-container'>
                <table class='top-problematic-table'>
                    <thead>
                        <tr><th>Entidad</th><th>Tipo</th><th>Archivo</th><th>Valor</th></tr>
                    </thead>
                    <tbody>
                        {"".join(rows)}
                    </tbody>
                </table>
            </div>
            """
                if rows
                else "<p class='no-problems'>No hay problemas detectados</p>"
            )

        return f"""
        <div class='metric-analysis-card'>
            <h4>📈 {metric_display_name}</h4>
            <div class='metric-stats'>
                <div class='stat-item'>
                    <span class='stat-label'>Alta Complejidad:</span>
                    <span class='stat-value error'>{_esc(analysis.get("high_complexity_entities", 0))}</span>
                </div>
                <div class='stat-item'>
                    <span class='stat-label'>Complejidad Media:</span>
                    <span class='stat-value warning'>{_esc(analysis.get("medium_complexity_entities", 0))}</span>
                </div>
            </div>

            <h5>🎯 Top Entidades Problemáticas</h5>
            {top_problematic_html}
        </div>
        """

    def render_metrics_documentation(self) -> str:
        """Renderiza la documentación completa de métricas."""
        return self.metrics_doc_generator.generate_metrics_documentation()
