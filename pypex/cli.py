#!/usr/bin/env python
"""Interfaz de línea de comandos para PyPex.

PyPex es un analizador estático de código Python que calcula métricas de complejidad
y genera reportes detallados sobre la calidad y mantenibilidad del código.

Características principales:
- 18 métricas de complejidad diferentes
- Múltiples formatos de reporte (HTML, JSON, SARIF, JUnit XML, Markdown y consola)
- Análisis a nivel de función, clase, módulo y proyecto
- Configuración flexible con perfiles de umbrales
- Filtros y exclusiones personalizables
- Salida rica con Rich o fallback a texto plano

Ejemplos de uso:
    # Análisis básico
    pypex analyze .

    # Reporte HTML completo
    pypex analyze --format html --output reporte.html ./src

    # Análisis con configuración personalizada
    pypex analyze --config pypex.yaml --exclude-metrics lcom4 --thresholds-profile strict .

    # Puertas de calidad para CI/CD (código de salida 1 si no se cumplen)
    pypex analyze --fail-on high --min-score 80 --strict-parse ./src

    # Code scanning (SARIF) y resumen de GitHub Actions (Markdown por stdout)
    pypex analyze -f sarif -o pypex.sarif ./src
    pypex analyze -f sarif --sarif-min-level high -o pypex.sarif ./src
    pypex analyze -f markdown ./src >> "$GITHUB_STEP_SUMMARY"

    # JUnit XML para Jenkins, GitLab CI o Azure DevOps
    pypex analyze -f junit --junit-min-level medium -o pypex-junit.xml ./src

    # Análisis en paralelo con 4 procesos
    pypex analyze --jobs 4 ./src

    # Ver umbrales configurados
    pypex thresholds
"""

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import click
import yaml
from click.core import ParameterSource

