"""Análisis y presentación de archivos en el reporte de consola.

Las funciones ``*_lines`` devuelven las líneas de una sección; ``ConsoleReporter``
decide cuándo imprimirlas.
"""

from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from pypex.core.results import (
    EntityAnalysisResult,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters._console_style import (
    Colors,
    Icons,
    Paint,
    complexity_color,
    metric_label,
    plural,
)
from pypex.reporters._labels import metric_abbreviation
from pypex.reporters._quality import (
    IssueClassifier,
    finite_issue_classifier,
    is_finite_number,
    metric_scalar,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

_FAN_OUT_KEYS = ("fan_out", "max_fan_out", "avg_coupling", "avg_fan_out", "avg_calls")


def analyze_file_issues(
    file_result: FileAnalysisResult, classify: IssueClassifier | None = None
) -> list[str]:
    """Problemas de un archivo: métricas en nivel alto de sus entidades y métodos.

    Usa ``finite_issue_classifier`` (frontera ``valor >= umbral
    medium`` del tipo de entidad), el mismo criterio que la columna «Alertas» y el
    estado «Con problemas» del reporte HTML. Devuelve una entrada por métrica con el
    número de entidades afectadas, de más a menos.
    """
    try:
        counts = _issue_counts(file_result, classify or finite_issue_classifier(ResultsProcessor))
    except Exception as e:
        logger.debug(f"Error analizando problemas del archivo {file_result.file_path}: {e}")
        return []
    return _issue_descriptions(counts)


def _issue_counts(file_result: FileAnalysisResult, classify: IssueClassifier) -> Counter[str]:
    """Número de entidades y métodos del archivo con cada métrica en nivel alto."""
    return Counter(
        metric_name
        for item in _entities_and_methods(file_result.entities)
        for metric_name in classify(item)
    )


def _issue_descriptions(counts: Counter[str]) -> list[str]:
    """Una entrada por métrica con su número de entidades, de más a menos."""
    ordered = sorted(counts.items(), key=lambda item: item[1], reverse=True)
    return [
        f"{metric_label(name)} alta en {plural(count, 'entidad', 'entidades')}"
        for name, count in ordered
    ]


def _entities_and_methods(entities: list[EntityAnalysisResult]) -> Iterator[EntityAnalysisResult]:
    """Cada entidad seguida de sus métodos (como las filas del reporte HTML)."""
    for entity in entities:
        yield entity
        yield from entity.children


def _fan_out(metrics: MetricsResult) -> float | None:
    """Escalar de acoplamiento saliente de las métricas de un módulo."""
    return metric_scalar(metrics.metrics.get("fan_in_out"), _FAN_OUT_KEYS)


def _finite_metric(metrics: MetricsResult, metric_name: str) -> float | None:
    """Valor escalar finito de una métrica (los ceros cuentan; NaN y bool no)."""
    value = metrics.get_metric_value(metric_name)
    return value if value is not None and is_finite_number(value) else None


def file_metrics_summary(file_result: FileAnalysisResult, paint: Paint) -> str:
    """Resumen coloreado de las métricas del módulo."""
    if not file_result.module_metrics:
        return ""

    parts: list[str] = []
    try:
        _add_metric_parts(parts, file_result.module_metrics, paint)
    except Exception as e:
        logger.debug(f"Error obteniendo resumen de métricas: {e}")

    return ", ".join(parts)


def _add_metric_parts(parts: list[str], metrics: MetricsResult, paint: Paint) -> None:
    """Añade las partes de una en una: un fallo conserva las ya generadas."""
    cc = _finite_metric(metrics, "cyclomatic_complexity")
    if cc is not None:
        label = metric_abbreviation("cyclomatic_complexity")
        parts.append(f"{label}: {paint(f'{cc:.0f}', complexity_color(cc))}")

    cog = _finite_metric(metrics, "cognitive_complexity")
    if cog is not None:
        color = complexity_color(cog, "cognitive_complexity")
        parts.append(f"{metric_abbreviation('cognitive_complexity')}: {paint(f'{cog:.0f}', color)}")

    fan_out = _fan_out(metrics)
    if fan_out is not None:
        color = complexity_color(fan_out, "fan_in_out")
        parts.append(f"{metric_label('fan_in_out')}: {paint(f'{fan_out:.0f}', color)}")


def file_complexity_summary(file_result: FileAnalysisResult) -> str:
    """Complejidad media y máxima de las entidades y métodos de un archivo."""
    items = _entities_and_methods(file_result.entities)
    values = (_finite_metric(item.metrics, "cyclomatic_complexity") for item in items)
    complexities = [value for value in values if value is not None]
    if not complexities:
        return ""
    average = sum(complexities) / len(complexities)
    return f", CC media: {average:.1f}, CC máx.: {max(complexities):.0f}"


def _display_path(file_result: FileAnalysisResult, root_path: Path | None) -> str:
    """Ruta relativa a la raíz del proyecto (fallback: ruta o nombre de módulo)."""
    path = Path(file_result.file_path)
    if root_path is not None and path.is_relative_to(root_path):
        return path.relative_to(root_path).as_posix()
    return path.as_posix() if str(path) not in ("", ".") else file_result.module_name


def summary_lines(results: ProjectAnalysisResult, paint: Paint) -> list[str]:
    """Resumen de archivos: con problemas, sin problemas y fallidos."""
    if not results.files:
        return []

    classify = finite_issue_classifier(ResultsProcessor)
    analyzed = [
        (f, analyze_file_issues(f, classify)) for f in results.files.values() if f.was_successful
    ]
    failed = [f for f in results.files.values() if not f.was_successful]

    # Los archivos problemáticos, primero
    root = results.root_path
    return [
        paint("📁 Resumen de archivos:", Colors.BOLD),
        *_problem_file_lines([(f, i) for f, i in analyzed if i], root, paint),
        *_clean_file_lines([f for f, i in analyzed if not i], root),
        *_failed_file_lines(failed, root, paint),
        "",
    ]


def _problem_file_lines(
    files_with_issues: list[tuple[FileAnalysisResult, list[str]]],
    root: Path | None,
    paint: Paint,
) -> list[str]:
    """Los primeros archivos con problemas."""
    if not files_with_issues:
        return []
    lines = [f"   ⚠️ Archivos con problemas ({len(files_with_issues)}):"]
    for file_result, issues in files_with_issues[:3]:
        path = paint(_display_path(file_result, root), Colors.YELLOW)
        lines.append(f"     • {path} - {', '.join(issues)}")

    if len(files_with_issues) > 3:
        lines.append(f"     ... y {len(files_with_issues) - 3} más con problemas")
    return lines


def _clean_file_lines(good_files: list[FileAnalysisResult], root: Path | None) -> list[str]:
    """Los primeros archivos sin problemas."""
    if not good_files:
        return []
    lines = [f"   ✅ Archivos sin problemas ({len(good_files)}):"]
    lines.extend(
        f"     • {_display_path(file_result, root)} "
        f"({file_result.line_count} LOC, "
        f"{plural(len(file_result.entities), 'entidad', 'entidades')}"
        f"{file_complexity_summary(file_result)})"
        for file_result in good_files[:3]
    )

    if len(good_files) > 3:
        lines.append(f"     ... y {len(good_files) - 3} más sin problemas")
    return lines


def _failed_file_lines(
    failed_files: list[FileAnalysisResult], root: Path | None, paint: Paint
) -> list[str]:
    """Todos los archivos que no se pudieron analizar."""
    if not failed_files:
        return []
    lines = [f"   ❌ Archivos fallidos ({len(failed_files)}):"]
    for file_result in failed_files:
        error_info = (
            f" ({plural(len(file_result.errors), 'error', 'errores')})"
            if file_result.errors
            else ""
        )
        lines.append(f"     • {paint(_display_path(file_result, root) + error_info, Colors.RED)}")
    return lines


def detail_lines(
    results: ProjectAnalysisResult, paint: Paint, *, show_entities: bool, debug: bool = False
) -> list[str]:
    """Ficha detallada de cada archivo."""
    if not results.files:
        return []

    lines = [paint("📄 Análisis detallado de archivos:", Colors.BOLD)]
    classify = finite_issue_classifier(ResultsProcessor)
    for file_path, file_result in results.files.items():
        lines.extend(_file_lines(file_path, file_result, paint, classify))
        if show_entities and file_result.was_successful:
            lines.extend(_entity_lines(file_result.entities, paint))
        if debug:
            lines.append(f"      Tiempo de análisis: {file_result.analysis_time_ms:.1f}ms")
        lines.append("")
    return lines


def _file_lines(
    file_path: str | Path,
    file_result: FileAnalysisResult,
    paint: Paint,
    classify: IssueClassifier | None = None,
) -> list[str]:
    """Ficha de un archivo: estado, tamaño y análisis o errores (sin sus entidades)."""
    successful = file_result.was_successful
    issues = analyze_file_issues(file_result, classify) if successful else []
    status_icon, status_color = _file_status(successful, issues)

    lines = [
        f"   {status_icon} {paint(Path(file_path).name, status_color)}",
        f"      Ruta: {paint(str(file_result.file_path), Colors.GRAY)}",
        f"      Tamaño: {file_result.file_size:,} bytes | Líneas: {file_result.line_count}",
    ]
    if not successful:
        return lines + _file_error_lines(file_result)

    return lines + _finding_lines(file_result, issues, paint)


def _file_status(successful: bool, issues: list[str]) -> tuple[str, str]:
    """(icono, color) del estado de un archivo."""
    if not successful:
        return Icons.ERROR, Colors.RED
    if issues:
        return Icons.WARNING, Colors.YELLOW
    return Icons.SUCCESS, Colors.GREEN


def _finding_lines(file_result: FileAnalysisResult, issues: list[str], paint: Paint) -> list[str]:
    """Problemas y métricas principales de un archivo."""
    lines = []
    if issues:
        lines.append(f"      Problemas: {paint(', '.join(issues), Colors.YELLOW)}")

    summary = file_metrics_summary(file_result, paint)
    if summary:
        lines.append(f"      Métricas: {summary}")
    return lines


def _entity_lines(entities: list[EntityAnalysisResult], paint: Paint) -> list[str]:
    """Primeras entidades de un archivo con su complejidad."""
    if not entities:
        return []
    lines = [f"      Entidades ({len(entities)}):"]
    for entity in entities[:3]:
        entity_icon = Icons.CLASS if entity.entity_type == "class" else Icons.FUNCTION
        complexity = _finite_metric(entity.metrics, "cyclomatic_complexity")
        suffix = ""
        if complexity is not None:
            suffix = paint(f" (CC: {complexity:.0f})", complexity_color(complexity))
        lines.append(f"        {entity_icon} {entity.name}{suffix}")

    if len(entities) > 3:
        lines.append(f"        ... y {len(entities) - 3} más")
    return lines


def _file_error_lines(file_result: FileAnalysisResult) -> list[str]:
    """Errores de un archivo que no se pudo analizar."""
    if not file_result.errors:
        return []
    return [
        "      Errores:",
        *(f"        {Icons.ERROR} {error.message}" for error in file_result.errors),
    ]
