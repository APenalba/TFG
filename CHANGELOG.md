# Changelog

Todos los cambios notables de este proyecto se documentan en este fichero.

El formato se basa en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/)
y el proyecto sigue [Versionado Semántico](https://semver.org/lang/es/).

## [Unreleased]

## [1.2.0] - 2026-12-07

### Añadido

- **Documentación bilingüe**: `README.md` en inglés y `README.es.md` en español, con selector de
  idioma y vista previa del reporte HTML.
- **Clasificador de alertas por entidad**: `ResultsProcessor.build_issue_classifier()` clasifica las
  alertas de cada entidad con los mismos umbrales que la puntuación de calidad.
- **Métricas declarativas**: `BaseMetric` lee `NAME`, `DESCRIPTION` y `DEFAULT_THRESHOLDS` como
  atributos de clase. `BaseMetric(name, description)` y las métricas que sobrescriben
  `get_default_thresholds` siguen funcionando.

### Cambiado

- **⚠️ Cambio incompatible en `Project.__init__`**: se eliminan los parámetros `ignore_patterns` y
  `max_file_size`, que se aceptaban pero no se usaban; el filtrado lo hace el `FileProcessor`.
  Quien los siga pasando recibirá un `TypeError`.
- **Reporte HTML rediseñado desde cero**:
  - Diseño editorial con vistas de *Análisis* y *Metodología*, tema claro por defecto y modo oscuro
    opcional, que se recuerda y se aplica antes del primer pintado (sin destello).
  - Iconos SVG en línea con trazo de 1,5 px, sin emojis.
  - Tabla de archivos filtrable y ordenable, y puntos críticos enlazados a su archivo.
  - Barra lateral con árbol de paquetes plegable; por debajo de 960 px pasa a ser un cajón lateral.
  - Explicación de la puntuación integrada en el resumen, según el perfil activo.
  - Las alertas por entidad usan la misma clasificación que la puntuación.
- **Arquitectura interna**: PyPex obtiene 100.0/100 en su propio análisis, sin ninguna alerta en todo
  el código (antes 144).
  - `ResultsProcessor`, `ConsoleReporter`, `JSONReporter`, `Analyzer` y `AstroidNodeVisitor` quedan
    como fachadas ligeras sobre módulos internos.
  - Las métricas declaran su identidad y umbrales como atributos de clase en lugar de repetir
    `__init__` y `get_default_thresholds`.
  - Las fórmulas y los umbrales de las métricas no cambian.
- **Repositorio**: renombrado de `APenalba/TFG` a `APenalba/pypex`, con las URL del README y los
  metadatos del paquete actualizadas.

### Eliminado

- Los iconos SVG de `pypex/assets`, el módulo `svg_icons.py` y los atajos de teclado del reporte HTML
  anterior; queda `/` para buscar archivos.

### CI

- La cobertura de tests sube al 97 % (2008 tests).

## [1.1.0] - 2026-12-07

### Corregido

- **Acoplamiento entre módulos**: `Ca` y Fan-In cuentan las dependencias y llamadas entre módulos,
  incluidos los imports relativos y de submódulos. CBO, RFC y MPC ya no cuentan las llamadas a
  la propia clase; CBO ignora la biblioteca estándar y MPC, los builtins.
- **Métricas**: se corrigen la agregación y las escalas de umbrales por tipo de entidad, y varios
  casos límite de `design_complexity` (`else` de un `try`) y `nesting_depth` (cabeceras de `for`,
  `while`, `with` y `match`).
- **Patrones glob y ficheros**: los patrones respetan los segmentos de ruta (`**/venv/**` ya no
  excluye `setup_venv.py`), `--ignore` y `--max-file-size` se aplican también a un único archivo y
  los archivos con errores de sintaxis cuentan como fallidos.
- **Parser**: lectura según PEP 263, también en `Project.parse_file`; `except*`, `global`/`nonlocal`
  e `ImportFrom.level` nulo se tratan correctamente.
- **Puntuación de calidad**: las dos puntuaciones cuentan cada entidad una vez. La básica es el
  porcentaje de entidades sin ninguna métrica alta; la avanzada las pondera por su peor nivel
  (1 en `high`, 0.5 en `medium`). Las métricas compuestas se evalúan con su componente principal.
- **Evaluación de clases**: solo se usan las métricas de clase (`lcom4`, `advanced_coupling`,
  `lines_of_code`); un método complejo ya no señala también a su clase.
- **LCOM4 en interfaces**: los métodos abstractos y los stubs de `ABC` y `Protocol` ya no forman
  componentes propios; una interfaz sin métodos concretos tiene LCOM4 = 0.
- **Umbrales y perfiles**: se respetan el perfil activo y los umbrales personalizados, y
  `permissive` ya no es más estricto que `normal`. La documentación describe `permissive` como se
  calcula: umbrales `medium` escalados por 1.5.
- **Orden de las métricas**: es el del registro; antes cambiaba entre ejecuciones según
  `PYTHONHASHSEED`.
- **Consola y logging**: las barras de progreso van a `stderr`, se respetan `NO_COLOR`,
  `FORCE_COLOR` y la salida sin TTY, y los mensajes de registro ya no ensucian el reporte.
- **Reporte HTML en móvil** (verificado en Chromium): la página ya no desborda la pantalla, las
  tablas y rutas largas no quedan recortadas y los saltos a una sección no la dejan bajo la cabecera.

### Cambiado

- **Umbrales de `design_complexity`**: pasan de 2/5/10 a 5/10/20, la escala de McCabe para v(G).
- **Idioma**: el reporte de consola y las recomendaciones están en español.
- **Hot spots**: una entrada por entidad con todas sus métricas destacadas.
- **Rendimiento**: cada archivo se lee una sola vez y el cuerpo de cada función se recorre una vez.
- **Complejidad interna**: se dividen las funciones más complejas de PyPex; ninguna alcanza ya el
  nivel alto de complejidad ciclomática ni cognitiva en su propio análisis.
- **Iconos SVG**: se cargan con `importlib.resources`, también desde un wheel instalado.
- **Documentación y metadatos**: README y configuración de ejemplo alineados con el comportamiento
  real; el paquete declara las URL de página principal e incidencias.

### Eliminado

- Código muerto, como `ResultsProcessor._generate_advanced_recommendations`.

### CI

- La cobertura de tests sube al 96 %.
- Nuevo job `Build & Wheel Smoke Test`: construye el wheel, comprueba sus recursos estáticos, lo
  instala en un entorno aislado y ejecuta un análisis de prueba.
- Nuevo workflow de release: al publicar una etiqueta `v*`, valida el proyecto y crea la release
  de GitHub con el wheel y el sdist.
- El workflow de GitHub Pages crea `.nojekyll`; `ruff-pre-commit` usa la misma versión de Ruff que
  el entorno de desarrollo.

## [1.0.0] - Versión inicial

### Añadido

- Análisis de 16 métricas de complejidad, tamaño, acoplamiento, cohesión y diseño para código Python,
  con umbrales configurables (perfiles `strict`, `normal` y `permissive`).
- Interfaz de línea de comandos `pypex` con los subcomandos `analyze` y `thresholds`.
- Reporters de consola (con cuatro niveles de verbosidad), JSON y HTML autocontenido,
  con navegación por árbol de paquetes, búsqueda y documentación integrada de métricas.
- Configuración mediante fichero YAML o JSON.
- Suite de tests unitarios, de integración y de referencia (golden).

[Unreleased]: https://github.com/APenalba/pypex/compare/v1.2.0...HEAD
[1.2.0]: https://github.com/APenalba/pypex/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/APenalba/pypex/compare/9dd7a48...v1.1.0
[1.0.0]: https://github.com/APenalba/pypex/tree/9dd7a48
