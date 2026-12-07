# PyPex: analizador de métricas de complejidad y calidad para Python

<div align="center">

[English](README.md) | **Español**

[![Python Version](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Status](https://img.shields.io/badge/status-stable-green.svg)](https://github.com/APenalba/pypex)
[![CI](https://github.com/APenalba/pypex/actions/workflows/ci.yml/badge.svg)](https://github.com/APenalba/pypex/actions/workflows/ci.yml)

[Ver reporte interactivo de PyPex sobre su propio código](https://apenalba.github.io/pypex)

<a href="https://apenalba.github.io/pypex">
  <img src="docs/assets/html-report-preview.png" alt="Vista previa del informe HTML de PyPex" width="900" />
</a>

</div>

---

## Índice

- [Qué es PyPex](#qué-es-pypex)
- [Características](#características)
- [Instalación](#instalación)
- [Uso rápido](#uso-rápido)
- [Métricas disponibles](#métricas-disponibles)
- [Metodología de las métricas](#metodología-de-las-métricas)
- [Comandos CLI](#comandos-cli)
- [Configuración](#configuración)
- [Formatos de salida](#formatos-de-salida)
- [Perfiles de umbrales](#perfiles-de-umbrales)
- [Arquitectura](#arquitectura)
- [Testing](#testing)
- [Contribuir](#contribuir)
- [Contacto](#contacto)
- [Licencia](#licencia)

---

## Qué es PyPex

PyPex es un analizador estático de código Python que calcula 18 métricas de complejidad, tamaño, acoplamiento,
cohesión y diseño sobre el AST de [astroid](https://github.com/pylint-dev/astroid), y las presenta en consola,
JSON, SARIF, JUnit XML, Markdown o un informe HTML autocontenido. Nació como Trabajo de Fin de Grado (TFG) y se usa como herramienta de
línea de comandos o como librería.

Casos de uso:

- Localizar funciones, clases y módulos candidatos a refactorización.
- Comparar la complejidad de un proyecto frente a umbrales configurables.
- Detener un pipeline de CI según el nivel de complejidad, la puntuación de calidad o los errores de análisis (`--fail-on`, `--min-score`, `--strict-parse`).
- Publicar los resultados en el *code scanning* de GitHub (SARIF), en los informes de tests de Jenkins o GitLab CI
  (JUnit XML) o en un *pull request* o resumen de job (Markdown).
- Generar datos estructurados (JSON) para integrarlos en otras herramientas.

---

## Características

- **18 métricas** agrupadas en complejidad estructural, específicas de Python, tamaño, acoplamiento y cohesión, y diseño. Cada una documenta qué cuenta y en qué difiere de otras herramientas (ver [Metodología](#metodología-de-las-métricas)).
- **Cuatro niveles de análisis**: función/método, clase, módulo y proyecto. No todas las métricas se calculan en todos los niveles; la tabla de [métricas](#métricas-disponibles) lo indica.
- **Seis formatos de salida**: consola (con colores ANSI y cuatro niveles de verbosidad), JSON, SARIF 2.1.0 (*code scanning* de GitHub), JUnit XML (Jenkins, GitLab CI, Azure DevOps), Markdown de GitHub (comentarios de PR y `$GITHUB_STEP_SUMMARY`) e informe HTML autocontenido con gráficos SVG en línea y exportación a CSV.
- **Puertas de calidad para CI**: `--fail-on`, `--min-score` y `--strict-parse` terminan con código 1 después de escribir el reporte.
- **Análisis repetidos rápidos**: una caché incremental por hash de contenido (`--cache-dir`) solo vuelve a analizar los archivos que cambian (~25× más rápido en caliente sobre el propio PyPex), y análisis en paralelo con `--jobs`.
- **Umbrales configurables** por métrica (`low`/`medium`/`high`) y tres perfiles (`strict`, `normal`, `permissive`).
- **Configuración por archivo** YAML, JSON o `pyproject.toml` (`[tool.pypex]`), que se descubre automáticamente desde la ruta analizada, y por opciones de línea de comandos (estas últimas tienen precedencia).
- **Filtros**: patrones glob de exclusión, selección y exclusión de métricas, y límite de tamaño de archivo.
- **API de Python** para integrarlo como librería (ver [`examples/`](examples/README.md)).

---

## Instalación

Requiere **Python 3.12 o superior** y [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/APenalba/pypex.git
cd pypex

# Crea el entorno e instala las dependencias (incluido el grupo de desarrollo)
uv sync

# Verifica la instalación
uv run pypex --help
```

También se puede invocar como módulo: `uv run python -m pypex --help`.

Para desarrollo, instala además los hooks de pre-commit:

```bash
uv run pre-commit install
```

---

## Uso rápido

Los ejemplos usan `pypex` directamente. Con `uv`, antepón `uv run` o activa el entorno virtual del proyecto.

```bash
# Analizar un directorio (salida de consola) o un archivo
pypex analyze ./src
pypex analyze mi_script.py

# Más o menos detalle en consola: quiet, normal, verbose, debug
pypex analyze --verbosity verbose ./src

# Informe HTML y datos JSON
pypex analyze --format html --output reporte.html ./src
pypex analyze --format json --output datos.json ./src

# SARIF para el code scanning de GitHub; Markdown por stdout para el resumen del job
pypex analyze --format sarif --output pypex.sarif ./src
pypex analyze --format markdown ./src >> "$GITHUB_STEP_SUMMARY"

# JUnit XML para los informes de tests de Jenkins o GitLab CI
pypex analyze --format junit --output pypex-junit.xml ./src

# Puertas de calidad para CI: código de salida 1 si alguna no se cumple
pypex analyze --fail-on high --min-score 80 --strict-parse ./src

# Analizar los archivos en paralelo con 4 procesos
pypex analyze --jobs 4 ./src

# Análisis incremental: en la siguiente ejecución solo se reanalizan los archivos que cambian
pypex analyze --cache-dir .pypex_cache ./src

# Solo algunas métricas
pypex analyze -m cyclomatic_complexity -m cognitive_complexity ./src

# Configuración desde archivo (se descubre sola si se omite), perfil estricto y exclusiones
pypex analyze --config pypex-config.example.yaml ./src
pypex analyze --thresholds-profile strict ./src
pypex analyze --ignore "**/tests/**" --ignore "**/migrations/**" ./src

# Mostrar las métricas y sus umbrales vigentes
pypex thresholds
```

Salida de `pypex analyze pypex` sobre este repositorio (extracto; ninguna entidad alcanza el nivel `high`,
así que `--fail-on high` se cumple y el reporte JUnit no tiene fallos):

```text
════════════════════════════════════════════════════════════════════════════════
                      🔍 Reporte de análisis PyPex - pypex
════════════════════════════════════════════════════════════════════════════════

📊 Resumen:
   Archivos analizados: 82 | Correctos: 82 | Fallidos: 0 | Tasa de éxito: 100.0%
   Total LOC: 23,411 | Tiempo de análisis: 4.49s

💎 Puntuación de calidad: 100.0/100 (Excelente)
...
📁 Resumen de archivos:
   ✅ Archivos sin problemas (82):
...
✅ ¡Excelente! No hay recomendaciones.
...
```

Con `--verbosity quiet`:

```text
✅ pypex: 82/82 archivos, 23411 LOC, Calidad: 100.0/100
```

---

## Métricas disponibles

PyPex implementa **18 métricas** en cinco categorías. En las tablas, «estadísticas en clase» indica que en una clase se informan la media, el máximo, el mínimo y el número de métodos, no un valor agregado.

### Complejidad estructural

| Métrica (`nombre`) | Qué mide | Niveles |
|--------------------|----------|---------|
| Complejidad Ciclomática (`cyclomatic_complexity`) | 1 + puntos de decisión (McCabe) | Función (estadísticas en clase) |
| Complejidad Cognitiva (`cognitive_complexity`) | Estructuras de control penalizadas por su anidamiento | Función (estadísticas en clase) |
| Profundidad de Anidamiento (`nesting_depth`) | Máximo de bloques anidados | Función (estadísticas en clase) |
| Complejidad Esencial (`essential_complexity`) | 1 + salidas no estructuradas (`break`, `continue`, `raise`, `yield`, `return` anticipado) | Función (estadísticas en clase) |
| Complejidad Lógica (`logical_complexity`) | 1 + operadores `and`/`or` | Función (estadísticas en clase) |

### Específicas de Python

| Métrica (`nombre`) | Qué mide | Niveles |
|--------------------|----------|---------|
| Complejidad de Comprensiones (`comprehension_complexity`) | Nº de cláusulas `if` y de `for` adicionales en comprensiones y expresiones generadoras | Función (estadísticas en clase) |
| Profundidad de Comprensiones Anidadas (`nested_comprehension_depth`) | Máximo anidamiento de cláusulas `for` en comprensiones | Función (estadísticas en clase) |
| Manejo de Excepciones (`exception_handling_complexity`) | Bloques `try` + cláusulas `except` / `except*` | Función (estadísticas en clase) |
| Complejidad de Generadores (`generator_complexity`) | Nº de `yield` / `yield from` | Función (estadísticas en clase) |

### Tamaño

| Métrica (`nombre`) | Qué mide | Niveles |
|--------------------|----------|---------|
| Líneas de Código (`lines_of_code`) | SLOC: líneas que no están en blanco, no son solo comentario y no son docstring | Función, clase, módulo, proyecto |
| Conteo de Parámetros (`parameter_count`) | Nº de parámetros (incluye `*args`, `**kwargs`; excluye `self`/`cls` en métodos, salvo `@staticmethod`) | Función y método; media por método en clase; no aplica a módulo ni proyecto |
| Métrica ABC (`abc_metric`) | Vector de Fitzpatrick de asignaciones (A), ramas o llamadas (B) y condiciones (C), y su magnitud √(A² + B² + C²) | Función y método; en clase, magnitud media, máxima y total, nº de métodos y métodos ≥ `medium` |

### Acoplamiento y cohesión

| Métrica (`nombre`) | Qué mide | Niveles |
|--------------------|----------|---------|
| Fan-In/Fan-Out (`fan_in_out`) | Fan-out: nº de destinos de llamada distintos. Fan-in: nº de funciones/métodos que llaman a cada entidad (grafo de llamadas del módulo o proyecto) | Función (fan-out), clase, módulo, proyecto (con fan-in) |
| LCOM4 (`lcom4`) | Componentes conexos del grafo de métodos concretos (sin `@staticmethod` ni métodos abstractos) | Clase |
| Acoplamiento Avanzado (`advanced_coupling`) | CBO, RFC, MPC (clase, sin contar llamadas a la propia clase); Ce, Ca, inestabilidad, abstracción, distancia a la secuencia principal (módulo y proyecto) | Clase, módulo, proyecto |

### Diseño

| Métrica (`nombre`) | Qué mide | Niveles |
|--------------------|----------|---------|
| Complejidad de Diseño (`design_complexity`) | iv(G) de McCabe: 1 + decisiones que contienen o gobiernan una llamada (1 ≤ iv(G) ≤ v(G)) | Función (estadísticas en clase) |
| Profundidad de herencia (`inheritance_depth`) | DIT: camino de herencia más largo desde la clase hasta `object` (la rama más profunda, no el tamaño del MRO) | Clase; módulo y proyecto (máximo, media y clases profundas) |
| Halstead (`halstead`) | η1, η2, N1, N2, vocabulario, longitud, volumen, dificultad, esfuerzo, tiempo, bugs | Función, clase, módulo, proyecto |

El cálculo exacto de cada una se detalla en [Metodología de las métricas](#metodología-de-las-métricas).

## Metodología de las métricas

PyPex calcula las métricas sobre el AST de [astroid](https://github.com/pylint-dev/astroid). Esta sección
describe exactamente qué cuenta cada métrica y en qué se diferencia de otras herramientas como
[radon](https://radon.readthedocs.io/).

### Entidades analizadas

- **Funciones**: funciones y funciones asíncronas, incluidas las lambdas asignadas a una variable.
- **Métodos**: funciones definidas dentro de clases.
- **Clases**: clases detectadas en el código.
- **Funciones anidadas** (closures y funciones internas) **no** son entidades propias.

Las métricas de complejidad (incluida Halstead) recorren el cuerpo de la función sin entrar en sus
funciones ni clases anidadas, que por tanto no suman a la función que las contiene; las lambdas en
línea sí forman parte de la expresión donde aparecen. El código suelto a nivel de módulo (fuera de
funciones y clases) no se mide con métricas de función.

### Niveles de cálculo

- **Función / método**: valor numérico de cada métrica (Halstead devuelve un diccionario).
- **Clase**: estadísticas sobre sus métodos (media, máximo, mínimo, nº de métodos y nº de métodos por
  encima de un límite), además de LCOM4, CBO/RFC/MPC y DIT. Para la complejidad no se suma el total de la clase.
- **Módulo**: solo líneas de código, Halstead, Fan-Out (media) y acoplamiento avanzado (Ce, inestabilidad,
  abstracción, distancia).
- **Proyecto**: agregados de líneas de código, Halstead, Fan-Out y acoplamiento avanzado (incluido Ca).
- La complejidad ciclomática, la cognitiva y el resto de métricas de función **no** se agregan a nivel de
  módulo ni de proyecto.

### Complejidad ciclomática (`cyclomatic_complexity`)

`CC = 1 + puntos de decisión`. Suman:

| Construcción | Incremento |
|---|---|
| `if`, cada `elif` | +1 |
| expresión condicional (`x if c else y`) | +1 |
| `for`, `async for`, `while` | +1 |
| cada `if` de una comprensión o expresión generadora | +1 |
| cada `except` o `except*` de un `try` | +1 |
| cada `case` refutable de un `match` | +1 |
| cada guarda `case … if …` | +1 |
| expresión booleana con *n* operandos (`a and b and c`) | +(n − 1) |

No suman: `else` (de `if`, bucles o `try`), `finally`, `with`, `assert`, los `for` de las comprensiones
ni los `case` irrefutables sin guarda (`case _`, `case nombre`).

**Decisiones que difieren de radon:**

1. **Cláusulas `for` de las comprensiones.** PyPex suma sus `if` pero no sus `for`; radon suma ambos.
   La iteración de las comprensiones se mide aparte con `comprehension_complexity`,
   `nested_comprehension_depth` y `nesting_depth`.
2. **`else` de bucles y de `try`, y `assert`** no suman en PyPex; en radon sí.
3. **Funciones anidadas.** Ninguna de las dos herramientas las suma a la función contenedora, pero radon
   las reporta por separado como closures y PyPex no.

Ejemplo (verificado con PyPex y radon 6.0.1):

| Función | PyPex | radon |
|---|---:|---:|
| `return [x for x in xs if x > 0]` | 2 | 3 |
| función con un closure que contiene un `if` | 1 | 1 (closure aparte con 2) |
| `if / elif / else` | 3 | 3 |
| `return 1 if x else 0` | 2 | 2 |
| `match` con `case 1` y `case _` | 2 | 2 |
| `for … if … break … else` | 3 | 4 |
| `try / except / else` | 2 | 3 |
| `assert x` | 1 | 2 |

Sobre el código de click 8.5, el 92 % de las funciones obtiene la misma CC en ambas herramientas;
el resto de diferencias se explica por las reglas anteriores.

### Complejidad cognitiva (`cognitive_complexity`)

Sigue la especificación de SonarSource (G. Ann Campbell, 2018). El recorrido empieza en el cuerpo de la
función con nivel de anidamiento 0:

- **Incremento estructural** (+1 más el nivel de anidamiento): `if`, expresión condicional, `for`,
  `async for`, `while`, cada `except` / `except*` y `match` (una sola vez; los `case` suman 0).
- **Incremento híbrido** (+1 sin penalización): cada `elif`, el `else` de un `if`, el `else` de un bucle
  o de un `try` y cada guarda de un `case` (`case x if cond:`).
- **Recursión** (+1, una sola vez por función): recursión directa, es decir, una llamada al propio nombre de
  la función que se resuelve a ella misma, o `self.<nombre>()`, `cls.<nombre>()` o `Clase.<nombre>()` en un
  método. La recursión indirecta (`a` → `b` → `a`) no se detecta.
- **Operadores booleanos**: +1 por cada secuencia de operadores iguales leída de izquierda a derecha
  (`a and b and c` → +1, `a and b or c` → +2, `a and not (b and c)` → +2).
- **Anidamiento**: los cuerpos de `if`/`elif`/`else`, bucles, `except`, `else` de `try`, cada `case` de un
  `match`, la expresión condicional completa y las lambdas en línea quedan un nivel más adentro. El
  cuerpo de `try` y el de `finally` no anidan, y las condiciones de `if`, `elif` y bucles se evalúan al
  nivel de la propia estructura.
- No suman: `try`, `finally`, `with`, comprensiones, `break`/`continue` ni la recursión indirecta.

### Profundidad de anidamiento (`nesting_depth`)

Máximo de bloques anidados dentro del cuerpo. Añaden un nivel: el cuerpo y el `else` de un `if`, `for`,
`while`, `try` (sus `except` no añaden otro), `with`, `match` (sus `case` no añaden otro) y cada
comprensión o expresión generadora. Un `elif` es una rama hermana del `if` y queda a su mismo nivel:
`if / elif / elif / else` tiene profundidad 1, mientras que un `if` dentro de un `else:` tiene
profundidad 2. Un `try/except` tiene profundidad 1.

### Complejidad esencial (`essential_complexity`)

No es la complejidad esencial de McCabe (reducibilidad del grafo), sino una aproximación:
`1 + nº de break + continue + raise + yield/yield from + return anticipados`. Un `return` no cuenta si
está en posición final: es la última sentencia del cuerpo o la última de una rama de la última sentencia
(`if`/`else`, `match`, `with` o `try`), aplicado de forma recursiva. Un `return` dentro de un bucle
nunca está en posición final.

### Métricas específicas de Python

- `logical_complexity`: `1 + Σ(n − 1)` sobre todas las expresiones `and`/`or`.
- `comprehension_complexity`: por cada comprensión (`list`, `set`, `dict`) o expresión generadora, nº de
  cláusulas `if` más las cláusulas `for` adicionales a la primera (`[x for r in m for x in r]` suma 1).
- `nested_comprehension_depth`: máxima profundidad de iteración en comprensiones; cada cláusula `for` es
  un nivel, también dentro de comprensiones anidadas (1 = un único `for`).
- `exception_handling_complexity`: nº de bloques `try` (incluidos los de `except*`) + nº de cláusulas
  `except` / `except*`.
- `generator_complexity`: nº de expresiones `yield` y `yield from` (las expresiones generadoras no cuentan).

### Tamaño

- `lines_of_code`: SLOC = líneas que no están en blanco, no son solo un comentario y no forman parte del
  docstring. En clases, módulos y proyecto el resultado incluye además líneas de documentación, comentarios,
  ratios de documentación y comentarios, y nº de imports. El SLOC de una clase ya incluye el de sus métodos
  (`class_sloc` es la parte propia de la clase), de modo que no se cuenta dos veces al agregar.
- `parameter_count`: parámetros de la firma (posicionales, solo-posicionales, solo-keyword, `*args`,
  `**kwargs`). En métodos no se cuenta el primer parámetro `self` o `cls`; en funciones libres y
  `@staticmethod` se cuentan todos. En una clase se informa la media por método con el mismo criterio.
  No se calcula para módulos ni para el proyecto (el resultado es `None` y no aparece en el informe). Un
  `self`/`cls` solo-keyword (`def m(*, self=1)`) nunca se trata como receptor.
- `abc_metric`: métrica ABC de Jerry Fitzpatrick (1997), una medida de tamaño menos sensible al formato que
  el SLOC. **A**signaciones: cada destino de `=` (`a = b = 0` suma 2), las asignaciones aumentadas (`+=`…),
  las anotadas con valor (`x: int = 0`; `x: int` sin valor no suma) y el operador morsa `:=`.
  **B** (ramas): cada llamada a función o método e instanciación de clase. **C**ondiciones: cada operador de
  comparación (`a < b < c` suma 2), `if`/`elif`, expresión condicional, `for`/`async for`/`while`, `try` y
  cada `except`/`except*`, `match`, cada `case` y su guarda, cada operando `and`/`or` adicional y cada filtro
  `if` de una comprensión. Una función informa `assignments`, `branches`, `conditions` y `magnitude`
  (`√(A² + B² + C²)`, redondeada a 2 decimales), y su nivel se juzga por la magnitud. Una clase informa la
  magnitud media (`average`), máxima (`max`) y total (`total`) de sus métodos, `method_count` y
  `high_abc_methods` (métodos que alcanzan `medium`), resumida por `max`; como en las demás métricas por
  método, las alertas se señalan en los métodos, no en la clase. Las funciones y clases anidadas no suman;
  las lambdas en línea sí. No se calcula para módulos ni para el proyecto. Umbrales
  (`15 / 30 / 60`):

  | Magnitud | Nivel | Lectura |
  |---|---|---|
  | < 15 | Baja | Función pequeña y fácil de seguir |
  | 15 – 30 | Media | Aceptable; vigilar su crecimiento |
  | 30 – 60 | Alta | Considerar dividir la función |
  | ≥ 60 | Muy alta | Refactoring recomendado |

### Acoplamiento, cohesión y diseño

- **Llamadas de una función**: destinos distintos que astroid consigue inferir (por ejemplo `builtins.len`).
  Si la inferencia falla con error se usa el texto de la llamada; las llamadas no inferibles se descartan.
  No incluye las llamadas hechas en decoradores ni en funciones anidadas.
- `fan_in_out`: en función es el fan-out, el nº de llamadas distintas. El fan-in se calcula con un grafo
  de llamadas del módulo (`calculate_module`, solo llamadas internas) o del proyecto (`calculate_project`)
  y se informa como `avg_fan_in`, `max_fan_in` y `total_fan_in` (junto a `avg_fan_out` y `max_fan_out`).
  Cada llamada se resuelve, por este orden, por qname exacto de astroid, `self.<m>`/`cls.<m>` en la misma
  clase, nombre calificado (`Clase.método`, `módulo.función`) y nombre simple de función. Las llamadas
  ambiguas o externas y las autollamadas no crean aristas. En clase, módulo y proyecto añade además la
  media de llamadas y el acoplamiento por herencia e imports.
- `design_complexity`: complejidad de diseño iv(G) de McCabe, 1 + nº de puntos de decisión que contienen
  o gobiernan una llamada. Cuentan `if`/`elif`, `x if c else y`, `for`, `while`, cada `except` (si el
  `try` o el `except` llaman a algo), cada `case` (y su guarda), los `if` de una comprensión y los
  operandos `and`/`or`, siempre que contengan una llamada. No entra en funciones ni clases anidadas.
  Una función sin decisiones que gobiernen llamadas vale 1 aunque llame a muchas funciones, y siempre
  se cumple 1 ≤ iv(G) ≤ v(G). Los umbrales (5/10/20) siguen la escala de McCabe para v(G), con 10 como
  límite por función: orquestar unas pocas llamadas (iv(G) de 5 a 9) es normal, y con el antiguo
  `medium` de 5 se marcaba en torno al 23 % de las funciones del propio PyPex (con 10, el 6 %).
- `lcom4`: grafo cuyos nodos son los métodos de la clase, sin contar los `@staticmethod`. Hay arista si dos
  métodos acceden al mismo atributo a través de su primer parámetro (`self.x`, también al escribirlo o
  borrarlo; no se mira dentro de funciones o clases anidadas) o si uno llama al otro con `self.m()`,
  `cls.m()` o `Clase.m()`. Las llamadas `self.m()` no cuentan como acceso a atributo, y llamadas como
  `dict.get` u `obj.get` no se confunden con un método propio `get`. El valor es el nº de componentes
  conexos (1 = clase cohesionada). Los métodos abstractos (`@abstractmethod` y, en clases abstractas o
  `Protocol`, los que solo tienen `...`, `pass`, docstring o `raise NotImplementedError`) siguen en el
  grafo para unir a los métodos que los llaman, pero solo cuentan los componentes con algún método
  concreto: una interfaz sin métodos concretos vale 0, como una clase sin métodos.
- `advanced_coupling`: en clase, CBO = clases base (sin `object`) + clases externas usadas; RFC = métodos
  propios + métodos externos llamados; MPC = nº de llamadas externas. Las llamadas a la propia clase
  (`self.m()`, `cls.m()`, `Clase.m()`) no cuentan en ninguna, y CBO ignora además los builtins, los
  receptores que son variables locales y las clases base ya contadas. En módulo, Ce = nº de dependencias
  distintas, inestabilidad I = Ce/(Ca+Ce), abstracción A = clases abstractas/clases y distancia
  D = |A + I − 1|. Ca solo se calcula a nivel de proyecto, contando cuántos módulos importan a cada uno
  (una vez por módulo importador). La distancia D (0–1) se interpreta con sus propios umbrales
  (0,2 / 0,4 / 0,7), no con los de CBO.
- `inheritance_depth`: DIT de Chidamber y Kemerer. Una clase sin bases (o solo con `object`) vale 0 y cada
  nivel de herencia suma 1; con herencia múltiple cuenta la rama más profunda, no el tamaño del MRO. Las
  bases de la biblioteca estándar cuentan como cualquier otra (`class MiError(Exception)` vale 2); las bases
  que no se pueden inferir y las formas especiales de `typing` (`Generic`, `Protocol`, `TypedDict`,
  `NamedTuple`) cuentan como un nivel. En clase informa `dit`, `direct_bases` y `ancestors`; en módulo y
  proyecto, `max_dit`, `avg_dit`, `class_count` y `deep_classes`. Umbrales: `2 / 4 / 6`.

### Halstead (`halstead`)

Aproximación sobre el AST en la que cada nodo cuenta solo sus propios símbolos, así que nada se cuenta dos
veces. Operadores: aritméticos, unarios, booleanos (`and`/`or` cuentan *n − 1* veces) y cada operador de
una comparación encadenada; asignaciones (`=`, `+=`…, `:`, `:=`); llamada `()`, subíndice `[]` y acceso a
atributo `.`; y las palabras clave de control (`if`, `elif`, `else`, `for`, `while`, `try`, `except`,
`finally`, `with`, `match`, `case`, `return`, `yield`, `raise`, `break`, `continue`, `assert`, `await`,
`del`, también los `for`/`if` de las comprensiones). Operandos: nombres leídos o asignados, nombres de
atributo y constantes (distinguidas por tipo: `1`, `1.0`, `"1"` y `True` son operandos distintos). Con
η1/η2 (únicos) y N1/N2 (totales): vocabulario η = η1 + η2, longitud N = N1 + N2, volumen V = N·log2 η,
dificultad D = (η1/2)·(N2/η2), esfuerzo E = D·V, tiempo T = E/18 s y bugs B = V/3000. Los valores no son
comparables con los de otras herramientas, porque cada una clasifica operadores y operandos de forma
distinta.

### Limitaciones conocidas

- Las funciones anidadas no se reportan como entidades ni suman a la función contenedora, así que su
  complejidad no aparece en ningún resultado.

---

## Comandos CLI

### `pypex analyze`

```text
pypex analyze [OPCIONES] RUTA
```

`RUTA` es un archivo o un directorio.

| Opción | Descripción |
|--------|-------------|
| `-o`, `--output ARCHIVO` | Archivo de salida del reporte. Obligatorio con `html`, `json`, `sarif` y `junit`; con `console` (sin colores) o `markdown` escribe el reporte en el archivo en lugar de imprimirlo por stdout |
| `-f`, `--format` | `console` (por defecto), `html`, `json`, `sarif`, `markdown` o `junit` |
| `-c`, `--config ARCHIVO` | Archivo de configuración YAML, JSON o `pyproject.toml` (`[tool.pypex]`). Sin esta opción se busca uno automáticamente (ver [Configuración](#configuración)) |
| `--no-config` | Desactiva la búsqueda automática del archivo de configuración |
| `--verbosity` | `quiet`, `normal` (por defecto), `verbose` o `debug`. Solo aplica al formato `console` |
| `-m`, `--metrics MÉTRICA` | Métricas a calcular (repetible). Por defecto, las 18 |
| `-x`, `--exclude-metrics MÉTRICA` | Métricas a excluir (repetible) |
| `-i`, `--ignore PATRÓN` | Patrón glob a ignorar (repetible). Sustituye a los patrones por defecto |
| `-s`, `--max-file-size BYTES` | Tamaño máximo de archivo (por defecto, 1 MiB) |
| `-t`, `--thresholds-profile` | `strict`, `normal` (por defecto) o `permissive` |
| `--fail-on NIVEL` | Sale con código 1 si alguna entidad alcanza la complejidad `medium`, `high` o `very_high` en alguna métrica (según el perfil activo) |
| `--min-score PUNTOS` | Sale con código 1 si la puntuación de calidad del proyecto (0–100) es inferior |
| `--strict-parse` / `--no-strict-parse` | Sale con código 1 si algún archivo no se pudo analizar o hubo errores de análisis (desactivado por defecto) |
| `-j`, `--jobs N` | Procesos con los que se analizan los archivos en paralelo (por defecto, `jobs` del archivo de configuración o `1`, secuencial). Los resultados son idénticos a los de un análisis secuencial |
| `--sarif-min-level NIVEL` | Nivel mínimo de los resultados SARIF: `medium` (por defecto), `high` o `very_high`. Solo aplica con `--format sarif` |
| `--junit-min-level NIVEL` | Nivel mínimo para que una entidad sea un test fallido en el reporte JUnit: `medium`, `high` (por defecto) o `very_high`. Solo aplica con `--format junit` |
| `--cache-dir DIR` | Directorio de la caché incremental de análisis (por defecto, `cache_dir` del archivo de configuración o sin caché). Los resultados son idénticos a los de un análisis sin caché |
| `--no-cache` | Desactiva la caché de análisis aunque se indique `--cache-dir` o `cache_dir` |

Las opciones explícitas tienen precedencia sobre el archivo de configuración, y este sobre los valores por defecto.

**Puertas de calidad.** El reporte se escribe siempre primero; después se listan por stderr las puertas no
superadas (con hasta cinco entidades o errores, como `archivo:línea`) y el comando sale con código 1. Los
niveles de `--fail-on` equivalen a `medium` (valor ≥ `low`), `high` (≥ `medium`) y `very_high` (≥ `high`).
`--min-score` usa la misma puntuación que muestran los reportes (la avanzada con `strict`). Las tres se pueden
fijar también en el archivo de configuración (`fail_on`, `min_score`, `strict_parse`).

**Análisis en paralelo.** Con `--jobs N` (o `jobs: N` en el archivo de configuración) y más de un archivo, los
archivos se analizan en `N` procesos; las métricas de proyecto se siguen calculando en el proceso principal, de
modo que los reportes son idénticos a los de un análisis secuencial. Compensa en proyectos grandes; con pocos
archivos domina el coste de arrancar los procesos.

**Caché incremental.** Con `--cache-dir DIR` (o `cache_dir: DIR` en el archivo de configuración), los resultados de
cada archivo se guardan en JSON con una clave que combina el hash de su contenido y el de los archivos del proyecto
que importa, además de la versión de PyPex, las métricas activas y los umbrales. En el siguiente análisis solo se
reanalizan los archivos que cambiaron (y los que dependen de ellos); si no cambió ninguno, también se reutilizan las
métricas de proyecto. Los reportes son idénticos a los de un análisis sin caché. Sobre el propio PyPex (84
archivos), un análisis en caliente es unas 25 veces más rápido que uno en frío. La precedencia es `--no-cache` >
`--cache-dir` > `cache_dir` > sin caché; un `cache_dir` relativo se resuelve desde el directorio del archivo de
configuración (`--cache-dir`, desde el directorio de trabajo). Añade el directorio (p. ej. `.pypex_cache/`) al
`.gitignore`.

Con independencia de la caché en disco, el motor de métricas memoiza los cálculos por entidad dentro del análisis
de cada archivo (un método se calcula una sola vez aunque lo necesiten su clase, su módulo y la lista de
entidades), lo que reduce el paso de métricas entre un 24 % y un 35 % aproximadamente.

Niveles de `--verbosity`:

- `quiet`: una línea de resumen.
- `normal`: resumen, métricas agregadas y puntos de mayor complejidad.
- `verbose`: añade detalle por archivo y entidad, y recomendaciones.
- `debug`: añade configuración, procesamiento, tiempos y errores.

Ejemplos:

```bash
# Informe HTML con métricas concretas
pypex analyze --format html --output reporte.html \
  -m cyclomatic_complexity -m cognitive_complexity -m nesting_depth ./src

# JSON con perfil estricto, excluyendo tests
pypex analyze --thresholds-profile strict \
  --ignore "**/tests/**" --format json --output calidad.json ./proyecto

# GitHub Actions: subida a code scanning, resumen del job y puertas de calidad
pypex analyze --format sarif --sarif-min-level high --output pypex.sarif ./src
pypex analyze --format markdown --fail-on very_high --min-score 80 ./src >> "$GITHUB_STEP_SUMMARY"

# Jenkins / GitLab CI: informe de tests JUnit XML con fallos desde el nivel medium
pypex analyze --format junit --junit-min-level medium --output pypex-junit.xml ./src
```

### `pypex thresholds`

Muestra una tabla con las 18 métricas, sus umbrales vigentes (`low`/`medium`/`high`), su descripción y el perfil activo.

| Opción | Descripción |
|--------|-------------|
| `-c`, `--config ARCHIVO` | Archivo de configuración cuyos `thresholds` y `thresholds_profile` se muestran. Sin esta opción se busca uno desde el directorio actual |
| `--no-config` | Desactiva la búsqueda automática del archivo de configuración |
| `-t`, `--thresholds-profile` | Perfil que se muestra (tiene precedencia sobre el archivo) |

```bash
pypex thresholds --config pyproject.toml --thresholds-profile strict
```

### Opciones globales

Se indican antes del subcomando (`pypex -v analyze ...`).

| Opción | Descripción |
|--------|-------------|
| `-v`, `--verbose` | Registro detallado (nivel DEBUG) |
| `--log-file ARCHIVO` | Escribe el registro en un archivo |
| `--version` | Muestra la versión |
| `--help` | Muestra la ayuda |

---

## Configuración

[`pypex-config.example.yaml`](pypex-config.example.yaml) contiene todas las opciones reconocidas con sus valores por defecto y se puede usar tal cual:

```bash
pypex analyze --config pypex-config.example.yaml ./src
```

**Búsqueda automática.** Sin `--config`, `pypex analyze` busca desde la ruta analizada hacia arriba
(`pypex thresholds`, desde el directorio actual) el primero de estos archivos: `.pypex.yaml`, `.pypex.yml`,
`pypex.yaml`, `pypex.yml` o un `pyproject.toml` con una tabla `[tool.pypex]`. La búsqueda se detiene en la raíz
del repositorio git (incluida). Copia el ejemplo como `.pypex.yaml` en la raíz del proyecto para aplicarlo sin
opciones, o usa `--no-config` para no buscar.

En `pyproject.toml` se usan las mismas claves dentro de `[tool.pypex]`:

```toml
[tool.pypex]
thresholds_profile = "strict"
fail_on = "high"
min_score = 80

[tool.pypex.thresholds]
cyclomatic_complexity = { low = 8, medium = 15, high = 30 }
```

Resumen de su contenido (el archivo completo incluye además los umbrales de las 18 métricas):

```yaml
# Formato: console, html, json, sarif, markdown, junit (equivale a --format)
output_format: "console"

# Ruta del reporte (equivale a --output; obligatoria con html, json, sarif y junit;
# sin ella, console y markdown escriben en stdout)
# output_path: "reporte.html"

# Detalle en consola: quiet, normal, verbose, debug (equivale a --verbosity)
verbosity: "normal"

# Tamaño máximo de archivo en bytes (equivale a --max-file-size)
max_file_size: 1048576

# Procesos para el análisis en paralelo; 1 = secuencial (equivale a --jobs)
jobs: 1

# Nivel mínimo de los resultados SARIF: medium, high, very_high (equivale a --sarif-min-level)
# sarif_min_level: "high"

# Nivel mínimo de los tests fallidos JUnit: medium, high, very_high (equivale a --junit-min-level)
# junit_min_level: "medium"

# Caché incremental de análisis, relativa a este archivo (equivale a --cache-dir; --no-cache la desactiva)
# cache_dir: ".pypex_cache"

# strict, normal, permissive (equivale a --thresholds-profile)
thresholds_profile: "normal"

# Puertas de calidad (equivalen a --fail-on, --min-score, --strict-parse); desactivadas por defecto
# fail_on: "high"
# min_score: 80
strict_parse: false

# Sin `metrics` se calculan las 18 métricas
# metrics:
#   - "cyclomatic_complexity"
#   - "cognitive_complexity"
# exclude_metrics:
#   - "halstead"

# Patrones glob a ignorar (sustituyen a los patrones por defecto)
ignore_patterns:
  - "**/__pycache__/**"
  - "**/.git/**"
  - "**/.venv/**"
  - "**/venv/**"
  - "**/.tox/**"
  - "**/.mypy_cache/**"
  - "**/.pytest_cache/**"
  - "**/node_modules/**"
  - "**/.ipynb_checkpoints/**"

logging:
  console_level: "INFO"
  file_level: "INFO"
  format: "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
  date_format: "%Y-%m-%d %H:%M:%S"

# Umbrales por métrica; si se omite una, usa su umbral por defecto
thresholds:
  cyclomatic_complexity: {low: 10, medium: 20, high: 50}
  # ... resto de métricas en pypex-config.example.yaml
```

Con la opción `--metrics`/`--exclude-metrics` en la CLI se sustituye lo definido en `metrics`/`exclude_metrics` del archivo.

---

## Formatos de salida

### Consola (`console`, por defecto)

Salida en texto con colores ANSI e iconos, y cuatro niveles de verbosidad (ver [`pypex analyze`](#pypex-analyze)). No usa tablas de Rich; las tablas y paneles de Rich solo aparecen en `pypex thresholds`. Con `--verbosity quiet`:

```text
✅ pypex: 82/82 archivos, 23411 LOC, Calidad: 100.0/100
```

### HTML (`html`)

```bash
pypex analyze --format html --output reporte.html ./proyecto
```

Genera un único archivo `.html` autocontenido (requiere `--output` o `output_path`; estilos, scripts e iconos incrustados; no carga recursos externos). Contenido:

- **Barra superior** con el proyecto, el selector entre *Análisis* y *Metodología*, el perfil de umbrales activo, la puntuación y el cambio de tema (claro por defecto; el oscuro se recuerda en el navegador).
- **Barra lateral** con la navegación de la vista activa y el árbol de paquetes y módulos con búsqueda (`/` la enfoca). Por debajo de 960 px se convierte en un cajón que se abre con el botón de menú y se cierra con `Esc`.
- **Resumen**: gráficos SVG en línea (indicador de la puntuación, entidades por nivel y principales puntos críticos según su gravedad respecto al umbral `high`; accesibles y adaptados al tema), archivos analizados y fallidos, líneas de código, entidades, entidades con problemas, errores críticos y métricas del proyecto, con una explicación desplegable de cómo se calcula la puntuación según el perfil (ver [Perfiles](#perfiles-de-umbrales)).
  La puntuación básica es el porcentaje de funciones, métodos y clases sin ninguna métrica en nivel alto (valor ≥ umbral `medium` del perfil, con la escala propia de clases y módulos en `lines_of_code`); una entidad con varias métricas altas cuenta una vez. Cada error crítico resta 10 puntos (máximo 50).
  La puntuación avanzada (score crítico) tiene la misma base, pero pondera cada entidad por su peor nivel: 1 si alguna métrica llega al umbral `high` y 0.5 si solo llega al `medium`. Con los mismos umbrales nunca es menor que la básica y coincide con ella cuando todos los problemas son muy altos.
  Las funciones y métodos se evalúan con todas las métricas; las clases, solo con las de clase (`lcom4`, `advanced_coupling`, `inheritance_depth` y `lines_of_code`), porque el resto solo resumen sus métodos y señalarían dos veces el mismo problema.
- **Puntos críticos**: las entidades con peores valores, que enlazan con su archivo, y las alertas por métrica.
- **Archivos**: tabla filtrable por estado (todos, con problemas, sin problemas, fallidos) y por ruta, y ordenable por nombre, SLOC, entidades, complejidad máxima y alertas. Cada archivo se despliega con el detalle de sus clases, métodos y funciones; los valores en nivel alto o muy alto se marcan en la propia celda. Los botones *Expandir todo / Contraer todo* actúan sobre el árbol de paquetes y el detalle de archivos, y *Exportar CSV* descarga las filas visibles (filtradas y ordenadas).
- **Recomendaciones** agrupadas por prioridad.
- **Metodología**: las 18 métricas por categoría, con su cálculo, los umbrales del perfil activo y ejemplos verificados.

El [reporte del propio PyPex](https://apenalba.github.io/pypex) se genera con este formato mediante el workflow `.github/workflows/pages.yml`.

### JSON (`json`)

```bash
pypex analyze --format json --output datos.json ./proyecto
```

Datos estructurados para procesarlos con otras herramientas (requiere `--output` o `output_path`). El siguiente extracto es real (de `pypex analyze --format json --output datos.json pypex/metrics/thresholds.py`): muestra las claves de primer nivel y una función completa.

```json
{
  "pypex_report": "...",
  "project": "...",
  "quality_reports": "...",
  "metrics_aggregation": "...",
  "performance_analysis": "...",
  "files": {
    "pypex/metrics/thresholds.py": {
      "file_info": "...",
      "module_metrics": "...",
      "entities": [
        {
          "name": "get_threshold_config",
          "type": "function",
          "metrics": {
            "entity_name": "get_threshold_config",
            "entity_type": "function",
            "metrics": {
              "cognitive_complexity": 1.0,
              "nested_comprehension_depth": 0.0,
              "logical_complexity": 1.0,
              "design_complexity": 2.0,
              "cyclomatic_complexity": 2.0,
              "exception_handling_complexity": 0.0,
              "lines_of_code": 5.0,
              "parameter_count": 0.0,
              "generator_complexity": 0.0,
              "halstead": {
                "eta1": 5.0,
                "eta2": 3.0,
                "N1": 5.0,
                "N2": 5.0,
                "vocabulary": 8,
                "length": 10,
                "volume": 30.0,
                "difficulty": 4.166666666666667,
                "effort": 125.00000000000001,
                "time": 6.9444444444444455,
                "bugs": 0.01
              },
              "comprehension_complexity": 0.0,
              "fan_in_out": 1.0,
              "essential_complexity": 1.0,
              "nesting_depth": 1.0
            },
            "metadata": {},
            "errors": []
          },
          "source_info": {"line_start": 303, "line_end": 312}
        }
      ]
    }
  },
  "hot_spots": "...",
  "error_analysis": "...",
  "recommendations": "..."
}
```

Desde Python, `JSONReporter` ofrece además los niveles `summary`, `detailed` y `full` y la salida solo de métricas ([ejemplos](examples/README.md)).

### SARIF (`sarif`)

```bash
pypex analyze --format sarif --output pypex.sarif ./proyecto
```

Registro [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html) para el *code
scanning* de GitHub y otros visores SARIF (requiere `--output` o `output_path`). Cada métrica registrada es una
regla (`pypex/<métrica>`, más `pypex/parse-error`) y cada métrica de una entidad que alcanza el nivel `medium` o
superior con el perfil activo es un resultado: `very_high` → `error`, `high` → `warning`, `medium` → `note`.
Las rutas son relativas al directorio de trabajo (`%SRCROOT%`), así que en CI conviene ejecutar PyPex desde la
raíz del repositorio. `--sarif-min-level high` (o `sarif_min_level: high`) emite solo los hallazgos `high` y
`very_high`, y `very_high` solo los errores, para que el *code scanning* se centre en los peores puntos críticos:

```yaml
- run: uv run pypex analyze --format sarif --sarif-min-level high --output pypex.sarif ./src
- uses: github/codeql-action/upload-sarif@v3
  with:
    sarif_file: pypex.sarif
```

### JUnit XML (`junit`)

```bash
pypex analyze --format junit --output pypex-junit.xml ./proyecto
```

Informe de tests JUnit XML para Jenkins, GitLab CI, Azure DevOps y cualquier otro servidor de CI que entienda
JUnit (requiere `--output` o `output_path`). El proyecto es `<testsuites name="PyPex">`, cada archivo analizado
es una `<testsuite>` y cada entidad (función, clase, método) un `<testcase>`. Una entidad con alguna métrica en
nivel `high` o superior con el perfil activo recibe un `<failure type="complexity">` con esas métricas; un
archivo que no se pudo analizar, un `<error type="parse_error">`. `--junit-min-level medium` (o
`junit_min_level: medium`) hace fallar también las entidades de nivel `medium`, y `very_high` solo las peores.
Los niveles usan los mismos umbrales que SARIF. Las rutas son relativas al directorio de trabajo, así que en CI
conviene ejecutar PyPex desde la raíz del repositorio:

```yaml
# GitLab CI
pypex:
  script:
    - uv run pypex analyze --format junit --junit-min-level medium --output pypex-junit.xml ./src
  artifacts:
    when: always
    reports:
      junit: pypex-junit.xml
```

```groovy
// Jenkins (plugin JUnit)
sh 'uv run pypex analyze --format junit --output pypex-junit.xml ./src'
junit 'pypex-junit.xml'
```

### Markdown (`markdown`)

```bash
pypex analyze --format markdown ./proyecto >> "$GITHUB_STEP_SUMMARY"
pypex analyze --format markdown --output resumen.md ./proyecto
```

Resumen en Markdown de GitHub para comentarios de *pull request* y resúmenes de jobs de GitHub Actions:
badge con la puntuación, totales, tabla de puntos críticos y secciones plegables con los archivos con problemas
y las recomendaciones. Sin `--output` el Markdown se escribe en stdout (los logs y mensajes de estado van a
stderr), así que se puede añadir directamente a `$GITHUB_STEP_SUMMARY`.

---

## Perfiles de umbrales

Cada métrica define tres umbrales (`low`, `medium`, `high`) que clasifican un valor en cuatro niveles: **Baja** (< low), **Media** (< medium), **Alta** (< high) y **Muy Alta** (≥ high).

Umbrales por defecto (`pypex thresholds`):

| Métrica | low | medium | high |
|---|---:|---:|---:|
| abc_metric | 15 | 30 | 60 |
| advanced_coupling | 5 | 10 | 20 |
| cognitive_complexity | 15 | 25 | 50 |
| comprehension_complexity | 2 | 5 | 8 |
| cyclomatic_complexity | 10 | 20 | 50 |
| design_complexity | 5 | 10 | 20 |
| essential_complexity | 2 | 4 | 7 |
| exception_handling_complexity | 3 | 6 | 9 |
| fan_in_out | 5 | 10 | 20 |
| generator_complexity | 3 | 6 | 10 |
| halstead | 500 | 2000 | 8000 |
| inheritance_depth | 2 | 4 | 6 |
| lcom4 | 2 | 3 | 4 |
| lines_of_code | 30 | 75 | 150 |
| logical_complexity | 2 | 5 | 10 |
| nested_comprehension_depth | 2 | 3 | 4 |
| nesting_depth | 3 | 6 | 9 |
| parameter_count | 3 | 5 | 7 |

### Umbrales personalizados

Se definen en la sección `thresholds:` del archivo de configuración con los tres valores (`low <= medium <= high`). Una métrica sin entrada usa su umbral por defecto.

```yaml
thresholds:
  cyclomatic_complexity:
    low: 5
    medium: 10
    high: 20
```

### Perfil (`--thresholds-profile`)

El perfil actúa en dos puntos:

1. **Escala de los umbrales por defecto**: `ThresholdConfig` multiplica los umbrales por defecto de cada métrica por el factor del perfil. Por ejemplo, el umbral `high` de `cyclomatic_complexity` (50) pasa a 35 con `strict` y a 75 con `permissive`. Los umbrales personalizados definidos en `thresholds:` **no** se escalan.

2. **Qué informes de calidad se generan** (`quality_reports` en JSON; bloques de calidad en HTML):

   | Perfil | Factor | Informe básico | Informe avanzado |
   |---|---|---|---|
   | `strict` (más exigente) | `0.7` | no | sí |
   | `normal` (por defecto) | `1.0` | sí | sí |
   | `permissive` (menos exigente) | `1.5` | sí | no |

   - **Básico**: una entidad es problemática si alguna métrica alcanza el umbral `medium` (`valor >= medium`).
   - **Avanzado**: cada entidad pesa 1 si alguna métrica alcanza el umbral `high` y 0.5 si solo alcanza el `medium`; los problemas críticos que lista son los de nivel `high`.

El perfil se indica con `--thresholds-profile` o con `thresholds_profile` en el archivo de configuración.

---

## Arquitectura

```text
pypex/
├── core/                    # Orquestación del análisis
│   ├── analyzer.py          # Coordinador principal
│   ├── project.py           # Modelo de proyecto
│   ├── file_processor.py    # Descubrimiento y lectura de archivos
│   ├── results.py           # Modelos de resultados
│   ├── results_processor.py # Calidad, hot spots y recomendaciones
│   └── interfaces.py        # Interfaces y contratos
│
├── parser/                  # AST y entidades de código
│   ├── ast_parser.py
│   ├── astroid_visitor.py
│   ├── code_entities.py
│   └── node_visitor.py
│
├── metrics/                 # Sistema de métricas
│   ├── base.py              # Interfaz base
│   ├── registry.py          # Registro de métricas
│   ├── engine.py            # Motor de cálculo
│   ├── thresholds.py        # Umbrales y perfiles
│   ├── complexity/          # Complejidad estructural y específicas de Python, Halstead
│   ├── coupling/            # fan_in_out, advanced_coupling
│   ├── cohesion/            # lcom4
│   ├── design/              # design_complexity, inheritance_depth
│   └── size/                # lines_of_code, parameter_count
│
├── reporters/
│   ├── console_reporter.py  # Salida en consola
│   ├── json_reporter.py     # Exportación JSON
│   ├── sarif_reporter.py    # SARIF 2.1.0 (code scanning)
│   ├── junit_reporter.py    # JUnit XML (Jenkins, GitLab CI)
│   ├── markdown_reporter.py # Resumen en Markdown de GitHub
│   └── html/                # Informe HTML
│       ├── html_reporter.py           # Punto de entrada: modelo → página
│       ├── view_model.py              # Datos ya clasificados para la vista
│       ├── page_layout.py             # Barra superior, barra lateral y vistas
│       ├── html_renderer.py, html_formatter.py, icons.py
│       ├── charts.py                  # Gráficos SVG en línea
│       ├── package_organizer.py       # Árbol jerárquico de paquetes
│       ├── metrics_documentation.py   # Vista de metodología
│       ├── static_assets.py
│       └── static/                    # styles.css y scripts.js incrustados en el informe
│
├── services/
│   ├── config_service.py    # Configuración (singleton)
│   └── logging_service.py   # Logging
│
├── __main__.py              # python -m pypex
└── cli.py                   # Interfaz de línea de comandos
```

Flujo de ejecución: la CLI procesa argumentos y configuración; `Analyzer` coordina el análisis; `FileProcessor` localiza y lee los archivos; el parser genera el AST y las entidades; el motor calcula las métricas registradas sobre cada entidad; y un reporter genera la salida.

Los componentes `MetricsRegistry`, `ThresholdConfig` y `ConfigService` son singletons.

---

## Testing

```bash
uv run pytest                          # toda la suite, con cobertura (--cov=pypex)
uv run pytest tests/unit/metrics/      # un subconjunto
uv run pytest -m golden                # solo los tests de referencia
```

`pyproject.toml` activa la cobertura por defecto y convierte las advertencias en errores (`filterwarnings = ["error"]`). La cobertura de líneas actual es del 97 %.

```text
tests/
├── conftest.py     # Restaura el MetricsRegistry global entre tests
├── unit/           # Tests unitarios: core, metrics, parser, reporters, services, CLI
├── integration/    # Tests end-to-end del CLI sobre el pipeline real
└── golden/         # Tests de referencia sobre un corpus fijo
    ├── corpus/     #   Código Python de entrada
    ├── expected/   #   Snapshots de métricas esperadas
    └── README.md   #   Cómo regenerarlos y diferencias conocidas con radon
```

Los tests `golden` fijan los resultados del pipeline completo y comparan la complejidad ciclomática con [radon](https://radon.readthedocs.io/); ver [`tests/golden/README.md`](tests/golden/README.md).

### Calidad del código

```bash
uv run ruff check .          # lint (incluye orden de imports)
uv run ruff format --check . # formato
uv run mypy pypex            # tipos
uv run pre-commit run --all-files
```

La CI (`.github/workflows/ci.yml`) ejecuta lint, formato, mypy, build + smoke tests del wheel y del sdist, y la suite de tests en Python 3.12, 3.13 y 3.14 (con cobertura mínima del 95 %).

---

## Contribuir

1. Haz un fork del repositorio y crea una rama (`git checkout -b feature/nueva-metrica`).
2. Desarrolla siguiendo las convenciones del proyecto: Ruff (formato y lint), docstrings estilo Google y tipos validados por mypy.
3. Añade tests para el código nuevo.
4. Ejecuta los tests y las validaciones de [Calidad del código](#calidad-del-código).
5. Abre un Pull Request con una descripción clara del cambio. Si modifica snapshots `golden`, explica el motivo.

### Añadir una métrica

Una métrica hereda de `BaseMetric`, declara su identidad y sus umbrales por defecto como atributos de clase (`NAME`, `DESCRIPTION`, `DEFAULT_THRESHOLDS`), calcula su valor por entidad y se registra en el `MetricsRegistry`. No hace falta sobrescribir `__init__` ni `get_default_thresholds()`; si se omite `DEFAULT_THRESHOLDS`, se usan los umbrales genéricos.

```python
from pypex.metrics.base import BaseMetric
from pypex.metrics.registry import get_registry
from pypex.parser.code_entities import Function


class MiMetrica(BaseMetric):
    NAME = "mi_metrica"
    DESCRIPTION = "Descripción de mi métrica"
    DEFAULT_THRESHOLDS = {"low": 3.0, "medium": 5.0, "high": 7.0}

    def calculate_function(self, function: Function) -> float:
        return float(len(function.parameters))


get_registry().register_metric(MiMetrica())
```

### Ideas futuras

- Sistema de plugins para métricas externas.
- Integración con editores (VS Code, PyCharm).

---

## Contacto

**Alejandro Penalba Tarrida** · TFG, Universidad de Barcelona · [LinkedIn](https://www.linkedin.com/in/apentar/)

Para informar de un error, abre una [issue](https://github.com/APenalba/pypex/issues) con la versión de PyPex y de Python, el comando completo, la salida de error y, si es posible, un fragmento de código que lo reproduzca.

---

## Licencia

Distribuido bajo la licencia MIT; ver [LICENSE](LICENSE).
