# Changelog

Todos los cambios notables de este proyecto se documentan en este fichero.

El formato se basa en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/)
y el proyecto sigue [Versionado Semántico](https://semver.org/lang/es/).

## [Unreleased]

### Añadido

- **Formatos SARIF y Markdown** (`-f sarif`, `-f markdown`):
  - `SARIFReporter` genera SARIF 2.1.0 estricto para el *code scanning* de GitHub: una regla por
    métrica (`pypex/<métrica>`, más `pypex/parse-error`) y un resultado por cada métrica de una
    entidad en nivel `medium` o superior (`very_high` → `error`, `high` → `warning`,
    `medium` → `note`), con rutas relativas a `%SRCROOT%`. Requiere `--output`.
  - `MarkdownReporter` genera un resumen en Markdown de GitHub (badge de puntuación, totales, puntos
    críticos y secciones plegables) para comentarios de PR y `$GITHUB_STEP_SUMMARY`. Sin `--output`
    se escribe en stdout: `pypex analyze -f markdown . >> "$GITHUB_STEP_SUMMARY"`.
- **Puertas de calidad para CI**: `--fail-on medium|high|very_high`, `--min-score N` y
  `--strict-parse` (y las claves `fail_on`, `min_score` y `strict_parse`). El reporte se genera
  igualmente; las puertas no superadas se listan por stderr y el comando sale con código 1.
- **Búsqueda automática de la configuración**: sin `--config` se usa el primero de `.pypex.yaml`,
  `.pypex.yml`, `pypex.yaml`, `pypex.yml` o `pyproject.toml` con `[tool.pypex]` desde la ruta
  analizada hacia arriba, hasta la raíz del repositorio git. `--no-config` la desactiva. `--config`
  acepta también `pyproject.toml`.
- **`pypex thresholds`** acepta `--config`, `--no-config` y `--thresholds-profile`.
- **Métrica `inheritance_depth` (DIT)**, registrada por defecto (17 métricas): camino de herencia más
  largo hasta `object`, con resúmenes de máximo y media por módulo y proyecto y umbrales `2/4/6`. Se
  evalúa como métrica de clase y aparece en todos los reportes y en la metodología del HTML.
- **Métrica `abc_metric` (ABC de Fitzpatrick)**, registrada por defecto (18 métricas): vector de
  asignaciones (A), ramas o llamadas (B) y condiciones (C) de cada función o método y su magnitud
  `√(A² + B² + C²)`; en una clase, magnitud media, máxima y total de sus métodos, nº de métodos y
  `high_abc_methods`. Umbrales `15/30/60`, nombre «Métrica ABC» (abreviatura `ABC`), categoría *Tamaño* en
  la metodología del HTML con ejemplos verificados contra el cálculo real, y documentada en
  `pypex-config.example.yaml` y en los README.
- **Reporte HTML**: gráficos SVG en línea (indicador de puntuación, entidades por nivel y principales
  puntos críticos), botones *Expandir todo / Contraer todo* y exportación a CSV de la tabla de archivos.
- **Empaquetado**: marcador PEP 561 `pypex/py.typed`.
- **Análisis en paralelo**: `pypex analyze -j/--jobs N` (y la clave `jobs`) reparte los archivos entre `N`
  procesos (`Analyzer(max_workers=N)`); las métricas de proyecto se calculan en el proceso principal, así
  que los resultados son idénticos a los secuenciales. Por defecto, `1` (secuencial). Si el parser, las
  métricas o la configuración no se pueden serializar, se vuelve al análisis secuencial.
- **`--sarif-min-level medium|high|very_high`** (y la clave `sarif_min_level`): nivel mínimo de los
  resultados del reporte SARIF, para que el *code scanning* de CI muestre solo los hallazgos graves
  (`-f sarif --sarif-min-level high`).
- **Formato JUnit XML** (`-f junit`, requiere `--output`): `JUnitReporter` (solo biblioteca estándar) genera
  un informe de tests para Jenkins, GitLab CI y Azure DevOps: `<testsuites name="PyPex">`, una
  `<testsuite>` por archivo, un `<testcase>` por entidad, `<failure type="complexity">` con las métricas
  que alcanzan el nivel mínimo (los mismos umbrales que SARIF), `<error type="parse_error">` para los
  archivos no analizables y una suite adicional con los errores globales graves. Las rutas son relativas al
  directorio de trabajo y se sustituyen los caracteres que XML 1.0 no admite.
- **`--junit-min-level medium|high|very_high`** (y la clave `junit_min_level`): nivel mínimo para que una
  entidad sea un test fallido en el reporte JUnit (por defecto, `high`). Como `--sarif-min-level`, se
  valida sin distinguir mayúsculas y se ignora con un aviso si el formato no es `junit`.
- **Caché incremental de análisis** (`--cache-dir DIR`, `--no-cache` y la clave `cache_dir`;
  `Analyzer(cache_dir=...)`): los resultados de cada archivo se guardan en JSON por hash de su contenido y
  del de los archivos del proyecto que importa (más la versión, las métricas activas y los umbrales). Solo se
  reanalizan los archivos que cambian y los que dependen de ellos, y las métricas de proyecto se reutilizan si
  no cambió ninguno; el resultado es idéntico al de un análisis sin caché. Sobre el propio `pypex`, un
  análisis en caliente es ~25× más rápido. Precedencia: `--no-cache` > `--cache-dir` > `cache_dir` > sin
  caché; un `cache_dir` relativo se resuelve desde el directorio del archivo de configuración y una ruta que
  existe y no es un directorio se rechaza antes de analizar. `.pypex_cache/` se añade al `.gitignore`.
- **`ConsoleReporter(width=None)`** detecta el ancho de la terminal (limitado a `[60, 140]`); el valor por
  defecto sigue siendo 80 columnas.
- **Recorrido recursivo de resultados**: `EntityAnalysisResult.walk()` y
  `FileAnalysisResult.iter_entities()` recorren las entidades a cualquier profundidad; los errores, los
  puntos críticos y las ubicaciones de `--fail-on` los usan.

### Cambiado

- `print_error()` de los servicios de presentación escribe en `stderr` (Rich usa una consola de errores
  propia, `Console(stderr=True)`), de modo que los errores nunca se mezclan con un reporte escrito en stdout
  (p. ej. `-f markdown >> "$GITHUB_STEP_SUMMARY"`).
- La recomendación general ya no suma las entidades de cada métrica: con listas de entidades cuenta
  las entidades problemáticas distintas (4 entidades que fallan 3 métricas son 4, no 12) y, con solo
  conteos por métrica, habla de incidencias («12 incidencias en 3 métricas»).
- En la metodología del HTML, los pasos numerados de los docstrings se muestran como listas ordenadas.
- **Memoización acotada en `MetricsEngine`**: dentro de un ámbito (`MetricsEngine.memoization_scope()`,
  reentrante) cada métrica calcula cada entidad una sola vez, aunque la necesiten su clase, su módulo, la
  lista de entidades o el proyecto; la caché se vacía al salir del ámbito. El análisis de cada archivo
  comparte un único ámbito entre `calculate_all_for_module` y `get_entities_from_module`, lo que evita
  recalcular Halstead y *fan-in/fan-out* de funciones y métodos: el paso de métricas baja entre un 24 % y un
  35 %, con resultados idénticos.
- `IASTParser.parse_with_astroid()` declara el parámetro `project_root` (como `ASTParser`), de modo que
  los parsers personalizados reciben la raíz del proyecto para nombrar los módulos fuera de un paquete
  clásico (PEP 420).
- Se eliminan los caminos de compatibilidad sin uso de `essential_complexity`, `halstead`, `lcom4`,
  `nesting_depth` y `BaseMetric`; los componentes de los resultados en diccionario son siempre `float`.

### Corregido

- **CLI y configuración**: solo un YAML vacío equivale a `{}`; se validan la sección `logging` y
  `log_file`, y `--verbose`/`--log-file` tienen precedencia sobre el archivo; `html`, `json` y
  `sarif` sin `--output` fallan antes de analizar; `--max-file-size` debe ser positivo; los patrones
  glob inválidos dan un error limpio.
- **Puntuación de calidad**: un proyecto en el que fallan todos los archivos ya no obtiene 100; los
  archivos con errores de sintaxis penalizan; se respetan los umbrales por tipo de entidad con un
  perfil explícito.
- **Patrones de exclusión**: `**` y los patrones de directorio (`build/`) se comportan como en glob;
  los enlaces simbólicos rotos se omiten.
- **Parser y métricas**: correcciones en los rasgos de las entidades del AST y en la precisión de
  `cognitive_complexity`, `cyclomatic_complexity`, `essential_complexity`, `halstead`,
  `advanced_coupling`, `design_complexity`, `lcom4` y `lines_of_code`.
- **Reporters**: `NaN` e infinitos no rompen la consola, el JSON ni el HTML; la consola, el JSON y el
  HTML usan los mismos nombres de métricas y los mismos criterios de alertas.
- **Caché de Astroid por proyecto**: el análisis de un proyecto descarta de la caché global de Astroid los
  módulos de código de usuario de análisis anteriores, así que un módulo homónimo de otro proyecto ya no
  altera la inferencia (acoplamiento, *fan-out*) en el mismo proceso. La biblioteca estándar y los paquetes
  instalados se conservan.
- **`cognitive_complexity` y recursión**: la recursión directa suma +1 (incremento fundamental, una sola
  vez por función), como indica la especificación de SonarSource: una llamada al propio nombre que se
  resuelve a la función, o `self.<nombre>()`, `cls.<nombre>()` o `Clase.<nombre>()` en un método. Antes no
  sumaba. La recursión indirecta no se detecta.
- **`parameter_count`**: un `self`/`cls` solo-keyword (`def m(*, self=1)`) ya no se descarta como receptor.
- **`fan_in_out`**: el Fan-Out de módulo y proyecto incluye los métodos de clases internas (las mismas
  entidades que el grafo de llamadas), y los nombres repetidos (getter/setter de una propiedad,
  redefiniciones) tienen cada uno su nodo, de modo que sus llamadas se resuelven a la primera definición en
  lugar de perderse o quedar ambiguas.
- **Parser con sintaxis de Python 3.10+**: `ASTNodeVisitor` trata `try/except*`, `match/case` (cada `case`
  es una rama; las capturas de patrones son variables), el operador morsa y los destinos `as` de
  `with`/`async with`; su grafo de llamadas usa el nombre calificado, de modo que los métodos homónimos
  (varios `__init__`) ya no se sobrescriben. Los imports dentro de `match/case` son condicionales, una
  reasignación sin anotación ya no borra la anotación anterior de un atributo o variable, y las lambdas con
  nombre anotadas (`f: Callable[[int], int] = lambda x: x`) se detectan.
- **Módulos analizados con el parser de respaldo**: su `line_end` usa el mismo conteo de líneas que el
  analizador y sus líneas cuentan en los totales del proyecto.
- **Analizador**: `analyze_file` valida la ruta antes de leerla; los paquetes de espacio de nombres
  (PEP 420) reciben nombres de módulo relativos a la raíz del proyecto; los resúmenes de complejidad omiten
  los archivos fallidos; `ASTParser.extract_functions` incluye las funciones `async`.

### CI

- Python 3.12 fijado en los workflows; cobertura mínima del 95 %; el workflow de publicación comprueba
  que la etiqueta coincide con la versión, el formato y la cobertura, y prueba el *wheel* y el *sdist*.
- Aislamiento entre tests del estado global (configuración, perfil activo y logging) y tests de
  sintaxis de Python 3.12 (PEP 695 y PEP 701).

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
