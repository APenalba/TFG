"""Tests de la caché de análisis en disco (``pypex.core._cache`` y ``Analyzer(cache_dir=...)``)."""

import dataclasses
import json
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest

import pypex
from pypex.core import _cache, _file_analysis
from pypex.core import analyzer as analyzer_module
from pypex.core._cache import (
    AnalysisCache,
    ProjectCacheSession,
    ProjectDependencies,
    analysis_fingerprint,
    file_result_from_json,
    file_result_to_json,
)
from pypex.core.analyzer import Analyzer
from pypex.core.file_processor import FileProcessor
from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.metrics.registry import get_registry
from pypex.metrics.thresholds import get_threshold_config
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
        "    class Inner:\n"
        "        def deep(self):\n"
        "            return [x for x in range(3) if x]\n\n"
        "    def run(self, value):\n"
        "        return [x for x in range(value) if x] or super().run(value)\n"
    ),
    "pkg/util.py": (
        "def compute(value):\n"
        "    try:\n"
        "        return 100 // value\n"
        "    except ZeroDivisionError:\n"
        "        return 0\n"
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

_CONFIG = {"no_progress_bar": True}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Proyecto con imports y herencia entre archivos y un archivo roto.

    La raíz está en ``sys.path`` para que Astroid resuelva los imports absolutos entre
    archivos (así las métricas de un archivo dependen de verdad de otros). El paquete
    ``pkg`` recibe un nombre único por test: Astroid recuerda en el proceso dónde
    encontró cada módulo, y otro ``pkg`` de un test anterior se usaría al inferir.
    """
    root = tmp_path / "project"
    package = f"pkg_{uuid.uuid4().hex[:8]}"
    for relative, content in _PROJECT_FILES.items():
        path = root / relative.replace("pkg", package)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content.replace("pkg", package))
    monkeypatch.syspath_prepend(str(root))
    return root


def _pkg(root: Path) -> Path:
    """Directorio del paquete ``pkg`` (con su nombre único) del proyecto ``root``."""
    return next(root.glob("pkg_*"))


@pytest.fixture
def cache_dir(tmp_path: Path) -> Path:
    return tmp_path / "cache"


def _analyze(root: Path, cache_dir: Path | None = None, **options) -> tuple:
    analyzer = Analyzer(ASTParser(), FileProcessor(), cache_dir=cache_dir, **options)
    return analyzer.analyze_project(root, _CONFIG), analyzer.cache


def _comparable(result: ProjectAnalysisResult) -> dict:
    """Resultado como dict sin los campos que dependen del reloj."""
    data = dataclasses.asdict(result)
    data.pop("analysis_time_ms")
    data.pop("analysis_timestamp")
    for file_data in data["files"].values():
        file_data.pop("analysis_time_ms")
    return data


def _assert_identical(first: ProjectAnalysisResult, second: ProjectAnalysisResult) -> None:
    assert list(first.files) == list(second.files)
    assert _comparable(first) == _comparable(second)


def _entry_files(cache_dir: Path, kind: str = "files") -> list[Path]:
    return sorted((cache_dir / "entries" / kind).rglob("*.json"))


def _error(severity: ErrorSeverity = ErrorSeverity.WARNING, **kwargs) -> AnalysisError:
    return AnalysisError(message="msg", severity=severity, component="test", **kwargs)


def _metrics(name: str, entity_type: str = "function") -> MetricsResult:
    return MetricsResult(
        entity_name=name,
        entity_type=entity_type,
        metrics={"cyclomatic_complexity": 3, "halstead": {"volume": 12.5, "count": 2.0}},
        errors=[_error(line_number=4)],
        metadata={"note": "x", "nested": {"values": [1, 2.5]}},
    )


def _nested_file_result(path: Path = Path("pkg/mod.py")) -> FileAnalysisResult:
    """Resultado con entidades anidadas en tres niveles, errores y avisos."""
    inner_method = EntityAnalysisResult(
        name="deep", entity_type="method", metrics=_metrics("deep", "method")
    )
    inner_class = EntityAnalysisResult(
        name="Inner",
        entity_type="class",
        metrics=_metrics("Inner", "class"),
        children=[inner_method],
        source_info={"line_start": 3, "line_end": 9},
    )
    outer = EntityAnalysisResult(
        name="Outer",
        entity_type="class",
        metrics=_metrics("Outer", "class"),
        children=[inner_class],
        source_info={"line_start": 1, "line_end": 20},
    )
    return FileAnalysisResult(
        file_path=path,
        module_name="mod",
        file_size=321,
        line_count=20,
        module_metrics=_metrics("mod", "module"),
        entities=[outer, EntityAnalysisResult("f", "function", _metrics("f"))],
        analysis_time_ms=12.75,
        errors=[_error(ErrorSeverity.WARNING, file_path=str(path))],
        warnings=[_error(ErrorSeverity.WARNING)],
        basic_ast_data={"function_count": 2, "names": ["a", "b"]},
    )


# --- Serialización ---------------------------------------------------------------------


class TestSerialization:
    def test_nested_entities_round_trip(self):
        original = _nested_file_result()
        restored = file_result_from_json(json.loads(json.dumps(file_result_to_json(original))))

        assert restored == original
        assert [e.name for e in restored.iter_entities()] == ["Outer", "Inner", "deep", "f"]
        assert isinstance(restored.file_path, Path)
        assert restored.errors[0].severity is ErrorSeverity.WARNING

    def test_failed_result_round_trip_keeps_was_successful(self):
        original = FileAnalysisResult(Path("bad.py"), "bad", 10, 1)
        original.errors.append(_error(ErrorSeverity.ERROR))
        restored = file_result_from_json(json.loads(json.dumps(file_result_to_json(original))))

        assert restored == original
        assert restored.was_successful is False
        assert restored.module_metrics is None

    def test_int_and_float_values_keep_their_type(self):
        restored = file_result_from_json(file_result_to_json(_nested_file_result()))
        values = restored.module_metrics.metrics
        assert isinstance(values["cyclomatic_complexity"], int)
        assert isinstance(values["halstead"]["count"], float)


# --- Almacén ---------------------------------------------------------------------------


class TestAnalysisCacheStore:
    def test_miss_then_hit(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        original = _nested_file_result()

        assert cache.get_file("k" * 64) is None
        assert cache.put_file("k" * 64, original) is True
        assert cache.get_file("k" * 64) == original
        assert (cache.hits, cache.misses) == (1, 1)

    def test_accepts_string_directory(self, cache_dir):
        cache = AnalysisCache(str(cache_dir))
        cache.put_file("ab" * 32, _nested_file_result())
        assert cache.cache_dir == cache_dir
        assert len(_entry_files(cache_dir)) == 1

    def test_write_is_atomic_and_leaves_no_temp_files(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        for index in range(3):
            cache.put_file(f"{index:064d}", _nested_file_result())
        leftovers = [p for p in cache_dir.rglob("*") if p.name.startswith(".tmp-")]
        assert leftovers == []
        assert len(_entry_files(cache_dir)) == 3

    def test_failed_write_removes_temp_file(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        with patch.object(_cache.os, "replace", side_effect=OSError("disk full")):
            cache.put_file("c" * 64, _nested_file_result())
        assert list(cache_dir.rglob("*.json")) == []
        assert cache.get_file("c" * 64) is None

    def test_unwritable_directory_does_not_raise(self, tmp_path):
        blocker = tmp_path / "not_a_dir"
        blocker.write_text("x")
        cache = AnalysisCache(blocker)
        cache.put_file("d" * 64, _nested_file_result())  # no lanza
        assert cache.get_file("d" * 64) is None

    def test_unrepresentable_result_is_not_stored(self, cache_dir):
        result = _nested_file_result()
        result.basic_ast_data = {"call_graph": {"f": {"g", "h"}}}  # conjuntos: no JSON
        cache = AnalysisCache(cache_dir)

        assert cache.put_file("e" * 64, result) is False
        assert _entry_files(cache_dir) == []

    def test_lossy_result_is_not_stored(self, cache_dir):
        result = _nested_file_result()
        result.basic_ast_data = {"pair": (1, 2)}  # una tupla volvería como lista
        assert AnalysisCache(cache_dir).put_file("f" * 64, result) is False

    def test_clear_removes_entries_and_resets_stats(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        cache.put_file("a" * 64, _nested_file_result())
        cache.get_file("a" * 64)
        cache.get_file("b" * 64)
        other = cache_dir / "keep.txt"
        other.write_text("not ours")

        cache.clear()

        assert _entry_files(cache_dir) == []
        assert (cache.hits, cache.misses) == (0, 0)
        assert other.read_text() == "not ours"
        assert cache.get_file("a" * 64) is None

    def test_clear_on_missing_directory(self, cache_dir):
        AnalysisCache(cache_dir).clear()  # no lanza
        assert not cache_dir.exists()

    def test_project_metrics_round_trip(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        metrics = _metrics("project", "project")

        assert cache.get_project_metrics("p" * 64) == (False, None)
        cache.put_project_metrics("p" * 64, metrics)
        assert cache.get_project_metrics("p" * 64) == (True, metrics)

    def test_project_without_metrics_is_cached_as_none(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        cache.put_project_metrics("q" * 64, None)
        assert cache.get_project_metrics("q" * 64) == (True, None)


class TestCorruptEntries:
    """Una entrada dañada o de otra versión es un fallo de caché, nunca un error."""

    KEY = "0123456789abcdef" * 4

    @pytest.fixture
    def entry(self, cache_dir) -> Path:
        AnalysisCache(cache_dir).put_file(self.KEY, _nested_file_result())
        (entry,) = _entry_files(cache_dir)
        return entry

    def _rewrite(self, entry: Path, mutate) -> None:
        data = json.loads(entry.read_text())
        mutate(data)
        entry.write_text(json.dumps(data))

    def _assert_miss(self, cache_dir: Path) -> None:
        cache = AnalysisCache(cache_dir)
        assert cache.get_file(self.KEY) is None
        assert (cache.hits, cache.misses) == (0, 1)

    @pytest.mark.parametrize("content", ["{not json", "", "[]", "null", "\x00\xff garbage"])
    def test_invalid_json(self, cache_dir, entry, content):
        entry.write_text(content, encoding="utf-8", errors="surrogateescape")
        self._assert_miss(cache_dir)

    def test_undecodable_bytes(self, cache_dir, entry):
        entry.write_bytes(b"\xff\xfe\x00garbage")
        self._assert_miss(cache_dir)

    def test_other_format_version(self, cache_dir, entry):
        self._rewrite(entry, lambda data: data.update(format=_cache.CACHE_FORMAT_VERSION + 1))
        self._assert_miss(cache_dir)

    def test_entry_of_another_key(self, cache_dir, entry):
        self._rewrite(entry, lambda data: data.update(key="f" * 64))
        self._assert_miss(cache_dir)

    def test_missing_field(self, cache_dir, entry):
        self._rewrite(entry, lambda data: data["data"].pop("entities"))
        self._assert_miss(cache_dir)

    def test_invalid_severity(self, cache_dir, entry):
        self._rewrite(entry, lambda data: data["data"]["errors"][0].update(severity="fatal"))
        self._assert_miss(cache_dir)

    def test_wrong_types(self, cache_dir, entry):
        self._rewrite(entry, lambda data: data["data"].update(entities=[None]))
        self._assert_miss(cache_dir)

    def test_unreadable_entry(self, cache_dir, entry):
        entry.unlink()
        entry.mkdir()  # leerlo da IsADirectoryError
        self._assert_miss(cache_dir)

    def test_corrupt_project_entry(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        cache.put_project_metrics(self.KEY, _metrics("p", "project"))
        (entry,) = _entry_files(cache_dir, "projects")
        self._rewrite(entry, lambda data: data["data"].pop("project_metrics"))
        assert cache.get_project_metrics(self.KEY) == (False, None)


class TestProjectCacheSession:
    def test_critical_results_are_not_stored(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        session = ProjectCacheSession(cache, {Path("a.py"): "a" * 64}, "p" * 64)
        result = _nested_file_result(Path("a.py"))
        result.errors.append(_error(ErrorSeverity.CRITICAL))

        session.store(Path("a.py"), result)

        assert _entry_files(cache_dir) == []

    def test_each_file_is_looked_up_once(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        session = ProjectCacheSession(cache, {Path("a.py"): "a" * 64}, "p" * 64)
        assert session.misses([Path("a.py"), Path("b.py")]) == [Path("a.py"), Path("b.py")]
        session.cached(Path("a.py"))
        # b.py no tiene clave: no se busca en disco ni cuenta como fallo
        assert (cache.hits, cache.misses) == (0, 1)

    def test_project_metrics_with_errors_are_not_stored(self, cache_dir):
        cache = AnalysisCache(cache_dir)
        session = ProjectCacheSession(cache, {}, "p" * 64)
        result = ProjectAnalysisResult("p", Path("."), "now")
        result.global_errors.append(
            AnalysisError("boom", ErrorSeverity.WARNING, component="project_metrics")
        )
        session.store_project_metrics(result)
        assert _entry_files(cache_dir, "projects") == []


# --- Claves ----------------------------------------------------------------------------


class TestFingerprint:
    @pytest.fixture
    def metrics(self):
        return get_registry().get_all_metrics_instances()

    def test_is_stable(self, metrics):
        parser = ASTParser()
        assert analysis_fingerprint(parser, metrics) == analysis_fingerprint(parser, metrics)

    def test_depends_on_metric_list_and_order(self, metrics):
        parser = ASTParser()
        full = analysis_fingerprint(parser, metrics)
        assert analysis_fingerprint(parser, metrics[:-1]) != full
        assert analysis_fingerprint(parser, list(reversed(metrics))) != full

    def test_depends_on_pypex_version(self, metrics, monkeypatch):
        parser = ASTParser()
        before = analysis_fingerprint(parser, metrics)
        monkeypatch.setattr(pypex, "__version__", "999.0.0")
        assert analysis_fingerprint(parser, metrics) != before

    def test_depends_on_threshold_profile(self, metrics):
        parser = ASTParser()
        config = get_threshold_config()
        before = analysis_fingerprint(parser, metrics)
        previous = config.active_profile
        config.set_active_profile("strict")
        try:
            assert analysis_fingerprint(parser, metrics) != before
        finally:
            config.set_active_profile(previous)

    def test_depends_on_parser_type(self, metrics):
        class OtherParser(ASTParser):
            pass

        assert analysis_fingerprint(OtherParser(), metrics) != analysis_fingerprint(
            ASTParser(), metrics
        )


class TestProjectDependencies:
    def _digests(self, root: Path) -> dict[str, str]:
        """Hash de cada archivo por su ruta relativa (con el paquete único como ``pkg``)."""
        files = sorted(root.rglob("*.py"))
        return {
            "/".join(
                "pkg" if part.startswith("pkg_") else part for part in path.relative_to(root).parts
            ): digest
            for path, digest in ProjectDependencies(root, files).digests()
        }

    def test_edit_invalidates_file_and_its_importers_only(self, project):
        before = self._digests(project)
        base = _pkg(project) / "base.py"
        base.write_text(base.read_text() + "\n# cambio\n")
        after = self._digests(project)

        changed = {name for name in before if before[name] != after[name]}
        # child importa base; app importa pkg.child (transitivo)
        assert changed == {"pkg/base.py", "pkg/child.py", "app.py"}

    def test_edit_of_shared_module_reaches_all_importers(self, project):
        before = self._digests(project)
        util = _pkg(project) / "util.py"
        util.write_text(util.read_text() + "\n# cambio\n")
        after = self._digests(project)

        changed = {name for name in before if before[name] != after[name]}
        assert changed == {"pkg/util.py", "pkg/child.py", "ns/tools.py", "app.py"}

    def test_relative_imports(self, tmp_path):
        (tmp_path / "pkg" / "sub").mkdir(parents=True)
        for name in ("pkg/__init__.py", "pkg/sub/__init__.py", "pkg/other.py"):
            (tmp_path / name).write_text("")
        (tmp_path / "pkg" / "sub" / "a.py").write_text("from ..other import x\nfrom . import b\n")
        (tmp_path / "pkg" / "sub" / "b.py").write_text("")
        before = self._digests(tmp_path)

        (tmp_path / "pkg" / "other.py").write_text("x = 1\n")
        assert self._digests(tmp_path)["pkg/sub/a.py"] != before["pkg/sub/a.py"]
        before = self._digests(tmp_path)
        (tmp_path / "pkg" / "sub" / "b.py").write_text("y = 2\n")
        after = self._digests(tmp_path)
        assert after["pkg/sub/a.py"] != before["pkg/sub/a.py"]
        assert after["pkg/other.py"] == before["pkg/other.py"]

    def test_new_file_that_satisfies_an_import(self, tmp_path):
        (tmp_path / "app.py").write_text("import helpers\n")
        (tmp_path / "unrelated.py").write_text("")
        before = self._digests(tmp_path)
        (tmp_path / "helpers.py").write_text("")
        after = self._digests(tmp_path)

        assert after["app.py"] != before["app.py"]
        assert after["unrelated.py"] == before["unrelated.py"]

    def test_adding_init_changes_module_name(self, tmp_path):
        (tmp_path / "ns").mkdir()
        (tmp_path / "ns" / "mod.py").write_text("")
        before = self._digests(tmp_path)
        (tmp_path / "ns" / "__init__.py").write_text("")
        assert self._digests(tmp_path)["ns/mod.py"] != before["ns/mod.py"]

    def test_unreadable_and_unparsable_files(self, tmp_path):
        (tmp_path / "broken.py").write_text("def broken(:\n")
        missing = tmp_path / "missing.py"
        digests = dict(ProjectDependencies(tmp_path, [tmp_path / "broken.py", missing]).digests())
        assert set(digests) == {tmp_path / "broken.py", missing}


# --- Integración con Analyzer -----------------------------------------------------------


class TestAnalyzerWithCache:
    def test_disabled_by_default(self, project, tmp_path):
        analyzer = Analyzer(ASTParser(), FileProcessor())
        analyzer.analyze_project(project, _CONFIG)
        assert analyzer.cache is None
        assert not (tmp_path / "cache").exists()

    def test_cold_warm_and_uncached_are_identical(self, project, cache_dir):
        uncached, _ = _analyze(project)
        cold, cold_cache = _analyze(project, cache_dir)
        warm, warm_cache = _analyze(project, cache_dir)

        files = len(_PROJECT_FILES)
        assert (cold_cache.hits, cold_cache.misses) == (0, files)
        assert (warm_cache.hits, warm_cache.misses) == (files, 0)
        _assert_identical(cold, uncached)
        _assert_identical(warm, uncached)
        # Hay métricas de proyecto y el archivo roto se cachea como fallido
        assert warm.project_metrics is not None and warm.project_metrics.metrics
        assert (warm.successful_files, warm.failed_files) == (files - 1, 1)
        # Herencia entre archivos resuelta (Child -> Base en otro módulo)
        child = warm.files[str(_pkg(project) / "child.py")]
        assert child.entities[0].metrics.metrics["inheritance_depth"]["ancestors"] == 1.0

    def test_warm_run_does_not_parse_or_compute_metrics(self, project, cache_dir):
        _analyze(project, cache_dir)
        with (
            patch.object(_file_analysis, "build_module_entity") as build,
            patch.object(_file_analysis, "apply_module_metrics") as apply_metrics,
            patch.object(_file_analysis, "rebuild_module_entity") as rebuild,
        ):
            _analyze(project, cache_dir)
        build.assert_not_called()
        apply_metrics.assert_not_called()
        rebuild.assert_not_called()

    def test_edit_invalidates_only_dependents(self, project, cache_dir):
        _analyze(project, cache_dir)
        app = project / "app.py"
        app.write_text(app.read_text() + "\n\ndef extra(flag):\n    return 1 if flag else 2\n")

        uncached, _ = _analyze(project)
        warm, cache = _analyze(project, cache_dir)

        assert (cache.hits, cache.misses) == (len(_PROJECT_FILES) - 1, 1)
        _assert_identical(warm, uncached)
        assert "extra" in [e.name for e in warm.files[str(app)].entities]

    def test_dependency_edit_updates_cross_file_metrics(self, project, cache_dir):
        """Cambiar una base en otro archivo cambia la profundidad de herencia de Child."""
        _analyze(project, cache_dir)
        (_pkg(project) / "base.py").write_text(
            "class Root:\n    pass\n\n\nclass Base(Root):\n    def run(self, value):\n"
            "        return value\n"
        )

        uncached, _ = _analyze(project)
        warm, cache = _analyze(project, cache_dir)

        # base, child (importa base) y app (importa pkg.child) se vuelven a analizar
        assert (cache.hits, cache.misses) == (len(_PROJECT_FILES) - 3, 3)
        _assert_identical(warm, uncached)
        child = warm.files[str(_pkg(project) / "child.py")]
        assert child.entities[0].metrics.metrics["inheritance_depth"]["ancestors"] == 2.0

    def test_partial_hit_rebuilds_modules_for_project_metrics(self, project, cache_dir):
        _analyze(project, cache_dir)
        (project / "app.py").write_text("def main():\n    return 0\n")
        with patch.object(
            _file_analysis, "rebuild_module_entity", wraps=_file_analysis.rebuild_module_entity
        ) as rebuild:
            warm, _ = _analyze(project, cache_dir)
        uncached, _ = _analyze(project)

        # Los 5 archivos correctos en caché se reconstruyen (sin métricas) para el proyecto
        assert rebuild.call_count == len(_PROJECT_FILES) - 2
        _assert_identical(warm, uncached)

    def test_version_change_invalidates_everything(self, project, cache_dir, monkeypatch):
        _analyze(project, cache_dir)
        monkeypatch.setattr(pypex, "__version__", "999.0.0")
        warm, cache = _analyze(project, cache_dir)
        assert (cache.hits, cache.misses) == (0, len(_PROJECT_FILES))
        _assert_identical(warm, _analyze(project)[0])

    def test_metric_list_change_invalidates_everything(self, project, cache_dir):
        metrics = get_registry().get_all_metrics_instances()
        _analyze(project, cache_dir)

        subset, cache = _analyze(project, cache_dir, specific_metrics=metrics[:3])
        assert (cache.hits, cache.misses) == (0, len(_PROJECT_FILES))
        _assert_identical(subset, _analyze(project, specific_metrics=metrics[:3])[0])

        again, cache = _analyze(project, cache_dir, specific_metrics=metrics[:3])
        assert (cache.hits, cache.misses) == (len(_PROJECT_FILES), 0)
        _assert_identical(again, subset)

    def test_corrupt_entries_are_reanalyzed(self, project, cache_dir):
        _analyze(project, cache_dir)
        for entry in _entry_files(cache_dir) + _entry_files(cache_dir, "projects"):
            entry.write_text("{corrupt")

        warm, cache = _analyze(project, cache_dir)
        assert (cache.hits, cache.misses) == (0, len(_PROJECT_FILES))
        _assert_identical(warm, _analyze(project)[0])
        # Las entradas se reescriben correctamente
        assert _analyze(project, cache_dir)[1].hits == len(_PROJECT_FILES)

    def test_cache_failure_falls_back_to_uncached(self, project, cache_dir):
        with (
            patch.object(AnalysisCache, "open_project", side_effect=OSError("boom")),
            patch.object(analyzer_module.logger, "warning") as warning,
        ):
            result, _ = _analyze(project, cache_dir)
        assert "sin caché" in warning.call_args[0][0]
        _assert_identical(result, _analyze(project)[0])

    def test_session_is_cleared_after_analysis(self, project, cache_dir):
        analyzer = Analyzer(ASTParser(), FileProcessor(), cache_dir=cache_dir)
        analyzer.analyze_project(project, _CONFIG)
        assert analyzer._cache_session is None

    def test_project_without_successful_files(self, tmp_path, cache_dir):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "broken.py").write_text("def broken(:\n")
        cold, _ = _analyze(tmp_path / "src", cache_dir)
        warm, cache = _analyze(tmp_path / "src", cache_dir)
        assert cache.hits == 1
        assert warm.project_metrics is None
        _assert_identical(warm, cold)

    def test_analyze_file_does_not_use_cache(self, project, cache_dir):
        analyzer = Analyzer(ASTParser(), FileProcessor(), cache_dir=cache_dir)
        analyzer.analyze_file(project / "app.py")
        assert not cache_dir.exists()


class TestParallelWithCache:
    def test_parallel_cold_and_warm_match_sequential(self, project, cache_dir):
        uncached, _ = _analyze(project)
        cold, _ = _analyze(project, cache_dir, max_workers=2)
        with patch.object(analyzer_module, "ProcessPoolExecutor") as pool:
            warm, cache = _analyze(project, cache_dir, max_workers=2)

        pool.assert_not_called()  # todo en caché: no se arrancan procesos
        assert cache.hits == len(_PROJECT_FILES)
        _assert_identical(cold, uncached)
        _assert_identical(warm, uncached)

    def test_parallel_only_submits_misses(self, project, cache_dir):
        _analyze(project, cache_dir)
        for name in ("app.py", "ns/tools.py"):
            path = project / name
            path.write_text(path.read_text() + "\n\nVALUE = 1\n")
        submitted = []
        original_submit = analyzer_module._submit_files

        def spy(executor, files, config):
            submitted.extend(files)
            return original_submit(executor, files, config)

        with patch.object(analyzer_module, "_submit_files", spy):
            warm, cache = _analyze(project, cache_dir, max_workers=2)

        assert sorted(p.name for p in submitted) == ["app.py", "tools.py"]
        assert (cache.hits, cache.misses) == (len(_PROJECT_FILES) - 2, 2)
        _assert_identical(warm, _analyze(project)[0])
