from unittest.mock import patch

import pytest

from pypex.metrics.complexity.cognitive import CognitiveComplexity
from pypex.metrics.complexity.comprehension_complexity import ComprehensionComplexityMetric
from pypex.metrics.complexity.cyclomatic import CyclomaticComplexity
from pypex.metrics.complexity.essential_complexity import EssentialComplexityMetric
from pypex.metrics.complexity.exception_handling_complexity import ExceptionHandlingComplexityMetric
from pypex.metrics.complexity.generator_complexity import GeneratorComplexityMetric
from pypex.metrics.complexity.logical_complexity import LogicalComplexityMetric
from pypex.metrics.complexity.nested_comprehension_depth import NestedComprehensionDepthMetric
from pypex.metrics.design.design_complexity import DesignComplexityMetric
from pypex.parser.code_entities import Class


@pytest.mark.parametrize(
    ("metric", "summary", "expected"),
    [
        (CyclomaticComplexity(), {"average": 3.0, "max": 5.0, "method_count": 4.0}, 5.0),
        (CognitiveComplexity(), {"average": 3.0, "max": 5.0, "method_count": 4.0}, 5.0),
        (EssentialComplexityMetric(), {"average": 3.0, "max": 5.0, "method_count": 4.0}, 5.0),
        (LogicalComplexityMetric(), {"average": 3.0, "max": 5.0, "method_count": 4.0}, 5.0),
        (ComprehensionComplexityMetric(), {"average": 3.0, "max": 5.0, "method_count": 4.0}, 5.0),
        (
            ExceptionHandlingComplexityMetric(),
            {"average": 3.0, "max": 5.0, "method_count": 4.0},
            5.0,
        ),
        (GeneratorComplexityMetric(), {"average": 3.0, "max": 5.0, "method_count": 4.0}, 5.0),
        (
            NestedComprehensionDepthMetric(),
            {"average_depth": 3.0, "max_depth": 5.0, "method_count": 4.0},
            5.0,
        ),
        (DesignComplexityMetric(), {"average": 3.0, "max": 5.0, "method_count": 4.0}, 5.0),
    ],
)
def test_class_aggregation_uses_max_summary(metric, summary, expected):
    with patch.object(metric, "calculate", return_value=summary):
        assert metric.get_aggregated_value(Class(name="Example")) == expected