from pypex import __version__
from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import (
    EntityAnalysisResult,
    ErrorSeverity,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.parser.ast_parser import ASTParser
from pypex.reporters import ReporterRegistry
from pypex.services.config_service import discover_config_file, get_config, parse_config_file
from pypex.services.logging_service import (
    configure_logging,
    configure_presentation_service,
    get_logger,
    get_presentation_service,
)

logger = get_logger(__name__)

_FORMATS = ("html", "json", "console", "sarif", "markdown", "junit")
# Formatos que se escriben a stdout si no se indica ``--output``; el resto lo exige
_STDOUT_FORMATS = ("console", "markdown")
_THRESHOLD_PROFILES = ("strict", "normal", "permissive")
_VERBOSITY_LEVELS = ("quiet", "normal", "verbose", "debug")

# Nivel de complejidad de ``--fail-on`` -> umbral a partir del cual se alcanza:
# ``v < low``: Baja | ``v < medium``: Media | ``v < high``: Alta | ``v >= high``: Muy alta
_FAIL_ON_THRESHOLD_LEVELS = {"medium": "low", "high": "medium", "very_high": "high"}
_FAIL_ON_LEVELS = tuple(_FAIL_ON_THRESHOLD_LEVELS)
# Niveles PyPex mínimos de ``--sarif-min-level`` y ``--junit-min-level`` (los de
# ``SARIFReporter`` y ``JUnitReporter``)
_SARIF_MIN_LEVELS = _FAIL_ON_LEVELS
_JUNIT_MIN_LEVELS = _FAIL_ON_LEVELS
# Formato -> ajuste de ``_AnalysisSettings`` con el ``min_level`` de su reporter
_MIN_LEVEL_SETTINGS = {"sarif": "sarif_min_level", "junit": "junit_min_level"}

# Entidades o errores que se detallan como máximo en el mensaje de una puerta fallida
_GATE_DETAIL_LIMIT = 5


def _parse_config_file(config_file: Path, config_path: str) -> Any:
    """Lee el contenido JSON, YAML o TOML (``[tool.pypex]``) del archivo de configuración.

    Raises:
        click.ClickException: Si el archivo no se puede leer o parsear.
    """
    try:
        # YAML es el formato por defecto para cualquier extensión distinta de .json/.toml
        data = parse_config_file(config_file)
    except (yaml.YAMLError, ValueError) as e:
        # Incluye JSONDecodeError, TOMLDecodeError y un .toml sin [tool.pypex]
        raise click.ClickException(
            f"Error al parsear archivo de configuración {config_path}: {e}"
        ) from e
    except Exception as e:
        raise click.ClickException(
            f"Error al leer archivo de configuración {config_path}: {e}"
        ) from e
    # Solo un YAML vacío (None) equivale a "sin opciones"; ``[]``, ``false``, ``0`` o
    # ``""`` no son un diccionario y los rechaza load_config_file()
    is_yaml = config_file.suffix.lower() not in (".json", ".toml")
    return {} if data is None and is_yaml else data


def load_config_file(config_path: str) -> dict:
    """Carga un archivo de configuración YAML, JSON o TOML (tabla ``[tool.pypex]``).

    Args:
        config_path: Ruta al archivo de configuración.

    Returns:
        dict: Configuración cargada.

    Raises:
        click.ClickException: Si hay error al cargar el archivo.
    """
    config_file = Path(config_path)

    if not config_file.exists():
        raise click.ClickException(f"Archivo de configuración no encontrado: {config_path}")

    config = _parse_config_file(config_file, config_path)
    if not isinstance(config, dict):
        raise click.ClickException(
            f"El archivo de configuración {config_path} debe contener un diccionario de opciones"
        )
    return config


_STR_CONFIG_KEYS = (
    "output_path",
    "output",
    "output_format",
    "format",
    "thresholds_profile",
    "verbosity",
    "log_file",
    "fail_on",
    "sarif_min_level",
    "junit_min_level",
)
_STR_LIST_CONFIG_KEYS = ("ignore_patterns", "metrics", "exclude_metrics")


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_dict(value: Any) -> bool:
    return isinstance(value, dict)


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_score(value: Any) -> bool:
    """Número (no booleano) finito entre 0 y 100."""
    is_number = isinstance(value, int | float) and not isinstance(value, bool)
    return is_number and math.isfinite(value) and 0 <= value <= 100


# (clave, tipo esperado para el mensaje, comprobación), en el orden en que se validan
_CONFIG_TYPE_RULES: tuple[tuple[str, str, Callable[[Any], bool]], ...] = (
    ("max_file_size", "un entero positivo", _is_positive_int),
    ("jobs", "un entero positivo", _is_positive_int),
    *((key, "una lista de cadenas", _is_str_list) for key in _STR_LIST_CONFIG_KEYS),
    *((key, "una cadena de texto", _is_str) for key in _STR_CONFIG_KEYS),
    ("min_score", "un número entre 0 y 100", _is_score),
    ("strict_parse", "un booleano (true/false)", _is_bool),
    ("cache_dir", "una ruta de directorio (cadena no vacía)", _is_non_empty_str),
    ("thresholds", "un diccionario", _is_dict),
    ("logging", "un diccionario", _is_dict),
)

# Claves admitidas en la sección ``logging`` del archivo de configuración
_LOGGING_LEVEL_KEYS = ("console_level", "file_level")
_LOGGING_KEYS = (*_LOGGING_LEVEL_KEYS, "format", "date_format")


def _logging_entry_error(key: Any, value: Any, valid_levels: dict[str, int]) -> str | None:
    """Motivo por el que una entrada de la sección ``logging`` no es válida, o None."""
    if key not in _LOGGING_KEYS:
        error = f"clave desconocida {key!r} (claves válidas: {', '.join(_LOGGING_KEYS)})"
    elif value is None:
        error = None
    elif not isinstance(value, str):
        error = f"'{key}' debe ser una cadena de texto (recibido {type(value).__name__})"
    elif key in _LOGGING_LEVEL_KEYS and value.upper() not in valid_levels:
        error = f"'{key}' no es un nivel de logging válido: {value!r}"
    else:
        error = None
    return error


def _logging_section_error(section: dict[Any, Any]) -> str | None:
    """Motivo por el que la sección ``logging`` no es válida, o None si lo es.

    Solo admite las claves de ``_LOGGING_KEYS`` con valores de texto (o nulos); los
    niveles deben ser nombres de nivel de ``logging`` (``DEBUG``, ``INFO``...).
    """
    valid_levels = logging.getLevelNamesMapping()
    errors = (_logging_entry_error(key, value, valid_levels) for key, value in section.items())
    return next((error for error in errors if error is not None), None)


def validate_config_types(config: dict[str, Any], config_path: str) -> None:
    """Valida los tipos de los campos de un archivo de configuración.

    Los valores nulos se consideran "no definidos" y se aceptan.

    Args:
        config: Configuración cargada del archivo.
        config_path: Ruta del archivo (solo para los mensajes de error).

    Raises:
        click.ClickException: Si algún campo tiene un tipo inválido.
    """
    for key, expected, is_valid in _CONFIG_TYPE_RULES:
        value = config.get(key)
        if value is not None and not is_valid(value):
            raise click.ClickException(
                f"Configuración inválida en {config_path}: '{key}' debe ser {expected} "
                f"(recibido {type(value).__name__}: {value!r})"
            )

    logging_section = config.get("logging")
    if logging_section is not None:
        error = _logging_section_error(logging_section)
        if error is not None:
            raise click.ClickException(
                f"Configuración inválida en {config_path}: sección 'logging': {error}"
            )


def _require_known_metrics(requested: list[str], available: list[str], error: str) -> None:
    """Falla si alguna de las métricas pedidas no está registrada."""
    invalid = set(requested).difference(available)
    if invalid:
        raise click.ClickException(
            f"{error}: {', '.join(sorted(invalid))}\n"
            f"Métricas disponibles: {', '.join(sorted(available))}"
        )


def validate_metrics_list(metrics: list[str], exclude_metrics: list[str]) -> list[str]:
    """Valida y procesa la lista de métricas a usar.

    Args:
        metrics: Lista de métricas específicas a incluir.
        exclude_metrics: Lista de métricas a excluir.

    Returns:
        List[str]: Lista final de métricas a usar.

    Raises:
        click.ClickException: Si hay métricas inválidas.
    """
    registry = get_registry()
    # Lista, no conjunto: el orden del registro fija el orden de las métricas en los reportes
    available_metrics = registry.get_available_metrics()

    # Validar métricas especificadas
    if metrics:
        _require_known_metrics(metrics, available_metrics, "Métricas no válidas especificadas")
        final_metrics = [m for m in available_metrics if m in metrics]
    else:
        # Usar todas las métricas disponibles
        final_metrics = list(available_metrics)

    # Excluir métricas especificadas
    if exclude_metrics:
        _require_known_metrics(exclude_metrics, available_metrics, "Métricas a excluir no válidas")
        final_metrics = [m for m in final_metrics if m not in exclude_metrics]

    if not final_metrics:
        raise click.ClickException("No quedan métricas válidas después de aplicar filtros.")

    return final_metrics


@click.group()
@click.version_option(version=__version__)
@click.option(
    "--verbose",
    "-v",
    is_flag=True,
    help="Activa el modo verboso con información detallada en la consola (nivel DEBUG en logs).",
)
@click.option(
    "--log-file",
    type=click.Path(),
    help="Archivo donde guardar los logs detallados del análisis.",
    metavar="ARCHIVO",
)
def main(verbose: bool, log_file: str | None = None):
    """🐍 PyPex: Analizador Avanzado de Complejidad de Código Python

    PyPex es una herramienta profesional para analizar código Python y calcular
    métricas de complejidad, generando reportes detallados sobre la calidad,
    mantenibilidad y arquitectura del código.

    \b
    🎯 CARACTERÍSTICAS PRINCIPALES:
    • 18 métricas de complejidad diferentes (ciclomática, cognitiva, etc.)
    • Análisis multi-nivel: función, clase, módulo y proyecto
    • Múltiples formatos de salida: HTML, JSON, SARIF, JUnit XML, Markdown y consola
    • Configuración flexible con archivos YAML/JSON o pyproject.toml ([tool.pypex])
    • Puertas de calidad para CI/CD (--fail-on, --min-score, --strict-parse)
    • Perfiles de umbrales personalizables (strict/normal/permissive)
    • Filtros y exclusiones avanzadas
    • Interfaz rica con colores y tablas (Rich) o texto plano

    \b
    📊 MÉTRICAS DISPONIBLES:
    • Complejidad Ciclomática        • Complejidad Cognitiva
    • Profundidad de Anidamiento     • Conteo de Parámetros
    • Complejidad Esencial          • Complejidad Lógica
    • Complejidad de Comprensiones  • Manejo de Excepciones
    • Complejidad de Generadores    • Complejidad de Diseño
    • Líneas de Código              • Acoplamiento Fan-In/Out
    • Cohesión LCOM4               • Profundidad de Comprensiones
    • Métricas de Halstead         • Acoplamiento Avanzado

    \b
    🚀 EJEMPLOS RÁPIDOS:
      pypex analyze .                         # Análisis básico en consola
      pypex analyze --format html -o reporte.html ./src  # Reporte HTML
      pypex analyze --verbosity verbose ./src # Análisis detallado en consola
      pypex thresholds                        # Ver umbrales configurados

    \b
    📖 Para más información y documentación completa:
      https://github.com/APenalba/pypex
    """
    # Configurar nivel de log según verbosidad
    log_level = logging.DEBUG if verbose else logging.INFO
    configure_logging(console_level=log_level, log_file=log_file)

    # Configurar servicio de presentación (prefiere Rich cuando esté disponible)
    configure_presentation_service(prefer_rich=True)

    # Actualizar configuración global
    config = get_config()
    config.set("verbose", verbose)
    if log_file:
        config.set("log_file", log_file)

    logger.debug(f"PyPex v{__version__} iniciado")


@dataclass(frozen=True)
class _QualityGates:
    """Puertas de calidad de ``analyze``: si alguna falla, el código de salida es 1.

    Attributes:
        fail_on: Nivel de complejidad (``medium``, ``high`` o ``very_high``) que
            ninguna entidad debe alcanzar.
        min_score: Puntuación de calidad mínima del proyecto (0-100).
        strict_parse: Falla si algún archivo no se pudo analizar o hubo errores.
    """

    fail_on: str | None = None
    min_score: float | None = None
    strict_parse: bool = False


@dataclass(frozen=True)
class _AnalysisSettings:
    """Opciones de ``analyze`` ya resueltas entre CLI y archivo de configuración."""

    output_format: str
    max_file_size: int
    thresholds_profile: str
    verbosity: str
    output: str | None
    gates: _QualityGates = _QualityGates()
    jobs: int = 1
    sarif_min_level: str | None = None
    junit_min_level: str | None = None
    cache_dir: Path | None = None

    def min_level_for(self, output_format: str) -> str | None:
        """``min_level`` configurado para el reporter de ``output_format`` (o None)."""
        setting = _MIN_LEVEL_SETTINGS.get(output_format)
        return None if setting is None else getattr(self, setting)


def _require_python_path(path: str) -> None:
    """Rechaza los archivos que no son código Python (los directorios se aceptan)."""
    path_obj = Path(path)
    if path_obj.is_file() and path_obj.suffix != ".py":
        raise click.ClickException(f"La ruta '{path}' no es un archivo Python (.py).")


def _config_path(ctx: click.Context, start: str | Path) -> str | None:
    """Archivo de configuración del comando.

    ``--config`` si se ha indicado; si no, el que se descubre buscando hacia arriba
    desde ``start`` (ver ``discover_config_file``), salvo con ``--no-config``.
    """
    explicit: str | None = ctx.params["config"]
    if explicit or ctx.params["no_config"]:
        return explicit
    discovered = discover_config_file(start)
    return None if discovered is None else str(discovered)


def _load_analysis_config(config_path: str | None) -> dict[str, Any]:
    """Carga y valida el archivo de configuración, si se ha especificado."""
    if not config_path:
        return {}
    logger.debug(f"Cargando configuración desde: {config_path}")
    file_config = load_config_file(config_path)
    validate_config_types(file_config, config_path)
    logger.debug(f"Configuración cargada: {file_config}")
    return file_config


def _config_value(file_config: dict[str, Any], *keys: str, fallback: Any = None) -> Any:
    """Primer valor no nulo de ``keys`` en el archivo de configuración."""
    for key in keys:
        value = file_config.get(key)
        if value is not None:
            return value
    return fallback


def _resolve_option(ctx: click.Context, file_config: dict[str, Any], name: str, *keys: str) -> Any:
    """Precedencia: CLI explícito > archivo de configuración > valor por defecto de Click.

    Args:
        ctx: Contexto de Click del comando.
        file_config: Configuración cargada del archivo.
        name: Nombre del parámetro de Click.
        keys: Claves del archivo de configuración (por defecto, ``name``).
    """
    value = ctx.params[name]
    if ctx.get_parameter_source(name) not in (ParameterSource.DEFAULT, None):
        return value
    return _config_value(file_config, *(keys or (name,)), fallback=value)


def _require_choice(value: str, choices: tuple[str, ...], error: str) -> str:
    """Devuelve ``value`` si es una de las opciones válidas."""
    if value not in choices:
        raise click.ClickException(f"{error}: '{value}'. Opciones: {', '.join(choices)}")
    return value


# Opciones con valores cerrados: (valores válidos, mensaje de error)
_CHOICE_OPTIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "format": (_FORMATS, "Formato inválido"),
    "thresholds_profile": (_THRESHOLD_PROFILES, "Perfil de umbrales inválido"),
    "verbosity": (_VERBOSITY_LEVELS, "Verbosidad inválida"),
    "fail_on": (_FAIL_ON_LEVELS, "Nivel de fail_on inválido"),
    "sarif_min_level": (_SARIF_MIN_LEVELS, "Nivel de sarif_min_level inválido"),
    "junit_min_level": (_JUNIT_MIN_LEVELS, "Nivel de junit_min_level inválido"),
}


