"""Ejemplo de uso del HTMLReporter para generar un reporte HTML interactivo.

El reporte es un único archivo autocontenido (estilos y scripts incrustados) con la
vista de análisis y la de metodología de las métricas; se abre con cualquier navegador.

Uso:
    python examples/html_report.py [ruta_proyecto] [archivo_salida]

Sin argumentos analiza el propio paquete ``pypex`` y escribe ``pypex_report.html`` en
el directorio actual.
"""

import sys
from pathlib import Path

from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import ProjectAnalysisResult
from pypex.parser.ast_parser import ASTParser
from pypex.reporters import HTMLReporter

PYPEX_DIR = Path(__file__).resolve().parent.parent / "pypex"
DEFAULT_OUTPUT = "pypex_report.html"


def analyze_project(project_path: str | Path) -> ProjectAnalysisResult:
    """Analiza ``project_path`` con los componentes por defecto de PyPex."""
    analyzer = Analyzer(parser=ASTParser(), file_processor=FileProcessor())
    return analyzer.analyze_project(project_path)


def generate_html_report(results: ProjectAnalysisResult, output_path: str | Path) -> Path:
    """Escribe el reporte HTML de ``results`` en ``output_path`` (crea los directorios).

    Returns:
        La ruta absoluta del reporte generado.
    """
    reporter = HTMLReporter(output_path)
    reporter.generate_report(results)
    return Path(output_path).resolve()


def build_html_in_memory(results: ProjectAnalysisResult) -> str:
    """Construye el documento HTML sin escribirlo (p. ej. para servirlo desde una web)."""
    return HTMLReporter().build_html(results)


def print_package_statistics(results: ProjectAnalysisResult) -> None:
    """Muestra las estadísticas de paquetes que usa la vista jerárquica del reporte."""
    stats = HTMLReporter().get_package_statistics(results)
    if not stats:
        return
    print("📦 Estructura del proyecto:")
    for key, value in stats.items():
        if isinstance(value, (int, float, str)):
            print(f"   - {key}: {value}")


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada: ``[ruta_proyecto] [archivo_salida]``. Devuelve el código de salida."""
    args = sys.argv[1:] if argv is None else argv
    project_path = args[0] if args else str(PYPEX_DIR)
    output_path = Path(args[1]) if len(args) > 1 else Path(DEFAULT_OUTPUT)

    try:
        print(f"🔍 Analizando proyecto: {project_path}")
        results = analyze_project(project_path)
        print(f"   - Archivos analizados: {results.total_files}")
        print(f"   - Líneas de código: {results.total_lines_of_code}")
        print_package_statistics(results)

        html = build_html_in_memory(results)
        print(f"🧱 Documento HTML construido en memoria ({len(html):,} caracteres)")

        report_path = generate_html_report(results, output_path)
        print(f"✅ Reporte HTML generado: {report_path}")
        print(f"   Ábrelo en el navegador: {report_path.as_uri()}")
    except Exception as e:
        print(f"❌ Error al generar el reporte HTML: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
