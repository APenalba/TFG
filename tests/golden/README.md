# Métricas de referencia (golden)

Este corpus pequeño fija los resultados del pipeline de análisis de PyPex para flujo de control,
comprensiones, clases, funciones anidadas, decoradores, lambdas y código asíncrono. Cada módulo
cuenta con un snapshot y hay otro para las métricas del proyecto. También se comprueba que el
reporte JSON del CLI coincide con `Analyzer` y que una segunda ejecución produce los mismos datos.

Los snapshots contienen métricas y errores por módulo y entidad, líneas, y métricas de proyecto.
Se normalizan las rutas a nombres relativos, los mensajes que incluyen la ruta del corpus, el orden
de claves y archivos, los sets y los floats (seis decimales). Se excluyen timestamps, duración,
tamaño de archivo y rutas absolutas. Los errores del reporter CLI se ordenan al compararlos porque
el reporter ejecuta las métricas en un orden distinto.

Regenera con `PYPEX_UPDATE_GOLDEN=1 uv run pytest tests/golden` o
`uv run python -m tests.golden.regenerate`. Todo diff de snapshots en una PR debe explicarse en su
descripción. Los tests fallan con las métricas cambiadas y un diff unificado.

## Diferencias de complejidad ciclomática con radon

La comparación usa archivo, nombre cualificado y línea de `def`. Las divergencias conocidas se
fijan por caso en `test_radon_crosscheck.py`; una divergencia nueva, una que desaparezca o un valor
que cambie hace fallar el test.

| Ejemplo | Diferencia conocida |
| --- | --- |
| `comprehensions.py`: `evens`, `index_pairs`, `flatten`, `upper_triangle`, `unique_lengths`, `total_positive`; `shapes.py`: `total_area` | PyPex suma +1 por cada `if` de una comprensión, pero no sus `for`; radon suma también cada `for`. |
| `functional.py`: `logged.wrapper`, `retry.decorator`, `retry.decorator.wrapper`, `make_counter.increment` | PyPex no reporta funciones anidadas como entidades; radon sí las reporta como closures. |
| `control_flow.py`: `sum_until` | radon suma el `else` del bucle. |
| `control_flow.py`: `safe_div` | radon suma el `else` de `try`. |
| `control_flow.py`: `require_positive` | radon suma `assert`; PyPex no. |
| `control_flow.py`: `handle_groups` | radon no recorre `try/except*` (CC 1); PyPex suma +1 por cada `except*` (CC 3). |
| `functional.py`: `double` | PyPex reporta la lambda de módulo como función (CC 1); radon no la reporta. |

Las funciones contenedoras (`logged`, `retry`, `make_counter`) coinciden con radon porque ninguno
suma a la función exterior las decisiones de sus funciones anidadas.

Para mantener las líneas y claves de comparación, no se deben añadir definiciones dentro de `if` o
`try` a nivel de módulo o clase. El corpus está excluido de ruff para preservar su contenido literal;
no se debe reformatear.
