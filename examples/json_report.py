"""Ejemplo de uso del JSONReporter para generar reportes en formato JSON.

Este archivo demuestra cómo utilizar el JSONReporter con diferentes niveles
de detalle y configuraciones.
"""

import json
import sys
from pathlib import Path
from typing import Any

from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.parser.ast_parser import ASTParser
from pypex.reporters.json_reporter import JSONReporter


def analyze_and_generate_json_reports(project_path: str) -> None:
    """
    Ejemplo completo de análisis y generación de reportes JSON.

    Args:
        project_path: Ruta al proyecto a analizar
    """
    # Configurar componentes del analyzer
    file_processor = FileProcessor()
    ast_parser = ASTParser()
    analyzer = Analyzer(parser=ast_parser, file_processor=file_processor)

    # Analizar el proyecto
    print(f"Analizando proyecto: {project_path}")
    results = analyzer.analyze_project(project_path)

    # Generar diferentes tipos de reportes JSON

    # 1. Reporte de resumen (básico)
    print("\n📊 Generando reporte de resumen...")
    summary_reporter = JSONReporter("pypex_summary.json")
    summary_reporter.generate_report(results, detail_level="summary")

    # 2. Reporte detallado
    print("📋 Generando reporte detallado...")
    detailed_reporter = JSONReporter("pypex_detailed.json")
    detailed_reporter.generate_report(results, detail_level="detailed")

    # 3. Reporte completo
    print("📖 Generando reporte completo...")
    full_reporter = JSONReporter("pypex_full.json")
    full_reporter.generate_report(
        results,
        detail_level="full",
        include_ast_data=True,
    )

    # 4. Reporte solo de métricas
    print("🔢 Generando reporte de métricas...")
    metrics_data = JSONReporter().generate_metrics_only(results)
    Path("pypex_metrics.json").write_text(
        json.dumps(metrics_data, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Mostrar estadísticas básicas
    print("\n✅ Análisis completado:")
    print(f"   - Archivos analizados: {results.total_files}")
    print(f"   - Archivos exitosos: {results.successful_files}")
    print(f"   - Líneas de código: {results.total_lines_of_code}")
    print(f"   - Tiempo de análisis: {results.analysis_time_ms / 1000:.2f}s")

    if results.project_metrics:
        print(f"   - Métricas de proyecto calculadas: {len(results.project_metrics.metrics)}")


def generate_custom_json_report(project_path: str, output_config: dict[str, Any]) -> None:
    """
    Ejemplo de generación de reporte JSON personalizado.

    Args:
        project_path: Ruta al proyecto a analizar
        output_config: Configuración del reporte de salida
    """
    # Configurar analyzer
    file_processor = FileProcessor()
    ast_parser = ASTParser()
    analyzer = Analyzer(parser=ast_parser, file_processor=file_processor)

    # Analizar
    results = analyzer.analyze_project(project_path)

    # Crear reporter personalizado
    reporter = JSONReporter(output_config.get("output_path", "custom_report.json"))

    # Generar reporte con configuración personalizada
    reporter.generate_report(
        results,
        detail_level=output_config.get("detail_level", "detailed"),
        include_ast_data=output_config.get("include_ast", False),
        pretty_print=output_config.get("pretty_print", True),
    )

    print(f"✅ Reporte personalizado generado: {output_config.get('output_path')}")


def analyze_single_file_to_json(file_path: str) -> dict[str, Any]:
    """
    Ejemplo de análisis de un solo archivo y generación de JSON.

    Args:
        file_path: Ruta al archivo a analizar

    Returns:
        Dict con los datos del reporte de resumen (sin puntuación de calidad
        de proyecto: un archivo suelto no genera métricas de proyecto)
    """
    # Configurar analyzer
    file_processor = FileProcessor()
    ast_parser = ASTParser()
    analyzer = Analyzer(parser=ast_parser, file_processor=file_processor)

    # Analizar archivo único
    results = analyzer.analyze(file_path)

    # Generar reporte de resumen en memoria
    reporter = JSONReporter()
    summary_data = reporter.generate_summary(results)

    print(f"✅ Archivo analizado: {file_path}")
    print(f"   - Exitoso: {list(results.files.values())[0].was_successful}")
    print(f"   - Líneas: {list(results.files.values())[0].line_count}")

    return summary_data


def main():
    """Función principal para demostrar el uso del JSONReporter."""

    # Ejemplo 1: Análisis completo de proyecto
    # La ruta se toma de sys.argv[1]; si falta, se pregunta solo en una terminal
    # interactiva. Sin ruta, se analiza el propio paquete pypex.
    if len(sys.argv) > 1:
        project_path = sys.argv[1]
    elif sys.stdin.isatty():
        project_path = input(
            "Ingresa la ruta del proyecto a analizar (o presiona Enter para ejemplo): "
        ).strip()
    else:
        project_path = ""

    if not project_path:
        # Usar el propio proyecto PyPex como ejemplo
        project_path = str(Path(__file__).resolve().parent.parent / "pypex")
        print(f"Usando proyecto PyPex como ejemplo: {project_path}")

    try:
        analyze_and_generate_json_reports(project_path)

        # Ejemplo 2: Reporte personalizado
        print("\n🔧 Generando reporte personalizado...")
        custom_config = {
            "output_path": "pypex_custom.json",
            "detail_level": "detailed",
            "include_ast": False,
            "pretty_print": True,
        }
        generate_custom_json_report(project_path, custom_config)

        # Ejemplo 3: Análisis de un solo archivo
        example_file = Path(project_path) / "core" / "analyzer.py"
        if example_file.exists():
            print("\n📄 Analizando archivo individual...")
            file_summary = analyze_single_file_to_json(str(example_file))
            hot_spots = file_summary["hot_spots"]
            print(f"   - Puntos críticos detectados: {len(hot_spots)}")
            if hot_spots:
                top = hot_spots[0]
                print(f"   - Mayor: {top['entity_name']} ({top['metric']} = {top['value']})")

        print("\n🎉 ¡Todos los reportes JSON generados exitosamente!")
        print("Archivos generados:")
        print("   - pypex_summary.json (resumen)")
        print("   - pypex_detailed.json (detallado)")
        print("   - pypex_full.json (completo)")
        print("   - pypex_metrics.json (solo métricas)")
        print("   - pypex_custom.json (personalizado)")

    except Exception as e:
        print(f"❌ Error durante el análisis: {e}")


if __name__ == "__main__":
    main()
