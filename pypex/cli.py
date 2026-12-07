#!/usr/bin/env python
"""Interfaz de línea de comandos para PyPex.

PyPex es un analizador estático de código Python que calcula métricas de complejidad
y genera reportes detallados sobre la calidad y mantenibilidad del código.

Características principales:
- 16 métricas de complejidad diferentes
- Múltiples formatos de reporte (HTML, JSON y consola)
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

    # Ver umbrales configurados
    pypex thresholds
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
import yaml
from click.core import ParameterSource

from pypex import __version__
from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import ErrorSeverity, ProjectAnalysisResult
from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.parser.ast_parser import ASTParser
from pypex.reporters import ReporterRegistry
from pypex.services.config_service import get_config
from pypex.services.logging_service import (
    configure_logging,
    configure_presentation_service,
    get_logger,
    get_presentation_service,
)

logger = get_logger(__name__)

_FORMATS = ("html", "json", "console")
_THRESHOLD_PROFILES = ("strict", "normal", "permissive")
_VERBOSITY_LEVELS = ("quiet", "normal", "verbose", "debug")


def _parse_config_file(config_file: Path, config_path: str) -> Any:
    """Lee el contenido JSON o YAML del archivo de configuración.

    Raises:
        click.ClickException: Si el archivo no se puede leer o parsear.
    """
    try:
        with open(config_file, encoding="utf-8") as f:
            # YAML (.yaml/.yml) es el formato por defecto para cualquier otra extensión
            is_json = config_file.suffix.lower() == ".json"
            return json.load(f) if is_json else yaml.safe_load(f) or {}
    except (yaml.YAMLError, json.JSONDecodeError) as e:
        raise click.ClickException(
            f"Error al parsear archivo de configuración {config_path}: {e}"
        ) from e
    except Exception as e:
        raise click.ClickException(
            f"Error al leer archivo de configuración {config_path}: {e}"
        ) from e


def load_config_file(config_path: str) -> dict:
    """Carga un archivo de configuración YAML o JSON.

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


# (clave, tipo esperado para el mensaje, comprobación), en el orden en que se validan
_CONFIG_TYPE_RULES: tuple[tuple[str, str, Callable[[Any], bool]], ...] = (
    ("max_file_size", "un entero positivo", _is_positive_int),
    *((key, "una lista de cadenas", _is_str_list) for key in _STR_LIST_CONFIG_KEYS),
    *((key, "una cadena de texto", _is_str) for key in _STR_CONFIG_KEYS),
    ("thresholds", "un diccionario", _is_dict),
)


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
    • 16 métricas de complejidad diferentes (ciclomática, cognitiva, etc.)
    • Análisis multi-nivel: función, clase, módulo y proyecto
    • Múltiples formatos de salida: HTML, JSON y consola
    • Configuración flexible con archivos YAML/JSON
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
      https://github.com/APenalba/TFG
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
class _AnalysisSettings:
    """Opciones de ``analyze`` ya resueltas entre CLI y archivo de configuración."""

    output_format: str
    max_file_size: int
    thresholds_profile: str
    verbosity: str
    output: str | None


def _require_python_path(path: str) -> None:
    """Rechaza los archivos que no son código Python (los directorios se aceptan)."""
    path_obj = Path(path)
    if path_obj.is_file() and path_obj.suffix != ".py":
        raise click.ClickException(f"La ruta '{path}' no es un archivo Python (.py).")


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


def _resolve_settings(ctx: click.Context, file_config: dict[str, Any]) -> _AnalysisSettings:
    """Combina las opciones de línea de comandos con el archivo de configuración."""
    output_format = str(
        _resolve_option(ctx, file_config, "format", "output_format", "format")
    ).lower()
    max_file_size = _resolve_option(ctx, file_config, "max_file_size")
    profile = str(_resolve_option(ctx, file_config, "thresholds_profile")).lower()
    verbosity = str(_resolve_option(ctx, file_config, "verbosity")).lower()
    output = ctx.params["output"]
    if output is None:
        output = _config_value(file_config, "output_path", "output")

    return _AnalysisSettings(
        output_format=_require_choice(output_format, _FORMATS, "Formato inválido"),
        max_file_size=max_file_size,
        thresholds_profile=_require_choice(
            profile, _THRESHOLD_PROFILES, "Perfil de umbrales inválido"
        ),
        verbosity=_require_choice(verbosity, _VERBOSITY_LEVELS, "Verbosidad inválida"),
        output=output,
    )


