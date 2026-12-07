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
from pypex.reporters._labels import metric_abbreviation
from pypex.reporters._quality import (
    as_int,
    extract_overall_score,
    finite_issue_classifier,
    finite_or_none,
    is_finite_number,
    rank_hot_spots,
    select_recommendations,
)

from .html_formatter import HTMLFormatter
from .package_organizer import PackageNode, PackageOrganizer

# Columnas de métricas de la tabla de entidades: (métrica, abreviatura compartida)
ENTITY_COLUMNS: tuple[tuple[str, str], ...] = tuple(
    (name, metric_abbreviation(name))
    for name in (
        "cyclomatic_complexity",
        "cognitive_complexity",
        "nesting_depth",
        "lines_of_code",
        "parameter_count",
        "lcom4",
    )
)

# Columnas que tienen sentido en una clase (el resto solo resumen sus métodos)
_CLASS_COLUMNS = frozenset({"lines_of_code", "lcom4"})

RECOMMENDATION_GROUPS = ("Alta", "Media", "Baja", "General")

_PRIORITY_RE = re.compile(r"^Prioridad\s+(Alta|Media|Baja)\s*:\s*(.+)$", re.DOTALL)
_GENERAL_RE = re.compile(r"^Recomendación General\s*:\s*(.+)$", re.DOTALL)

_LEVEL_RANK = {"high": 1, "very_high": 2}

# Niveles de una métrica, de mejor a peor
LEVEL_ORDER = ("low", "medium", "high", "very_high")


@dataclass
class EntityRow:
    """Fila de la tabla de entidades de un archivo."""

    name: str
    entity_type: str
    line: int | None
    depth: int
    values: dict[str, float | None]
    issues: dict[str, tuple[float, str]]
    base_level: str = "low"  # peor nivel sin alertas: ``low`` o ``medium``

    @property
    def level(self) -> str | None:
        """Peor nivel de sus métricas (``high``/``very_high``) o None si no hay alertas."""
        levels = [level for _, level in self.issues.values()]
        return max(levels, key=_LEVEL_RANK.__getitem__) if levels else None

    @property
    def overall_level(self) -> str:
        """Nivel global de la entidad: el de sus alertas o, sin alertas, ``base_level``."""
        return self.level or self.base_level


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
    in_tree: bool = True  # False si el archivo queda fuera de la raíz del proyecto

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
    metrics: dict[str, float]  # de más a menos severa

    @property
    def severity(self) -> float:
        """Valor de su métrica más severa dividido por el umbral alto del perfil."""
        metric_name, value = next(iter(self.metrics.items()), ("", 0.0))
        return hot_spot_severity(metric_name, value) if metric_name else 0.0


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

    def level_distribution(self) -> dict[str, int]:
        """Número de entidades en cada nivel global (``low``...``very_high``)."""
        counts = dict.fromkeys(LEVEL_ORDER, 0)
        for file_row in self.files:
            for entity in file_row.entities:
                counts[entity.overall_level] = counts.get(entity.overall_level, 0) + 1
        return counts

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


def hot_spot_severity(metric_name: str, value: Any) -> float:
    """Valor de una métrica dividido por su umbral alto del perfil (mínimo 1).

    Es la misma normalización con la que ``rank_hot_spots`` ordena los puntos
    críticos: 1.0 significa «justo en el umbral alto». 0 si el dato no es válido.
    """
    if not is_finite_number(value):
        return 0.0
    try:
        high = float(get_threshold_config().get_thresholds(metric_name).get("high", 20.0))
    except Exception:
        high = 20.0
    if not is_finite_number(high):
        high = 20.0
    return float(value) / max(high, 1.0)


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
    return as_int(loc, default=as_int(file_result.line_count))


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

    La selección (``select_recommendations``) es la misma que en consola y JSON.
    """
    return group_recommendations(select_recommendations(quality_report, advanced_report))


def _resolved(path: Any) -> str | None:
    """Ruta absoluta normalizada con ``/``, o None si no se puede resolver."""
    try:
        return Path(path).resolve().as_posix()
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def _path_variants(path: Any, root: Path | None) -> list[str]:
    """Formas equivalentes de una ruta: tal cual, con ``/``, absoluta y bajo ``root``."""
    text = str(path)
    variants = [text, Path(text).as_posix(), _resolved(text)]
    if root is not None and not Path(text).is_absolute():
        variants.append(_resolved(Path(root) / text))
    return [variant for variant in variants if variant]


def _unique_anchor(candidates: list[str], used: set[str]) -> str:
    """Primer ancla libre de ``candidates``; si todas están usadas, la última numerada."""
    for anchor in candidates:
        if anchor not in used:
            used.add(anchor)
            return anchor
    base = candidates[-1]
    counter = 2
    while f"{base}-{counter}" in used:
        counter += 1
    used.add(f"{base}-{counter}")
    return f"{base}-{counter}"


def _line_number(value: Any) -> int | None:
    """``value`` si es un número de línea entero (no booleano); None en otro caso."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass(frozen=True)
class _FileLocation:
    """Ruta visible, ancla única y pertenencia al árbol de un archivo del reporte."""

    display: str
    anchor: str
    in_tree: bool


