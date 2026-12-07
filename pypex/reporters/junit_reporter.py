"""JUnit XML Reporter para PyPex - Exporta los hallazgos como resultados de tests.

Jenkins, GitLab CI, Azure DevOps y casi cualquier servidor de integración continua
muestran informes JUnit XML sin configuración adicional. La correspondencia es:

=========================  ==================================================
PyPex                      JUnit XML
=========================  ==================================================
Proyecto                   ``<testsuites name="PyPex">``
Archivo analizado          ``<testsuite name="ruta/relativa/al/archivo.py">``
Entidad (función, clase)   ``<testcase classname="modulo" name="Clase.metodo">``
Métricas >= ``min_level``  ``<failure type="complexity">``
Archivo no analizable      ``<error type="parse_error">``
Error global del análisis  ``<error type="analysis_error">``
=========================  ==================================================

Los niveles y umbrales son los mismos que usa el reporter SARIF (perfil activo y por
tipo de entidad). Solo se usa la biblioteca estándar (``xml.etree.ElementTree``); los
caracteres que XML 1.0 no admite se sustituyen para que el documento siempre sea válido.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    ProjectAnalysisResult,
)
from pypex.reporters._labels import metric_display_name
from pypex.reporters._quality import finite_or_none
from pypex.reporters.sarif_reporter import LEVELS, SARIFReporter, format_metric_value
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

__all__ = ["JUnitReporter", "xml_text"]

XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'
SUITES_NAME = "PyPex"
GLOBAL_SUITE_NAME = "PyPex (análisis)"
FAILURE_TYPE = "complexity"
PARSE_ERROR_TYPE = "parse_error"
GLOBAL_ERROR_TYPE = "analysis_error"
_COUNTERS = ("tests", "failures", "errors")
_LEVEL_LABELS = {"medium": "media", "high": "alta", "very_high": "muy alta"}

# Todo lo que XML 1.0 no admite (controles C0 salvo tab/LF/CR, sustitutos, U+FFFE/FFFF)
_INVALID_XML_CHARS = re.compile("[^\t\n\r -퟿-�\U00010000-\U0010ffff]")

# {id(entidad): {métrica: (valor, nivel)}}, como lo devuelve SARIFReporter.classify_entities
Issues = dict[int, dict[str, tuple[float, str]]]


def xml_text(value: Any) -> str:
    """Texto apto para XML 1.0: los caracteres no admitidos pasan a ``U+FFFD``.

    El escape de ``<``, ``>``, ``&`` y comillas lo hace ``ElementTree`` al serializar.
    """
    return _INVALID_XML_CHARS.sub("�", str(value))


def _display_path(path: Any) -> str:
    """Ruta POSIX relativa al directorio de trabajo (en CI, la raíz del repositorio).

    Las rutas fuera de él se dejan tal cual.
    """
    resolved, base = Path(path).resolve(), Path.cwd().resolve()
    return resolved.relative_to(base).as_posix() if resolved.is_relative_to(base) else str(path)


def _seconds(milliseconds: Any) -> str:
    """Duración JUnit en segundos con tres decimales (0 si no es un número finito)."""
    value = finite_or_none(milliseconds)
    return f"{max(float(value or 0), 0.0) / 1000:.3f}"


class JUnitReporter:
    """Generador de reportes JUnit XML para PyPex.

    Attributes:
        output_path: Ruta donde se escribe el reporte.
        min_level: Nivel PyPex mínimo para que una métrica haga fallar su testcase
            (``"medium"``, ``"high"`` o ``"very_high"``).
    """

    def __init__(self, output_path: str | Path = "pypex_report.xml", min_level: str = "high"):
        if min_level not in LEVELS:
            raise ValueError(
                f"Nivel mínimo no válido: {min_level!r}. Niveles disponibles: {', '.join(LEVELS)}"
            )
        self.output_path = output_path
        self.min_level = min_level
        self._classifier = SARIFReporter(min_level=min_level)

    # --- API pública -------------------------------------------------------------------

    def generate_report(
        self, analysis_results: ProjectAnalysisResult, pretty_print: bool = True
    ) -> None:
        """Genera el reporte JUnit XML y lo escribe en ``output_path``.

        Raises:
            OSError: Si no se puede crear el directorio padre o escribir el archivo.
        """
        try:
            content = self.to_xml(analysis_results, pretty_print=pretty_print)
            path = Path(self.output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            logger.info(f"Reporte JUnit generado exitosamente en: {path.resolve()}")
        except Exception as e:
            logger.error(f"Error al generar el reporte JUnit: {e}", exc_info=True)
            raise

    def to_xml(self, analysis_results: ProjectAnalysisResult, pretty_print: bool = True) -> str:
        """Reporte JUnit como texto XML (UTF-8, con declaración)."""
        root = self.build_tree(analysis_results)
        if pretty_print:
            ET.indent(root)
        return XML_DECLARATION + ET.tostring(root, encoding="unicode") + "\n"

    def build_tree(self, analysis_results: ProjectAnalysisResult) -> ET.Element:
        """Elemento ``<testsuites>`` con una ``<testsuite>`` por archivo."""
        issues = self._classifier.classify_entities(analysis_results)
        suites = [
            _FileScope(file_key, file_result, issues, self.min_level).suite()
            for file_key, file_result in sorted(analysis_results.files.items())
        ]
        suites.extend(_global_errors_suites(analysis_results.global_errors))
        return _testsuites(suites, analysis_results.analysis_time_ms)


# --- Suites ----------------------------------------------------------------------------


def _testsuites(suites: list[ET.Element], milliseconds: Any) -> ET.Element:
    """``<testsuites>`` raíz, con los contadores como suma de los de sus suites."""
    totals = {name: str(sum(int(suite.get(name, "0")) for suite in suites)) for name in _COUNTERS}
    root = ET.Element("testsuites", {"name": SUITES_NAME, **totals, "time": _seconds(milliseconds)})
    root.extend(suites)
    return root


def _suite(name: str, cases: list[ET.Element], milliseconds: Any = 0) -> ET.Element:
    """``<testsuite>`` con sus testcases y los contadores calculados a partir de ellos."""
    attributes = {
        "name": xml_text(name),
        "tests": str(len(cases)),
        "failures": _count_children(cases, "failure"),
        "errors": _count_children(cases, "error"),
        "skipped": "0",
        "time": _seconds(milliseconds),
    }
    suite = ET.Element("testsuite", attributes)
    suite.extend(cases)
    return suite


def _count_children(cases: list[ET.Element], tag: str) -> str:
    return str(sum(1 for case in cases if case.find(tag) is not None))


def _global_errors_suites(errors: list[AnalysisError]) -> list[ET.Element]:
    """Suite con los errores globales graves del análisis (lista vacía si no hay)."""
    serious = [error for error in errors if error.severity >= ErrorSeverity.ERROR]
    cases = [_global_error_case(index, error) for index, error in enumerate(serious, 1)]
    return [_suite(GLOBAL_SUITE_NAME, cases)] if cases else []


def _iter_entities(file_result: FileAnalysisResult) -> Iterator[tuple[EntityAnalysisResult, str]]:
    """Entidades del archivo seguidas de sus hijos, con nombre cualificado (``Clase.metodo``)."""
    for entity in file_result.entities:
        yield entity, entity.name
        for child in entity.children:
            yield child, f"{entity.name}.{child.name}"


# --- Testcases -------------------------------------------------------------------------


@dataclass(frozen=True)
class _FileScope:
    """Datos compartidos por todos los testcases de un archivo."""

    file_key: str
    file_result: FileAnalysisResult
    issues: Issues
    min_level: str

    def suite(self) -> ET.Element:
        if self.file_result.was_successful:
            cases = [
                self.entity_case(entity, name) for entity, name in _iter_entities(self.file_result)
            ]
        else:
            cases = [self.parse_error_case()]
        return _suite(_display_path(self.file_key), cases, self.file_result.analysis_time_ms)

    def testcase(self, name: str, line: Any) -> ET.Element:
        attributes = {
            "classname": xml_text(self.file_result.module_name or Path(self.file_key).stem),
            "name": xml_text(name),
            "file": xml_text(_display_path(self.file_result.file_path)),
            "line": str(_positive_line(line)),
            "time": "0.000",
        }
        return ET.Element("testcase", attributes)

    def entity_case(self, entity: EntityAnalysisResult, name: str) -> ET.Element:
        case = self.testcase(name, entity.source_info.get("line_start"))
        metrics = self.issues.get(id(entity))
        if metrics:
            case.append(_failure(f"{entity.entity_type} '{name}'", metrics, self.min_level))
        return case

    def parse_error_case(self) -> ET.Element:
        errors = [e for e in self.file_result.errors if e.severity >= ErrorSeverity.ERROR]
        case = self.testcase("parse", errors[0].line_number if errors else None)
        messages = [_error_message(error) for error in errors] or [
            "El archivo no se pudo analizar."
        ]
        case.append(_error(messages, PARSE_ERROR_TYPE))
        return case


def _failure(subject: str, metrics: dict[str, tuple[float, str]], min_level: str) -> ET.Element:
    details = [_metric_detail(metric, metrics[metric]) for metric in sorted(metrics)]
    message = (
        f"{subject}: {len(details)} métrica(s) alcanzan el nivel "
        f"{_LEVEL_LABELS[min_level]} o superior"
    )
    failure = ET.Element("failure", message=xml_text(message), type=FAILURE_TYPE)
    failure.text = xml_text("\n".join(details))
    return failure


def _metric_detail(metric_name: str, issue: tuple[float, str]) -> str:
    value, level = issue
    return (
        f"{metric_display_name(metric_name)} = {format_metric_value(value)} "
        f"(nivel {_LEVEL_LABELS[level]})"
    )


def _global_error_case(index: int, error: AnalysisError) -> ET.Element:
    attributes = {"classname": SUITES_NAME, "name": f"{error.component}-{index}", "time": "0.000"}
    case = ET.Element("testcase", attributes)
    case.append(_error([_error_message(error)], GLOBAL_ERROR_TYPE))
    return case


def _error(messages: list[str], error_type: str) -> ET.Element:
    error = ET.Element("error", message=xml_text(messages[0]), type=error_type)
    error.text = xml_text("\n".join(messages))
    return error


def _error_message(error: AnalysisError) -> str:
    message = str(error.message).strip() or "Error sin descripción"
    return f"[{error.component}] {message}"


def _positive_line(value: Any) -> int:
    line = finite_or_none(value)
    return 1 if line is None else max(int(line), 1)
