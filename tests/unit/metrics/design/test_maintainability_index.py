"""Tests del Índice de Mantenibilidad (MI) normalizado de Visual Studio / SEI."""

import math
import textwrap

import astroid
import pytest

import pypex.metrics as metrics_package
from pypex.metrics import MaintainabilityIndexMetric, get_registry
from pypex.metrics.design import MaintainabilityIndexMetric as DesignExport
from pypex.metrics.design.maintainability_index import (
    comment_weight,
    maintainability_index,
    maintainability_index_with_comments,
)
from pypex.metrics.registry import _DEFAULT_METRICS
from pypex.metrics.thresholds import ComplexityLevel, get_threshold_config
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Class, Function, Module, Project

_SOURCE = '''
def documented(x):
    """Devuelve el doble si supera uno."""
    # Comentario explicativo
    if x > 1:
        return x * 2
    return 0


def plain(x):
    if x > 1:
        return x * 2
    return 0


def branchy(a, b, c):
    total = 0
    for item in a:
        if item > b and item < c:
            total += item
        elif item == b:
            total -= 1
        else:
            total = total * 2
    while total > 100:
        total //= 2
    return total


class Shape:
    def area(self):
        return 1

    def perimeter(self, factor):
        if factor:
            return factor * 4
        return 4


class Empty:
    pass
'''


def _reference_mi(volume: float, complexity: float, sloc: float) -> float:
    raw = 171 - 5.2 * math.log(max(volume, 1)) - 0.23 * complexity - 16.2 * math.log(max(sloc, 1))
    return max(0.0, raw * 100 / 171)


@pytest.fixture
def module() -> Module:
    source = textwrap.dedent(_SOURCE)
    tree = astroid.parse(source, module_name="sample")
    return AstroidNodeVisitor(tree, "", source.splitlines()).analyze()


@pytest.fixture
def metric() -> MaintainabilityIndexMetric:
    return MaintainabilityIndexMetric()


def _function(module: Module, name: str) -> Function:
    return next(function for function in module.functions if function.name == name)


def _class(module: Module, name: str) -> Class:
    return next(cls for cls in module.classes if cls.name == name)


class TestFormula:
    def test_matches_reference_formula(self):
        assert maintainability_index(30.0, 2.0, 4.0) == pytest.approx(
            _reference_mi(30.0, 2.0, 4.0), abs=0.01
        )

    def test_known_value(self):
        # 171 - 5.2·ln(30) - 0.23·2 - 16.2·ln(4) = 130.396 → · 100 / 171
        assert maintainability_index(30.0, 2.0, 4.0) == 76.25

    def test_empty_code_is_fully_maintainable(self):
        # ln(max(0, 1)) = 0 y CC 0: 171 · 100 / 171
        assert maintainability_index(0.0, 0.0, 0.0) == 100.0

    def test_volume_and_sloc_below_one_are_clamped(self):
        assert maintainability_index(0.5, 1.0, 0.2) == maintainability_index(1.0, 1.0, 1.0)

    def test_huge_code_is_clamped_to_zero(self):
        assert maintainability_index(1e12, 500.0, 1e6) == 0.0

    @pytest.mark.parametrize(
        ("smaller", "larger"),
        [
            ((10.0, 1.0, 5.0), (1000.0, 1.0, 5.0)),
            ((10.0, 1.0, 5.0), (10.0, 30.0, 5.0)),
            ((10.0, 1.0, 5.0), (10.0, 1.0, 500.0)),
        ],
    )
    def test_decreases_with_each_input(self, smaller, larger):
        assert maintainability_index(*larger) < maintainability_index(*smaller)

    def test_result_is_rounded_to_two_decimals(self):
        value = maintainability_index(123.4, 7.0, 33.0)
        assert value == round(value, 2)


