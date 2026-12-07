"""Tests para ThresholdConfig."""

import math
from typing import Any

import pytest

from pypex.metrics.thresholds import ComplexityLevel, ThresholdConfig, level_for_value


class FakeConfigService:
    """ConfigService mínimo respaldado por un diccionario plano."""

    def __init__(self, values: dict[str, Any] | None = None):
        self.values = dict(values or {})

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value


class FakeMetric:
    def get_default_thresholds(self) -> dict[str, float]:
        return {"low": 3.0, "medium": 5.0, "high": 7.0}


class FakeRegistry:
    def __init__(self):
        self.metric = FakeMetric()

    def get_metric(self, name: str) -> FakeMetric:
        return self.metric


def make_config(values: dict[str, Any] | None = None) -> tuple[ThresholdConfig, FakeConfigService]:
    config = ThresholdConfig()
    service = FakeConfigService(values)
    config._config_service = service  # type: ignore[assignment]
    config._metric_registry = FakeRegistry()  # type: ignore[assignment]
    return config, service


class TestValidateThresholds:
    def test_valid_returns_float_copy(self):
        config, _ = make_config()
        original = {"low": 1, "medium": 2, "high": 3}

        result = config._validate_thresholds(original)

        assert result == {"low": 1.0, "medium": 2.0, "high": 3.0}
        assert all(isinstance(v, float) for v in result.values())
        assert result is not original

    def test_extra_keys_are_dropped(self):
        config, _ = make_config()

        result = config._validate_thresholds({"low": 1, "medium": 2, "high": 3, "x": 9})

        assert set(result) == {"low", "medium", "high"}

    def test_equal_values_are_allowed(self):
        config, _ = make_config()

        assert config._validate_thresholds({"low": 2, "medium": 2, "high": 2})["high"] == 2.0

    @pytest.mark.parametrize(
        "bad",
        [
            None,
            [1, 2, 3],
            "low",
            {},
            {"low": 1, "medium": 2},
            {"low": 1, "high": 3},
            {"low": "1", "medium": 2, "high": 3},
            {"low": None, "medium": 2, "high": 3},
            {"low": True, "medium": 2, "high": 3},
            {"low": 1, "medium": False, "high": 3},
            {"low": math.nan, "medium": 2, "high": 3},
            {"low": 1, "medium": math.inf, "high": 3},
            {"low": 1, "medium": 2, "high": -math.inf},
            {"low": 5, "medium": 2, "high": 3},
            {"low": 1, "medium": 5, "high": 3},
        ],
    )
    def test_invalid_raises(self, bad):
        config, _ = make_config()

        with pytest.raises(ValueError):
            config._validate_thresholds(bad)


class TestGetThresholds:
    def test_defaults_without_custom_config(self):
        config, _ = make_config()

        assert config.get_thresholds("m") == {"low": 3.0, "medium": 5.0, "high": 7.0}

    def test_valid_custom_thresholds_win_over_profile(self):
        config, _ = make_config({"thresholds.m": {"low": 1, "medium": 2, "high": 3}})
        config.set_active_profile("strict")

        assert config.get_thresholds("m") == {"low": 1.0, "medium": 2.0, "high": 3.0}

    @pytest.mark.parametrize(
        "bad",
        [
            "nope",
            {"low": 1, "medium": 2},
            {"low": 10, "medium": 5, "high": 7},
            {"low": 1, "medium": "x", "high": 3},
            {"low": float("nan"), "medium": 2, "high": 3},
        ],
    )
    def test_invalid_custom_falls_back_to_defaults(self, bad, caplog):
        config, _ = make_config({"thresholds.m": bad})

        with caplog.at_level("WARNING"):
            result = config.get_thresholds("m")

        assert result == {"low": 3.0, "medium": 5.0, "high": 7.0}
        assert any("no válidos" in r.getMessage() for r in caplog.records)

    def test_custom_result_is_defensive_copy(self):
        stored = {"low": 1.0, "medium": 2.0, "high": 3.0}
        config, service = make_config({"thresholds.m": stored})

        result = config.get_thresholds("m")
        result["low"] = 99.0

        assert service.values["thresholds.m"] == {"low": 1.0, "medium": 2.0, "high": 3.0}
        assert config.get_thresholds("m")["low"] == 1.0

    def test_default_result_is_defensive_copy(self):
        config, _ = make_config()
        metric_defaults = {"low": 3.0, "medium": 5.0, "high": 7.0}
        config.get_default_thresholds = lambda name: metric_defaults  # type: ignore[method-assign]

        result = config.get_thresholds("m")
        result["low"] = 99.0

        assert metric_defaults["low"] == 3.0
        assert config.get_thresholds("m")["low"] == 3.0

    def test_profiles_scale_defaults(self):
        config, _ = make_config()

        assert config.get_thresholds("m", profile="permissive")["low"] == pytest.approx(4.5)
        assert config.get_thresholds("m", profile="strict")["low"] == pytest.approx(2.1)

    def test_unknown_profile_falls_back_to_normal(self):
        config, _ = make_config()

        assert config.get_thresholds("m", profile="weird") == {
            "low": 3.0,
            "medium": 5.0,
            "high": 7.0,
        }


