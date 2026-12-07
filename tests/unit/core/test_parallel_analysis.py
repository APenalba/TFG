"""Tests del análisis de proyectos en paralelo (``Analyzer(max_workers=...)``)."""

import dataclasses
import pickle
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import patch

import pytest

from pypex.core import _file_analysis
from pypex.core import analyzer as analyzer_module
from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import ErrorSeverity, ProjectAnalysisResult
from pypex.parser.ast_parser import ASTParser

_PROJECT_FILES = {
    "pkg/__init__.py": "",
    "pkg/base.py": (
        "class Base:\n"
        "    def run(self, value):\n"
        "        if value > 10:\n"
        "            return value * 2\n"
        "        return value\n"
    ),
    "pkg/child.py": (
        "from pkg.base import Base\n"
        "from pkg.util import compute\n\n\n"
        "class Child(Base):\n"
        "    def run(self, value):\n"
        "        total = super().run(value)\n"
        "        for item in range(value):\n"
        "            if item % 2 and item > 3:\n"
        "                total += compute(item)\n"
        "        return total\n\n\n"
        "class GrandChild(Child):\n"
        "    def run(self, value):\n"
        "        return [x for x in range(value) if x] or super().run(value)\n"
    ),
    "pkg/util.py": (
        "def compute(value):\n"
        "    try:\n"
        "        return 100 // value\n"
        "    except ZeroDivisionError:\n"
        "        return 0\n\n\n"
        "async def fetch(values):\n"
        "    async for value in values:\n"
        "        yield compute(value)\n"
    ),
    # Paquete de espacio de nombres (PEP 420): sin __init__.py
    "ns/tools.py": (
        "from pkg.util import compute\n\n\n"
        "def use(values):\n"
        "    return sum(compute(v) for v in values if v)\n"
    ),
    "app.py": (
        "import pkg.child\n"
        "from ns import tools\n\n\n"
        "def main(argv):\n"
        "    while argv:\n"
        "        argv = argv[1:]\n"
        "    return tools.use([1, 2]) + pkg.child.Child().run(3)\n"
    ),
    "broken.py": "def broken(:\n    pass\n",
}


@pytest.fixture
def multi_module_project(tmp_path: Path) -> Path:
    """Proyecto con imports entre módulos, herencia entre archivos y un archivo roto."""
    root = tmp_path / "project"
    for relative, content in _PROJECT_FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def _analyze(root: Path, max_workers: int) -> ProjectAnalysisResult:
    analyzer = Analyzer(ASTParser(), FileProcessor(), max_workers=max_workers)
    return analyzer.analyze_project(root, {"no_progress_bar": True})


def _comparable(result: ProjectAnalysisResult) -> dict:
    """Resultado como dict sin los campos que dependen del reloj."""
    data = dataclasses.asdict(result)
    data.pop("analysis_time_ms")
    data.pop("analysis_timestamp")
    for file_data in data["files"].values():
        file_data.pop("analysis_time_ms")
    return data


class TestMaxWorkersParameter:
    def test_default_is_sequential(self):
        assert Analyzer(ASTParser(), FileProcessor()).max_workers == 1

    @pytest.mark.parametrize("invalid", [0, -1])
    def test_rejects_less_than_one(self, invalid):
        with pytest.raises(ValueError, match="max_workers"):
            Analyzer(ASTParser(), FileProcessor(), max_workers=invalid)

    def test_default_never_starts_processes(self, multi_module_project):
        with patch.object(analyzer_module, "ProcessPoolExecutor") as pool:
            result = _analyze(multi_module_project, max_workers=1)
        pool.assert_not_called()
        assert result.total_files == len(_PROJECT_FILES)

    def test_single_file_project_is_sequential(self, tmp_path):
        (tmp_path / "only.py").write_text("def f():\n    return 1\n")
        with patch.object(analyzer_module, "ProcessPoolExecutor") as pool:
            result = _analyze(tmp_path, max_workers=4)
        pool.assert_not_called()
        assert result.successful_files == 1