class _FileRowIndex:
    """Busca la fila de un archivo por su ruta, sea relativa o absoluta."""

    def __init__(self, files: list[FileRow], root: Path | None, organizer: PackageOrganizer | None):
        self._files = files
        self._root = root
        self._organizer = organizer
        self._by_path: dict[str, FileRow] = {}
        for file_row in files:
            for variant in _path_variants(file_row.key, root):
                self._by_path.setdefault(variant, file_row)

    def find(self, file_path: Any) -> FileRow | None:
        """Fila del archivo de ``file_path``; None si está vacío o no se encuentra."""
        if file_path is None or str(file_path) == "":
            return None
        for variant in _path_variants(file_path, self._root):
            if variant in self._by_path:
                return self._by_path[variant]
        return self._find_in_tree(str(file_path))

    def _find_in_tree(self, file_path: str) -> FileRow | None:
        """Fila del árbol con la misma ruta relativa a la raíz que ``file_path``."""
        rel_path = self._organizer.relative_path(file_path) if self._organizer else None
        if not rel_path:
            return None
        return next((row for row in self._files if row.in_tree and row.rel_path == rel_path), None)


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
            hot_spots=self._build_hot_spots(results, files, organizer),
            recommendations=_report_recommendations(quality_report, advanced_report),
        )

    def _build_files(
        self, results: ProjectAnalysisResult, organizer: PackageOrganizer
    ) -> list[FileRow]:
        classify = finite_issue_classifier(self.processor)
        used_anchors: set[str] = set()
        # Primero los archivos del árbol: conservan el ancla de su ruta relativa
        ordered = sorted(
            results.files.items(), key=lambda item: organizer.relative_path(item[0]) is None
        )
        rows = [
            self._file_row(
                key, file_result, self._file_location(key, organizer, used_anchors), classify
            )
            for key, file_result in ordered
        ]
        return sorted(rows, key=_file_sort_key)

    def _file_location(
        self, key: str, organizer: PackageOrganizer, used_anchors: set[str]
    ) -> _FileLocation:
        """Ruta visible y ancla (única entre ``used_anchors``) del archivo ``key``."""
        # Fuera de la raíz se muestra la ruta completa: dos archivos con el mismo
        # nombre en carpetas distintas no deben confundirse ni compartir ancla
        display = organizer.display_path(key)
        anchor = _unique_anchor(
            [
                f"file-{self.formatter.safe_id(display)}",
                f"file-{self.formatter.safe_id(str(key))}",
            ],
            used_anchors,
        )
        return _FileLocation(
            display=display, anchor=anchor, in_tree=organizer.relative_path(key) is not None
        )

    def _file_row(
        self,
        key: str,
        file_result: FileAnalysisResult,
        location: _FileLocation,
        classify: Callable[[EntityAnalysisResult], dict[str, tuple[float, str]]],
    ) -> FileRow:
        return FileRow(
            key=key,
            rel_path=location.display,
            anchor=location.anchor,
            successful=file_result.was_successful,
            sloc=_module_sloc(file_result),
            entities=self._build_entities(file_result, classify),
            module_metrics=dict(file_result.module_metrics.metrics)
            if file_result.module_metrics
            else {},
            errors=[str(error) for error in file_result.errors],
            basic_ast_data=file_result.basic_ast_data,
            in_tree=location.in_tree,
        )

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
            else finite_or_none(self.processor.get_metric_scalar(entity, metric_name))
            for metric_name, _ in ENTITY_COLUMNS
        }
        return EntityRow(
            name=name,
            entity_type=entity.entity_type,
            line=_line_number(entity.source_info.get("line_start")),
            depth=depth,
            values=values,
            issues=classify(entity),
            base_level=self._base_level(values, entity.entity_type),
        )

    def _base_level(self, values: dict[str, float | None], entity_type: str) -> str:
        """``medium`` si alguna métrica pasa del nivel bajo; si no, ``low``.

        Las alertas (``high``/``very_high``) las decide el clasificador de problemas,
        el mismo que la puntuación; aquí solo se distingue el resto.
        """
        for metric_name, value in values.items():
            level = (
                None
                if value is None
                else self.formatter.interpret_level(metric_name, value, entity_type)
            )
            if level not in (None, "low"):
                return "medium"
        return "low"

    def _build_hot_spots(
        self,
        results: ProjectAnalysisResult,
        files: list[FileRow],
        organizer: PackageOrganizer | None = None,
    ) -> list[HotSpot]:
        root = Path(results.root_path) if results.root_path is not None else None
        index = _FileRowIndex(files, root, organizer)
        return [
            self._hot_spot(spot, index.find(spot.get("file_path")))
            for spot in rank_hot_spots(self.processor, results, limit=10)
        ]

    def _hot_spot(self, spot: dict[str, Any], row: FileRow | None) -> HotSpot:
        """Punto crítico enlazado a la fila de su archivo (si se encuentra)."""
        return HotSpot(
            name=str(spot["entity_name"]),
            entity_type=str(spot["entity_type"]),
            rel_path=row.rel_path if row else str(spot.get("file_path") or ""),
            anchor=row.anchor if row else "",
            line=_line_number(spot.get("line_start")),
            level=self.formatter.interpret_level(
                spot["metric"], spot["value"], spot["entity_type"]
            ),
            metrics=dict(spot["metrics"]),
        )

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
        if not is_finite_number(multiplier):
            multiplier = 1.0
        value = extract_overall_score(quality_report, advanced_report)
        if quality_report is not None:
            return ScoreInfo(
                value=value,
                profile=profile,
                multiplier=multiplier,
                analysis="basic",
                total_entities=as_int(quality_report.get("total_entities", 0)),
                critical_errors=critical,
            )
        report = advanced_report or {}
        return ScoreInfo(
            value=value,
            profile=profile,
            multiplier=multiplier,
            analysis="advanced",
            total_entities=as_int(report.get("total_entities_analyzed", 0)),
            critical_errors=critical,
        )

    @staticmethod
    def _project_sloc(results: ProjectAnalysisResult, files: list[FileRow]) -> int:
        metrics = results.project_metrics.metrics if results.project_metrics else {}
        loc = metrics.get("lines_of_code")
        if isinstance(loc, dict) and is_finite_number(loc.get("total_sloc")):
            return int(loc["total_sloc"])
        return sum(row.sloc for row in files)
