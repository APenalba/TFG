"""Regresiones del score de calidad y de la resolución de umbrales por tipo de entidad."""

from unittest.mock import Mock, patch

import pytest

from pypex.core._metric_values import iter_file_entities, iter_successful_entities
from pypex.core._quality_reports import (
    _describe_problem,
    basic_quality_report,
    count_entities,
    count_fatal_problems,
    detailed_quality_report,
    entity_score,
)
from pypex.core._thresholds import entity_threshold_resolver
from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config


@pytest.fixture(autouse=True)
def _normal_profile():
    get_threshold_config().set_active_profile("normal")
    yield
    get_threshold_config().set_active_profile("normal")


def _entity(name, metrics, entity_type="function"):
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(entity_name=name, entity_type=entity_type, metrics=metrics),
        source_info={"line_start": 1, "line_end": 2},
    )


def _error(severity, component="parser"):
    return AnalysisError(message="boom", severity=severity, component=component)


def _file(path, entities=(), errors=()):
    return FileAnalysisResult(
        file_path=path,
        module_name=path,
        file_size=1,
        line_count=1,
        entities=list(entities),
        errors=list(errors),
    )


def _project(*files, global_errors=()):
    return ProjectAnalysisResult(
        project_name="pkg",
        root_path="/proj",
        analysis_timestamp="2026-01-01T00:00:00",
        files={f.file_path: f for f in files},
        global_errors=list(global_errors),
    )


class TestEntityScoreWithoutEntities:
    def test_empty_project_without_errors_is_perfect(self):
        assert entity_score(_project(), 0) == 100.0

    def test_critical_errors_penalize_project_without_entities(self):
        project = _project(_file("a.py", errors=[_error(ErrorSeverity.CRITICAL)]))

        assert entity_score(project, 0) == 90.0

    def test_global_critical_errors_penalize_project_without_entities(self):
        project = _project(global_errors=[_error(ErrorSeverity.CRITICAL)] * 2)

        assert entity_score(project, 0) == 80.0

    def test_all_files_with_syntax_errors_do_not_score_100(self):
        # Los errores de sintaxis se registran con severidad ERROR (archivo fallido)
        project = _project(
            _file("a.py", errors=[_error(ErrorSeverity.ERROR, "ast_parser")]),
            _file("b.py", errors=[_error(ErrorSeverity.ERROR, "ast_parser")]),
        )

        assert entity_score(project, 0) == 80.0
        assert basic_quality_report(project, "normal")["overall_quality_score"] == 80.0
        assert detailed_quality_report(project, "normal")["overall_score"] == 80.0

    def test_penalty_is_capped_at_50(self):
        files = [_file(f"f{i}.py", errors=[_error(ErrorSeverity.CRITICAL)]) for i in range(8)]

        assert entity_score(_project(*files), 0) == 50.0


def _nested_file():
    """Archivo con anidamiento de 3 niveles: clase > clase interna > método > función."""
    inner_function = _entity("helper", {"cyclomatic_complexity": 50.0})
    method = _entity("Inner.run", {"cyclomatic_complexity": 1.0}, "method")
    method.children.append(inner_function)
    inner_class = _entity("Inner", {}, "class")
    inner_class.children.append(method)
    outer = _entity("Outer", {}, "class")
    outer.children.append(inner_class)
    top_function = _entity("main", {"cyclomatic_complexity": 1.0})
    return _file("pkg/nested.py", [outer, top_function])


class TestNestedEntityTraversal:
    """Las entidades anidadas a 2+ niveles se cuentan y evalúan como las de primer nivel."""

    def test_iter_file_entities_walks_any_depth_in_preorder(self):
        names = [entity.name for entity in iter_file_entities(_nested_file())]

        assert names == ["Outer", "Inner", "Inner.run", "helper", "main"]

    def test_iter_successful_entities_includes_deep_descendants(self):
        project = _project(_nested_file())

        names = [entity.name for _path, entity in iter_successful_entities(project)]

        assert "helper" in names and "Inner.run" in names

    def test_count_entities_counts_all_levels(self):
        failed = _file("pkg/broken.py", [_entity("x", {})], [_error(ErrorSeverity.ERROR)])

        assert count_entities(_project(_nested_file(), failed)) == 5

    def test_deeply_nested_problem_is_reported_and_scored(self):
        report = basic_quality_report(_project(_nested_file()), "normal")

        assert report["total_entities"] == 5
        assert report["problematic_entities"]["cyclomatic_complexity"] == 1
        assert report["overall_quality_score"] == pytest.approx(80.0)


