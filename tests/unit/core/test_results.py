"""Tests unitarios para las estructuras de resultados de PyPex."""

from pathlib import Path

import pytest

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)

WARNING = ErrorSeverity.WARNING
ERROR = ErrorSeverity.ERROR
CRITICAL = ErrorSeverity.CRITICAL


def _err(message: str, severity: ErrorSeverity, path: str | None = None, line: int | None = None):
    return AnalysisError(message, severity, "test", path, line)


def _metrics(name: str, errors=None, **values) -> MetricsResult:
    return MetricsResult(name, "function", dict(values), errors=list(errors or []))


def _entity(name: str, children=(), errors=None, **values) -> EntityAnalysisResult:
    return EntityAnalysisResult(
        name=name,
        entity_type="function",
        metrics=_metrics(name, errors, **values),
        children=list(children),
    )


def _project(*files: FileAnalysisResult, global_errors=()) -> ProjectAnalysisResult:
    return ProjectAnalysisResult(
        project_name="demo",
        root_path=Path("demo"),
        analysis_timestamp="2026-01-01T00:00:00",
        files={str(f.file_path): f for f in files},
        global_errors=list(global_errors),
    )


def _file(name="a.py", **kwargs) -> FileAnalysisResult:
    return FileAnalysisResult(
        file_path=Path(name), module_name=Path(name).stem, file_size=1, line_count=1, **kwargs
    )


class TestErrorSeverity:
    def test_values_are_preserved(self):
        assert [s.value for s in ErrorSeverity] == ["warning", "error", "critical"]

    def test_rank(self):
        assert [WARNING.rank, ERROR.rank, CRITICAL.rank] == [0, 1, 2]

    def test_ordering(self):
        assert WARNING < ERROR < CRITICAL
        assert CRITICAL > ERROR > WARNING
        assert WARNING <= WARNING
        assert CRITICAL >= CRITICAL
        assert not CRITICAL < WARNING
        assert not ERROR <= WARNING

    def test_sorting(self):
        assert sorted([CRITICAL, WARNING, ERROR]) == [WARNING, ERROR, CRITICAL]

    def test_comparison_with_other_types_returns_not_implemented(self):
        assert WARNING.__lt__("error") is NotImplemented
        assert WARNING.__lt__(1) is NotImplemented
        with pytest.raises(TypeError):
            _ = WARNING < "error"


class TestMetricsResultHasErrors:
    def test_no_errors(self):
        assert not _metrics("f").has_errors()

    @pytest.mark.parametrize(
        ("severity", "min_severity", "expected"),
        [
            (WARNING, WARNING, True),
            (WARNING, ERROR, False),
            (WARNING, CRITICAL, False),
            (ERROR, WARNING, True),
            (ERROR, ERROR, True),
            (ERROR, CRITICAL, False),
            (CRITICAL, WARNING, True),
            (CRITICAL, ERROR, True),
            (CRITICAL, CRITICAL, True),
        ],
    )
    def test_min_severity(self, severity, min_severity, expected):
        metrics = _metrics("f", errors=[_err("x", severity)])
        assert metrics.has_errors(min_severity) is expected

    def test_default_min_severity_is_warning(self):
        assert _metrics("f", errors=[_err("x", WARNING)]).has_errors()

    def test_any_error_above_threshold_is_enough(self):
        metrics = _metrics("f", errors=[_err("a", WARNING), _err("b", CRITICAL)])
        assert metrics.has_errors(ERROR)