def _resolve_choice(ctx: click.Context, file_config: dict[str, Any], name: str, *keys: str) -> str:
    """Opción resuelta (``_resolve_option``) en minúsculas y validada contra sus valores."""
    choices, error = _CHOICE_OPTIONS[name]
    value = str(_resolve_option(ctx, file_config, name, *keys)).lower()
    return _require_choice(value, choices, error)


def _resolve_optional_choice(
    ctx: click.Context, file_config: dict[str, Any], name: str
) -> str | None:
    """Como ``_resolve_choice``, pero None si ni el CLI ni el archivo la definen."""
    if _resolve_option(ctx, file_config, name) is None:
        return None
    return _resolve_choice(ctx, file_config, name)


def _resolve_gates(ctx: click.Context, file_config: dict[str, Any]) -> _QualityGates:
    """Puertas de calidad: CLI explícito > archivo de configuración > desactivadas."""
    fail_on = _resolve_optional_choice(ctx, file_config, "fail_on")
    min_score = _resolve_option(ctx, file_config, "min_score")
    return _QualityGates(
        fail_on=fail_on,
        min_score=None if min_score is None else float(min_score),
        strict_parse=bool(_resolve_option(ctx, file_config, "strict_parse")),
    )


def _resolve_settings(ctx: click.Context, file_config: dict[str, Any]) -> _AnalysisSettings:
    """Combina las opciones de línea de comandos con el archivo de configuración."""
    output = ctx.params["output"]
    if output is None:
        output = _config_value(file_config, "output_path", "output")

    return _AnalysisSettings(
        output_format=_resolve_choice(ctx, file_config, "format", "output_format", "format"),
        max_file_size=_resolve_option(ctx, file_config, "max_file_size"),
        thresholds_profile=_resolve_choice(ctx, file_config, "thresholds_profile"),
        verbosity=_resolve_choice(ctx, file_config, "verbosity"),
        output=output,
        gates=_resolve_gates(ctx, file_config),
        # ``--jobs`` no tiene valor por defecto en Click para que el archivo pueda fijarlo
        jobs=_resolve_option(ctx, file_config, "jobs") or 1,
        sarif_min_level=_resolve_optional_choice(ctx, file_config, "sarif_min_level"),
        junit_min_level=_resolve_optional_choice(ctx, file_config, "junit_min_level"),
    )


def _config_cache_dir(file_config: dict[str, Any], config_path: str | None) -> Path | None:
    """``cache_dir`` del archivo de configuración, relativo al directorio del archivo."""
    cache_dir = file_config.get("cache_dir")
    if cache_dir is None:
        return None
    path = Path(cache_dir).expanduser()
    if config_path is not None and not path.is_absolute():
        path = Path(config_path).parent / path
    return path


def _resolve_cache_dir(
    ctx: click.Context, file_config: dict[str, Any], config_path: str | None
) -> Path | None:
    """Caché de análisis: ``--no-cache`` > ``--cache-dir`` > ``cache_dir`` del archivo > None.

    Raises:
        click.ClickException: Si la ruta elegida existe y no es un directorio.
    """
    if ctx.params["no_cache"]:
        return None
    cache_dir: Path | None = ctx.params["cache_dir"]
    if cache_dir is None:
        cache_dir = _config_cache_dir(file_config, config_path)
    if cache_dir is not None and cache_dir.exists() and not cache_dir.is_dir():
        raise click.ClickException(
            f"El directorio de caché '{cache_dir}' existe y no es un directorio"
        )
    return cache_dir


def _require_output_destination(settings: _AnalysisSettings) -> None:
    """Falla antes de analizar si el formato necesita un archivo y no hay ``--output``."""
    if settings.output_format not in _STDOUT_FORMATS and not settings.output:
        raise click.ClickException(
            f"Formato '{settings.output_format}' requiere especificar --output/-o "
            "para el archivo de destino"
        )


def _writes_to_stdout(settings: _AnalysisSettings) -> bool:
    """El reporte se escribe en la salida estándar en lugar de en un archivo."""
    return settings.output_format in _STDOUT_FORMATS and not settings.output


@dataclass(frozen=True)
class _CliLogging:
    """Opciones de logging pasadas al grupo ``pypex`` (``--verbose``/``--log-file``)."""

    verbose: bool
    log_file: str | None

    @classmethod
    def from_context(cls, ctx: click.Context) -> "_CliLogging":
        root_params = ctx.find_root().params
        return cls(
            verbose=bool(root_params.get("verbose", False)),
            log_file=root_params.get("log_file"),
        )


