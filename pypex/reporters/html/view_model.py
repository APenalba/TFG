"""Modelo de datos del reporte HTML.

Convierte un ``ProjectAnalysisResult`` en estructuras planas (archivos, entidades,
puntos críticos, recomendaciones) que el renderizador solo tiene que pintar. Aquí
se decide *qué* se muestra; ``html_renderer`` decide *cómo*.
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pypex.core.results import (
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters._quality import collect_unique_recommendations, rank_hot_spots

from .html_formatter import HTMLFormatter
from .package_organizer import PackageNode, PackageOrganizer

# Columnas de métricas de la tabla de entidades: (métrica, abreviatura)
ENTITY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("cyclomatic_complexity", "CC"),
    ("cognitive_complexity", "CogC"),
    ("nesting_depth", "Anid."),
    ("lines_of_code", "SLOC"),
    ("parameter_count", "Parám."),
    ("lcom4", "LCOM4"),
)

# Columnas que tienen sentido en una clase (el resto solo resumen sus métodos)
_CLASS_COLUMNS = frozenset({"lines_of_code", "lcom4"})

# Abreviaturas de las métricas de los puntos críticos
HOT_SPOT_LABELS = {
    "cyclomatic_complexity": "CC",
    "cognitive_complexity": "CogC",
    "lines_of_code": "SLOC",
}

RECOMMENDATION_GROUPS = ("Alta", "Media", "Baja", "General")

_PRIORITY_RE = re.compile(r"^Prioridad\s+(Alta|Media|Baja)\s*:\s*(.+)$", re.DOTALL)
_GENERAL_RE = re.compile(r"^Recomendación General\s*:\s*(.+)$", re.DOTALL)

_LEVEL_RANK = {"high": 1, "very_high": 2}


@dataclass
class EntityRow:
    """Fila de la tabla de entidades de un archivo."""

    name: str
    entity_type: str
    line: int | None
    depth: int
    values: dict[str, float | None]
    issues: dict[str, tuple[float, str]]

    @property
    def level(self) -> str | None:
        """Peor nivel de sus métricas (``high``/``very_high``) o None si no hay alertas."""
        levels = [level for _, level in self.issues.values()]
        return max(levels, key=_LEVEL_RANK.__getitem__) if levels else None


@dataclass
class FileRow:
    """Archivo analizado con sus métricas agregadas para la tabla y el detalle."""

    key: str
    rel_path: str
    anchor: str
    successful: bool
    sloc: int
    entities: list[EntityRow]
    module_metrics: dict[str, Any]
    errors: list[str]
    basic_ast_data: dict[str, Any] | None

    @property
    def issue_count(self) -> int:
        return sum(1 for entity in self.entities if entity.issues)

    @property
    def status(self) -> str:
        """``failed``, ``issues`` u ``ok``."""
        if not self.successful:
            return "failed"
        return "issues" if self.issue_count else "ok"

    def max_value(self, metric_name: str) -> float:
        """Máximo de una métrica entre sus entidades (0 si ninguna la tiene)."""
        values = [entity.values.get(metric_name) for entity in self.entities]
        return max((value for value in values if value is not None), default=0.0)


@dataclass
class HotSpot:
    """Función o método con los valores más altos de complejidad o tamaño."""

    name: str
    entity_type: str
    rel_path: str
    anchor: str
    line: int | None
    level: str | None
    metrics: dict[str, float]


@dataclass
class ScoreInfo:
    """Puntuación de calidad y datos para explicar cómo se calcula."""

    value: float
    profile: str
    multiplier: float
    analysis: str  # "basic" o "advanced"
    total_entities: int
    critical_errors: int


@dataclass
class ReportModel:
    """Todo lo que el renderizador necesita para pintar el reporte."""

    project_name: str
    timestamp: str
    score: ScoreInfo
    total_files: int
    successful_files: int
    failed_files: int
    sloc: int
    analysis_time_ms: float
    files: list[FileRow]
    tree: PackageNode
    hot_spots: list[HotSpot]
    recommendations: dict[str, list[str]]
    global_errors: list[str]
    project_metrics: dict[str, Any] = field(default_factory=dict)

    def issue_counts(self) -> tuple[int, int]:
        """(entidades cuyo peor nivel es alto, entidades con algún nivel muy alto)."""
        levels = [entity.level for row in self.files for entity in row.entities]
        return levels.count("high"), levels.count("very_high")

    def alerts_by_metric(self) -> list[tuple[str, int, int]]:
        """(métrica, entidades en nivel alto, entidades en nivel muy alto), de más a menos."""
        counts: dict[str, list[int]] = {}
        for file_row in self.files:
            for entity in file_row.entities:
                for metric_name, (_, level) in entity.issues.items():
                    bucket = counts.setdefault(metric_name, [0, 0])
                    bucket[_LEVEL_RANK[level] - 1] += 1
        ordered = sorted(counts.items(), key=lambda item: (item[1][1], item[1][0]), reverse=True)
        return [(name, high, very_high) for name, (high, very_high) in ordered]


def format_timestamp(value: str) -> str:
    """Fecha ISO del análisis como ``AAAA-MM-DD HH:MM``; otro texto se devuelve tal cual."""
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value


def strip_leading_icon(text: str) -> str:
    """Quita el emoji inicial (símbolos, selectores de variante, espacios) de un texto."""
    index = 0
    while index < len(text) and (
        text[index].isspace() or unicodedata.category(text[index]) in ("So", "Sk", "Mn", "Cf")
    ):
        index += 1
    return text[index:]


def parse_recommendation(text: str) -> tuple[str, str]:
    """Separa una recomendación en (prioridad, texto) sin el icono inicial."""
    text = strip_leading_icon(text)
    match = _PRIORITY_RE.match(text)
    if match:
        return match.group(1), match.group(2).strip()
    match = _GENERAL_RE.match(text)
    if match:
        return "General", match.group(1).strip()
    return "General", text.strip()


def group_recommendations(recommendations: list[str]) -> dict[str, list[str]]:
    """Agrupa las recomendaciones por prioridad, en el orden de ``RECOMMENDATION_GROUPS``."""
    groups: dict[str, list[str]] = {group: [] for group in RECOMMENDATION_GROUPS}
    for recommendation in recommendations:
        priority, text = parse_recommendation(str(recommendation))
        if text:
            groups[priority].append(text)
    return {group: items for group, items in groups.items() if items}


def _module_sloc(file_result: FileAnalysisResult) -> int:
    """SLOC del módulo, o sus líneas físicas si no hay métrica de tamaño."""
    metrics = file_result.module_metrics.metrics if file_result.module_metrics else {}
    loc = metrics.get("lines_of_code")
    if isinstance(loc, dict):
        loc = loc.get("total_sloc", loc.get("sloc"))
    if isinstance(loc, (int, float)) and not isinstance(loc, bool):
        return int(loc)
    return int(file_result.line_count)


def _file_sort_key(row: FileRow) -> tuple[str, int, str]:
    """Orden natural: por carpeta, ``__init__.py`` primero y después alfabético."""
    path = Path(row.rel_path)
    return (str(path.parent).lower(), 0 if path.name == "__init__.py" else 1, path.name.lower())


def _run_fields(results: ProjectAnalysisResult) -> dict[str, Any]:
    """Campos del ``ReportModel`` que salen directamente de los resultados."""
    stats = results.get_summary_stats()
    return {
        "project_name": str(results.project_name),
        "timestamp": format_timestamp(str(results.analysis_timestamp)),
        "total_files": stats["total_files"],
        "successful_files": stats["successful_files"],
        "failed_files": stats["failed_files"],
        "analysis_time_ms": float(results.analysis_time_ms),
        "global_errors": [str(error) for error in results.global_errors],
        "project_metrics": dict(results.project_metrics.metrics) if results.project_metrics else {},
    }


def _report_recommendations(
    quality_report: dict[str, Any] | None, advanced_report: dict[str, Any] | None
) -> dict[str, list[str]]:
    """Recomendaciones agrupadas del reporte que da la puntuación.

    Solo las de ese reporte: mezclar los dos repetía cada métrica con recuentos
    distintos (umbral medium frente a high).
    """
    return group_recommendations(
        collect_unique_recommendations(quality_report or advanced_report, None)
    )


class ReportModelBuilder:
    """Construye el ``ReportModel`` a partir de los resultados del análisis."""

    def __init__(self, processor: ResultsProcessor, formatter: HTMLFormatter):
        self.processor = processor
        self.formatter = formatter

    def build(
        self,
        results: ProjectAnalysisResult,
        quality_report: dict[str, Any] | None,
        advanced_report: dict[str, Any] | None,
    ) -> ReportModel:
        """Reúne en un ``ReportModel`` todo lo que se muestra en el reporte."""
        organizer = PackageOrganizer(results.root_path)
        files = self._build_files(results, organizer)
        return ReportModel(
            **_run_fields(results),
            score=self._build_score(results, quality_report, advanced_report),
            sloc=self._project_sloc(results, files),
            files=files,
            tree=organizer.organize_files_hierarchically(results.files),
            hot_spots=self._build_hot_spots(results, files),
            recommendations=_report_recommendations(quality_report, advanced_report),
        )

    def _build_files(
        self, results: ProjectAnalysisResult, organizer: PackageOrganizer
    ) -> list[FileRow]:
        classify = self.processor.build_issue_classifier()
        rows = []
        for key, file_result in results.files.items():
            rel_path = organizer.relative_path(key) or Path(key).name
            rows.append(
                FileRow(
                    key=key,
                    rel_path=rel_path,
                    anchor=f"file-{self.formatter.safe_id(rel_path)}",
                    successful=file_result.was_successful,
                    sloc=_module_sloc(file_result),
                    entities=self._build_entities(file_result, classify),
                    module_metrics=dict(file_result.module_metrics.metrics)
                    if file_result.module_metrics
                    else {},
                    errors=[str(error) for error in file_result.errors],
                    basic_ast_data=file_result.basic_ast_data,
                )
            )
        return sorted(rows, key=_file_sort_key)

    def _build_entities(
        self,
        file_result: FileAnalysisResult,
        classify: Callable[[EntityAnalysisResult], dict[str, tuple[float, str]]],
    ) -> list[EntityRow]:
        rows = []
        for entity in file_result.entities:
            rows.append(self._entity_row(entity, entity.name, 0, classify))
            rows.extend(
                self._entity_row(child, f"{entity.name}.{child.name}", 1, classify)
                for child in entity.children
            )
        return rows

    def _entity_row(
        self,
        entity: EntityAnalysisResult,
        name: str,
        depth: int,
        classify: Callable[[EntityAnalysisResult], dict[str, tuple[float, str]]],
    ) -> EntityRow:
        is_class = entity.entity_type == "class"
        values = {
            metric_name: None
            if is_class and metric_name not in _CLASS_COLUMNS
            else self.processor.get_metric_scalar(entity, metric_name)
            for metric_name, _ in ENTITY_COLUMNS
        }
        line = entity.source_info.get("line_start")
        return EntityRow(
            name=name,
            entity_type=entity.entity_type,
            line=line if isinstance(line, int) else None,
            depth=depth,
            values=values,
            issues=classify(entity),
        )

    def _build_hot_spots(
        self, results: ProjectAnalysisResult, files: list[FileRow]
    ) -> list[HotSpot]:
        by_key = {row.key: row for row in files}
        spots = []
        for spot in rank_hot_spots(self.processor, results, limit=10):
            row = by_key.get(str(spot.get("file_path")))
            spots.append(
                HotSpot(
                    name=str(spot["entity_name"]),
                    entity_type=str(spot["entity_type"]),
                    rel_path=row.rel_path if row else str(spot.get("file_path", "")),
                    anchor=row.anchor if row else "",
                    line=spot.get("line_start"),
                    level=self.formatter.interpret_level(
                        spot["metric"], spot["value"], spot["entity_type"]
                    ),
                    metrics=dict(spot["metrics"]),
                )
            )
        return spots

    def _build_score(
        self,
        results: ProjectAnalysisResult,
        quality_report: dict[str, Any] | None,
        advanced_report: dict[str, Any] | None,
    ) -> ScoreInfo:
        profile = str(self.processor.config.get("thresholds_profile", "normal"))
        critical = sum(
            1 for error in results.get_all_errors() if error.severity == ErrorSeverity.CRITICAL
        )
        try:
            multiplier = float(get_threshold_config().get_profile_multiplier(profile))
        except Exception:
            multiplier = 1.0
        if quality_report is not None:
            return ScoreInfo(
                value=float(quality_report.get("overall_quality_score", 0.0)),
                profile=profile,
                multiplier=multiplier,
                analysis="basic",
                total_entities=int(quality_report.get("total_entities", 0)),
                critical_errors=critical,
            )
        report = advanced_report or {}
        return ScoreInfo(
            value=float(report.get("overall_score", 0.0)),
            profile=profile,
            multiplier=multiplier,
            analysis="advanced",
            total_entities=int(report.get("total_entities_analyzed", 0)),
            critical_errors=critical,
        )

    @staticmethod
    def _project_sloc(results: ProjectAnalysisResult, files: list[FileRow]) -> int:
        metrics = results.project_metrics.metrics if results.project_metrics else {}
        loc = metrics.get("lines_of_code")
        if isinstance(loc, dict) and isinstance(loc.get("total_sloc"), (int, float)):
            return int(loc["total_sloc"])
        return sum(row.sloc for row in files)
