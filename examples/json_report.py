"""Ejemplo de uso del JSONReporter para generar reportes en formato JSON.

Este archivo demuestra cómo utilizar el JSONReporter con los distintos niveles de
detalle, cómo serializar datos propios con el mismo formato (JSON estricto, sin
``NaN``) y cómo obtener el resumen de un único archivo en memoria.

Uso:
    python examples/json_report.py [ruta_proyecto] [directorio_salida]

Sin ruta de proyecto se pregunta en una terminal interactiva; sin terminal (o con
Enter) se analiza el propio paquete ``pypex``. Los reportes se escriben en
``directorio_salida`` (por defecto, el directorio actual).
"""

import sys
from pathlib import Path
from typing import Any

from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import ProjectAnalysisResult
from pypex.parser.ast_parser import ASTParser
from pypex.reporters import JSONReporter

PYPEX_DIR = Path(__file__).resolve().parent.parent / "pypex"

# Archivos que genera ``generate_json_reports`` y su contenido
REPORT_FILES = {
    "pypex_summary.json": "resumen",
    "pypex_detailed.json": "detallado",
    "pypex_full.json": "completo, con datos del AST",
    "pypex_metrics.json": "solo métricas",
    "pypex_custom.json": "personalizado",
}


def create_analyzer() -> Analyzer:
    """Analyzer con los componentes por defecto de PyPex."""
    return Analyzer(parser=ASTParser(), file_processor=FileProcessor())


def generate_json_reports(results: ProjectAnalysisResult, output_dir: Path) -> list[Path]:
    """Genera en ``output_dir`` un reporte por nivel de detalle y otro solo de métricas.

    Returns:
        Las rutas de los archivos generados.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Reporte de resumen (básico)
    print("\n📊 Generando reporte de resumen...")
    JSONReporter(output_dir / "pypex_summary.json").generate_report(results, "summary")

    # 2. Reporte detallado
    print("📋 Generando reporte detallado...")
    JSONReporter(output_dir / "pypex_detailed.json").generate_report(results, "detailed")

    # 3. Reporte completo
    print("📖 Generando reporte completo...")
    JSONReporter(output_dir / "pypex_full.json").generate_report(
        results, detail_level="full", include_ast_data=True
    )

    # 4. Reporte solo de métricas: ``to_json`` usa el mismo serializador estricto que
    # los reportes escritos a disco (rutas como texto y NaN/infinitos como null)
    print("🔢 Generando reporte de métricas...")
    metrics_path = output_dir / "pypex_metrics.json"
    metrics_data = JSONReporter.generate_metrics_only(results)
    metrics_path.write_text(JSONReporter.to_json(metrics_data), encoding="utf-8")

    return [
        output_dir / "pypex_summary.json",
        output_dir / "pypex_detailed.json",
        output_dir / "pypex_full.json",
        metrics_path,
    ]


def print_statistics(results: ProjectAnalysisResult) -> None:
    """Muestra las estadísticas básicas del análisis."""
    print("\n✅ Análisis completado:")
    print(f"   - Archivos analizados: {results.total_files}")
    print(f"   - Archivos correctos: {results.successful_files}")
    print(f"   - Líneas de código: {results.total_lines_of_code}")
    print(f"   - Tiempo de análisis: {results.analysis_time_ms / 1000:.2f}s")
    if results.project_metrics:
        print(f"   - Métricas de proyecto calculadas: {len(results.project_metrics.metrics)}")


def generate_custom_json_report(
    results: ProjectAnalysisResult, output_config: dict[str, Any]
) -> Path:
    """Genera un reporte JSON configurado desde un diccionario.

    Args:
        results: Resultados del análisis.
        output_config: Claves opcionales ``output_path``, ``detail_level``,
            ``include_ast`` y ``pretty_print``.

    Returns:
        La ruta del reporte generado (la de ``output_config`` o la por defecto).
    """
    reporter = JSONReporter(output_config.get("output_path") or "custom_report.json")
    reporter.generate_report(
        results,
        detail_level=output_config.get("detail_level", "detailed"),
        include_ast_data=output_config.get("include_ast", False),
        pretty_print=output_config.get("pretty_print", True),
    )
    output_path = Path(reporter.output_path)
    print(f"✅ Reporte personalizado generado: {output_path}")
    return output_path


def analyze_single_file_to_json(file_path: str | Path) -> dict[str, Any] | None:
    """Analiza un solo archivo y devuelve su resumen JSON en memoria.

    Returns:
        El resumen (sin puntuación de calidad de proyecto: un archivo suelto no genera
        métricas de proyecto), o ``None`` si el archivo no llegó a analizarse (por
        ejemplo, porque la configuración lo excluye).
    """
    results = create_analyzer().analyze(file_path)
    file_results = list(results.files.values())
    if not file_results:
        reasons = "; ".join(error.message for error in results.global_errors)
        print(f"⚠️ No se analizó {file_path}" + (f": {reasons}" if reasons else ""))
        return None

    summary = JSONReporter().generate_summary(results)
    file_result = file_results[0]
    print(f"✅ Archivo analizado: {file_path}")
    print(f"   - Correcto: {'sí' if file_result.was_successful else 'no'}")
    print(f"   - Líneas: {file_result.line_count}")
    return summary


def _resolve_project_path(args: list[str]) -> str:
    """Ruta del proyecto: argumento, pregunta interactiva o el propio paquete pypex."""
    if args:
        project_path = args[0]
    elif sys.stdin.isatty():
        project_path = input(
            "Introduce la ruta del proyecto a analizar (o pulsa Enter para el ejemplo): "
        ).strip()
    else:
        project_path = ""

    if not project_path:
        project_path = str(PYPEX_DIR)
        print(f"Usando el propio paquete PyPex como ejemplo: {project_path}")
    return project_path


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada: ``[ruta_proyecto] [directorio_salida]``. Devuelve el código de salida."""
    args = sys.argv[1:] if argv is None else argv
    project_path = _resolve_project_path(args)
    output_dir = Path(args[1]) if len(args) > 1 else Path.cwd()

    try:
        # Ejemplo 1: análisis completo del proyecto (se analiza una sola vez)
        print(f"Analizando proyecto: {project_path}")
        results = create_analyzer().analyze_project(project_path)
        generate_json_reports(results, output_dir)
        print_statistics(results)

        # Ejemplo 2: reporte personalizado
        print("\n🔧 Generando reporte personalizado...")
        generate_custom_json_report(
            results,
            {
                "output_path": output_dir / "pypex_custom.json",
                "detail_level": "detailed",
                "include_ast": False,
                "pretty_print": True,
            },
        )

        # Ejemplo 3: resumen en memoria de un solo archivo
        example_file = Path(project_path) / "core" / "analyzer.py"
        if example_file.exists():
            print("\n📄 Analizando archivo individual...")
            file_summary = analyze_single_file_to_json(example_file)
            if file_summary is not None:
                hot_spots = file_summary.get("hot_spots", [])
                print(f"   - Puntos críticos detectados: {len(hot_spots)}")
                if hot_spots:
                    top = hot_spots[0]
                    print(f"   - Mayor: {top['entity_name']} ({top['metric']} = {top['value']})")

        print(f"\n🎉 Reportes JSON generados en {output_dir}:")
        for name, description in REPORT_FILES.items():
            print(f"   - {name} ({description})")
    except Exception as e:
        print(f"❌ Error durante el análisis: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
