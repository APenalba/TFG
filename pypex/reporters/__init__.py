"""Reporters package - Generadores de reportes para PyPex.

Autor: Alejandro Penalba Tarrida
Licencia: MIT
"""

from pypex.reporters.console_reporter import ConsoleReporter
from pypex.reporters.html import HTMLReporter
from pypex.reporters.json_reporter import JSONReporter
from pypex.reporters.junit_reporter import JUnitReporter
from pypex.reporters.markdown_reporter import MarkdownReporter
from pypex.reporters.sarif_reporter import SARIFReporter


class ReporterRegistry:
    """Registro de reporteros disponibles en PyPex."""

    _registry: dict[str, type] = {}

    @classmethod
    def register(cls, name: str, reporter_cls: type) -> None:
        cls._registry[name] = reporter_cls

    @classmethod
    def get_reporter(cls, name: str) -> type:
        if name not in cls._registry:
            available = ", ".join(cls.get_available_reporters())
            raise ValueError(f"Reporter '{name}' no registrado. Disponibles: {available}")
        return cls._registry[name]

    @classmethod
    def get_available_reporters(cls):
        return list(cls._registry.keys())


# Registrar los reporteros por defecto
ReporterRegistry.register("json", JSONReporter)
ReporterRegistry.register("html", HTMLReporter)
ReporterRegistry.register("console", ConsoleReporter)
ReporterRegistry.register("sarif", SARIFReporter)
ReporterRegistry.register("markdown", MarkdownReporter)
ReporterRegistry.register("junit", JUnitReporter)

__all__ = [
    "ConsoleReporter",
    "HTMLReporter",
    "JSONReporter",
    "JUnitReporter",
    "MarkdownReporter",
    "ReporterRegistry",
    "SARIFReporter",
    "get_reporter",
]


def get_reporter(name: str, **kwargs):
    """
    Obtiene una instancia del reporter especificado.

    Args:
        name: Nombre del reporter ('html', 'json', 'console', 'sarif',
            'markdown', 'junit')
        **kwargs: Argumentos adicionales para el constructor del reporter

    Returns:
        Instancia del reporter solicitado

    Raises:
        ValueError: Si el nombre del reporter no es válido
    """
    return ReporterRegistry.get_reporter(name)(**kwargs)