class TestParallelDeterminism:
    @pytest.mark.parametrize("max_workers", [2, 4])
    def test_parallel_matches_sequential(self, multi_module_project, max_workers):
        sequential = _analyze(multi_module_project, max_workers=1)
        parallel = _analyze(multi_module_project, max_workers=max_workers)

        assert list(parallel.files) == list(sequential.files)
        assert _comparable(parallel) == _comparable(sequential)
        # El proyecto tiene métricas de proyecto (calculadas con nodos de Astroid)
        assert sequential.project_metrics is not None
        assert sequential.project_metrics.metrics
        assert sequential.failed_files == 1
        assert sequential.successful_files == len(_PROJECT_FILES) - 1

    def test_parallel_state_is_cleared(self, multi_module_project):
        analyzer = Analyzer(ASTParser(), FileProcessor(), max_workers=2)
        analyzer.analyze_project(multi_module_project, {"no_progress_bar": True})
        assert analyzer._module_cache is None
        assert analyzer._project_root is None


class _UnpicklableParser(ASTParser):
    def __init__(self):
        super().__init__()
        self.callback = lambda: None  # las lambdas no se pueden serializar


class TestSequentialFallback:
    def test_unpicklable_parser_falls_back_to_sequential(self, multi_module_project):
        analyzer = Analyzer(_UnpicklableParser(), FileProcessor(), max_workers=2)
        with (
            patch.object(analyzer_module, "ProcessPoolExecutor") as pool,
            patch.object(analyzer_module.logger, "warning") as warning,
        ):
            result = analyzer.analyze_project(multi_module_project, {"no_progress_bar": True})

        pool.assert_not_called()
        assert "secuencialmente" in warning.call_args[0][0]
        assert _comparable(result) == _comparable(_analyze(multi_module_project, 1))


class TestWorkerFunctions:
    @pytest.fixture
    def worker(self, monkeypatch, multi_module_project):
        """Inicializa el proceso de análisis dentro del propio proceso de test."""
        monkeypatch.setattr(analyzer_module, "_worker_analyzer", None)
        monkeypatch.setattr(analyzer_module.atexit, "register", lambda *args: None)
        monkeypatch.setattr(analyzer_module, "configure_logging", lambda **kwargs: None)
        root = multi_module_project.resolve()
        setup = analyzer_module._WorkerSetup(
            workers=2,
            parser=ASTParser(),
            file_processor=FileProcessor(),
            specific_metrics=None,
            config={"thresholds_profile": "normal"},
            project_root=root,
        )
        analyzer_module._init_worker(setup)
        return root

    def test_uninitialized_worker_raises(self, monkeypatch, tmp_path):
        monkeypatch.setattr(analyzer_module, "_worker_analyzer", None)
        with pytest.raises(RuntimeError):
            analyzer_module._analyze_file_in_worker(tmp_path / "a.py", {})

    def test_worker_uses_project_root(self, worker):
        assert analyzer_module._worker_analyzer is not None
        assert analyzer_module._worker_analyzer._project_root == worker

    def test_worker_returns_detached_module(self, worker):
        file_result, detached = analyzer_module._analyze_file_in_worker(
            worker / "pkg" / "child.py", {}
        )

        assert file_result.was_successful
        assert detached is not None and detached.module is not None
        assert detached.module.astroid_node is None
        assert all(entity.astroid_node is None for entity, _ in detached.node_refs)
        restored = pickle.loads(pickle.dumps((file_result, detached)))
        assert restored[0].file_path == file_result.file_path

    def test_worker_failed_file_has_no_module(self, worker):
        file_result, detached = analyzer_module._analyze_file_in_worker(worker / "broken.py", {})
        assert not file_result.was_successful
        assert detached is None

    def test_namespace_module_named_from_project_root(self, worker):
        _, detached = analyzer_module._analyze_file_in_worker(worker / "ns" / "tools.py", {})
        attached = _file_analysis.attach_module_entity(
            ASTParser(), worker / "ns" / "tools.py", detached, worker
        )
        assert attached is not None
        assert attached.astroid_node.name == "ns.tools"


