"""Reporters package - Generadores de reportes para PyPex.

Autor: Alejandro Penalba Tarrida
Licencia: MIT
"""

from pypex.reporters.console_reporter import ConsoleReporter
from pypex.reporters.html import HTMLReporter
from pypex.reporters.json_reporter import JSONReporter


class ReporterRegistry:
    """Registro de reporteros disponibles en PyPex."""

    _registry: dict[str, type] = {}

    @classmethod
    def register(cls, name: str, reporter_cls: type) -> None:
        cls._registry[name] = reporter_cls

    @classmethod
    def get_reporter(cls, name: str):
        return cls._registry.get(name)

    @classmethod
    def get_available_reporters(cls):
        return list(cls._registry.keys())


# Registrar los reporteros por defecto
ReporterRegistry.register("json", JSONReporter)
ReporterRegistry.register("html", HTMLReporter)
ReporterRegistry.register("console", ConsoleReporter)

__all__ = ["HTMLReporter", "JSONReporter", "ConsoleReporter", "ReporterRegistry", "get_reporter"]


def get_reporter(name: str, **kwargs):
    """
    Obtiene una instancia del reporter especificado.

    Args:
        name: Nombre del reporter ('html', 'json', 'console')
        **kwargs: Argumentos adicionales para el constructor del reporter

    Returns:
        Instancia del reporter solicitado

    Raises:
        ValueError: Si el nombre del reporter no es válido
    """
    reporter_cls = ReporterRegistry.get_reporter(name)
    if reporter_cls is None:
        available = ", ".join(ReporterRegistry.get_available_reporters())
        raise ValueError(f"Reporter '{name}' no encontrado. Disponibles: {available}")

    return reporter_cls(**kwargs)