class TestSetThresholds:
    def test_stores_validated_copy(self):
        config, service = make_config()
        original = {"low": 1, "medium": 2, "high": 3, "extra": 4}

        config.set_thresholds("m", original)  # type: ignore[arg-type]
        original["low"] = 50

        assert service.values["thresholds.m"] == {"low": 1.0, "medium": 2.0, "high": 3.0}

    @pytest.mark.parametrize(
        "bad",
        [
            {"low": 1, "medium": 2},
            {"low": "a", "medium": 2, "high": 3},
            {"low": True, "medium": 2, "high": 3},
            {"low": math.nan, "medium": 2, "high": 3},
            {"low": 1, "medium": 2, "high": math.inf},
            {"low": 3, "medium": 2, "high": 1},
        ],
    )
    def test_invalid_raises_and_stores_nothing(self, bad):
        config, service = make_config()

        with pytest.raises(ValueError):
            config.set_thresholds("m", bad)

        assert "thresholds.m" not in service.values

    def test_set_then_get_roundtrip(self):
        config, _ = make_config()

        config.set_thresholds("m", {"low": 10, "medium": 20, "high": 30})

        assert config.get_thresholds("m") == {"low": 10.0, "medium": 20.0, "high": 30.0}


class TestInterpretValue:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (2.9, ComplexityLevel.LOW),
            (3.0, ComplexityLevel.MEDIUM),
            (5.0, ComplexityLevel.HIGH),
            (7.0, ComplexityLevel.VERY_HIGH),
        ],
    )
    def test_levels(self, value, expected):
        config, _ = make_config()

        assert config.interpret_value("m", value) is expected

    def test_complexity_level_values_are_spanish_labels(self):
        assert [level.value for level in ComplexityLevel] == ["Baja", "Media", "Alta", "Muy Alta"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.0, ComplexityLevel.LOW),
        (4.9, ComplexityLevel.LOW),
        (5.0, ComplexityLevel.MEDIUM),
        (10.0, ComplexityLevel.HIGH),
        (15.0, ComplexityLevel.VERY_HIGH),
        (math.inf, ComplexityLevel.VERY_HIGH),
    ],
)
def test_level_for_value_uses_first_threshold_not_reached(value, expected):
    thresholds = {"low": 5.0, "medium": 10.0, "high": 15.0}

    assert level_for_value(value, thresholds) is expected


class TestActiveProfileProperty:
    def test_defaults_to_normal(self):
        assert ThresholdConfig().active_profile == "normal"

    def test_reflects_set_active_profile(self):
        config = ThresholdConfig()
        config.set_active_profile("permissive")

        assert config.active_profile == "permissive"

    def test_is_read_only(self):
        config = ThresholdConfig()

        with pytest.raises(AttributeError):
            config.active_profile = "strict"  # type: ignore[misc]