class TestWorkerFailures:
    def test_failed_future_becomes_critical_file_error(self, tmp_path):
        future: Future = Future()
        future.set_exception(RuntimeError("worker died"))

        file_result, detached = analyzer_module._worker_output(tmp_path / "x.py", future)

        assert detached is None
        assert not file_result.was_successful
        assert file_result.errors[0].severity == ErrorSeverity.CRITICAL
        assert file_result.errors[0].component == "parallel_analyzer"
        assert "worker died" in file_result.errors[0].message


class TestDetachAttach:
    @pytest.fixture
    def module_entity(self, multi_module_project):
        path = multi_module_project / "pkg" / "child.py"
        source = ASTParser().read_source(path)
        return path, _file_analysis.build_module_entity(ASTParser(), path, source)

    def test_roundtrip_restores_equivalent_nodes(self, module_entity):
        path, module = module_entity
        before = _node_descriptions(module)

        detached = _file_analysis.detach_module_entity(module)
        restored = pickle.loads(pickle.dumps(detached))
        attached = _file_analysis.attach_module_entity(ASTParser(), path, restored, None)

        assert attached is restored.module
        assert len(before) > 3
        assert _node_descriptions(attached) == before

    def test_attach_rejects_changed_file(self, module_entity):
        path, module = module_entity
        detached = _file_analysis.detach_module_entity(module)
        path.write_text("def other():\n    pass\n")
        assert _file_analysis.attach_module_entity(ASTParser(), path, detached, None) is None

    def test_attach_without_module_returns_none(self, tmp_path):
        detached = _file_analysis.DetachedModule(module=None)
        assert _file_analysis.attach_module_entity(ASTParser(), tmp_path, detached, None) is None

    def test_attach_parse_error_returns_none(self, module_entity):
        path, module = module_entity
        detached = _file_analysis.detach_module_entity(module)
        path.write_text("def broken(:\n")
        assert _file_analysis.attach_module_entity(ASTParser(), path, detached, None) is None

    def test_detach_rejects_foreign_nodes(self, module_entity, tmp_path):
        _, module = module_entity
        other = tmp_path / "other.py"
        other.write_text("def g():\n    pass\n")
        foreign = ASTParser().parse_with_astroid(other)
        module.classes[0].astroid_node = foreign
        assert _file_analysis.detach_module_entity(module).module is None

    def test_detach_module_without_tree(self, module_entity):
        _, module = module_entity
        module.astroid_node = None
        assert _file_analysis.detach_module_entity(module).module is None

    def test_detach_unpicklable_entity(self, module_entity):
        _, module = module_entity
        module.module_level_constants = {"callback": lambda: None}
        assert _file_analysis.detach_module_entity(module).module is None

    def test_analyzer_rebuilds_when_attach_fails(self, multi_module_project):
        analyzer = Analyzer(ASTParser(), FileProcessor())
        path = multi_module_project / "pkg" / "base.py"
        file_result, _ = _file_analysis.new_file_result(analyzer.parser, path)
        entities: list = []

        analyzer._attach_module_entity(
            path, file_result, _file_analysis.DetachedModule(module=None), entities
        )

        assert len(entities) == 1
        assert entities[0].astroid_node is not None


def _node_descriptions(module) -> list[tuple[str, str | None, int]]:
    """Tipo, nombre y línea del nodo de Astroid de cada entidad del módulo."""
    return [
        (
            type(entity.astroid_node).__name__,
            getattr(entity.astroid_node, "name", None),
            entity.astroid_node.lineno,
        )
        for entity in _file_analysis._iter_code_entities(module)
        if entity.astroid_node is not None
    ]
