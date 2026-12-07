# PyPex: Static Complexity & Code Quality Analyzer for Python

<div align="center">

**English** | [Español](README.es.md)

[![Python Version](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Status](https://img.shields.io/badge/status-stable-green.svg)](https://github.com/APenalba/pypex)
[![CI](https://github.com/APenalba/pypex/actions/workflows/ci.yml/badge.svg)](https://github.com/APenalba/pypex/actions/workflows/ci.yml)

[Live interactive report of PyPex analyzing its own codebase](https://apenalba.github.io/pypex)

<a href="https://apenalba.github.io/pypex">
  <img src="docs/assets/html-report-preview.png" alt="PyPex HTML report preview" width="900" />
</a>

</div>

---

## Table of Contents

- [What is PyPex](#what-is-pypex)
- [Features](#features)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Available Metrics](#available-metrics)
- [Metrics Methodology](#metrics-methodology)
- [CLI Commands](#cli-commands)
- [Configuration](#configuration)
- [Output Formats](#output-formats)
- [Threshold Profiles](#threshold-profiles)
- [Architecture](#architecture)
- [Testing](#testing)
- [Contributing](#contributing)
- [Contact](#contact)
- [License](#license)

---

## What is PyPex

PyPex is a static code analyzer for Python that computes 18 complexity, size, coupling, cohesion, and design
metrics over the [astroid](https://github.com/pylint-dev/astroid) AST, and presents them in the console, as
JSON, SARIF, JUnit XML, or Markdown, or as a self-contained HTML report. Originally created as a Bachelor's Thesis (TFG) at the University of
Barcelona, it can be used both as a command-line tool and as a Python library.

Use cases:

- Pinpoint functions, classes, and modules that are good candidates for refactoring.
- Check project complexity against configurable thresholds.
- Gate CI pipelines on complexity level, quality score, or parse errors (`--fail-on`, `--min-score`, `--strict-parse`).
- Publish findings to GitHub code scanning (SARIF), Jenkins / GitLab CI test reports (JUnit XML), or a pull
  request / job summary (Markdown).
- Export structured JSON data for external tooling.

---

## Features

- **18 metrics** grouped into structural complexity, Python-specific constructs, size, coupling & cohesion, and design. Each metric documents exactly what it counts and how it differs from other tools (see [Metrics Methodology](#metrics-methodology)).
- **Four analysis levels**: function/method, class, module, and project. Not every metric applies at every level; the [Available Metrics](#available-metrics) tables specify each one.
- **Six output formats**: console (ANSI colors and four verbosity levels), JSON, SARIF 2.1.0 (GitHub code scanning), JUnit XML (Jenkins, GitLab CI, Azure DevOps), GitHub-flavored Markdown (PR comments and `$GITHUB_STEP_SUMMARY`), and a self-contained HTML report with inline SVG charts and CSV export.
- **CI quality gates**: `--fail-on`, `--min-score`, and `--strict-parse` exit with code 1 after writing the report.
- **Fast repeated runs**: an incremental content-hash cache (`--cache-dir`) re-analyzes only the files that changed (~25× faster warm runs on PyPex itself), and parallel analysis with `--jobs`.
- **Configurable thresholds** per metric (`low`/`medium`/`high`) and three built-in profiles (`strict`, `normal`, `permissive`).
- **Flexible configuration** via YAML, JSON, or `pyproject.toml` (`[tool.pypex]`), discovered automatically from the analyzed path, plus CLI flags (CLI flags take precedence).
- **Filtering**: glob ignore patterns, metric include/exclude lists, and maximum file size limits.
- **Python API** for library integration (see [`examples/`](examples/README.md)).

---

## Installation

Requires **Python 3.12 or higher** and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/APenalba/pypex.git
cd pypex

# Create the virtual environment and install dependencies (including dev tools)
uv sync

# Verify installation
uv run pypex --help
```

You can also run it as a module: `uv run python -m pypex --help`.

For development, install the pre-commit hooks as well:

```bash
uv run pre-commit install
```

---

## Quick Start

The examples invoke `pypex` directly. With `uv`, prefix with `uv run` or activate the project's virtual environment.

```bash
# Analyze a directory (console output) or a single file
pypex analyze ./src
pypex analyze my_script.py

# Adjust console verbosity: quiet, normal, verbose, debug
pypex analyze --verbosity verbose ./src

# Self-contained HTML report and JSON output
pypex analyze --format html --output report.html ./src
pypex analyze --format json --output metrics.json ./src

# SARIF for GitHub code scanning; Markdown to stdout for the job summary
pypex analyze --format sarif --output pypex.sarif ./src
pypex analyze --format markdown ./src >> "$GITHUB_STEP_SUMMARY"

# JUnit XML for Jenkins / GitLab CI test reports
pypex analyze --format junit --output pypex-junit.xml ./src

# CI quality gates: exit code 1 if any gate fails
pypex analyze --fail-on high --min-score 80 --strict-parse ./src

# Analyze files in parallel with 4 worker processes
pypex analyze --jobs 4 ./src

# Incremental analysis: only changed files are re-analyzed on the next run
pypex analyze --cache-dir .pypex_cache ./src

# Run a subset of metrics
pypex analyze -m cyclomatic_complexity -m cognitive_complexity ./src

# Config file (auto-discovered when omitted), strict profile, and ignore patterns
pypex analyze --config pypex-config.example.yaml ./src
pypex analyze --thresholds-profile strict ./src
pypex analyze --ignore "**/tests/**" --ignore "**/migrations/**" ./src

# Display all metrics and their active thresholds
pypex thresholds
```

Output of `pypex analyze pypex` on this repository (excerpt; no entity reaches the `high` level, so
`--fail-on high` passes and the JUnit report has 0 failures):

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

With `--verbosity quiet`:

```text
✅ pypex: 82/82 archivos, 23411 LOC, Calidad: 100.0/100
```

---

## Available Metrics

PyPex implements **18 metrics** across five categories. In the tables below, "class stats" means a class reports the average, maximum, minimum, and method count rather than an aggregated sum.

### Structural Complexity

| Metric (`name`) | What it measures | Levels |
|-----------------|------------------|--------|
| Cyclomatic Complexity (`cyclomatic_complexity`) | 1 + decision points (McCabe) | Function (class stats) |
| Cognitive Complexity (`cognitive_complexity`) | Control-flow structures penalized by nesting depth | Function (class stats) |
| Nesting Depth (`nesting_depth`) | Maximum depth of nested blocks | Function (class stats) |
| Essential Complexity (`essential_complexity`) | 1 + unstructured exits (`break`, `continue`, `raise`, `yield`, early `return`) | Function (class stats) |
| Logical Complexity (`logical_complexity`) | 1 + boolean `and`/`or` operators | Function (class stats) |

### Python-Specific

| Metric (`name`) | What it measures | Levels |
|-----------------|------------------|--------|
| Comprehension Complexity (`comprehension_complexity`) | Number of `if` clauses and extra `for` clauses in comprehensions and generator expressions | Function (class stats) |
| Nested Comprehension Depth (`nested_comprehension_depth`) | Maximum nesting depth of `for` clauses in comprehensions | Function (class stats) |
| Exception Handling Complexity (`exception_handling_complexity`) | `try` blocks + `except` / `except*` handlers | Function (class stats) |
| Generator Complexity (`generator_complexity`) | Number of `yield` / `yield from` expressions | Function (class stats) |

### Size

| Metric (`name`) | What it measures | Levels |
|-----------------|------------------|--------|
| Lines of Code (`lines_of_code`) | SLOC: non-blank, non-comment-only, non-docstring lines | Function, class, module, project |
| Parameter Count (`parameter_count`) | Number of parameters (includes `*args`, `**kwargs`; excludes `self`/`cls` on methods, except `@staticmethod`) | Function & method; average per method on class; not applicable to module/project |
| ABC Metric (`abc_metric`) | Fitzpatrick's Assignments, Branches (calls), and Conditions vector and its magnitude √(A² + B² + C²) | Function & method; on class, average/max/total magnitude, method count, and methods ≥ `medium` |

### Coupling & Cohesion

| Metric (`name`) | What it measures | Levels |
|-----------------|------------------|--------|
| Fan-In / Fan-Out (`fan_in_out`) | Fan-out: distinct call targets. Fan-in: number of functions/methods calling each entity (module or project call graph) | Function (fan-out), class, module, project (with fan-in) |
| LCOM4 (`lcom4`) | Connected components of the concrete method graph (excluding `@staticmethod` and abstract methods) | Class |
| Advanced Coupling (`advanced_coupling`) | CBO, RFC, MPC (class, excluding self-class calls); Ce, Ca, instability, abstractness, distance from main sequence (module & project) | Class, module, project |

### Design

| Metric (`name`) | What it measures | Levels |
|-----------------|------------------|--------|
| Design Complexity (`design_complexity`) | McCabe's iv(G): 1 + decisions that contain or govern a call (1 ≤ iv(G) ≤ v(G)) | Function (class stats) |
| Depth of Inheritance Tree (`inheritance_depth`) | DIT: longest inheritance path from the class to `object` (deepest branch, not MRO size) | Class; module and project (max, average, deep classes) |
| Halstead (`halstead`) | η1, η2, N1, N2, vocabulary, length, volume, difficulty, effort, time, bugs | Function, class, module, project |

The exact calculation rules for every metric are detailed in [Metrics Methodology](#metrics-methodology).

## Metrics Methodology

PyPex computes metrics over the [astroid](https://github.com/pylint-dev/astroid) AST. This section documents
exactly what each metric counts and where it intentionally differs from tools like
[radon](https://radon.readthedocs.io/).

### Analyzed Entities

- **Functions**: regular and `async` functions, including lambdas assigned to a variable.
- **Methods**: functions defined inside classes.
- **Classes**: classes defined in the module.
- **Nested functions** (closures and inner functions) are **not** reported as separate entities.

Complexity metrics (including Halstead) traverse a function's body without descending into nested functions or
classes, so nested definitions do not inflate their enclosing function; inline lambdas are counted as part of
the expression in which they appear. Top-level module code outside functions and classes is not measured with
function-level metrics.

### Calculation Levels

- **Function / method**: numeric value for each metric (Halstead returns a dictionary).
- **Class**: statistics over its methods (mean, max, min, method count, and count above threshold), plus
  LCOM4, CBO/RFC/MPC, and DIT. Complexity metrics are not summed across methods.
- **Module**: lines of code, Halstead, Fan-Out (average), and advanced coupling (Ce, instability,
  abstractness, distance).
- **Project**: aggregates of lines of code, Halstead, Fan-Out, and advanced coupling (including Ca).
- Cyclomatic complexity, cognitive complexity, and other function-level metrics are **not** aggregated at
  module or project level.

### Cyclomatic Complexity (`cyclomatic_complexity`)

`CC = 1 + decision points`. Increments:

| Construct | Increment |
|---|---|
| `if`, each `elif` | +1 |
| conditional expression (`x if c else y`) | +1 |
| `for`, `async for`, `while` | +1 |
| each `if` in a comprehension or generator expression | +1 |
| each `except` or `except*` handler in a `try` | +1 |
| each refutable `case` in a `match` | +1 |
| each guard `case … if …` | +1 |
| boolean expression with *n* operands (`a and b and c`) | +(n − 1) |

Not counted: `else` (on `if`, loops, or `try`), `finally`, `with`, `assert`, comprehension `for` clauses,
and irrefutable unguarded `case` patterns (`case _`, `case name`).

**Intentional differences from radon:**

1. **Comprehension `for` clauses.** PyPex counts their `if` filters but not their `for` clauses; radon counts
   both. Comprehension iteration is measured separately by `comprehension_complexity`,
   `nested_comprehension_depth`, and `nesting_depth`.
2. **Loop/`try` `else` and `assert`** do not increment CC in PyPex; radon counts them.
3. **Nested functions.** Neither tool adds nested functions to their enclosing function, but radon reports
   closures separately whereas PyPex does not.

Examples (verified against PyPex and radon 6.0.1):

| Function | PyPex | radon |
|---|---:|---:|
| `return [x for x in xs if x > 0]` | 2 | 3 |
| function containing a closure with an `if` | 1 | 1 (separate closure with 2) |
| `if / elif / else` | 3 | 3 |
| `return 1 if x else 0` | 2 | 2 |
| `match` with `case 1` and `case _` | 2 | 2 |
| `for … if … break … else` | 3 | 4 |
| `try / except / else` | 2 | 3 |
| `assert x` | 1 | 2 |

On click 8.5's codebase, 92% of functions receive the exact same CC in both tools; the remaining differences
come from the rules above.

### Cognitive Complexity (`cognitive_complexity`)

Follows the SonarSource specification (G. Ann Campbell, 2018). Traversal starts at the function body with
nesting level 0:

- **Structural increment** (+1 plus current nesting level): `if`, conditional expression, `for`, `async for`,
  `while`, each `except` / `except*`, and `match` (once; individual `case` branches add 0).
- **Hybrid increment** (+1 without nesting penalty): each `elif`, `else` on an `if`, `else` on a loop or
  `try`, and each `case` guard (`case x if cond:`).
- **Recursion** (+1, once per function): direct recursion, i.e. a call to the function's own name that
  resolves to the function itself, or `self.<name>()`, `cls.<name>()`, or `Class.<name>()` inside a method.
  Indirect recursion (`a` → `b` → `a`) is not detected.
- **Boolean operators**: +1 per sequence of identical operators read left-to-right
  (`a and b and c` → +1, `a and b or c` → +2, `a and not (b and c)` → +2).
- **Nesting**: bodies of `if`/`elif`/`else`, loops, `except`, `try`'s `else`, each `match` `case`, the full
  conditional expression, and inline lambdas increase nesting by 1. The `try` and `finally` bodies do not
  nest, and conditions of `if`, `elif`, and loops are evaluated at the structure's own level.
- Not counted: `try`, `finally`, `with`, comprehensions, `break`/`continue`, and indirect recursion.

### Nesting Depth (`nesting_depth`)

Maximum nested block depth inside the body. Adding one level: the body and `else` of `if`, `for`, `while`,
`try` (its `except` handlers do not add another), `with`, `match` (its `case` branches do not add another),
and each comprehension or generator expression. An `elif` is a sibling of `if` at the same level:
`if / elif / elif / else` has depth 1, whereas an `if` inside an `else:` has depth 2. A `try/except` has
depth 1.

### Essential Complexity (`essential_complexity`)

Rather than McCabe's graph-reducibility definition, PyPex uses an unstructured-exit approximation:
`1 + count(break, continue, raise, yield, yield from, early return)`. A `return` does not count if it is in
tail position: the last statement of the body or the last statement of a branch of the last statement
(`if`/`else`, `match`, `with`, or `try`), applied recursively. A `return` inside a loop is never in tail
position.

### Python-Specific Metrics

- `logical_complexity`: `1 + Σ(n − 1)` over all `and`/`or` expressions.
- `comprehension_complexity`: for each comprehension (`list`, `set`, `dict`) or generator expression, count
  of `if` clauses plus any `for` clauses beyond the first (`[x for r in m for x in r]` adds 1).
- `nested_comprehension_depth`: maximum iteration depth in comprehensions; each `for` clause is one level,
  including nested comprehensions (1 = a single `for`).
- `exception_handling_complexity`: number of `try` blocks (including `except*`) + number of `except` /
  `except*` handlers.
- `generator_complexity`: number of `yield` and `yield from` expressions (generator expressions are not
  counted).

### Size

- `lines_of_code`: SLOC = lines that are neither blank, comment-only, nor part of a docstring. For classes,
  modules, and projects, the result also includes docstring lines, comment lines, documentation/comment ratios,
  and import counts. A class's SLOC already includes its methods (`class_sloc` tracks the class's own lines)
  so nothing is double-counted when aggregating.
- `parameter_count`: signature parameters (positional, positional-only, keyword-only, `*args`, `**kwargs`).
  Methods exclude their first `self` or `cls` parameter; free functions and `@staticmethod` count all
  parameters. Classes report the average per method using the same rule. Not computed for modules or the
  project (returns `None` and is omitted from reports). A keyword-only `self`/`cls` (`def m(*, self=1)`) is
  never treated as the receiver.
- `abc_metric`: Jerry Fitzpatrick's ABC metric (1997), a size measure less sensitive to formatting than SLOC.
  **A**ssignments: each `=` target (`a = b = 0` counts 2), augmented assignments (`+=`…), annotated
  assignments with a value (`x: int = 0`; a bare `x: int` does not count), and the walrus `:=`.
  **B**ranches: each function/method call or class instantiation. **C**onditions: each comparison operator
  (`a < b < c` counts 2), `if`/`elif`, conditional expression, `for`/`async for`/`while`, `try` and each
  `except`/`except*`, `match`, each `case` and its guard, each extra `and`/`or` operand, and each comprehension
  `if` filter. Functions report `assignments`, `branches`, `conditions`, and `magnitude`
  (`√(A² + B² + C²)`, rounded to 2 decimals), and their level is judged on the magnitude. Classes report the
  `average`, `max`, and `total` magnitude of their methods, `method_count`, and `high_abc_methods` (methods at
  or above `medium`), summarized by `max`; like other per-method metrics, alerts are raised on the methods,
  not on the class. Nested functions and classes are excluded; inline lambdas count. Not computed for modules or the project. Thresholds (`15 / 30 / 60`):

  | Magnitude | Level | Reading |
  |---|---|---|
  | < 15 | Low | Small, easy-to-follow function |
  | 15 – 30 | Medium | Acceptable; watch its growth |
  | 30 – 60 | High | Consider splitting the function |
  | ≥ 60 | Very High | Refactoring recommended |

### Coupling, Cohesion & Design

- **Function calls**: distinct targets inferred by astroid (e.g. `builtins.len`). If inference raises an
  error, the call text is used as fallback; uninferable calls are skipped. Calls inside decorators or nested
  functions are excluded.
- `fan_in_out`: on a function, returns fan-out (number of distinct calls). Fan-in is computed from a module
  (`calculate_module`, internal calls only) or project (`calculate_project`) call graph and reported as
  `avg_fan_in`, `max_fan_in`, and `total_fan_in` (alongside `avg_fan_out` and `max_fan_out`). Each call is
  resolved in order by exact astroid qname, `self.<m>`/`cls.<m>` on the same class, qualified name
  (`Class.method`, `module.func`), and simple function name. Ambiguous, external, and self-calls do not add
  edges. At class, module, and project levels, average calls and inheritance/import coupling are also included.
- `design_complexity`: McCabe's design complexity iv(G), `1 + decision points that contain or govern a call`.
  Counts `if`/`elif`, `x if c else y`, `for`, `while`, each `except` (if the `try` or `except` makes a call),
  each `case` (and its guard), comprehension `if` filters, and `and`/`or` operands whenever they contain a
  call. Does not descend into nested functions or classes. A function with no decisions governing calls scores
  1 regardless of how many calls it makes, and `1 ≤ iv(G) ≤ v(G)` always holds. Thresholds (`5/10/20`) follow
  McCabe's v(G) scale with 10 as the per-function limit.
- `lcom4`: graph whose nodes are the class's methods (excluding `@staticmethod`). An edge connects two methods
  if they access the same attribute via their first parameter (`self.x`, including writes and deletes; nested
  functions/classes are ignored) or if one calls the other via `self.m()`, `cls.m()`, or `Class.m()`. Calls
  like `self.m()` do not count as attribute accesses, and `dict.get` / `obj.get` are not confused with a local
  method `get`. The value is the number of connected components (1 = cohesive class). Abstract methods
  (`@abstractmethod`, and in abstract classes or `Protocol` those whose body is only `...`, `pass`, a
  docstring, or `raise NotImplementedError`) remain in the graph to bridge callers, but only components
  containing at least one concrete method are counted: an interface with no concrete methods scores 0, just
  like an empty class.
- `advanced_coupling`: for classes, CBO = base classes (excluding `object`) + external classes used; RFC = own
  methods + external methods called; MPC = number of external calls. Self-class calls (`self.m()`, `cls.m()`,
  `Class.m()`) are excluded from all three, and CBO also ignores builtins, local-variable receivers, and
  already-counted base classes. For modules, Ce = distinct dependencies, instability `I = Ce / (Ca + Ce)`,
  abstractness `A = abstract_classes / classes`, and distance `D = |A + I − 1|`. Ca is computed at project
  level by counting how many distinct modules import each module. Distance D (0–1) uses its own thresholds
  (`0.2 / 0.4 / 0.7`), not CBO's.
- `inheritance_depth`: Chidamber & Kemerer's DIT. A class with no bases (or only `object`) scores 0 and each
  inheritance level adds 1; with multiple inheritance the deepest branch counts, not the MRO size. Standard
  library bases count like any other (`class MyError(Exception)` scores 2), while uninferable bases and
  `typing` special forms (`Generic`, `Protocol`, `TypedDict`, `NamedTuple`) count as one level. Classes report
  `dit`, `direct_bases`, and `ancestors`; modules and the project report `max_dit`, `avg_dit`, `class_count`,
  and `deep_classes`. Thresholds: `2 / 4 / 6`.

### Halstead (`halstead`)

AST-based approximation where each node counts only its own tokens so nothing is double-counted. Operators:
arithmetic, unary, boolean (`and`/`or` counted *n − 1* times), each operator in chained comparisons,
assignments (`=`, `+=`…, `:`, `:=`), call `()`, subscript `[]`, attribute access `.`, and control keywords
(`if`, `elif`, `else`, `for`, `while`, `try`, `except`, `finally`, `with`, `match`, `case`, `return`, `yield`,
`raise`, `break`, `continue`, `assert`, `await`, `del`, plus comprehension `for`/`if`). Operands: read or
assigned names, attribute names, and typed constants (`1`, `1.0`, `"1"`, and `True` are distinct operands).
From unique η1/η2 and total N1/N2: vocabulary `η = η1 + η2`, length `N = N1 + N2`, volume `V = N·log2(η)`,
difficulty `D = (η1/2)·(N2/η2)`, effort `E = D·V`, time `T = E/18` s, and estimated bugs `B = V/3000`.
Values are not directly comparable across different tools due to differing operator/operand classifications.

### Known Limitations

- Nested functions are neither reported as standalone entities nor added to their enclosing function, so their
  complexity does not appear in analysis results.

---

## CLI Commands

### `pypex analyze`

```text
pypex analyze [OPTIONS] PATH
```

`PATH` can be a single file or a directory.

| Option | Description |
|--------|-------------|
| `-o`, `--output FILE` | Output file path. Required for `html`, `json`, `sarif`, and `junit`; with `console` (plain text, no ANSI colors) or `markdown`, writes to the file instead of stdout |
| `-f`, `--format` | `console` (default), `html`, `json`, `sarif`, `markdown`, or `junit` |
| `-c`, `--config FILE` | YAML, JSON, or `pyproject.toml` (`[tool.pypex]`) configuration file. When omitted, one is discovered automatically (see [Configuration](#configuration)) |
| `--no-config` | Disable automatic config file discovery |
| `--verbosity` | `quiet`, `normal` (default), `verbose`, or `debug` (applies to `console` only) |
| `-m`, `--metrics METRIC` | Metrics to compute (repeatable). Defaults to all 18 |
| `-x`, `--exclude-metrics METRIC` | Metrics to exclude (repeatable) |
| `-i`, `--ignore PATTERN` | Glob pattern to ignore (repeatable). Replaces default ignore patterns |
| `-s`, `--max-file-size BYTES` | Maximum file size in bytes (default: 1 MiB) |
| `-t`, `--thresholds-profile` | `strict`, `normal` (default), or `permissive` |
| `--fail-on LEVEL` | Exit with code 1 if any entity reaches `medium`, `high`, or `very_high` complexity in any metric (per the active profile) |
| `--min-score POINTS` | Exit with code 1 if the project quality score (0–100) is lower |
| `--strict-parse` / `--no-strict-parse` | Exit with code 1 if any file failed to parse or any analysis error occurred (default: off) |
| `-j`, `--jobs N` | Number of worker processes used to analyze files in parallel (default: `jobs` from the config file, or `1` = sequential). Results are identical to a sequential run |
| `--sarif-min-level LEVEL` | Lowest level reported as a SARIF result: `medium` (default), `high`, or `very_high`. Only applies to `--format sarif` |
| `--junit-min-level LEVEL` | Lowest level that turns an entity into a failed JUnit test case: `medium`, `high` (default), or `very_high`. Only applies to `--format junit` |
| `--cache-dir DIR` | Directory of the incremental analysis cache (default: `cache_dir` from the config file, or no cache). Results are identical to an uncached run |
| `--no-cache` | Disable the analysis cache, even if `--cache-dir` or `cache_dir` is set |

Explicit CLI flags override the config file, which in turn overrides defaults.

**Quality gates.** The report is always written first; then every failed gate is listed on stderr (with up to
five offending entities or errors, as `file:line`) and the command exits with code 1. `--fail-on` levels map to
thresholds as `medium` (value ≥ `low`), `high` (≥ `medium`), and `very_high` (≥ `high`). `--min-score` uses the
same score the reports show (the advanced score under `strict`). All three can also be set in the config file
(`fail_on`, `min_score`, `strict_parse`).

**Parallel analysis.** With `--jobs N` (or `jobs: N` in the config file) and more than one file, files are
analyzed in `N` worker processes; project-level metrics are still computed in the main process, so reports are
identical to a sequential run. It pays off on large projects; for a handful of files the process start-up cost
dominates.

**Incremental cache.** With `--cache-dir DIR` (or `cache_dir: DIR` in the config file), each file's results are
stored as JSON keyed by a hash of its content and of the project files it imports, plus the PyPex version, the
active metrics, and thresholds. On the next run only changed files (and the files that depend on them) are
re-analyzed; if nothing changed, project metrics are reused as well. Reports are identical to an uncached run.
On PyPex itself (84 files) a warm run analyzes about 25× faster than a cold one. Precedence is `--no-cache` >
`--cache-dir` > `cache_dir` > no cache; a relative `cache_dir` is resolved against the config file's directory
(`--cache-dir` against the working directory). Add the directory (e.g. `.pypex_cache/`) to `.gitignore`.

Independently of the disk cache, the metrics engine memoizes per-entity calculations within each file's
analysis (a method is computed once even though its class, its module, and the entity list all need it), which
cuts the metrics step by roughly 24–35%.

`--verbosity` levels:

- `quiet`: single summary line.
- `normal`: summary, aggregated metrics, and top complexity hot spots.
- `verbose`: adds per-file and per-entity breakdown plus recommendations.
- `debug`: adds active config, processing details, timings, and errors.

Examples:

```bash
# HTML report with specific metrics
pypex analyze --format html --output report.html \
  -m cyclomatic_complexity -m cognitive_complexity -m nesting_depth ./src

# Strict-profile JSON report excluding tests
pypex analyze --thresholds-profile strict \
  --ignore "**/tests/**" --format json --output quality.json ./project

# GitHub Actions: code scanning upload, job summary, and gates
pypex analyze --format sarif --sarif-min-level high --output pypex.sarif ./src
pypex analyze --format markdown --fail-on very_high --min-score 80 ./src >> "$GITHUB_STEP_SUMMARY"

# Jenkins / GitLab CI: JUnit XML test report with failures from the medium level
pypex analyze --format junit --junit-min-level medium --output pypex-junit.xml ./src
```

### `pypex thresholds`

Displays a table with all 18 metrics, their active thresholds (`low`/`medium`/`high`), descriptions, and the active profile.

| Option | Description |
|--------|-------------|
| `-c`, `--config FILE` | Configuration file whose `thresholds` and `thresholds_profile` are shown. When omitted, one is discovered from the current directory |
| `--no-config` | Disable automatic config file discovery |
| `-t`, `--thresholds-profile` | Profile to display (overrides the config file) |

```bash
pypex thresholds --config pyproject.toml --thresholds-profile strict
```

### Global Options

Placed before the subcommand (`pypex -v analyze ...`).

| Option | Description |
|--------|-------------|
| `-v`, `--verbose` | Detailed logging (DEBUG level) |
| `--log-file FILE` | Write logs to a file |
| `--version` | Show version |
| `--help` | Show help |

---

## Configuration

[`pypex-config.example.yaml`](pypex-config.example.yaml) lists every supported option with its default value and can be used as-is:

```bash
pypex analyze --config pypex-config.example.yaml ./src
```

**Automatic discovery.** Without `--config`, `pypex analyze` searches upward from the analyzed path
(`pypex thresholds` from the current directory) for the first of `.pypex.yaml`, `.pypex.yml`, `pypex.yaml`,
`pypex.yml`, or a `pyproject.toml` containing a `[tool.pypex]` table. The search stops at the git repository
root (inclusive). Copy the example as `.pypex.yaml` to the project root to apply it without flags, or pass
`--no-config` to skip discovery.

In `pyproject.toml`, use the same keys under `[tool.pypex]`:

```toml
[tool.pypex]
thresholds_profile = "strict"
fail_on = "high"
min_score = 80

[tool.pypex.thresholds]
cyclomatic_complexity = { low = 8, medium = 15, high = 30 }
```

Summary (the full file also includes thresholds for all 18 metrics):

```yaml
# Format: console, html, json, sarif, markdown, junit (same as --format)
output_format: "console"

# Report path (same as --output; required for html, json, sarif, and junit;
# console and markdown print to stdout without it)
# output_path: "report.html"

# Console verbosity: quiet, normal, verbose, debug (same as --verbosity)
verbosity: "normal"

# Maximum file size in bytes (same as --max-file-size)
max_file_size: 1048576

# Worker processes for parallel analysis; 1 = sequential (same as --jobs)
jobs: 1

# Lowest SARIF result level: medium, high, very_high (same as --sarif-min-level)
# sarif_min_level: "high"

# Lowest level that fails a JUnit test case: medium, high, very_high (same as --junit-min-level)
# junit_min_level: "medium"

# Incremental analysis cache, relative to this file (same as --cache-dir; --no-cache disables it)
# cache_dir: ".pypex_cache"

# strict, normal, permissive (same as --thresholds-profile)
thresholds_profile: "normal"

# Quality gates (same as --fail-on, --min-score, --strict-parse); disabled by default
# fail_on: "high"
# min_score: 80
strict_parse: false

# Without `metrics`, all 18 metrics are computed
# metrics:
#   - "cyclomatic_complexity"
#   - "cognitive_complexity"
# exclude_metrics:
#   - "halstead"

# Glob patterns to ignore (replaces default patterns)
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

# Per-metric thresholds; omitted metrics fall back to their defaults
thresholds:
  cyclomatic_complexity: {low: 10, medium: 20, high: 50}
  # ... remaining metrics in pypex-config.example.yaml
```

Passing `--metrics` / `--exclude-metrics` on the CLI overrides `metrics` / `exclude_metrics` from the config file.

---

## Output Formats

### Console (`console`, default)

ANSI-colored text output with icons and four verbosity levels (see [`pypex analyze`](#pypex-analyze)). Rich tables and panels are used only in `pypex thresholds`. With `--verbosity quiet`:

```text
✅ pypex: 82/82 archivos, 23411 LOC, Calidad: 100.0/100
```

### HTML (`html`)

```bash
pypex analyze --format html --output report.html ./project
```

Generates a single self-contained `.html` file (requires `--output` or `output_path`; styles, scripts, and icons are inlined with zero external requests). Includes:

- **Top bar** with project name, switcher between *Analysis* and *Methodology* views, active threshold profile, quality score, and theme toggle (light by default; dark mode preference is persisted in the browser).
- **Sidebar** with section navigation and a searchable package/module tree (`/` focuses search). Below 960 px it collapses into a drawer toggled via the menu button and dismissed with `Esc`.
- **Overview**: inline SVG charts (quality score gauge, entities by level, and top hot spots by severity relative to the `high` threshold; accessible and theme-aware), analyzed and failed files, SLOC, entities, entities with alerts, critical errors, project-level metrics, and a collapsible explanation of how the score is computed under the active profile (see [Threshold Profiles](#threshold-profiles)).
  The basic score is the percentage of functions, methods, and classes with no metric at high level (value ≥ profile's `medium` threshold, using class/module scaling for `lines_of_code`); an entity with multiple high metrics counts once. Each critical error deducts 10 points (capped at 50).
  The advanced (critical) score uses the same base, weighting each entity by its worst level: 1 if any metric reaches `high`, 0.5 if it only reaches `medium`. With the same thresholds it is never lower than the basic score and equals it when all issues are `high`.
  Functions and methods are evaluated on all metrics; classes are evaluated only on class-level metrics (`lcom4`, `advanced_coupling`, `inheritance_depth`, and `lines_of_code`) so a complex method does not double-penalize its enclosing class.
- **Hot Spots**: entities with the highest metric values, linking directly to their file, alongside per-metric alert counts.
- **Files**: table filterable by status (all, with issues, clean, failed) and path, and sortable by name, SLOC, entities, max complexity, and alerts. Each file expands to show its classes, methods, and functions, with high/very-high cells highlighted inline. *Expand all / Collapse all* buttons apply to the package tree and the file details, and *Export CSV* downloads the visible (filtered and sorted) rows.
- **Recommendations** grouped by priority.
- **Methodology**: all 18 metrics organized by category with calculation rules, active profile thresholds, and verified examples.

The [self-analysis report for PyPex](https://apenalba.github.io/pypex) is generated in this format by `.github/workflows/pages.yml`.

### JSON (`json`)

```bash
pypex analyze --format json --output metrics.json ./project
```

Structured data ready for downstream processing (requires `--output` or `output_path`). The snippet below is real output from `pypex analyze --format json --output metrics.json pypex/metrics/thresholds.py`, showing top-level keys and a full function entry:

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

From Python, `JSONReporter` also supports `summary`, `detailed`, and `full` detail levels as well as metrics-only export ([examples](examples/README.md)).

### SARIF (`sarif`)

```bash
pypex analyze --format sarif --output pypex.sarif ./project
```

[SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html) log for GitHub code scanning
and other SARIF viewers (requires `--output` or `output_path`). Each registered metric is a rule
(`pypex/<metric>`, plus `pypex/parse-error`), and each entity metric reaching the `medium` level or above under
the active profile is a result: `very_high` → `error`, `high` → `warning`, `medium` → `note`. File URIs are
relative to the working directory (`%SRCROOT%`), so run PyPex from the repository root in CI.
`--sarif-min-level high` (or `sarif_min_level: high`) reports only `high` and `very_high` findings, and
`very_high` only errors, which keeps code scanning focused on the worst hot spots:

```yaml
- run: uv run pypex analyze --format sarif --sarif-min-level high --output pypex.sarif ./src
- uses: github/codeql-action/upload-sarif@v3
  with:
    sarif_file: pypex.sarif
```

### JUnit XML (`junit`)

```bash
pypex analyze --format junit --output pypex-junit.xml ./project
```

JUnit XML test report for Jenkins, GitLab CI, Azure DevOps, and any other CI server that understands JUnit
(requires `--output` or `output_path`). The project is `<testsuites name="PyPex">`, each analyzed file is a
`<testsuite>`, and each entity (function, class, method) is a `<testcase>`. An entity with at least one metric at
the `high` level or above under the active profile gets a `<failure type="complexity">` listing those metrics; a
file that could not be parsed gets an `<error type="parse_error">`. `--junit-min-level medium` (or
`junit_min_level: medium`) also fails entities at the `medium` level, and `very_high` only the worst ones. Levels
use the same thresholds as SARIF. Paths are relative to the working directory, so run PyPex from the repository
root in CI:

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
// Jenkins (JUnit plugin)
sh 'uv run pypex analyze --format junit --output pypex-junit.xml ./src'
junit 'pypex-junit.xml'
```

### Markdown (`markdown`)

```bash
pypex analyze --format markdown ./project >> "$GITHUB_STEP_SUMMARY"
pypex analyze --format markdown --output summary.md ./project
```

GitHub-flavored Markdown summary for pull request comments and GitHub Actions job summaries: quality score
badge, totals, a hot spots table, and collapsible sections with problem files and recommendations. Without
`--output` the Markdown is written to stdout (logs and status messages go to stderr), so it can be appended
directly to `$GITHUB_STEP_SUMMARY`.

---

## Threshold Profiles

Each metric defines three thresholds (`low`, `medium`, `high`) classifying values into four levels: **Low** (< low), **Medium** (< medium), **High** (< high), and **Very High** (≥ high).

Default thresholds (`pypex thresholds`):

| Metric | low | medium | high |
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

### Custom Thresholds

Defined under the `thresholds:` section of the config file with all three values (`low <= medium <= high`). Metrics without an entry keep their default thresholds.

```yaml
thresholds:
  cyclomatic_complexity:
    low: 5
    medium: 10
    high: 20
```

### Profile (`--thresholds-profile`)

The profile affects two things:

1. **Scaling of default thresholds**: `ThresholdConfig` multiplies each metric's default thresholds by the profile factor. For instance, `cyclomatic_complexity`'s `high` threshold (50) becomes 35 under `strict` and 75 under `permissive`. Custom thresholds defined under `thresholds:` are **not** scaled.

2. **Which quality reports are generated** (`quality_reports` in JSON; quality blocks in HTML):

   | Profile | Factor | Basic report | Advanced report |
   |---|---|---|---|
   | `strict` (stricter) | `0.7` | no | yes |
   | `normal` (default) | `1.0` | yes | yes |
   | `permissive` (more relaxed) | `1.5` | yes | no |

   - **Basic**: an entity is flagged if any metric reaches the `medium` threshold (`value >= medium`).
   - **Advanced**: each entity weighs 1 if any metric reaches `high` and 0.5 if it only reaches `medium`; listed critical issues are those at `high`.

Set the profile via `--thresholds-profile` or `thresholds_profile` in the configuration file.

---

## Architecture

```text
pypex/
├── core/                    # Analysis orchestration
│   ├── analyzer.py          # Main coordinator
│   ├── project.py           # Project model
│   ├── file_processor.py    # File discovery and reading
│   ├── results.py           # Result data models
│   ├── results_processor.py # Quality scores, hot spots, recommendations
│   └── interfaces.py        # Interfaces and contracts
│
├── parser/                  # AST and code entities
│   ├── ast_parser.py
│   ├── astroid_visitor.py
│   ├── code_entities.py
│   └── node_visitor.py
│
├── metrics/                 # Metric system
│   ├── base.py              # Base metric interface
│   ├── registry.py          # Metric registry
│   ├── engine.py            # Calculation engine
│   ├── thresholds.py        # Thresholds and profiles
│   ├── complexity/          # Structural, Python-specific, and Halstead metrics
│   ├── coupling/            # fan_in_out, advanced_coupling
│   ├── cohesion/            # lcom4
│   ├── design/              # design_complexity, inheritance_depth
│   └── size/                # lines_of_code, parameter_count
│
├── reporters/
│   ├── console_reporter.py  # Console output
│   ├── json_reporter.py     # JSON export
│   ├── sarif_reporter.py    # SARIF 2.1.0 (code scanning)
│   ├── junit_reporter.py    # JUnit XML (Jenkins, GitLab CI)
│   ├── markdown_reporter.py # GitHub-flavored Markdown summary
│   └── html/                # HTML report
│       ├── html_reporter.py           # Entry point: model → page
│       ├── view_model.py              # Pre-classified view data
│       ├── page_layout.py             # Top bar, sidebar, and views
│       ├── html_renderer.py, html_formatter.py, icons.py
│       ├── charts.py                  # Inline SVG charts
│       ├── package_organizer.py       # Hierarchical package tree
│       ├── metrics_documentation.py   # Methodology view
│       ├── static_assets.py
│       └── static/                    # Inlined styles.css and scripts.js
│
├── services/
│   ├── config_service.py    # Configuration (singleton)
│   └── logging_service.py   # Logging
│
├── __main__.py              # python -m pypex
└── cli.py                   # Command-line interface
```

Execution flow: the CLI parses arguments and configuration; `Analyzer` orchestrates the run; `FileProcessor` discovers and reads files; the parser builds the AST and code entities; the engine computes registered metrics per entity; and the selected reporter renders the output.

`MetricsRegistry`, `ThresholdConfig`, and `ConfigService` are singletons.

---

## Testing

```bash
uv run pytest                          # full suite with coverage (--cov=pypex)
uv run pytest tests/unit/metrics/      # subset
uv run pytest -m golden                # golden snapshot tests only
```

`pyproject.toml` enables coverage by default and treats warnings as errors (`filterwarnings = ["error"]`). Current line coverage is 97%.

```text
tests/
├── conftest.py     # Resets the global MetricsRegistry between tests
├── unit/           # Unit tests: core, metrics, parser, reporters, services, CLI
├── integration/    # End-to-end CLI tests against the full pipeline
└── golden/         # Reference snapshot tests on a fixed corpus
    ├── corpus/     #   Input Python files
    ├── expected/   #   Expected metric snapshots
    └── README.md   #   How to regenerate and known differences from radon
```

Golden tests lock down the full pipeline output and cross-check cyclomatic complexity against [radon](https://radon.readthedocs.io/); see [`tests/golden/README.md`](tests/golden/README.md).

### Code Quality

```bash
uv run ruff check .          # lint (including import sorting)
uv run ruff format --check . # formatting
uv run mypy pypex            # type checking
uv run pre-commit run --all-files
```

CI (`.github/workflows/ci.yml`) runs lint, formatting, mypy, build + wheel and sdist smoke tests, and the test suite on Python 3.12, 3.13, and 3.14 (with a 95% minimum coverage gate).

---

## Contributing

1. Fork the repository and create a branch (`git checkout -b feature/new-metric`).
2. Follow project conventions: Ruff (lint & format), Google-style docstrings, and mypy-clean type annotations.
3. Add tests for new code.
4. Run the test suite and [Code Quality](#code-quality) checks.
5. Open a Pull Request with a clear description. If golden snapshots change, explain why.

### Adding a Metric

Subclass `BaseMetric`, declare its identity and default thresholds as class attributes (`NAME`, `DESCRIPTION`, `DEFAULT_THRESHOLDS`), compute its value per entity, and register it in `MetricsRegistry`. There is no need to override `__init__` or `get_default_thresholds()`; if `DEFAULT_THRESHOLDS` is omitted, generic thresholds are used.

```python
from pypex.metrics.base import BaseMetric
from pypex.metrics.registry import get_registry
from pypex.parser.code_entities import Function


class MyMetric(BaseMetric):
    NAME = "my_metric"
    DESCRIPTION = "Description of my metric"
    DEFAULT_THRESHOLDS = {"low": 3.0, "medium": 5.0, "high": 7.0}

    def calculate_function(self, function: Function) -> float:
        return float(len(function.parameters))


get_registry().register_metric(MyMetric())
```

### Future Ideas

- Plugin system for external metrics.
- Editor integrations (VS Code, PyCharm).

---

## Contact

**Alejandro Penalba Tarrida** · B.Sc. Thesis (TFG), University of Barcelona · [LinkedIn](https://www.linkedin.com/in/apentar/)

To report a bug, open an [issue](https://github.com/APenalba/pypex/issues) with your PyPex and Python versions, the full command, the error output, and a minimal reproducible snippet if possible.

---

## License

Distributed under the MIT License; see [LICENSE](LICENSE).