class TestCountFatalProblems:
    def test_failed_file_with_critical_error_is_counted_once(self):
        project = _project(
            _file(
                "a.py",
                errors=[_error(ErrorSeverity.CRITICAL), _error(ErrorSeverity.ERROR)],
            )
        )

        assert count_fatal_problems(project) == 1

    def test_failed_file_without_critical_error_counts(self):
        project = _project(_file("a.py", errors=[_error(ErrorSeverity.ERROR)]))

        assert count_fatal_problems(project) == 1

    def test_successful_files_and_warnings_do_not_count(self):
        project = _project(
            _file("a.py", [_entity("f", {"cyclomatic_complexity": 1})]),
            _file("b.py", errors=[_error(ErrorSeverity.WARNING)]),
        )

        assert count_fatal_problems(project) == 0

    def test_failed_file_penalizes_score_with_entities(self):
        project = _project(
            _file("ok.py", [_entity("f", {"cyclomatic_complexity": 1})]),
            _file("broken.py", errors=[_error(ErrorSeverity.ERROR)]),
        )

        assert entity_score(project, 0) == 90.0


class TestDescribeProblemEntityType:
    def test_passes_entity_type_to_interpret(self):
        metric = Mock()
        metric.interpret.return_value = "Alta"
        entity = _entity("Big", {"lines_of_code": 600.0}, "class")

        described = _describe_problem(
            metric, {"entity": entity, "metric_value": 600.0, "file_path": "a.py"}
        )

        metric.interpret.assert_called_once_with(600.0, entity_type="class")
        assert described["interpretation"] == "Alta"
        assert described["type"] == "class"

    def test_class_lines_of_code_use_class_scale(self):
        metric = get_registry().get_metric("lines_of_code")
        cls = _entity("Big", {"lines_of_code": 600.0}, "class")
        func = _entity("long", {"lines_of_code": 600.0}, "function")

        def describe(entity):
            info = {"entity": entity, "metric_value": 600.0, "file_path": "a.py"}
            return _describe_problem(metric, info)["interpretation"]

        # 600 está entre medium (500) y high (1000) de clase; supera el high de función
        assert describe(cls) == "Alta"
        assert describe(func) == "Muy Alta"

    def test_interpret_failure_gives_na(self):
        metric = Mock()
        metric.interpret.side_effect = RuntimeError("x")
        entity = _entity("f", {"cyclomatic_complexity": 30})

        described = _describe_problem(
            metric, {"entity": entity, "metric_value": 30, "file_path": "a.py"}
        )

        assert described["interpretation"] == "N/A"


class TestEntityThresholdResolverExplicitProfile:
    @staticmethod
    def _thresholds(profile, level="high"):
        resolver = entity_threshold_resolver("lines_of_code", level, profile)
        cls = _entity("C", {"lines_of_code": 1.0}, "class")
        method = _entity("m", {"lines_of_code": 1.0}, "method")
        module = _entity("mod", {"lines_of_code": 1.0}, "module")
        return resolver(cls), resolver(method), resolver(module)

    def test_explicit_profile_keeps_class_thresholds(self):
        class_high, method_high, module_high = self._thresholds("normal")

        assert class_high == 1000.0
        assert module_high == 3000.0
        assert method_high < class_high

    def test_explicit_profile_matches_active_profile_resolution(self):
        explicit = self._thresholds("strict")
        get_threshold_config().set_active_profile("strict")
        active = self._thresholds(None)

        assert explicit == active
        assert explicit[0] == pytest.approx(700.0)

    def test_explicit_profile_does_not_change_active_profile(self):
        get_threshold_config().set_active_profile("permissive")

        class_high, _, _ = self._thresholds("strict")

        assert class_high == pytest.approx(700.0)
        assert get_threshold_config().active_profile == "permissive"

    def test_active_profile_restored_when_metric_raises(self):
        metric = get_registry().get_metric("lines_of_code")
        with patch.object(metric, "get_thresholds_for_entity", side_effect=RuntimeError("x")):
            resolver = entity_threshold_resolver("lines_of_code", "high", "strict")
            value = resolver(_entity("C", {"lines_of_code": 1.0}, "class"))

        # Sin umbral propio se usa el de función del perfil pedido
        function_high = get_threshold_config().get_thresholds("lines_of_code", "strict")["high"]
        assert value == pytest.approx(function_high)
        assert get_threshold_config().active_profile == "normal"

    def test_invalid_profile_resolves_like_normal(self):
        get_threshold_config().set_active_profile("strict")

        class_high, _, _ = self._thresholds("unknown")

        assert class_high == 1000.0
        assert get_threshold_config().active_profile == "strict"

    def test_very_high_level_uses_high_threshold(self):
        assert self._thresholds("normal", "very_high")[0] == 1000.0
