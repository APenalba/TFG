"""Regresiones de líneas de código: escala de interpretación y SLOC propio de las clases."""

import pytest

from pypex.metrics.size.lines_of_code import LinesOfCodeMetric, _interpretation_scale
from pypex.parser.code_entities import Class, Function


class TestInterpretationScale:
    def setup_method(self):
        self.metric = LinesOfCodeMetric()

    @pytest.mark.parametrize(
        "component", ["documentation_ratio", "comment_ratio", "import_density"]
    )
    @pytest.mark.parametrize("entity_type", ["module", "class", "project", None])
    def test_ratios_are_unscaled(self, component, entity_type):
        assert _interpretation_scale(component, entity_type) == "unscaled"
        assert self.metric.interpret(0.95, component, entity_type) == "Baja"

    @pytest.mark.parametrize("component", [None, "total_sloc", "total_loc", "total_blank_lines"])
    def test_project_totals_are_not_module_sized(self, component):
        assert _interpretation_scale(component, "project") == "unscaled"
        assert self.metric.interpret(50_000.0, component, "project") == "Baja"

    @pytest.mark.parametrize(
        ("component", "value", "expected"),
        [
            ("avg_module_sloc", 1600.0, "Alta"),
            ("max_module_sloc", 3000.0, "Muy Alta"),
            ("avg_entity_sloc", 80.0, "Alta"),
        ],
    )
    def test_project_per_module_and_per_entity_components(self, component, value, expected):
        assert self.metric.interpret(value, component, "project") == expected

    @pytest.mark.parametrize(
        ("component", "entity_type", "scale"),
        [
            (None, "module", "module"),
            ("total_sloc", "module", "module"),
            ("total_code_sloc", "module", "module"),
            (None, "class", "class"),
            ("avg_method_sloc", "class", "function"),
            (None, "function", "function"),
            (None, None, None),
        ],
    )
    def test_other_scales_unchanged(self, component, entity_type, scale):
        assert _interpretation_scale(component, entity_type) == scale


class TestClassOwnSloc:
    def test_inner_classes_are_subtracted(self):
        inner = Class(name="Inner", source_lines_of_code=6)
        cls = Class(
            name="Outer",
            source_lines_of_code=20,
            methods=[Function(name="a", source_lines_of_code=5)],
            inner_classes=[inner],
        )
        result = LinesOfCodeMetric().calculate_class(cls)
        assert result["methods_sloc"] == 5.0
        assert result["class_sloc"] == 9.0  # 20 - 5 (métodos) - 6 (clase interna)

    def test_own_sloc_is_never_negative(self):
        cls = Class(
            name="Outer",
            source_lines_of_code=3,
            inner_classes=[Class(name="Inner", source_lines_of_code=10)],
        )
        assert LinesOfCodeMetric().calculate_class(cls)["class_sloc"] == 0.0