class TestCommentWeight:
    def test_no_comments_adds_nothing(self):
        assert comment_weight(0.0) == 0.0

    def test_full_comments_is_about_fifty(self):
        # sin(√2.4) ≈ 0.9997
        assert comment_weight(1.0) == pytest.approx(50 * math.sin(math.sqrt(2.4)))
        assert 49.9 < comment_weight(1.0) <= 50.0

    @pytest.mark.parametrize(("ratio", "clamped"), [(-0.5, 0.0), (3.0, 1.0)])
    def test_ratio_is_clamped(self, ratio, clamped):
        assert comment_weight(ratio) == comment_weight(clamped)

    def test_is_monotonic_in_valid_range(self):
        weights = [comment_weight(ratio / 10) for ratio in range(11)]
        assert weights == sorted(weights)

    def test_variant_without_comments_equals_plain_mi(self):
        assert maintainability_index_with_comments(30.0, 2.0, 4.0, 0.0) == (
            maintainability_index(30.0, 2.0, 4.0)
        )

    def test_variant_is_capped_at_one_hundred(self):
        assert maintainability_index_with_comments(1.0, 0.0, 1.0, 1.0) == 100.0


class TestFunction:
    def test_components(self, metric, module):
        result = metric.calculate(_function(module, "plain"))
        assert set(result) == {
            "maintainability_index",
            "mi_with_comments",
            "maintainability_risk",
            "halstead_volume",
            "cyclomatic_complexity",
            "sloc",
        }

    def test_uses_halstead_cyclomatic_and_loc(self, metric, module):
        function = _function(module, "plain")
        result = metric.calculate_function(function)
        assert result["cyclomatic_complexity"] == 2.0
        assert result["sloc"] == float(function.source_lines_of_code)
        assert result["halstead_volume"] > 0
        assert result["maintainability_index"] == pytest.approx(
            _reference_mi(result["halstead_volume"], 2.0, result["sloc"]), abs=0.01
        )

    def test_risk_is_complement_of_mi(self, metric, module):
        result = metric.calculate_function(_function(module, "branchy"))
        assert result["maintainability_risk"] == round(100.0 - result["maintainability_index"], 2)

    def test_comments_raise_only_the_comment_variant(self, metric, module):
        documented = metric.calculate_function(_function(module, "documented"))
        plain = metric.calculate_function(_function(module, "plain"))
        assert documented["maintainability_index"] == plain["maintainability_index"]
        assert documented["mi_with_comments"] > documented["maintainability_index"]
        assert plain["mi_with_comments"] == plain["maintainability_index"]

    def test_more_complex_function_scores_lower(self, metric, module):
        simple = metric.calculate_function(_function(module, "plain"))
        complex_ = metric.calculate_function(_function(module, "branchy"))
        assert complex_["maintainability_index"] < simple["maintainability_index"]

    def test_function_without_ast_node(self, metric):
        result = metric.calculate_function(Function(name="ghost"))
        # V = 0, CC = 1 (camino base), SLOC = 0
        assert result["maintainability_index"] == maintainability_index(0.0, 1.0, 0.0)
        assert result["halstead_volume"] == 0.0
        assert result["mi_with_comments"] == result["maintainability_index"]

    def test_aggregated_value_is_the_risk(self, metric, module):
        function = _function(module, "branchy")
        expected = metric.calculate_function(function)["maintainability_risk"]
        assert metric.get_aggregated_value(function) == expected