class TestGetAllErrors:
    @pytest.fixture
    def project(self):
        child = _entity("method", errors=[_err("child-warning", WARNING, "a.py", 7)])
        entity = _entity(
            "func",
            children=[child],
            errors=[_err("entity-critical", CRITICAL, "a.py", 3)],
        )
        child.metrics.errors.append(_err("child-error", ERROR, "a.py", 8))
        file_result = _file(
            "a.py",
            module_metrics=_metrics("a", errors=[_err("module-error", ERROR, "a.py", 1)]),
            entities=[entity],
            errors=[_err("file-critical", CRITICAL, "a.py", 5)],
            warnings=[_err("file-warning", WARNING, "a.py", 2)],
        )
        return _project(
            file_result,
            global_errors=[
                _err("global-warning", WARNING),
                _err("global-error", ERROR),
                _err("global-critical", CRITICAL),
            ],
        )

    def test_collects_every_source(self, project):
        messages = {e.message for e in project.get_all_errors()}
        assert messages == {
            "global-warning",
            "global-error",
            "global-critical",
            "file-critical",
            "file-warning",
            "module-error",
            "entity-critical",
            "child-warning",
            "child-error",
        }

    def test_sorted_critical_first_then_error_then_warning(self, project):
        errors = project.get_all_errors()
        assert [e.severity for e in errors] == [CRITICAL] * 3 + [ERROR] * 3 + [WARNING] * 3

    def test_sorted_by_path_and_line_within_severity(self, project):
        criticals = project.get_all_errors(CRITICAL)
        assert [e.message for e in criticals] == [
            "global-critical",
            "entity-critical",
            "file-critical",
        ]

    def test_min_severity_error(self, project):
        errors = project.get_all_errors(ERROR)
        assert {e.severity for e in errors} == {ERROR, CRITICAL}
        assert len(errors) == 6

    def test_min_severity_critical(self, project):
        errors = project.get_all_errors(CRITICAL)
        assert {e.message for e in errors} == {
            "global-critical",
            "file-critical",
            "entity-critical",
        }

    def test_each_source_is_filtered_by_severity(self, project):
        file_result = next(iter(project.files.values()))
        entity = file_result.entities[0]
        for source in (
            project.global_errors,
            file_result.errors,
            file_result.warnings,
            file_result.module_metrics.errors,
            entity.metrics.errors,
            entity.children[0].metrics.errors,
        ):
            source.clear()
            source.extend([_err("w", WARNING), _err("c", CRITICAL)])
        assert {e.message for e in project.get_all_errors(ERROR)} == {"c"}
        assert len(project.get_all_errors(ERROR)) == 6
        assert len(project.get_all_errors(WARNING)) == 12

    def test_empty_project(self):
        assert _project().get_all_errors() == []

    def test_collects_errors_of_nested_descendants(self):
        grandchild = _entity("inner", errors=[_err("deep-error", ERROR, "a.py", 9)])
        method = _entity("method", children=[grandchild])
        cls = _entity("Outer", children=[method])
        project = _project(_file("a.py", entities=[cls]))

        assert [e.message for e in project.get_all_errors()] == ["deep-error"]

    def test_skips_failed_files_hot_spots_but_not_their_errors(self):
        failed = _file("b.py", errors=[_err("syntax", ERROR, "b.py", 1)])
        project = _project(failed)

        assert [e.message for e in project.get_all_errors()] == ["syntax"]
        assert project.get_hot_spots("cyclomatic_complexity", 0) == []


class TestGetHotSpots:
    @pytest.fixture
    def project(self):
        entities = [
            _entity("zero", cyclomatic_complexity=0),
            _entity("two", cyclomatic_complexity=2),
            _entity("none"),
            _entity(
                "parent",
                cyclomatic_complexity=1,
                children=[_entity("child_zero", cyclomatic_complexity=0)],
            ),
        ]
        return _project(_file(entities=entities))

    def test_zero_values_are_included_when_threshold_is_zero(self, project):
        names = [e.name for e in project.get_hot_spots("cyclomatic_complexity", 0)]
        assert names[:2] == ["two", "parent"]
        assert set(names) == {"zero", "two", "parent", "child_zero"}

    def test_entities_without_metric_are_skipped(self, project):
        names = [e.name for e in project.get_hot_spots("cyclomatic_complexity", 0)]
        assert "none" not in names

    def test_positive_threshold(self, project):
        names = [e.name for e in project.get_hot_spots("cyclomatic_complexity", 2)]
        assert names == ["two"]

    def test_limit(self, project):
        assert len(project.get_hot_spots("cyclomatic_complexity", 0, limit=2)) == 2

    def test_nested_descendants_are_included(self):
        inner = _entity("inner", cyclomatic_complexity=9)
        method = _entity("method", cyclomatic_complexity=3, children=[inner])
        cls = _entity("Outer", children=[method])
        project = _project(_file(entities=[cls]))

        names = [e.name for e in project.get_hot_spots("cyclomatic_complexity", 3)]
        assert names == ["inner", "method"]


class TestEntityTraversal:
    def test_walk_is_preorder_at_any_depth(self):
        tree = _entity(
            "a",
            children=[_entity("b", children=[_entity("c")]), _entity("d")],
        )
        assert [e.name for e in tree.walk()] == ["a", "b", "c", "d"]

    def test_iter_entities_walks_every_top_level_entity(self):
        file_result = _file(
            entities=[_entity("f"), _entity("C", children=[_entity("m", children=[_entity("g")])])]
        )
        assert [e.name for e in file_result.iter_entities()] == ["f", "C", "m", "g"]


class TestFileAnalysisWasSuccessful:
    def test_no_errors_is_successful(self):
        assert _file().was_successful is True

    def test_warning_only_is_successful(self):
        """Astroid falló pero el fallback AST funcionó: sigue siendo exitoso."""
        assert _file(errors=[_err("astroid", WARNING)]).was_successful is True

    @pytest.mark.parametrize("severity", [ERROR, CRITICAL])
    def test_error_or_critical_is_failure(self, severity):
        assert _file(errors=[_err("boom", severity)]).was_successful is False

    def test_mixed_errors_fail_when_any_is_error(self):
        errors = [_err("w", WARNING), _err("e", ERROR)]
        assert _file(errors=errors).was_successful is False