def _analysis_console_level(
    settings: _AnalysisSettings, logging_section: dict[str, Any], verbose: bool
) -> int | str | None:
    """Nivel de consola: ``--verbose`` > archivo de configuración > valor por defecto.

    Por defecto, cuando el reporte sale por la terminal (``console``, o ``markdown``
    sin ``--output``) se suben a WARNING para que los logs INFO no se intercalen con
    el reporte; con el resto de formatos se mantiene el actual.
    """
    if verbose:
        return logging.DEBUG
    configured: str | None = logging_section.get("console_level")
    if configured is not None:
        return configured
    return logging.WARNING if _writes_to_stdout(settings) else None


def _configure_analysis_logging(
    settings: _AnalysisSettings, file_config: dict[str, Any], cli_logging: _CliLogging
) -> None:
    """Aplica la sección ``logging`` y ``log_file`` del archivo respetando el CLI.

    ``_merge_file_config`` ya ha copiado el archivo en la configuración global
    (formato, niveles...); aquí se restauran las opciones explícitas del CLI que el
    archivo no puede sobrescribir y se reconfiguran los handlers.
    """
    config_obj = get_config()
    if cli_logging.verbose:
        config_obj.set("verbose", True)
    log_file = cli_logging.log_file or file_config.get("log_file") or config_obj.get("log_file")
    config_obj.set("log_file", log_file)

    logging_section: dict[str, Any] = file_config.get("logging") or {}
    configure_logging(
        console_level=_analysis_console_level(
            settings, logging_section, bool(config_obj.get("verbose", False))
        ),
        file_level=logging_section.get("file_level"),
        log_file=log_file,
    )


def _activate_profile(profile: str) -> None:
    """Activa ``profile`` en la configuración global y en los umbrales."""
    get_config().set("thresholds_profile", profile)
    get_threshold_config().set_active_profile(profile)


def _apply_settings(settings: _AnalysisSettings) -> None:
    """Traslada las opciones resueltas a la configuración global y a los umbrales."""
    config_obj = get_config()
    config_obj.set("output_format", settings.output_format)
    config_obj.set("max_file_size", settings.max_file_size)
    config_obj.set("verbosity", settings.verbosity)
    config_obj.set("jobs", settings.jobs)
    if settings.output:
        config_obj.set("output_path", settings.output)

    _activate_profile(settings.thresholds_profile)
    logger.info(
        f"Usando perfil de umbrales: {settings.thresholds_profile} (para selección de análisis)"
    )
    _warn_unused_min_levels(settings)


def _warn_unused_min_levels(settings: _AnalysisSettings) -> None:
    """Avisa de los ``--<formato>-min-level`` indicados para otro formato de reporte."""
    for output_format in _MIN_LEVEL_SETTINGS:
        if output_format != settings.output_format and settings.min_level_for(output_format):
            logger.warning(
                f"--{output_format}-min-level solo aplica al formato {output_format}; "
                f"se ignora con '{settings.output_format}'"
            )


def _resolve_ignore_patterns(cli_ignore: tuple, file_config: dict[str, Any]) -> Any:
    """Patrones de exclusión: CLI > archivo de configuración > configuración global."""
    config_obj = get_config()
    patterns = list(cli_ignore) if cli_ignore else file_config.get("ignore_patterns")
    if patterns is None:
        return config_obj.get("ignore_patterns")
    config_obj.set("ignore_patterns", patterns)
    return patterns


def _select_metrics(
    cli_metrics: tuple, cli_exclude: tuple, file_config: dict[str, Any]
) -> list | None:
    """Instancia las métricas a calcular (None para usar todas las disponibles)."""
    metrics = list(cli_metrics) or _config_value(file_config, "metrics", fallback=[])
    excluded = list(cli_exclude) or _config_value(file_config, "exclude_metrics", fallback=[])
    metric_names = validate_metrics_list(metrics, excluded)

    if not metric_names:
        logger.info("Usando todas las métricas disponibles")
        return None

    configured_metrics = _load_metrics(metric_names)
    if not configured_metrics:
        logger.warning("No se pudieron cargar métricas válidas. Usando todas las disponibles.")
        return None

    logger.info(f"Configuradas {len(configured_metrics)} métricas específicas")
    logger.info(f"Métricas activas: {', '.join(metric_names)}")
    if excluded:
        logger.info(f"Métricas excluidas: {', '.join(excluded)}")
    return configured_metrics


def _load_metrics(metric_names: list[str]) -> list:
    """Obtiene del registro las métricas indicadas, omitiendo las que fallen."""
    registry = get_registry()
    configured_metrics = []
    for metric_name in metric_names:
        try:
            configured_metrics.append(registry.get_metric(metric_name))
            logger.debug(f"Métrica configurada: {metric_name}")
        except Exception as e:
            logger.warning(f"Error al cargar métrica {metric_name}: {str(e)}")
    return configured_metrics


def _ensure_files_analyzed(results: ProjectAnalysisResult, path: str) -> None:
    """Falla si el análisis no ha encontrado ningún archivo."""
    if results.files:
        return
    critical = [
        e.message for e in results.global_errors if e.severity == ErrorSeverity.CRITICAL
    ] or [e.message for e in results.global_errors]
    detail = f" Detalle: {critical[0]}" if critical else ""
    raise click.ClickException(
        f"No se encontraron archivos Python que analizar en '{path}'. Revisa la ruta y "
        f"los patrones de exclusión (--ignore / ignore_patterns).{detail}"
    )


def _new_file_processor(
    ctx: click.Context, file_config: dict[str, Any], settings: _AnalysisSettings
) -> FileProcessor:
    """Procesador de archivos con los patrones de exclusión y el tamaño máximo resueltos."""
    try:
        return FileProcessor(
            ignore_patterns=_resolve_ignore_patterns(ctx.params["ignore"], file_config),
            max_file_size=settings.max_file_size,
        )
    except ValueError as e:
        raise click.ClickException(str(e)) from e


def _new_analyzer(
    ctx: click.Context, file_config: dict[str, Any], settings: _AnalysisSettings
) -> Analyzer:
    """Construye el analizador con sus dependencias y las opciones resueltas."""
    if settings.cache_dir is not None:
        logger.info(f"Usando caché de análisis en: {settings.cache_dir}")
    return Analyzer(
        parser=ASTParser(),
        file_processor=_new_file_processor(ctx, file_config, settings),
        specific_metrics=_select_metrics(
            ctx.params["metrics"], ctx.params["exclude_metrics"], file_config
        ),
        max_workers=settings.jobs,
        cache_dir=settings.cache_dir,
    )


def _run_analysis(
    ctx: click.Context, file_config: dict[str, Any], settings: _AnalysisSettings
) -> ProjectAnalysisResult:
    """Construye el analizador y analiza la ruta del comando."""
    path = ctx.params["path"]
    results = _new_analyzer(ctx, file_config, settings).analyze(path)
    _ensure_files_analyzed(results, path)
    return results


def _reporter_options(settings: _AnalysisSettings) -> dict[str, Any]:
    """Argumentos adicionales del reporter del formato elegido."""
    min_level = settings.min_level_for(settings.output_format)
    return {"min_level": min_level} if min_level else {}


