# Ejemplos

Scripts que muestran cómo usar PyPex como librería, sin pasar por la CLI. Se ejecutan desde la raíz del repositorio.

## `console_report.py`

Analiza un proyecto y lo muestra con `ConsoleReporter`.

```bash
# Con argumentos: <ruta> [quiet|normal|verbose|debug] (por defecto, normal)
uv run python examples/console_report.py pypex verbose

# Sin argumentos: demo de los mensajes y colores del reporter (no analiza nada)
uv run python examples/console_report.py
```

## `json_report.py`

Analiza un proyecto y escribe con `JSONReporter` cinco archivos en el **directorio actual**:

| Archivo | Contenido |
|---|---|
| `pypex_summary.json` | Nivel `summary` |
| `pypex_detailed.json` | Nivel `detailed` |
| `pypex_full.json` | Nivel `full`, con datos del AST |
| `pypex_metrics.json` | Solo métricas (`generate_metrics_only`) |
| `pypex_custom.json` | Reporte configurado desde un diccionario |

Además analiza `core/analyzer.py` del proyecto (si existe) y muestra su resumen en memoria, sin escribirlo a disco.

```bash
# Ruta como primer argumento
uv run python examples/json_report.py pypex

# Sin argumentos: pregunta la ruta en una terminal interactiva;
# sin terminal (o con Enter) analiza el paquete pypex
uv run python examples/json_report.py
```

Para no ensuciar el repositorio, ejecútalo desde otro directorio:

```bash
cd "$(mktemp -d)" && uv run --project <ruta-al-repo> python <ruta-al-repo>/examples/json_report.py <ruta-al-repo>/pypex
```
