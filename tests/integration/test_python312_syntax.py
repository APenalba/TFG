"""Análisis end-to-end de sintaxis exclusiva de Python 3.12+.

Ejecuta el pipeline real (``ASTParser`` + ``FileProcessor`` + ``Analyzer`` con
todas las métricas registradas) sobre código con:

* PEP 695: alias ``type X = ...``, funciones genéricas ``def f[T](x: T)`` y
  clases genéricas ``class Box[T]:``.
* PEP 701: f-strings anidadas que reutilizan las mismas comillas.

PyPex exige Python >= 3.12, así que este código debe analizarse sin errores y
con métricas coherentes, no solo "sin explotar".
"""

import textwrap
from pathlib import Path

from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import EntityAnalysisResult, FileAnalysisResult, ProjectAnalysisResult
from pypex.parser.ast_parser import ASTParser

TYPE_ALIASES = '''
"""Alias de tipo PEP 695."""

type IntList = list[int]
type Pair[K, V] = tuple[K, V]
type Tree[T] = T | list[Tree[T]]


def total(values: IntList) -> int:
    result = 0
    for value in values:
        if value > 0:
            result += value
    return result
'''

GENERIC_FUNCTIONS = """
def identity[T](value: T) -> T:
    return value


def first_truthy[T: (int, str), *Ts, **P](items: list[T]) -> T | None:
    for item in items:
        if item:
            return item
    return None


async def gather_one[T](value: T) -> T:
    return value
"""

GENERIC_CLASSES = """
class Box[T]:
    def __init__(self, item: T) -> None:
        self.item = item

    def get(self) -> T:
        return self.item

    def map[U](self, func) -> "Box[U]":
        if func is None:
            raise ValueError("func")
        return Box(func(self.item))


class Registry[K: str, V]:
    def __init__(self) -> None:
        self.items: dict[K, V] = {}

    def add(self, key: K, value: V) -> None:
        self.items[key] = value
"""

NESTED_FSTRINGS = """
def render(names: list[str], width: int) -> str:
    joined = f"{"-".join(names)}"
    padded = f"{f"{joined!r:>{width}}"}"
    return f"{padded} {f"{len(names)} {"items" if names else "empty"}"}"
"""


def _analyze(tmp_path: Path, filename: str, source: str) -> ProjectAnalysisResult:
    path = tmp_path / filename
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    analyzer = Analyzer(parser=ASTParser(), file_processor=FileProcessor())
    return analyzer.analyze(path)


def _single_file(result: ProjectAnalysisResult) -> FileAnalysisResult:
    assert result.global_errors == []
    assert result.successful_files == 1
    assert result.failed_files == 0
    (file_result,) = result.files.values()
    assert file_result.errors == []
    assert file_result.warnings == []
    return file_result


def _entities(file_result: FileAnalysisResult) -> dict[str, EntityAnalysisResult]:
    found: dict[str, EntityAnalysisResult] = {}

    def walk(entity: EntityAnalysisResult, prefix: str = "") -> None:
        qualified = f"{prefix}{entity.name}"
        found[qualified] = entity
        assert entity.metrics.errors == [], f"{qualified}: {entity.metrics.errors}"
        for child in entity.children:
            walk(child, f"{qualified}.")

    for entity in file_result.entities:
        walk(entity)
    return found


def _metric(entity: EntityAnalysisResult, name: str) -> float:
    value = entity.metrics.get_metric_value(name)
    assert value is not None, f"{entity.name} no tiene la métrica {name}"
    return value


class TestPep695TypeAliases:
    def test_module_with_type_aliases_is_analyzed(self, tmp_path):
        file_result = _single_file(_analyze(tmp_path, "aliases.py", TYPE_ALIASES))
        entities = _entities(file_result)

        # Los alias no son funciones ni clases: no generan entidades propias
        assert set(entities) == {"total"}
        assert _metric(entities["total"], "cyclomatic_complexity") == 3
        assert _metric(entities["total"], "cognitive_complexity") == 3

        assert file_result.module_metrics is not None
        assert file_result.module_metrics.errors == []
        assert "halstead" in file_result.module_metrics.metrics


class TestPep695GenericFunctions:
    def test_generic_functions_get_metrics(self, tmp_path):
        file_result = _single_file(_analyze(tmp_path, "generic_funcs.py", GENERIC_FUNCTIONS))
        entities = _entities(file_result)

        assert set(entities) == {"identity", "first_truthy", "gather_one"}
        assert _metric(entities["identity"], "cyclomatic_complexity") == 1
        # for + if → 3 caminos; la lista de parámetros de tipo no suma complejidad
        assert _metric(entities["first_truthy"], "cyclomatic_complexity") == 3
        assert _metric(entities["first_truthy"], "cognitive_complexity") == 3
        assert _metric(entities["gather_one"], "cyclomatic_complexity") == 1


class TestPep695GenericClasses:
    def test_generic_classes_and_methods_get_metrics(self, tmp_path):
        file_result = _single_file(_analyze(tmp_path, "generic_classes.py", GENERIC_CLASSES))
        entities = _entities(file_result)

        assert {
            "Box",
            "Box.__init__",
            "Box.get",
            "Box.map",
            "Registry",
            "Registry.__init__",
            "Registry.add",
        } <= set(entities)
        assert entities["Box"].entity_type == "class"
        assert entities["Box.map"].entity_type == "method"
        assert _metric(entities["Box.map"], "cyclomatic_complexity") == 2

        box_cc = entities["Box"].metrics.get_metric_value("cyclomatic_complexity", "method_count")
        assert box_cc == 3


class TestPep701NestedFStrings:
    def test_nested_fstrings_are_analyzed(self, tmp_path):
        file_result = _single_file(_analyze(tmp_path, "fstrings.py", NESTED_FSTRINGS))
        entities = _entities(file_result)

        render = entities["render"]
        assert _metric(render, "lines_of_code") == 4
        # El condicional dentro de la f-string es una rama real
        assert _metric(render, "cyclomatic_complexity") == 2