def _write_report(
    results: ProjectAnalysisResult, settings: _AnalysisSettings, output_path: Path
) -> None:
    """Genera el reporte en ``output_path`` con el reporter del formato elegido."""
    if settings.output_format != "console":
        reporter_cls = ReporterRegistry.get_reporter(settings.output_format)
        reporter_cls(output_path, **_reporter_options(settings)).generate_report(results)
        return

    from pypex.reporters.console_reporter import ConsoleReporter

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as stream:
        ConsoleReporter(output_stream=stream, use_colors=False).generate_report(
            results, verbosity=settings.verbosity, show_files=True
        )


def _announce_report(output_path: Path, output_format: str) -> None:
    """Informa al usuario del archivo generado."""
    presentation_service = get_presentation_service()
    presentation_service.print_success(f"Reporte generado exitosamente: {output_path}")
    presentation_service.print_info(f"Formato: {output_format.upper()}")
    if output_path.stat().st_size > 0:
        size_mb = output_path.stat().st_size / (1024 * 1024)
        presentation_service.print_info(f"Tamaño: {size_mb:.2f} MB")


def _save_report(results: ProjectAnalysisResult, settings: _AnalysisSettings, output: str) -> None:
    """Escribe el reporte en un archivo."""
    output_path = Path(output)
    try:
        _write_report(results, settings, output_path)
        logger.info(f"Reporte {settings.output_format} generado en {output_path}")
        _announce_report(output_path, settings.output_format)
    except Exception as e:
        logger.error(f"Error al generar reporte: {e}")
        raise click.ClickException(f"Error al generar reporte {settings.output_format}: {e}") from e


def _show_console_report(results: ProjectAnalysisResult, verbosity: str) -> None:
    """Muestra el reporte en la terminal."""
    try:
        from pypex.reporters.console_reporter import ConsoleReporter

        console_reporter = ConsoleReporter()  # autodetecta TTY, NO_COLOR y FORCE_COLOR
        console_reporter.generate_report(results, verbosity=verbosity, show_files=True)
    except Exception as e:
        logger.error(f"Error usando ConsoleReporter: {e}")
        raise click.ClickException(f"Error al mostrar resultados en consola: {e}") from e


def _print_markdown_report(results: ProjectAnalysisResult) -> None:
    """Escribe el reporte Markdown en stdout (p. ej. para ``$GITHUB_STEP_SUMMARY``).

    Solo sale el Markdown: los mensajes de progreso y los logs van a stderr.
    """
    from pypex.reporters.markdown_reporter import MarkdownReporter

    try:
        content = MarkdownReporter().build_markdown(results)
    except Exception as e:
        logger.error(f"Error al generar reporte markdown: {e}")
        raise click.ClickException(f"Error al generar reporte markdown: {e}") from e
    click.echo(content, nl=not content.endswith("\n"))


def _emit_report(results: ProjectAnalysisResult, settings: _AnalysisSettings) -> None:
    """Envía el reporte a un archivo o a la salida estándar según las opciones.

    ``_require_output_destination`` ya garantiza que los formatos de archivo tienen
    ``output``.
    """
    if settings.output:
        _save_report(results, settings, settings.output)
    elif settings.output_format == "markdown":
        _print_markdown_report(results)
    else:
        _show_console_report(results, settings.verbosity)


def _without_nulls(config: dict[str, Any]) -> dict[str, Any]:
    """Copia de ``config`` sin valores nulos, también en los diccionarios anidados."""
    return {
        key: _without_nulls(value) if isinstance(value, dict) else value
        for key, value in config.items()
        if value is not None
    }


def _merge_file_config(file_config: dict[str, Any]) -> None:
    """Vuelca el archivo en la configuración global, ignorando valores nulos."""
    non_null_file_config = _without_nulls(file_config)
    if non_null_file_config:
        get_config().update_from_dict(non_null_file_config)


def _display_path(root: Path, file_path: Path) -> str:
    """Ruta de ``file_path`` relativa a la ruta analizada (o su nombre si no cuelga de ella)."""
    base = root if root.is_dir() else root.parent
    if file_path.is_relative_to(base):
        return file_path.relative_to(base).as_posix()
    return file_path.name


def _entity_locations(results: ProjectAnalysisResult) -> dict[int, str]:
    """``archivo:línea`` de cada entidad (y de sus métodos), indexado por identidad."""
    root = Path(results.root_path)
    locations: dict[int, str] = {}
    for path, file_result in results.files.items():
        display = _display_path(root, Path(path))
        for item in file_result.iter_entities():
            locations[id(item)] = f"{display}:{item.source_info.get('line_start', '?')}"
    return locations


def _metric_offenders(
    results: ProjectAnalysisResult, metric_name: str, threshold_level: str
) -> list[tuple[EntityAnalysisResult, float]]:
    """(entidad, valor) que alcanzan el umbral ``threshold_level`` de ``metric_name``.

    Los valores no finitos (NaN, infinitos) son datos inválidos, no alertas.
    """
    entities = ResultsProcessor.get_entities_by_threshold_level(
        results, metric_name, threshold_level
    )
    values = (
        (entity, ResultsProcessor.get_metric_scalar(entity, metric_name)) for entity in entities
    )
    return [
        (entity, value) for entity, value in values if value is not None and math.isfinite(value)
    ]


def _entities_at_level(results: ProjectAnalysisResult, fail_on: str) -> list[str]:
    """Entidades con alguna métrica en el nivel ``fail_on`` o superior.

    Devuelve una descripción ``nombre (métrica = valor) archivo:línea`` por entidad,
    con la primera métrica que alcanza el nivel.
    """
    level = _FAIL_ON_THRESHOLD_LEVELS[fail_on]
    locations = _entity_locations(results)
    offenders: dict[int, str] = {}
    for metric_name in get_registry().get_available_metrics():
        for entity, value in _metric_offenders(results, metric_name, level):
            location = locations.get(id(entity), "?")
            offenders.setdefault(
                id(entity), f"{entity.name} ({metric_name} = {value:g}) {location}"
            )
    return list(offenders.values())


def _quality_score(results: ProjectAnalysisResult) -> float:
    """Puntuación de calidad del proyecto, la misma que muestran los reportes.

    Usa el reporte básico y, si el perfil no lo genera (``strict``), el avanzado.
    """
    processor = ResultsProcessor()
    report = processor.generate_quality_report(results)
    if report is None:
        score = (processor.generate_detailed_quality_report(results) or {}).get("overall_score")
    else:
        score = report.get("overall_quality_score")
    return float(score) if isinstance(score, int | float) else math.nan


def _with_details(summary: str, details: list[str]) -> str:
    """``summary`` seguido de los primeros ``_GATE_DETAIL_LIMIT`` detalles."""
    lines = [summary, *(f"    - {detail}" for detail in details[:_GATE_DETAIL_LIMIT])]
    if len(details) > _GATE_DETAIL_LIMIT:
        lines.append(f"    ... y {len(details) - _GATE_DETAIL_LIMIT} más")
    return "\n".join(lines)


def _fail_on_failure(results: ProjectAnalysisResult, fail_on: str) -> str | None:
    """Mensaje de la puerta ``--fail-on``, o None si ninguna entidad alcanza el nivel."""
    offenders = _entities_at_level(results, fail_on)
    if not offenders:
        return None
    return _with_details(
        f"--fail-on {fail_on}: {len(offenders)} entidad(es) alcanzan el nivel "
        f"de complejidad '{fail_on}' o superior",
        offenders,
    )


def _min_score_failure(results: ProjectAnalysisResult, min_score: float) -> str | None:
    """Mensaje de la puerta ``--min-score``, o None si la puntuación es suficiente."""
    score = _quality_score(results)
    if math.isfinite(score) and score >= min_score:
        return None
    shown = f"{score:.1f}" if math.isfinite(score) else "N/D"
    return f"--min-score {min_score:g}: la puntuación de calidad ({shown}) es inferior"


