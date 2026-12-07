# Ejemplos

Scripts que muestran cómo usar PyPex como librería, sin pasar por la CLI. Se ejecutan desde la raíz del repositorio y solo usan la API pública de los reporters. `tests/integration/test_examples.py` los ejecuta en CI, así que un cambio de API que los rompa hace fallar los tests.

## `console_report.py`

Analiza un proyecto y lo muestra con `ConsoleReporter`. Los colores se detectan automáticamente: se desactivan al redirigir la salida (p. ej. en CI).

```bash
# Con argumentos: <ruta> [quiet|normal|verbose|debug] (por defecto, normal)
uv run python examples/console_report.py pypex verbose

# Sin argumentos: muestra los mensajes del reporter y el resumen de una línea del paquete pypex
uv run python examples/console_report.py
```

## `json_report.py`

Analiza un proyecto una sola vez y escribe con `JSONReporter` cinco archivos en el directorio de salida (por defecto, el **directorio actual**):

| Archivo | Contenido |
|---|---|
| `pypex_summary.json` | Nivel `summary` |
| `pypex_detailed.json` | Nivel `detailed` |
| `pypex_full.json` | Nivel `full`, con datos del AST |
| `pypex_metrics.json` | Solo métricas (`generate_metrics_only`, serializado con `JSONReporter.to_json`) |
| `pypex_custom.json` | Reporte configurado desde un diccionario |

Además analiza `core/analyzer.py` del proyecto (si existe) y muestra su resumen en memoria, sin escribirlo a disco.

```bash
# Ruta del proyecto y, opcionalmente, directorio de salida
uv run python examples/json_report.py pypex /tmp/pypex-json

# Sin argumentos: pregunta la ruta en una terminal interactiva;
# sin terminal (o con Enter) analiza el paquete pypex
uv run python examples/json_report.py
```

## `html_report.py`

Analiza un proyecto y genera con `HTMLReporter` el reporte HTML autocontenido. También muestra cómo construir el documento en memoria (`build_html`) y cómo consultar la estructura de paquetes.

```bash
# Ruta del proyecto y, opcionalmente, archivo de salida (por defecto, pypex_report.html)
uv run python examples/html_report.py pypex /tmp/pypex/index.html
```

## Otros reporters

`SARIFReporter` (SARIF 2.1.0, para GitHub Code Scanning) y `MarkdownReporter` (comentarios de PR y `$GITHUB_STEP_SUMMARY`) se usan igual:

```python
from pypex.reporters import MarkdownReporter, SARIFReporter

SARIFReporter("pypex.sarif", min_level="high").generate_report(results)
MarkdownReporter("pypex.md", hot_spot_limit=5).generate_report(results)
```