class TestClassModuleProject:
    def test_class_averages_its_methods(self, metric, module):
        shape = _class(module, "Shape")
        per_method = [metric.calculate_function(m)["maintainability_index"] for m in shape.methods]
        result = metric.calculate(shape)
        assert result["method_count"] == 2.0
        assert result["maintainability_index"] == round(sum(per_method) / 2, 2)
        assert result["min_maintainability_index"] == min(per_method)
        assert result["maintainability_risk"] == round(100.0 - result["maintainability_index"], 2)
        assert result["low_mi_entities"] == 0.0

    def test_class_without_methods(self, metric, module):
        result = metric.calculate(_class(module, "Empty"))
        assert result["maintainability_index"] == 100.0
        assert result["min_maintainability_index"] == 100.0
        assert result["maintainability_risk"] == 0.0
        assert result["method_count"] == 0.0

    def test_module_includes_functions_and_methods(self, metric, module):
        result = metric.calculate(module)
        assert result["entity_count"] == 5.0
        worst = metric.calculate_function(_function(module, "branchy"))["maintainability_index"]
        assert result["min_maintainability_index"] == worst
        assert worst <= result["maintainability_index"] <= 100.0

    def test_empty_module(self, metric):
        result = metric.calculate_module(Module(name="empty"))
        assert result["maintainability_index"] == 100.0
        assert result["entity_count"] == 0.0

    def test_project_aggregates_all_modules(self, metric, module):
        project = Project(name="p", modules=[module, Module(name="empty")])
        result = metric.calculate_project(project)
        assert result["module_count"] == 2.0
        assert result["total_entities"] == 5.0
        assert result["maintainability_index"] == metric.calculate(module)["maintainability_index"]

    def test_empty_project(self, metric):
        result = metric.calculate_project(Project(name="p"))
        assert result["maintainability_index"] == 100.0
        assert result["total_entities"] == 0.0
        assert result["module_count"] == 0.0

    def test_low_mi_entities_counts_risky_functions(self, metric, module, monkeypatch):
        # Con un umbral de riesgo medium de 0, toda función cuenta como de riesgo
        monkeypatch.setattr(
            metric, "get_thresholds", lambda: {"low": 0.0, "medium": 0.0, "high": 0.0}
        )
        assert metric.calculate_module(module)["low_mi_entities"] == 5.0


class TestThresholdsAndInterpretation:
    def test_not_registered_by_default(self):
        assert "maintainability_index" not in get_registry().get_available_metrics()
        assert all(cls != "MaintainabilityIndexMetric" for _, cls in _DEFAULT_METRICS)

    def test_exported_from_packages(self):
        assert DesignExport is MaintainabilityIndexMetric
        assert "MaintainabilityIndexMetric" in metrics_package.__all__

    def test_unregistered_uses_its_defaults(self, metric):
        assert metric.get_thresholds() == {"low": 50.0, "medium": 62.0, "high": 80.0}

    def test_unregistered_applies_profile_multiplier(self, metric):
        get_threshold_config().set_active_profile("strict")
        multiplier = get_threshold_config().get_profile_multiplier()
        assert metric.get_thresholds()["medium"] == pytest.approx(62.0 * multiplier)

    def test_registered_uses_threshold_config(self, metric):
        get_registry().register_metric(metric)
        get_threshold_config().set_thresholds(
            "maintainability_index", {"low": 10.0, "medium": 20.0, "high": 30.0}
        )
        assert metric.get_thresholds() == {"low": 10.0, "medium": 20.0, "high": 30.0}

    @pytest.mark.parametrize(
        ("risk", "level"),
        [
            (10.0, ComplexityLevel.LOW),
            (55.0, ComplexityLevel.MEDIUM),
            (70.0, ComplexityLevel.HIGH),
            (90.0, ComplexityLevel.VERY_HIGH),
        ],
    )
    def test_interprets_risk(self, metric, risk, level):
        assert metric.interpret(risk) == level.value
        assert metric.interpret(risk, "maintainability_risk") == level.value

    @pytest.mark.parametrize(
        "component", ["maintainability_index", "mi_with_comments", "min_maintainability_index"]
    )
    def test_interprets_mi_components_as_higher_is_better(self, metric, component):
        assert metric.interpret(95.0, component) == ComplexityLevel.LOW.value
        assert metric.interpret(5.0, component) == ComplexityLevel.VERY_HIGH.value

    def test_aggregate_result(self):
        aggregate = MaintainabilityIndexMetric.aggregate_result
        assert aggregate({"maintainability_index": 70.0, "maintainability_risk": 30.0}) == 30.0
        assert aggregate(12.0) == 12.0
        assert aggregate(None) is None

    def test_default_thresholds_are_ordered(self, metric):
        thresholds = metric.get_default_thresholds()
        assert thresholds["low"] <= thresholds["medium"] <= thresholds["high"]