def _apply_settings(settings: _AnalysisSettings) -> None:
    """Traslada las opciones resueltas a la configuración global y a los umbrales."""
    config_obj = get_config()

    # Evitar logs INFO intercalados en el reporte de consola (salvo --verbose)
    if settings.output_format == "console" and not config_obj.get("verbose", False):
        configure_logging(console_level=logging.WARNING, log_file=config_obj.get("log_file", None))

    config_obj.set("output_format", settings.output_format)
    config_obj.set("max_file_size", settings.max_file_size)
    config_obj.set("thresholds_profile", settings.thresholds_profile)
    config_obj.set("verbosity", settings.verbosity)
    if settings.output:
        config_obj.set("output_path", settings.output)

    get_threshold_config().set_active_profile(settings.thresholds_profile)
    logger.info(
        f"Usando perfil de umbrales: {settings.thresholds_profile} (para selección de análisis)"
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


def _run_analysis(
    ctx: click.Context, file_config: dict[str, Any], settings: _AnalysisSettings
) -> ProjectAnalysisResult:
    """Construye el analizador con sus dependencias y analiza la ruta del comando."""
    path = ctx.params["path"]
    file_processor = FileProcessor(
        ignore_patterns=_resolve_ignore_patterns(ctx.params["ignore"], file_config),
        max_file_size=settings.max_file_size,
    )
    analyzer = Analyzer(
        parser=ASTParser(),
        file_processor=file_processor,
        specific_metrics=_select_metrics(
            ctx.params["metrics"], ctx.params["exclude_metrics"], file_config
        ),
    )
    results = analyzer.analyze(path)
    _ensure_files_analyzed(results, path)
    return results


def _write_report(
    results: ProjectAnalysisResult, settings: _AnalysisSettings, output_path: Path
) -> None:
    """Genera el reporte en ``output_path`` con el reporter del formato elegido."""
    if settings.output_format != "console":
        reporter_cls = ReporterRegistry.get_reporter(settings.output_format)
        reporter_cls(output_path).generate_report(results)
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


def _emit_report(results: ProjectAnalysisResult, settings: _AnalysisSettings) -> None:
    """Envía el reporte a un archivo o a la consola según las opciones."""
    if settings.output:
        _save_report(results, settings, settings.output)
    elif settings.output_format == "console":
        _show_console_report(results, settings.verbosity)
    else:
        raise click.ClickException(
            f"Formato '{settings.output_format}' requiere especificar --output/-o "
            "para el archivo de destino"
        )


def _merge_file_config(file_config: dict[str, Any]) -> None:
    """Vuelca el archivo en la configuración global, ignorando valores nulos."""
    non_null_file_config = {k: v for k, v in file_config.items() if v is not None}
    if non_null_file_config:
        get_config().update_from_dict(non_null_file_config)


def _analyze_path(ctx: click.Context, path: str) -> None:
    """Resuelve las opciones, analiza la ruta y emite el reporte."""
    logger.debug(f"Analizando ruta: {path}")

    _require_python_path(path)
    file_config = _load_analysis_config(ctx.params["config"])

    # El archivo se aplica primero (menor precedencia)
    _merge_file_config(file_config)

    settings = _resolve_settings(ctx, file_config)
    _apply_settings(settings)
    _emit_report(_run_analysis(ctx, file_config, settings), settings)


@main.command()
@click.argument("path", type=click.Path(exists=True), metavar="RUTA")
@click.option(
    "--output",
    "-o",
    default=None,
    help="Ruta del archivo de salida del reporte. Si no se especifica, se muestra resumen en consola.",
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
    help="Archivo de configuración YAML o JSON con opciones personalizadas.",
    metavar="ARCHIVO",
)
@click.option(
    "--max-file-size",
    "-s",
    default=1024 * 1024,  # 1MB por defecto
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
    • console: Reporte formateado en la terminal con colores e iconos (por defecto)

    \b
    🔊 NIVELES DE VERBOSIDAD (para formato console):
    • quiet: Resumen mínimo en una línea
    • normal: Información balanceada con estadísticas y hot spots (por defecto)
    • verbose: Análisis detallado con métricas y recomendaciones
    • debug: Información completa incluyendo configuración y tiempos

    \b
    ⚙️ CONFIGURACIÓN:
    Las opciones de línea de comandos tienen precedencia sobre el archivo de configuración.
    El archivo de configuración puede ser YAML (.yaml/.yml) o JSON (.json).

    \b
    🎚️ PERFILES DE UMBRALES:
    • strict:     Umbrales estrictos para código de alta calidad
    • normal:     Umbrales balanceados para proyectos típicos (por defecto)
    • permissive: Umbrales relajados para código legacy o prototipado
    """
    try:
        _analyze_path(ctx, path)
    except click.ClickException:
        raise  # Re-lanzar excepciones de Click sin modificar
    except Exception as e:
        logger.error(f"Error durante el análisis: {str(e)}", exc_info=True)
        raise click.ClickException(f"Error durante el análisis: {str(e)}") from e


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
        "• [cyan]Valores por debajo del umbral bajo:[/cyan] Código excelente ✨\n"
        "• [yellow]Valores entre bajo y medio:[/yellow] Código aceptable, revisar ocasionalmente 👀\n"
        "• [red]Valores por encima del umbral alto:[/red] Código problemático, refactoring urgente 🚨\n\n"
        "🔧 [bold]Cambiar perfil:[/bold] Use [code]--thresholds-profile strict|normal|permissive[/code]\n"
        "📚 [bold]Más info:[/bold] [link]https://github.com/APenalba/TFG#perfiles-de-umbrales[/link]",
        title="ℹ️  Información Adicional",
        border_style="green",
    )
    presentation_service.print_panel(footer_panel)


def _print_thresholds_table(table: Any, metric_names: list[str]) -> None:
    """Muestra los umbrales con Rich: cabecera, tabla y consejos."""
    _print_thresholds_header(get_threshold_config()._active_profile, len(metric_names))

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
    click.echo(f"📋 Perfil activo: {get_threshold_config()._active_profile}")
    click.echo(f"📊 Métricas disponibles: {len(metric_names)}")
    click.echo("=" * 80)

    for idx, metric_name in enumerate(metric_names, 1):
        _echo_threshold_entry(idx, metric_name)

    click.echo("\n" + "=" * 80)
    click.echo("💡 Cambiar perfil: Use --thresholds-profile strict|normal|permissive")
    click.echo("📚 Más información: https://github.com/APenalba/TFG")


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


@main.command()
def thresholds():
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
    💡 INTERPRETACIÓN DE UMBRALES:
    • Bajo:  Valores aceptables, código de calidad
    • Medio: Valores moderados, revisar si es necesario
    • Alto:  Valores problemáticos, refactoring recomendado

    \b
    📋 PERFILES DISPONIBLES:
    • strict:     Umbrales estrictos para código de alta calidad
    • normal:     Umbrales balanceados (activo por defecto)
    • permissive: Umbrales relajados para código legacy

    \b
    🔧 CAMBIAR PERFIL:
    Use --thresholds-profile en el comando analyze:
      pypex analyze --thresholds-profile strict ./src
    """
    try:
        _show_thresholds()
    except click.ClickException:
        raise
    except Exception as e:
        logger.error(f"Error al mostrar thresholds: {e}")
        raise click.ClickException(f"Error al cargar umbrales: {e}") from e


if __name__ == "__main__":
    main()
