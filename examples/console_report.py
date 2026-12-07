"""Ejemplo de uso del ConsoleReporter para mostrar reportes en la terminal.

Este archivo demuestra cómo utilizar el ConsoleReporter con los distintos niveles
de verbosidad. Los colores se detectan automáticamente: se desactivan al redirigir
la salida a un archivo o a otro programa (p. ej. en CI).

Uso:
    python examples/console_report.py [ruta_proyecto] [quiet|normal|verbose|debug]

Sin argumentos muestra los mensajes del reporter y analiza el propio paquete
``pypex`` en modo ``quiet``.
"""

import sys
from pathlib import Path

from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import ProjectAnalysisResult
from pypex.parser.ast_parser import ASTParser
from pypex.reporters import ConsoleReporter

PYPEX_DIR = Path(__file__).resolve().parent.parent / "pypex"

VERBOSITY_LEVELS = ("quiet", "normal", "verbose", "debug")

# Qué secciones muestra cada nivel de verbosidad (además de las que siempre incluye)
_SECTIONS_BY_VERBOSITY = {
    "quiet": {},
    "normal": {"show_files": True, "show_entities": False},
    "verbose": {"show_files": True, "show_entities": True},
    "debug": {"show_files": True, "show_entities": True, "show_metrics": True},
}


def analyze_project(project_path: str | Path) -> ProjectAnalysisResult:
    """Analiza ``project_path`` con los componentes por defecto de PyPex."""
    analyzer = Analyzer(parser=ASTParser(), file_processor=FileProcessor())
    return analyzer.analyze_project(project_path)


def show_console_report(
    project_path: str | Path,
    verbosity: str = "normal",
    use_colors: bool | None = None,
) -> ProjectAnalysisResult:
    """Analiza un proyecto y muestra su reporte en la consola.

    Args:
        project_path: Ruta al proyecto a analizar.
        verbosity: Nivel de verbosidad (``quiet``, ``normal``, ``verbose`` o ``debug``).
        use_colors: Si usar colores; ``None`` los detecta según la terminal.

    Returns:
        Los resultados del análisis, por si se quieren reutilizar.

    Raises:
        ValueError: Si el nivel de verbosidad no existe.
    """
    if verbosity not in VERBOSITY_LEVELS:
        raise ValueError(
            f"Nivel de verbosidad '{verbosity}' no válido. "
            f"Niveles disponibles: {', '.join(VERBOSITY_LEVELS)}"
        )

    print(f"🔍 Analizando proyecto: {project_path}")
    print("=" * 60)

    results = analyze_project(project_path)
    reporter = ConsoleReporter(use_colors=use_colors)
    reporter.generate_report(results, verbosity, **_SECTIONS_BY_VERBOSITY[verbosity])
    return results


def demo_messages(use_colors: bool | None = None) -> None:
    """Muestra los mensajes y encabezados que ofrece el ConsoleReporter."""
    reporter = ConsoleReporter(use_colors=use_colors)

    reporter.print_section_header("Mensajes del ConsoleReporter", "🌈")
    reporter.print_success("Este es un mensaje de éxito")
    reporter.print_warning("Este es un mensaje de advertencia")
    reporter.print_error("Este es un mensaje de error")
    reporter.print_info("Este es un mensaje informativo")
    reporter.print_separator("═")


def demo_quick_summary(project_path: str | Path) -> None:
    """Muestra el resumen de una línea de un proyecto (útil en logs o scripts)."""
    results = analyze_project(project_path)
    print(f"📝 Resumen rápido: {ConsoleReporter().quick_summary(results)}")


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada: ``[ruta_proyecto] [verbosidad]``. Devuelve el código de salida."""
    args = sys.argv[1:] if argv is None else argv

    if not args:
        print("🚀 Demo del ConsoleReporter")
        print("=" * 60)
        demo_messages()
        print()
        demo_quick_summary(PYPEX_DIR)
        print("\n💡 Para analizar un proyecto concreto:")
        print("   python examples/console_report.py <ruta_proyecto> [verbosidad]")
        print(f"   Verbosidades disponibles: {', '.join(VERBOSITY_LEVELS)}")
        return 0

    project_path = args[0]
    verbosity = args[1] if len(args) > 1 else "normal"
    try:
        show_console_report(project_path, verbosity)
    except ValueError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"❌ Error durante el análisis: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
