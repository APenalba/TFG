"""Configuración común de pytest."""

import logging

import pytest

from pypex.metrics.registry import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.services import logging_service
from pypex.services.config_service import ConfigService


@pytest.fixture(autouse=True)
def _restore_metrics_registry():
    """Restaura el registro global de métricas tras cada test.

    El registro es un singleton: las métricas falsas que un test registre en él
    afectarían a los demás.
    """
    registry = get_registry()
    saved = dict(registry._metrics)
    yield
    registry._metrics.clear()
    registry._metrics.update(saved)


def _reset_config_and_thresholds() -> None:
    ConfigService().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


@pytest.fixture(autouse=True)
def _reset_global_services():
    """Aísla los singletons de servicios entre tests.

    ``ConfigService``, el perfil activo de ``ThresholdConfig`` y el estado
    global de ``logging_service`` (archivo de log, loggers cacheados, servicio
    de presentación y gestor de progreso) se restauran antes y después de
    cada test para que ningún test dependa del orden de ejecución.
    """
    # Algunos tests descartan el singleton (``ConfigService._instance = None``);
    # se restaura la instancia original porque ThresholdConfig la cachea.
    saved_config_instance = ConfigService()
    _reset_config_and_thresholds()
    saved_loggers = dict(logging_service._loggers)
    saved_explicit = dict(logging_service._explicit_log_files)
    saved_presentation = logging_service._presentation_service
    saved_progress = logging_service._progress_manager
    saved_parent_handlers = list(logging.getLogger(logging_service._PARENT_LOGGER_NAME).handlers)
    logging_service._active_log_file = None

    yield

    ConfigService._instance = saved_config_instance
    _reset_config_and_thresholds()
    logging_service._active_log_file = None
    logging_service._presentation_service = saved_presentation
    logging_service._progress_manager = saved_progress

    logging_changed = (
        logging_service._loggers.keys() != saved_loggers.keys()
        or logging_service._explicit_log_files != saved_explicit
        or logging.getLogger(logging_service._PARENT_LOGGER_NAME).handlers != saved_parent_handlers
    )
    if not logging_changed:
        return

    # Cerrar los loggers creados durante el test y reconstruir los handlers
    # con la configuración por defecto (sin archivo de log activo).
    for name in list(logging_service._loggers):
        if name not in saved_loggers:
            logging_service._close_handlers(logging_service._loggers[name])
            del logging_service._loggers[name]
    logging_service._explicit_log_files.clear()
    logging_service._explicit_log_files.update(saved_explicit)
    logging_service._configure_parent_logger()
    for name, logger in saved_loggers.items():
        logging_service._configure_logger_handlers(logger, saved_explicit.get(name))
