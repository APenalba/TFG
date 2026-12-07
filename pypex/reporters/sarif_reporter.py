"""SARIF Reporter para PyPex - Exporta los hallazgos en formato SARIF 2.1.0.

SARIF (*Static Analysis Results Interchange Format*) es el formato que entienden GitHub
Code Scanning, Azure DevOps y la mayoría de editores. Cada métrica registrada en
``MetricsRegistry`` es una regla (``pypex/<métrica>``) y cada métrica de una entidad que
alcanza el nivel mínimo es un resultado:

==============  ==========================  =============
Nivel PyPex     Umbral alcanzado            Nivel SARIF
==============  ==========================  =============
``very_high``   ``high``                    ``error``
``high``        ``medium``                  ``warning``
``medium``      ``low``                     ``note``
==============  ==========================  =============

Los umbrales son los del perfil activo y por tipo de entidad, los mismos que usan los
scores y el resto de reporters. Los archivos que no se pudieron analizar se informan con
la regla ``pypex/parse-error`` y nivel ``error``.

La salida es JSON estricto (RFC 8259): los ``NaN`` e infinitos nunca llegan al archivo.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from pypex import __version__
from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters._json_analysis import json_default, strict_json
from pypex.reporters._labels import metric_display_name
from pypex.reporters._quality import finite_or_none
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

__all__ = ["SARIF_SCHEMA", "SARIF_VERSION", "SARIFReporter", "iter_analyzed_entities"]

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
INFORMATION_URI = "https://github.com/APenalba/pypex"
RULE_PREFIX = "pypex/"
PARSE_ERROR_RULE_ID = f"{RULE_PREFIX}parse-error"
SRCROOT = "%SRCROOT%"

# Niveles PyPex de menor a mayor gravedad, con el umbral que hay que alcanzar y el nivel SARIF
LEVELS: tuple[str, ...] = ("medium", "high", "very_high")
_LEVEL_THRESHOLD = {"medium": "low", "high": "medium", "very_high": "high"}
SARIF_LEVELS = {"medium": "note", "high": "warning", "very_high": "error"}
_LEVEL_LABELS = {"medium": "media", "high": "alta", "very_high": "muy alta"}

_ENTITY_LABELS = {
    "function": "la función",
    "method": "el método",
    "class": "la clase",
    "module": "el módulo",
}

# Tipo de entidad de PyPex -> ``kind`` de una ubicación lógica SARIF
_LOGICAL_KINDS = {"function": "function", "method": "member", "class": "type", "module": "module"}


def metric_rule_id(metric_name: str) -> str:
    """Identificador SARIF de la regla de ``metric_name``."""
    return f"{RULE_PREFIX}{metric_name}"


def format_metric_value(value: float) -> str:
    """Valor legible: entero si no tiene decimales; si no, con dos decimales como máximo."""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


class SARIFReporter:
    """Generador de reportes SARIF 2.1.0 para PyPex.

    Attributes:
        output_path: Ruta donde se escribe el reporte.
        min_level: Nivel PyPex mínimo para emitir un resultado (``"medium"``,
            ``"high"`` o ``"very_high"``).
        base_path: Directorio respecto al que se escriben las rutas de los archivos
            (``%SRCROOT%``). Por defecto, el directorio de trabajo al generar el
            reporte, que en CI es la raíz del repositorio.
    """

    def __init__(
        self,
        output_path: str | Path = "pypex_report.sarif",
        min_level: str = "medium",
        base_path: str | Path | None = None,
    ):
        if min_level not in LEVELS:
            raise ValueError(
                f"Nivel mínimo no válido: {min_level!r}. Niveles disponibles: {', '.join(LEVELS)}"
            )
        self.output_path = output_path
        self.min_level = min_level
        self.base_path = Path(base_path) if base_path is not None else None
        self.processor = ResultsProcessor()

    # --- API pública -------------------------------------------------------------------

    def generate_report(
        self, analysis_results: ProjectAnalysisResult, pretty_print: bool = True
    ) -> None:
        """Genera el reporte SARIF y lo escribe en ``output_path``.

        Raises:
            OSError: Si no se puede crear el directorio padre o escribir el archivo.
        """
        try:
            content = self.to_json(analysis_results, pretty_print=pretty_print)
            path = Path(self.output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            logger.info(f"Reporte SARIF generado exitosamente en: {path.resolve()}")
        except Exception as e:
            logger.error(f"Error al generar el reporte SARIF: {e}", exc_info=True)
            raise

    def to_json(self, analysis_results: ProjectAnalysisResult, pretty_print: bool = True) -> str:
        """Reporte SARIF como texto JSON estricto (sin ``NaN`` ni infinitos)."""
        return json.dumps(
            strict_json(self.build_sarif(analysis_results)),
            indent=2 if pretty_print else None,
            ensure_ascii=False,
            allow_nan=False,
            default=json_default,
        )

    def build_sarif(self, analysis_results: ProjectAnalysisResult) -> dict[str, Any]:
        """Documento SARIF 2.1.0 completo como diccionario."""
        base = self._resolve_base()
        rules = self._build_rules()
        rule_index = {rule["id"]: index for index, rule in enumerate(rules)}

        results = [
            *self._metric_results(analysis_results, base),
            *self._parse_error_results(analysis_results, base),
        ]
        for result in results:
            index = rule_index.get(result["ruleId"])
            if index is not None:
                result["ruleIndex"] = index

        run: dict[str, Any] = {
            "tool": {
                "driver": {
                    "name": "PyPex",
                    "version": __version__,
                    "informationUri": INFORMATION_URI,
                    "rules": rules,
                }
            },
            "originalUriBaseIds": {SRCROOT: {"uri": base.as_uri().rstrip("/") + "/"}},
            "invocations": [self._invocation(analysis_results)],
            "results": results,
            "properties": {
                "projectName": analysis_results.project_name,
                "minLevel": self.min_level,
            },
        }
        return {"$schema": SARIF_SCHEMA, "version": SARIF_VERSION, "runs": [run]}

    # --- Reglas ------------------------------------------------------------------------

    @staticmethod
    def _registered_metrics() -> list[Any]:
        from pypex.metrics.registry import get_registry

        try:
            return list(get_registry().get_all_metrics_instances())
        except Exception as e:
            logger.warning(f"No se pudo consultar el registro de métricas: {e}")
            return []

    def _build_rules(self) -> list[dict[str, Any]]:
        """Una regla por métrica registrada, más la de errores de parseo."""
        rules: list[dict[str, Any]] = []
        for metric in self._registered_metrics():
            name = str(metric.name)
            description = str(getattr(metric, "description", "") or "").strip()
            display_name = metric_display_name(name)
            rules.append(
                {
                    "id": metric_rule_id(name),
                    "name": name,
                    "shortDescription": {"text": display_name},
                    "fullDescription": {"text": description or display_name},
                    "defaultConfiguration": {"level": "warning"},
                    "helpUri": INFORMATION_URI,
                    "properties": {"tags": ["maintainability", "complexity"]},
                }
            )
        rules.append(
            {
                "id": PARSE_ERROR_RULE_ID,
                "name": "parse-error",
                "shortDescription": {"text": "Archivo no analizable"},
                "fullDescription": {
                    "text": "PyPex no pudo leer o parsear el archivo, así que no tiene métricas."
                },
                "defaultConfiguration": {"level": "error"},
                "helpUri": INFORMATION_URI,
                "properties": {"tags": ["correctness"]},
            }
        )
        return rules

    # --- Resultados de métricas --------------------------------------------------------

    def classify_entities(
        self, analysis_results: ProjectAnalysisResult
    ) -> dict[int, dict[str, tuple[float, str]]]:
        """Nivel PyPex de cada métrica de cada entidad que alcanza ``min_level``.

        Returns:
            ``{id(entidad): {métrica: (valor, nivel)}}``; el nivel es el más grave que
            alcanza la entidad en esa métrica (``medium``, ``high`` o ``very_high``).
        """
        levels = LEVELS[LEVELS.index(self.min_level) :]
        metric_names = [str(metric.name) for metric in self._registered_metrics()]
        classified: dict[int, dict[str, tuple[float, str]]] = {}
        for level in levels:  # de menor a mayor: el último nivel alcanzado prevalece
            for metric_name in metric_names:
                for entity in self._entities_reaching(analysis_results, metric_name, level):
                    value = self.processor.get_metric_scalar(entity, metric_name)
                    if value is not None and math.isfinite(value):
                        classified.setdefault(id(entity), {})[metric_name] = (value, level)
        return classified

    def _entities_reaching(
        self, analysis_results: ProjectAnalysisResult, metric_name: str, level: str
    ) -> list[EntityAnalysisResult]:
        try:
            return self.processor.get_entities_by_threshold_level(
                analysis_results, metric_name, _LEVEL_THRESHOLD[level]
            )
        except Exception as e:
            logger.warning(f"No se pudieron evaluar los umbrales de {metric_name}: {e}")
            return []

    def _metric_results(
        self, analysis_results: ProjectAnalysisResult, base: Path
    ) -> list[dict[str, Any]]:
        classified = self.classify_entities(analysis_results)
        if not classified:
            return []
        results: list[dict[str, Any]] = []
        for file_key, file_result, entity, name in iter_analyzed_entities(analysis_results):
            issues = classified.get(id(entity))
            if not issues:
                continue
            location = _EntityLocation(
                file_result, entity, name, self._artifact_location(file_key, file_result, base)
            )
            for metric_name in sorted(issues):
                value, level = issues[metric_name]
                results.append(self._metric_result(location, metric_name, value, level))
        return sorted(results, key=_result_sort_key)

    @staticmethod
    def _metric_result(
        location: _EntityLocation, metric_name: str, value: float, level: str
    ) -> dict[str, Any]:
        entity = location.entity
        message = (
            f"{metric_display_name(metric_name)} = {format_metric_value(value)} en "
            f"{_ENTITY_LABELS.get(entity.entity_type, entity.entity_type)} '{location.name}' "
            f"(nivel {_LEVEL_LABELS[level]})."
        )
        return {
            "ruleId": metric_rule_id(metric_name),
            "level": SARIF_LEVELS[level],
            "message": {"text": message},
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": location.artifact,
                        "region": _region(entity.source_info),
                    },
                    "logicalLocations": [location.logical_location()],
                }
            ],
            "properties": {
                "metric": metric_name,
                "value": value,
                "pypexLevel": level,
                "entityType": entity.entity_type,
            },
        }

    # --- Errores de análisis -----------------------------------------------------------

    def _parse_error_results(
        self, analysis_results: ProjectAnalysisResult, base: Path
    ) -> list[dict[str, Any]]:
        """Un resultado ``error`` por cada error grave de un archivo no analizado."""
        results: list[dict[str, Any]] = []
        for file_key, file_result in sorted(analysis_results.files.items()):
            if file_result.was_successful:
                continue
            artifact = self._artifact_location(file_key, file_result, base)
            errors = [e for e in file_result.errors if e.severity >= ErrorSeverity.ERROR]
            if not errors:  # no debería ocurrir, pero el archivo falló igualmente
                errors = [
                    AnalysisError(
                        message="El archivo no se pudo analizar.",
                        severity=ErrorSeverity.ERROR,
                        component="analyzer",
                    )
                ]
            for error in errors:
                results.append(
                    {
                        "ruleId": PARSE_ERROR_RULE_ID,
                        "level": "error",
                        "message": {"text": _error_message(error)},
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": artifact,
                                    "region": {"startLine": _positive_line(error.line_number)},
                                }
                            }
                        ],
                        "properties": {
                            "component": error.component,
                            "severity": error.severity.value,
                        },
                    }
                )
        return results

    @staticmethod
    def _invocation(analysis_results: ProjectAnalysisResult) -> dict[str, Any]:
        """Ejecución de la herramienta, con los errores globales como notificaciones."""
        notifications = [
            {
                "level": "error" if error.severity >= ErrorSeverity.ERROR else "warning",
                "message": {"text": _error_message(error)},
                "descriptor": {"id": f"{RULE_PREFIX}{error.component}"},
            }
            for error in analysis_results.global_errors
        ]
        invocation: dict[str, Any] = {
            "executionSuccessful": not any(
                error.severity >= ErrorSeverity.CRITICAL for error in analysis_results.global_errors
            ),
        }
        if notifications:
            invocation["toolExecutionNotifications"] = notifications
        return invocation

    # --- Rutas -------------------------------------------------------------------------

    def _resolve_base(self) -> Path:
        base = self.base_path if self.base_path is not None else Path.cwd()
        return base.resolve()

    @staticmethod
    def _artifact_location(
        file_key: str, file_result: FileAnalysisResult, base: Path
    ) -> dict[str, Any]:
        """``artifactLocation`` del archivo: relativa a ``%SRCROOT%`` siempre que se pueda.

        Una ruta relativa se toma tal cual (ya es relativa a la raíz); una absoluta se
        expresa respecto a ``base`` y, si queda fuera de ella, como URI ``file://``.
        """
        path = Path(file_result.file_path) if file_result.file_path else Path(file_key)
        if not path.is_absolute():
            relative = PurePosixPath(path.as_posix())
            return {"uri": _uri_path(relative), "uriBaseId": SRCROOT}
        try:
            relative = PurePosixPath(path.resolve().relative_to(base).as_posix())
        except ValueError:
            return {"uri": path.resolve().as_uri()}
        return {"uri": _uri_path(relative), "uriBaseId": SRCROOT}


def _result_sort_key(result: dict[str, Any]) -> tuple[Any, ...]:
    """Orden estable de los resultados: archivo, línea de inicio y regla."""
    physical = result["locations"][0]["physicalLocation"]
    return (physical["artifactLocation"]["uri"], physical["region"]["startLine"], result["ruleId"])


@dataclass(frozen=True)
class _EntityLocation:
    """Entidad con alertas: su archivo, su nombre mostrado y su ``artifactLocation``.

    ``name`` lleva delante el nombre del padre en los métodos (``Clase.metodo``).
    """

    file_result: FileAnalysisResult
    entity: EntityAnalysisResult
    name: str
    artifact: dict[str, Any]

    def logical_location(self) -> dict[str, Any]:
        """``logicalLocation`` SARIF: nombre, nombre cualificado por el módulo y tipo."""
        module_name = self.file_result.module_name
        logical: dict[str, Any] = {
            "name": self.entity.name,
            "fullyQualifiedName": f"{module_name}.{self.name}" if module_name else self.name,
        }
        kind = _LOGICAL_KINDS.get(self.entity.entity_type)
        if kind:
            logical["kind"] = kind
        return logical


def iter_analyzed_entities(
    analysis_results: ProjectAnalysisResult,
) -> Iterator[tuple[str, FileAnalysisResult, EntityAnalysisResult, str]]:
    """``(clave, archivo, entidad, nombre)`` de los archivos analizados correctamente.

    Cada entidad va seguida de sus hijos; el nombre de un hijo lleva delante el de su
    padre (``Clase.metodo``), como en los rankings de ``ResultsProcessor``.
    """
    for file_key, file_result in analysis_results.files.items():
        if not file_result.was_successful:
            continue
        for entity in file_result.entities:
            yield file_key, file_result, entity, entity.name
            for child in entity.children:
                yield file_key, file_result, child, f"{entity.name}.{child.name}"


def _uri_path(path: PurePosixPath) -> str:
    """Ruta POSIX relativa escapada como referencia URI (espacios, ``#``, ``%``...)."""
    text = path.as_posix()
    while text.startswith("./"):
        text = text[2:]
    return quote(text, safe="/")


def _positive_line(value: Any) -> int:
    """Número de línea SARIF válido (entero >= 1)."""
    line = finite_or_none(value)
    return 1 if line is None else max(int(line), 1)


def _region(source_info: dict[str, Any]) -> dict[str, int]:
    start = _positive_line(source_info.get("line_start"))
    region = {"startLine": start}
    end = finite_or_none(source_info.get("line_end"))
    if end is not None and int(end) >= start:
        region["endLine"] = int(end)
    return region


def _error_message(error: AnalysisError) -> str:
    message = str(error.message).strip() or "Error sin descripción"
    return f"[{error.component}] {message}"