def _strict_parse_failure(results: ProjectAnalysisResult) -> str | None:
    """Mensaje de la puerta ``--strict-parse``, o None si todo se analizó sin errores."""
    errors = results.get_all_errors()
    if results.failed_files == 0 and not errors:
        return None
    return _with_details(
        f"--strict-parse: {results.failed_files} archivo(s) no se pudieron analizar y "
        f"hubo {len(errors)} error(es) de análisis",
        [str(error) for error in errors],
    )


def _gate_failures(results: ProjectAnalysisResult, gates: _QualityGates) -> list[str]:
    """Mensajes de las puertas de calidad que no se cumplen (vacío si todas pasan)."""
    checks = (
        _fail_on_failure(results, gates.fail_on) if gates.fail_on else None,
        _min_score_failure(results, gates.min_score) if gates.min_score is not None else None,
        _strict_parse_failure(results) if gates.strict_parse else None,
    )
    return [failure for failure in checks if failure is not None]


def _exit_on_gate_failures(ctx: click.Context, failures: list[str]) -> None:
    """Informa por stderr de las puertas de calidad fallidas y sale con código 1."""
    if not failures:
        return
    click.echo("✖ Puertas de calidad no superadas:", err=True)
    for failure in failures:
        click.echo(f"  • {failure}", err=True)
    ctx.exit(1)


def _prepare_analysis(ctx: click.Context, path: str) -> tuple[dict[str, Any], _AnalysisSettings]:
    """Carga el archivo de configuración y resuelve y valida las opciones.

    No toca el estado global, así que un error en las opciones falla antes de analizar.
    """
    _require_python_path(path)
    config_path = _config_path(ctx, path)
    file_config = _load_analysis_config(config_path)
    settings = replace(
        _resolve_settings(ctx, file_config),
        cache_dir=_resolve_cache_dir(ctx, file_config, config_path),
    )
    _require_output_destination(settings)
    return file_config, settings


def _apply_analysis_config(
    ctx: click.Context, file_config: dict[str, Any], settings: _AnalysisSettings
) -> None:
    """Aplica el archivo (menor precedencia), el logging y las opciones resueltas."""
    _merge_file_config(file_config)
    _configure_analysis_logging(settings, file_config, _CliLogging.from_context(ctx))
    _apply_settings(settings)


def _analyze_path(ctx: click.Context, path: str) -> list[str]:
    """Resuelve las opciones, analiza la ruta y emite el reporte.

    Returns:
        Mensajes de las puertas de calidad que no se cumplen.
    """
    logger.debug(f"Analizando ruta: {path}")
    file_config, settings = _prepare_analysis(ctx, path)
    _apply_analysis_config(ctx, file_config, settings)
    results = _run_analysis(ctx, file_config, settings)
    _emit_report(results, settings)
    return _gate_failures(results, settings.gates)


