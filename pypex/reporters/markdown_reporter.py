"""Markdown Reporter para PyPex - Resumen en GitHub-Flavored Markdown.

Pensado para comentarios de *pull request* y para ``$GITHUB_STEP_SUMMARY``: una cabecera
con la puntuación de calidad y los totales, una tabla con los puntos críticos y secciones
plegables (``<details>``) con los archivos con problemas y las recomendaciones.

Usa los mismos criterios que la consola, el JSON y el HTML: la puntuación sale de
``resolve_quality_reports``, los puntos críticos de ``rank_hot_spots`` y los problemas
de cada archivo de ``finite_issue_classifier``.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pypex import __version__
from pypex.core.results import EntityAnalysisResult, FileAnalysisResult, ProjectAnalysisResult
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters._console_files import analyze_file_issues
from pypex.reporters._console_sections import QUALITY_LEVEL_LABELS
from pypex.reporters._labels import metric_abbreviation
from pypex.reporters._quality import (
    IssueClassifier,
    QualityReport,
    extract_overall_score,
    finite_issue_classifier,
    format_score,
    get_quality_level,
    is_finite_number,
    metric_scalar,
    rank_hot_spots,
    resolve_quality_reports,
    select_recommendations,
)
from pypex.reporters.sarif_reporter import format_metric_value, iter_analyzed_entities
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

__all__ = ["MarkdownReporter", "escape_markdown", "markdown_code"]

# Nivel de calidad -> (emoji de estado, color del badge de shields.io)
QUALITY_STYLES: dict[str, tuple[str, str]] = {
    "excellent": ("🟢", "brightgreen"),
    "good": ("🟢", "green"),
    "fair": ("🟡", "yellow"),
    "poor": ("🟠", "orange"),
    "critical": ("🔴", "red"),
    "unknown": ("⚪", "lightgrey"),
}

# Columnas de métricas de la tabla de puntos críticos
HOT_SPOT_COLUMNS: tuple[str, ...] = (
    "cyclomatic_complexity",
    "cognitive_complexity",
    "lines_of_code",
    "nesting_depth",
)

_ENTITY_LABELS = {"function": "función", "method": "método", "class": "clase", "module": "módulo"}
_SLOC_KEYS = ("total_sloc", "total", "sum", "total_loc")
_HOT_SPOTS_TITLE = "### 🔥 Puntos críticos"

# Archivo y entidad del análisis que corresponden a un punto crítico
_LocatedEntity = tuple[FileAnalysisResult, EntityAnalysisResult]
# Fila de archivos con problemas: (orden, ruta, estado, problemas); los fallidos van antes
_ProblemRow = tuple[int, str, str, str]

# Signos con significado en Markdown en línea (se escapan con ``\``). Los paréntesis y el
# ``!`` solo forman enlaces o imágenes junto a ``[``/``]``, que ya se escapan.
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]|~<>])")
# Marcadores de bloque al principio de un texto (encabezado, lista, regla horizontal...)
_BLOCK_MARKER = re.compile(r"^(\d+)([.)])|^([#=+-])")


def escape_markdown(text: Any, *, block: bool = False) -> str:
    """Texto literal para Markdown: sin formato accidental ni celdas rotas por ``|``.

    Escapa los signos que GFM interpreta en línea, convierte ``&`` en entidad y junta
    las líneas en una (una celda de tabla o un elemento de lista no admiten saltos de
    línea). Con ``block`` escapa además un marcador de bloque inicial (``#``, ``-``,
    ``1.``...), necesario cuando el texto empieza una línea o un elemento de lista.
    """
    value = " ".join(str(text).split())
    value = _MARKDOWN_SPECIAL.sub(r"\\\1", value.replace("&", "&amp;"))
    if not block:
        return value
    return _BLOCK_MARKER.sub(lambda m: f"{m[1]}\\{m[2]}" if m[1] else f"\\{m[3]}", value, count=1)


def markdown_code(text: Any, *, in_table: bool = True) -> str:
    """``text`` como código en línea, con una valla más larga que sus acentos graves.

    Dentro de una tabla GFM el ``|`` corta la celda incluso en un código en línea, así
    que se escapa como ``\\|`` (GFM lo muestra como ``|``).
    """
    value = " ".join(str(text).split())
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    fence = "`" * (longest + 1)
    if in_table:
        value = value.replace("|", "\\|")
    padding = " " if value.startswith("`") or value.endswith("`") else ""
    return f"{fence}{padding}{value}{padding}{fence}"


def quality_badge(score: float) -> str:
    """Badge estático de shields.io con la puntuación (``N/D`` si no hay puntuación)."""
    _, color = QUALITY_STYLES[get_quality_level(score)]
    label = quote(f"{format_score(score)}/100", safe="")
    alt = escape_markdown(f"Calidad PyPex {format_score(score)}/100")
    return f"![{alt}](https://img.shields.io/badge/calidad-{label}-{color})"


class MarkdownReporter:
    """Generador de reportes Markdown (GFM) para PyPex.

    Attributes:
        output_path: Ruta donde se escribe el reporte.
        hot_spot_limit: Número máximo de puntos críticos en la tabla.
        include_badge: Si se añade el badge de calidad de shields.io.
        base_path: Directorio respecto al que se muestran las rutas. Por defecto, el
            directorio de trabajo; las rutas fuera de él se muestran respecto a la raíz
            del proyecto analizado.
    """

    def __init__(
        self,
        output_path: str | Path = "pypex_report.md",
        hot_spot_limit: int = 10,
        include_badge: bool = True,
        base_path: str | Path | None = None,
    ):
        self.output_path = output_path
        self.hot_spot_limit = max(int(hot_spot_limit), 0)
        self.include_badge = include_badge
        self.base_path = Path(base_path) if base_path is not None else None
        self.processor = ResultsProcessor()

    # --- API pública -------------------------------------------------------------------

    def generate_report(self, analysis_results: ProjectAnalysisResult) -> None:
        """Genera el reporte y lo escribe en ``output_path``.

        Raises:
            OSError: Si no se puede crear el directorio padre o escribir el archivo.
        """
        try:
            content = self.build_markdown(analysis_results)
            path = Path(self.output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            logger.info(f"Reporte Markdown generado exitosamente en: {path.resolve()}")
        except Exception as e:
            logger.error(f"Error al generar el reporte Markdown: {e}", exc_info=True)
            raise

    def build_markdown(self, analysis_results: ProjectAnalysisResult) -> str:
        """Documento Markdown completo (termina en un único salto de línea)."""
        quality_report, advanced_report = resolve_quality_reports(self.processor, analysis_results)
        score = extract_overall_score(quality_report, advanced_report)
        sections = [
            self._header(analysis_results, score),
            self._hot_spots(analysis_results),
            self._problem_files(analysis_results),
            self._recommendations(quality_report, advanced_report),
            self._footer(),
        ]
        return "\n\n".join(section for section in sections if section).rstrip() + "\n"

    # --- Secciones ---------------------------------------------------------------------

    def _header(self, results: ProjectAnalysisResult, score: float) -> str:
        level = get_quality_level(score)
        emoji, _ = QUALITY_STYLES[level]
        stats = results.get_summary_stats()
        lines = [f"## 📊 PyPex · {escape_markdown(results.project_name)}", ""]
        if self.include_badge:
            lines += [quality_badge(score), ""]

        files_text = f"{stats['total_files']} analizados · {stats['successful_files']} correctos"
        if stats["failed_files"]:
            files_text += f" · ❌ {stats['failed_files']} con errores"
        lines_text = f"{stats['total_lines_of_code']:,} líneas"
        sloc = _project_sloc(results)
        if sloc is not None:
            lines_text += f" · {int(sloc):,} SLOC"

        lines += [
            "| | |",
            "|:--|:--|",
            f"| **Calidad** | {emoji} {format_score(score)}/100 · "
            f"{QUALITY_LEVEL_LABELS.get(level, level)} |",
            f"| **Archivos** | {files_text} |",
            f"| **Código** | {lines_text} |",
            f"| **Tiempo de análisis** | {_format_seconds(results.analysis_time_ms)} |",
        ]
        if not stats["total_files"]:
            lines += ["", "> [!NOTE]", "> No se encontraron archivos Python que analizar."]
        return "\n".join(lines)

    def _hot_spots(self, results: ProjectAnalysisResult) -> str:
        if self.hot_spot_limit == 0:
            return ""
        spots = self._ranked_hot_spots(results)
        if not spots:
            return f"{_HOT_SPOTS_TITLE}\n\nNo hay funciones ni métodos destacables. 🎉"
        entities = _entities_by_location(results)
        rows = (
            self._hot_spot_row(position, spot, entities.get(_spot_location_key(spot)), results)
            for position, spot in enumerate(spots, start=1)
        )
        return "\n".join([_HOT_SPOTS_TITLE, "", *_hot_spots_header(), *rows])

    def _ranked_hot_spots(self, results: ProjectAnalysisResult) -> list[dict[str, Any]]:
        """Puntos críticos ordenados, o lista vacía si no se pueden calcular."""
        try:
            return rank_hot_spots(self.processor, results, self.hot_spot_limit)
        except Exception as e:
            logger.warning(f"No se pudieron calcular los puntos críticos: {e}")
            return []

    def _hot_spot_row(
        self,
        position: int,
        spot: dict[str, Any],
        match: _LocatedEntity | None,
        results: ProjectAnalysisResult,
    ) -> str:
        """Fila de la tabla de puntos críticos (``match`` es la entidad del análisis)."""
        file_result, entity = match or (None, None)
        entity_type = _ENTITY_LABELS.get(spot.get("entity_type", ""), spot.get("entity_type"))
        values = [self._metric_cell(entity, metric_name, spot) for metric_name in HOT_SPOT_COLUMNS]
        return _table_row(
            [
                str(position),
                f"{markdown_code(spot.get('entity_name'))} "
                f"<sub>{escape_markdown(entity_type)}</sub>",
                markdown_code(self._spot_location(spot, file_result, results)),
                *values,
            ]
        )

    def _spot_location(
        self,
        spot: dict[str, Any],
        file_result: FileAnalysisResult | None,
        results: ProjectAnalysisResult,
    ) -> str:
        """Ruta mostrada del punto crítico con su línea, si se conoce."""
        location = self._display_path(str(spot.get("file_path")), file_result, results)
        line_start: Any = spot.get("line_start")
        return f"{location}:{int(line_start)}" if is_finite_number(line_start) else location

    def _metric_cell(
        self, entity: EntityAnalysisResult | None, metric_name: str, spot: dict[str, Any]
    ) -> str:
        value: Any = spot.get("metrics", {}).get(metric_name)
        if entity is not None:
            value = self.processor.get_metric_scalar(entity, metric_name)
        if not is_finite_number(value):
            return "—"
        text = format_metric_value(float(value))
        return f"**{text}**" if metric_name == spot.get("metric") else text

    def _problem_files(self, results: ProjectAnalysisResult) -> str:
        rows = self._problem_rows(results)
        if not rows:
            return ""
        lines = [
            "<details>",
            f"<summary>📁 Archivos con problemas ({len(rows)})</summary>",
            "",
            "| Archivo | Estado | Problemas |",
            "|:--|:--|:--|",
            *(_table_row(row[1:]) for row in rows),
            "",
            "</details>",
        ]
        return "\n".join(lines)

    def _problem_rows(self, results: ProjectAnalysisResult) -> list[_ProblemRow]:
        """Filas de los archivos fallidos o con problemas, primero los fallidos."""
        try:
            classify = finite_issue_classifier(self.processor)
        except Exception as e:
            logger.warning(f"No se pudieron clasificar los problemas por archivo: {e}")
            return []
        rows = (
            _problem_row(
                markdown_code(self._display_path(file_key, file_result, results)),
                file_result,
                classify,
            )
            for file_key, file_result in results.files.items()
        )
        return sorted((row for row in rows if row is not None), key=lambda row: row[:2])

    @staticmethod
    def _recommendations(
        quality_report: QualityReport | None, advanced_report: QualityReport | None
    ) -> str:
        recommendations = select_recommendations(quality_report, advanced_report)
        if not recommendations:
            return ""
        return "\n".join(
            [
                "<details>",
                f"<summary>💡 Recomendaciones ({len(recommendations)})</summary>",
                "",
                *(f"- {escape_markdown(item, block=True)}" for item in recommendations),
                "",
                "</details>",
            ]
        )

    @staticmethod
    def _footer() -> str:
        from pypex.metrics.thresholds import get_threshold_config

        try:
            profile = get_threshold_config().active_profile
        except Exception:
            profile = "desconocido"
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        return (
            f"<sub>Generado por PyPex {escape_markdown(__version__)} · "
            f"perfil de umbrales {escape_markdown(profile)} · {timestamp}</sub>"
        )

    # --- Rutas -------------------------------------------------------------------------

    def _display_path(
        self,
        file_key: str,
        file_result: FileAnalysisResult | None,
        results: ProjectAnalysisResult,
    ) -> str:
        """Ruta POSIX relativa a ``base_path`` o, si no cabe, a la raíz del proyecto."""
        path = Path(file_result.file_path) if file_result is not None else Path(file_key)
        if not path.is_absolute():
            return path.as_posix()
        base = (self.base_path or Path.cwd()).resolve()
        candidates = [base]
        if results.root_path is not None:
            root = Path(results.root_path).resolve()
            candidates.append(root.parent if root.is_file() else root)
        resolved = path.resolve()
        for candidate in candidates:
            if resolved.is_relative_to(candidate):
                return resolved.relative_to(candidate).as_posix()
        return resolved.as_posix()


def _hot_spots_header() -> list[str]:
    """Cabecera y alineación de la tabla de puntos críticos."""
    header_cells = ["#", "Entidad", "Ubicación", *map(metric_abbreviation, HOT_SPOT_COLUMNS)]
    alignment = ["--:", ":--", ":--", *(["--:"] * len(HOT_SPOT_COLUMNS))]
    return [
        _table_row(escape_markdown(cell) for cell in header_cells),
        "|" + "|".join(alignment) + "|",
    ]


def _spot_location_key(spot: dict[str, Any]) -> tuple[Any, ...]:
    """Clave ``(archivo, línea, nombre)`` con la que se busca la entidad de un punto crítico."""
    return (spot.get("file_path"), spot.get("line_start"), spot.get("entity_name"))


def _entities_by_location(
    results: ProjectAnalysisResult,
) -> dict[tuple[Any, ...], _LocatedEntity]:
    """Entidades analizadas indexadas por ``(archivo, línea, nombre)``."""
    return {
        (file_key, entity.source_info.get("line_start"), name): (file_result, entity)
        for file_key, file_result, entity, name in iter_analyzed_entities(results)
    }


def _problem_row(
    path: str, file_result: FileAnalysisResult, classify: IssueClassifier
) -> _ProblemRow | None:
    """Fila de un archivo fallido o con problemas, o None si no tiene ninguno."""
    if not file_result.was_successful:
        messages = [str(error.message) for error in file_result.errors]
        return (0, path, "❌ Error", _join_items(messages or ["No se pudo analizar"]))
    issues = analyze_file_issues(file_result, classify)
    return (1, path, "⚠️ Con problemas", _join_items(issues)) if issues else None


def _table_row(cells: Any) -> str:
    return "| " + " | ".join(cells) + " |"


def _join_items(items: list[str], limit: int = 5) -> str:
    """Elementos escapados separados por ``<br>``, con el recuento de los omitidos."""
    shown = [escape_markdown(item) for item in items[:limit]]
    if len(items) > limit:
        shown.append(f"_… y {len(items) - limit} más_")
    return "<br>".join(shown)


def _project_sloc(results: ProjectAnalysisResult) -> int | float | None:
    if results.project_metrics is None:
        return None
    value = results.project_metrics.metrics.get("lines_of_code")
    return metric_scalar(value, _SLOC_KEYS) if value is not None else None


def _format_seconds(milliseconds: Any) -> str:
    if not is_finite_number(milliseconds):
        return "N/D"
    return f"{float(milliseconds) / 1000:.2f} s"