@main.command()
@click.argument("path", type=click.Path(exists=True), metavar="RUTA")
@click.option(
    "--output",
    "-o",
    default=None,
    help=(
        "Archivo de salida del reporte. Obligatorio con los formatos html, json, sarif y "
        "junit; con console (sin colores) y markdown guarda el reporte en el archivo en "
        "lugar de escribirlo en la salida estándar."
    ),
    metavar="ARCHIVO",
)
@click.option(
    "--format",
    "-f",
    default="console",
    type=click.Choice(_FORMATS, case_sensitive=False),
    help="Formato del reporte de salida.",
    show_default=True,
)
@click.option(
    "--config",
    "-c",
    type=click.Path(exists=True),
    help=(
        "Archivo de configuración YAML, JSON o pyproject.toml ([tool.pypex]). Sin esta "
        "opción se busca .pypex.yaml, .pypex.yml, pypex.yaml, pypex.yml o pyproject.toml "
        "desde la RUTA hacia arriba, hasta la raíz del repositorio git."
    ),
    metavar="ARCHIVO",
)
@click.option(
    "--no-config",
    is_flag=True,
    help="No buscar automáticamente un archivo de configuración.",
)
@click.option(
    "--max-file-size",
    "-s",
    default=1024 * 1024,  # 1MB por defecto
    type=click.IntRange(min=1),
    help="Tamaño máximo de archivo a analizar en bytes.",
    metavar="BYTES",
    show_default=True,
)
@click.option(
    "--ignore",
    "-i",
    multiple=True,
    help="Patrones glob para ignorar archivos o directorios. Se puede usar múltiples veces.",
    metavar="PATRÓN",
)
@click.option(
    "--metrics",
    "-m",
    multiple=True,
    help="Métricas específicas a calcular. Si no se especifican, se usan todas. Se puede usar múltiples veces.",
    metavar="MÉTRICA",
)
@click.option(
    "--exclude-metrics",
    "-x",
    multiple=True,
    help="Métricas a excluir del análisis. Útil para omitir métricas específicas. Se puede usar múltiples veces.",
    metavar="MÉTRICA",
)
@click.option(
    "--thresholds-profile",
    "-t",
    default="normal",
    type=click.Choice(_THRESHOLD_PROFILES, case_sensitive=False),
    help="Perfil de umbrales para la interpretación de métricas.",
    show_default=True,
)
@click.option(
    "--verbosity",
    default="normal",
    type=click.Choice(_VERBOSITY_LEVELS, case_sensitive=False),
    help="Nivel de detalle para la salida en consola (solo aplica con formato 'console').",
    show_default=True,
)
@click.option(
    "--fail-on",
    default=None,
    type=click.Choice(_FAIL_ON_LEVELS, case_sensitive=False),
    help=(
        "Sale con código 1 si alguna entidad alcanza este nivel de complejidad o uno "
        "superior en alguna métrica (según el perfil de umbrales)."
    ),
)
@click.option(
    "--min-score",
    default=None,
    type=click.FloatRange(min=0.0, max=100.0),
    help="Sale con código 1 si la puntuación de calidad del proyecto es inferior.",
    metavar="PUNTOS",
)
@click.option(
    "--strict-parse/--no-strict-parse",
    default=False,
    help="Sale con código 1 si algún archivo no se pudo analizar o hubo errores de análisis.",
)
@click.option(
    "--jobs",
    "-j",
    default=None,
    type=click.IntRange(min=1),
    help=(
        "Procesos con los que se analizan los archivos en paralelo. Por defecto, el valor "
        "'jobs' del archivo de configuración o 1 (secuencial)."
    ),
    metavar="N",
)
@click.option(
    "--sarif-min-level",
    default=None,
    type=click.Choice(_SARIF_MIN_LEVELS, case_sensitive=False),
    help=(
        "Nivel de complejidad mínimo de los resultados del reporte SARIF "
        "(por defecto, medium). Solo aplica con --format sarif."
    ),
)
@click.option(
    "--junit-min-level",
    default=None,
    type=click.Choice(_JUNIT_MIN_LEVELS, case_sensitive=False),
    help=(
        "Nivel de complejidad mínimo para que una entidad sea un test fallido en el "
        "reporte JUnit XML (por defecto, high). Solo aplica con --format junit."
    ),
)
@click.option(
    "--cache-dir",
    default=None,
    type=click.Path(file_okay=False, path_type=Path),
    help=(
        "Directorio de la caché incremental de análisis (por hash de contenido): solo "
        "se vuelven a analizar los archivos que cambian. Por defecto, el valor "
        "'cache_dir' del archivo de configuración o sin caché."
    ),
    metavar="DIR",
)
@click.option(
    "--no-cache",
    is_flag=True,
    help="No usar la caché de análisis, aunque se indique --cache-dir o 'cache_dir'.",
)
@click.pass_context
def analyze(ctx: click.Context, path: str, **_options: Any):
    """📊 Analiza código Python y genera reportes de complejidad.

    Analiza el código Python en la RUTA especificada (archivo o directorio)
    y calcula métricas de complejidad para evaluar la calidad y mantenibilidad.

    \b
    RUTA: Archivo .py o directorio con código Python a analizar

    \b
    🎯 EJEMPLOS DE USO:

    \b
    Análisis básico:
      pypex analyze .
      pypex analyze mi_script.py

    \b
    Reporte HTML completo:
      pypex analyze --format html --output reporte.html ./src

    \b
    SARIF para code scanning y Markdown para el resumen de GitHub Actions:
      pypex analyze -f sarif -o pypex.sarif ./src
      pypex analyze -f sarif --sarif-min-level high -o pypex.sarif ./src
      pypex analyze -f markdown ./src >> "$GITHUB_STEP_SUMMARY"

    \b
    JUnit XML para Jenkins, GitLab CI o Azure DevOps:
      pypex analyze -f junit -o pypex-junit.xml ./src
      pypex analyze -f junit --junit-min-level medium -o pypex-junit.xml ./src

    \b
    Análisis en paralelo (varios procesos):
      pypex analyze --jobs 4 ./src

    \b
    Análisis incremental con caché (solo reanaliza los archivos que cambian):
      pypex analyze --cache-dir .pypex_cache ./src
      pypex analyze --no-cache ./src

    \b
    Análisis con métricas específicas:
      pypex analyze -m cyclomatic_complexity -m cognitive_complexity ./proyecto

    \b
    Excluir métricas específicas:
      pypex analyze --exclude-metrics lcom4 --exclude-metrics design_complexity .

    \b
    Configuración avanzada:
      pypex analyze --config pypex.yaml --thresholds-profile strict ./src

    \b
    Filtrar archivos:
      pypex analyze --ignore "test_*.py" --ignore "__pycache__" ./proyecto

    \b
    📁 FORMATOS DE SALIDA:
    • html: Reporte web interactivo con gráficos y navegación (requiere --output)
    • json: Datos estructurados para procesamiento automático (requiere --output)
    • sarif: SARIF 2.1.0 para GitHub code scanning y otros visores (requiere --output)
    • junit: JUnit XML para Jenkins, GitLab CI y Azure DevOps (requiere --output)
    • markdown: Resumen GFM para PRs y $GITHUB_STEP_SUMMARY (stdout sin --output)
    • console: Reporte formateado en la terminal con colores e iconos (por defecto)

    \b
    🔊 NIVELES DE VERBOSIDAD (para formato console):
    • quiet: Resumen mínimo en una línea
    • normal: Información balanceada con estadísticas y hot spots (por defecto)
    • verbose: Análisis detallado con métricas y recomendaciones
    • debug: Información completa incluyendo configuración y tiempos

    \b
    🚦 PUERTAS DE CALIDAD (CI/CD):
      pypex analyze --fail-on high --min-score 80 --strict-parse ./src
    • --fail-on NIVEL: falla si alguna entidad alcanza medium, high o very_high
    • --min-score N:   falla si la puntuación de calidad es inferior a N
    • --strict-parse:  falla si algún archivo no se pudo analizar
    El reporte se genera igualmente; después se informa por stderr de las puertas
    no superadas y el comando sale con código 1.

    \b
    ⚙️ CONFIGURACIÓN:
    Las opciones de línea de comandos tienen precedencia sobre el archivo de configuración.
    El archivo de configuración puede ser YAML (.yaml/.yml), JSON (.json) o un
    pyproject.toml con una tabla [tool.pypex]. Sin --config se usa el primero que se
    encuentre desde la RUTA hacia arriba (hasta la raíz del repositorio git):
    .pypex.yaml, .pypex.yml, pypex.yaml, pypex.yml o pyproject.toml con [tool.pypex].
    --no-config desactiva esa búsqueda.

    \b
    🎚️ PERFILES DE UMBRALES:
    • strict:     Umbrales estrictos para código de alta calidad
    • normal:     Umbrales balanceados para proyectos típicos (por defecto)
    • permissive: Umbrales relajados para código legacy o prototipado
    """
    try:
        failures = _analyze_path(ctx, path)
    except click.ClickException:
        raise  # Re-lanzar excepciones de Click sin modificar
    except Exception as e:
        logger.error(f"Error durante el análisis: {str(e)}", exc_info=True)
        raise click.ClickException(f"Error durante el análisis: {str(e)}") from e
    _exit_on_gate_failures(ctx, failures)


def _metric_title(metric_name: str) -> str:
    return metric_name.replace("_", " ").title()


def _truncate_description(description: str) -> str:
    """Recorta las descripciones largas para la tabla, preferiblemente en un punto."""
    if len(description) <= 180:
        return description
    cut_point = description.find(". ", 150)
    if 0 < cut_point < 200:
        return description[: cut_point + 1] + "..."
    return description[:180] + "..."


def _add_threshold_row(table: Any, idx: int, metric_name: str) -> None:
    """Añade a la tabla la fila de una métrica (o una fila de error)."""
    try:
        metric = get_registry().get_metric(metric_name)
        values = get_threshold_config().get_thresholds(metric_name)
        table.add_row(
            str(idx),
            _metric_title(metric_name),
            str(values.get("low", "N/A")),
            str(values.get("medium", "N/A")),
            str(values.get("high", "N/A")),
            _truncate_description(metric.description),
        )
    except Exception as e:
        logger.warning(f"Error obteniendo thresholds para {metric_name}: {e}")
        table.add_row(
            str(idx),
            _metric_title(metric_name),
            "❌",
            "❌",
            "❌",
            f"[red]Error: {str(e)}[/red]",
        )


def _print_thresholds_header(profile: str, metric_count: int) -> None:
    presentation_service = get_presentation_service()
    header_panel = presentation_service.create_panel(
        f"🎯 [bold cyan]Configuración de Umbrales PyPex[/bold cyan]\n\n"
        f"📋 [yellow]Perfil activo:[/yellow] [bold magenta]{profile}[/bold magenta]\n"
        f"📊 [yellow]Métricas disponibles:[/yellow] [bold]{metric_count}[/bold]\n"
        f"💡 [dim]Los umbrales determinan cuándo una métrica indica código problemático[/dim]",
        title="📈 Sistema de Umbrales",
        border_style="blue",
    )
    presentation_service.print_panel(header_panel)


def _print_thresholds_footer() -> None:
    presentation_service = get_presentation_service()
    footer_panel = presentation_service.create_panel(
        "💡 [bold]Consejos de Uso:[/bold]\n\n"
        "• [cyan]Por debajo del umbral bajo (Baja):[/cyan] Código excelente ✨\n"
        "• [green]Desde el umbral bajo hasta el medio (Media):[/green] Código aceptable, "
        "revisar ocasionalmente 👀\n"
        "• [yellow]Desde el umbral medio hasta el alto (Alta):[/yellow] Código complejo, "
        "conviene refactorizar ⚠️\n"
        "• [red]Desde el umbral alto (Muy Alta):[/red] Código problemático, refactoring urgente 🚨\n\n"
        "🔧 [bold]Cambiar perfil:[/bold] Use [code]--thresholds-profile strict|normal|permissive[/code]\n"
        "📚 [bold]Más info:[/bold] [link]https://github.com/APenalba/pypex#perfiles-de-umbrales[/link]",
        title="ℹ️  Información Adicional",
        border_style="green",
    )
    presentation_service.print_panel(footer_panel)


def _print_thresholds_table(table: Any, metric_names: list[str]) -> None:
    """Muestra los umbrales con Rich: cabecera, tabla y consejos."""
    _print_thresholds_header(get_threshold_config().active_profile, len(metric_names))

    table.add_column("#", style="bold dim", width=3, justify="right")
    table.add_column("Métrica", style="bold cyan", width=25, no_wrap=False)
    table.add_column("🟢 Bajo", style="bold green", justify="center", width=8)
    table.add_column("🟡 Medio", style="bold yellow", justify="center", width=8)
    table.add_column("🔴 Alto", style="bold red", justify="center", width=8)
    table.add_column("📖 Descripción", style="dim", width=65, no_wrap=False)

    for idx, metric_name in enumerate(metric_names, 1):
        _add_threshold_row(table, idx, metric_name)

    get_presentation_service().print_table(table)
    _print_thresholds_footer()


def _wrap_words(text: str, width: int) -> list[str]:
    """Divide un texto en líneas de menos de ``width`` caracteres."""
    lines = []
    current_line = ""
    for word in text.split():
        if len(current_line + word) < width:
            current_line += word + " "
        else:
            lines.append(current_line.strip())
            current_line = word + " "
    if current_line:
        lines.append(current_line.strip())
    return lines


def _echo_description(description: str) -> None:
    """Imprime la descripción de una métrica en tres líneas como máximo."""
    if len(description) <= 70:
        click.echo(f"     📖 {description}")
        return

    lines = _wrap_words(description, 70)
    for i, line in enumerate(lines[:3]):
        prefix = "     📖 " if i == 0 else "        "
        click.echo(f"{prefix}{line}")
    if len(lines) > 3:
        click.echo("        ...")


def _echo_threshold_entry(idx: int, metric_name: str) -> None:
    """Imprime los umbrales de una métrica en texto plano."""
    try:
        metric = get_registry().get_metric(metric_name)
        values = get_threshold_config().get_thresholds(metric_name)

        click.echo(f"\n{idx:2d}. 📊 {_metric_title(metric_name)}")
        click.echo(
            f"     🟢 Bajo: {values.get('low', 'N/A'):<8} "
            f"🟡 Medio: {values.get('medium', 'N/A'):<8} "
            f"🔴 Alto: {values.get('high', 'N/A')}"
        )
        _echo_description(metric.description)

    except Exception as e:
        logger.warning(f"Error obteniendo thresholds para {metric_name}: {e}")
        click.echo(f"\n{idx:2d}. ❌ {metric_name} - Error: {e}")


def _echo_thresholds(metric_names: list[str]) -> None:
    """Muestra los umbrales en texto plano cuando Rich no está disponible."""
    click.echo("🎯 UMBRALES CONFIGURADOS PARA PYPEX")
    click.echo("=" * 80)
    click.echo(f"📋 Perfil activo: {get_threshold_config().active_profile}")
    click.echo(f"📊 Métricas disponibles: {len(metric_names)}")
    click.echo("=" * 80)

    for idx, metric_name in enumerate(metric_names, 1):
        _echo_threshold_entry(idx, metric_name)

    click.echo("\n" + "=" * 80)
    click.echo(
        "🟢 < bajo: Baja · 🟡 bajo..medio: Media · 🟠 medio..alto: Alta · 🔴 >= alto: Muy Alta"
    )
    click.echo("💡 Cambiar perfil: Use --thresholds-profile strict|normal|permissive")
    click.echo("📚 Más información: https://github.com/APenalba/pypex")


def _show_thresholds() -> None:
    """Muestra los umbrales de todas las métricas, con Rich o en texto plano."""
    metric_names = sorted(get_registry().get_available_metrics())

    # Crear tabla de thresholds más amplia
    thresholds_table = get_presentation_service().create_table(
        title="🎯 Umbrales Detallados por Métrica",
        show_header=True,
        header_style="bold magenta",
        title_style="bold cyan",
        border_style="bright_blue",
        width=120,
    )

    # Solo la tabla de Rich admite columnas
    if hasattr(thresholds_table, "add_column"):
        _print_thresholds_table(thresholds_table, metric_names)
    else:
        _echo_thresholds(metric_names)


def _apply_thresholds_options(ctx: click.Context) -> None:
    """Aplica ``--config`` y ``--thresholds-profile`` antes de mostrar los umbrales.

    Precedencia del perfil: CLI explícito > ``thresholds_profile`` del archivo >
    ``normal``. Los umbrales personalizados del archivo (``thresholds``) se aplican.
    Sin ``--config`` (ni ``--no-config``) el archivo se busca desde el directorio
    actual hacia arriba.
    """
    file_config = _load_analysis_config(_config_path(ctx, Path.cwd()))
    profile = _resolve_choice(ctx, file_config, "thresholds_profile")
    _merge_file_config(file_config)
    _activate_profile(profile)


@main.command()
@click.option(
    "--config",
    "-c",
    type=click.Path(exists=True),
    help=(
        "Archivo de configuración YAML, JSON o pyproject.toml (perfil y umbrales "
        "personalizados). Sin esta opción se busca desde el directorio actual hacia arriba."
    ),
    metavar="ARCHIVO",
)
@click.option(
    "--no-config",
    is_flag=True,
    help="No buscar automáticamente un archivo de configuración.",
)
@click.option(
    "--thresholds-profile",
    "-t",
    default="normal",
    type=click.Choice(_THRESHOLD_PROFILES, case_sensitive=False),
    help="Perfil de umbrales a mostrar.",
    show_default=True,
)
@click.pass_context
def thresholds(ctx: click.Context, **_options: Any):
    """🎯 Muestra los umbrales configurados para todas las métricas.

    Presenta una tabla detallada con los umbrales de complejidad configurados
    para cada métrica disponible, incluyendo descripciones completas y el
    perfil de umbrales actualmente activo.

    \b
    🎚️ INFORMACIÓN MOSTRADA:
    • Número de métrica para referencia
    • Nombre de la métrica
    • Umbrales: Bajo, Medio, Alto
    • Descripción detallada de cada métrica

    \b
    💡 INTERPRETACIÓN DE UMBRALES (valor de la métrica):
    • < bajo:          Baja, código de calidad
    • bajo .. medio:   Media, revisar si es necesario
    • medio .. alto:   Alta, refactoring recomendado
    • >= alto:         Muy Alta, refactoring urgente

    \b
    📋 PERFILES DISPONIBLES:
    • strict:     Umbrales estrictos para código de alta calidad
    • normal:     Umbrales balanceados (activo por defecto)
    • permissive: Umbrales relajados para código legacy

    \b
    🔧 CAMBIAR PERFIL:
    Use --thresholds-profile (aquí o en el comando analyze):
      pypex thresholds --thresholds-profile strict
      pypex thresholds --config pypex.yaml
      pypex analyze --thresholds-profile strict ./src
    """
    try:
        _apply_thresholds_options(ctx)
        _show_thresholds()
    except click.ClickException:
        raise
    except Exception as e:
        logger.error(f"Error al mostrar thresholds: {e}")
        raise click.ClickException(f"Error al cargar umbrales: {e}") from e


if __name__ == "__main__":
    main()
