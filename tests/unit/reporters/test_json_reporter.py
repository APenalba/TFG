"""Tests para el JSONReporter."""

import json
from pathlib import Path

import pytest

from pypex.core.results import EntityAnalysisResult, MetricsResult
from pypex.reporters import ReporterRegistry, get_reporter
from pypex.reporters.json_reporter import JSONReporter
from tests.unit.core.test_results_processor import _project_with_entities


class TestJSONReporterHotSpots:
    """Los hot spots deben incluir las entidades con mayor valor de cada métrica."""

    def test_top_hot_spots_are_not_empty(self):
        hot_spots = JSONReporter()._get_top_hot_spots(_project_with_entities())

        assert hot_spots[0] == {
            "metric": "cyclomatic_complexity",
            "entity_name": "Service.run",
            "entity_type": "method",
            "value": 9,
            "file_path": "pkg/module.py",
            "line_start": 3,
        }

    def test_entities_by_metric_are_not_empty(self):
        top = JSONReporter()._get_entities_by_metric(
            _project_with_entities(), "cyclomatic_complexity", 10
        )

        assert [e["entity_name"] for e in top] == ["Service.run", "helper", "Service"]


class TestJSONReporterBehavior:
    @pytest.mark.parametrize(
        ("profile", "basic", "advanced", "score"),
        [
            ("normal", {"overall_quality_score": 88, "recommendations": []}, None, 88),
            ("strict", None, {"overall_score": 55, "recommendations": ["fix"]}, 55),
            ("permissive", {"overall_quality_score": 70, "recommendations": []}, None, 70),
        ],
    )
    def test_quality_summary_profiles(self, monkeypatch, profile, basic, advanced, score):
        reporter = JSONReporter()
        results = _project_with_entities()
        monkeypatch.setattr(reporter.processor, "generate_quality_report", lambda r: basic)
        monkeypatch.setattr(
            reporter.processor, "generate_detailed_quality_report", lambda r: advanced
        )
        summary = reporter._generate_summary_report(results)
        assert summary["quality_assessment"]["overall_score"] == score
        assert summary["quality_assessment"]["quality_level"] in {
            "excellent",
            "good",
            "fair",
        }

    def test_summary_uses_detailed_score_and_actual_performance(self, monkeypatch):
        reporter = JSONReporter()
        results = _project_with_entities()
        monkeypatch.setattr(reporter.processor, "generate_quality_report", lambda r: None)
        monkeypatch.setattr(
            reporter.processor,
            "generate_detailed_quality_report",
            lambda r: {"overall_score": 72, "recommendations": ["refactor"]},
        )
        monkeypatch.setattr(
            reporter.processor,
            "create_performance_report",
            lambda r: {
                "analysis_performance": {
                    "total_analysis_time_ms": 2000,
                    "total_files_processed": 4,
                    "average_time_per_file_ms": 500,
                    "total_lines_processed": 100,
                },
                "file_statistics": {"largest_file_lines": 60, "average_file_size_lines": 25},
            },
        )
        summary = reporter._generate_summary_report(results)
        assert summary["quality_assessment"] == {
            "overall_score": 72,
            "quality_level": "good",
            "recommendations_count": 1,
        }
        assert summary["performance"] == {
            "analysis_time_seconds": 2,
            "files_per_second": 2,
            "average_time_per_file_ms": 500,
            "largest_file_lines": 60,
            "average_file_size_lines": 25,
        }

    def test_levels_and_invalid_level(self, tmp_path):
        results = _project_with_entities()
        for level in ("summary", "detailed", "full"):
            reporter = JSONReporter(tmp_path / f"{level}.json")
            reporter.generate_report(results, detail_level=level)
            assert (
                json.loads((tmp_path / f"{level}.json").read_text())["pypex_report"]["level"]
                == level
            )
        with pytest.raises(ValueError, match="Nivel de detalle no válido"):
            JSONReporter(tmp_path / "bad.json").generate_report(results, detail_level="bad")

    def test_generate_summary_calculates_once_and_creates_parent(self, tmp_path, monkeypatch):
        reporter = JSONReporter()
        results = _project_with_entities()
        original = reporter._generate_summary_report
        calls = 0

        def spy(value):
            nonlocal calls
            calls += 1
            return original(value)

        monkeypatch.setattr(reporter, "_generate_summary_report", spy)
        target = tmp_path / "missing" / "nested" / "summary.json"
        summary = reporter.generate_summary(results, target)
        assert calls == 1
        assert json.loads(target.read_text()) == summary

    def test_full_config_serializes_get_all_without_private_fields(self, monkeypatch):
        class Config:
            _initialized = True
            _config = {"secret": "internal"}

            def get_all(self):
                return {"setting": "value"}

        reporter = JSONReporter()
        reporter.config = Config()
        report = reporter._generate_full_report(_project_with_entities())
        assert report["analysis_configuration"]["config"] == {"setting": "value"}
        assert "_initialized" not in str(report["analysis_configuration"])

    def test_metrics_only_and_json_serializer(self):
        reporter = JSONReporter()
        report = reporter.generate_metrics_only(_project_with_entities())
        assert report["pypex_report"]["level"] == "metrics_only"
        assert reporter._json_serializer(Path("x.py")) == "x.py"
        assert reporter._json_serializer({1, 2}) == [1, 2]

    def test_dependency_analysis_uses_file_and_project_coupling_metrics(self):
        reporter = JSONReporter()
        results = _project_with_entities()
        results.project_metrics = MetricsResult(
            "project", "project", {"fan_in_out": 8, "advanced_coupling": {"ce": 3, "ca": 2}}
        )
        file_result = next(iter(results.files.values()))
        file_result.basic_ast_data = {"import_count": 4}
        file_result.module_metrics = MetricsResult(
            "module",
            "module",
            {
                "advanced_coupling": {"imports_count": 4, "ce": 3, "ca": 2},
                "fan_in_out": {"fan_in": 1, "fan_out": 6},
            },
        )
        file_dependencies = reporter._analyze_file_dependencies(file_result)
        summary = reporter._generate_dependency_analysis(results)
        assert file_dependencies["import_count"] == 4
        assert file_dependencies["advanced_coupling"]["ce"] == 3
        assert summary["module_count"] == len(results.files)
        assert summary["project_coupling"]["fan_in_out"] == 8
        assert summary["coupling_totals"]["fan_out"] == 6
        assert summary["most_coupled_modules"][0]["fan_out"] == 6

        file_result.basic_ast_data = None
        assert reporter._analyze_file_dependencies(file_result)["import_count"] == 4

    def test_full_report_can_include_ast_data(self):
        reporter = JSONReporter()
        results = _project_with_entities()
        file_result = next(iter(results.files.values()))
        file_result.basic_ast_data = {"import_count": 3, "custom": "data"}
        report = reporter._generate_full_report(results, include_ast=True)
        assert report["files"][str(file_result.file_path)]["ast_data"] == file_result.basic_ast_data

    def test_generate_report_pretty_print_option(self, tmp_path):
        target = tmp_path / "compact.json"
        JSONReporter(target).generate_report(
            _project_with_entities(), detail_level="summary", pretty_print=False
        )
        assert '\n  "pypex_report"' not in target.read_text()

    def test_registry_and_get_reporter_share_registry(self):
        assert ReporterRegistry.get_reporter("json") is JSONReporter
        assert isinstance(get_reporter("json"), JSONReporter)
        assert "json" in ReporterRegistry.get_available_reporters()
        ReporterRegistry.register("test-json", JSONReporter)
        try:
            assert ReporterRegistry.get_reporter("test-json") is JSONReporter
        finally:
            ReporterRegistry._registry.pop("test-json", None)
        with pytest.raises(ValueError, match="Disponibles"):
            ReporterRegistry.get_reporter("missing")
        with pytest.raises(ValueError, match="Disponibles"):
            get_reporter("missing")

    def test_pattern_analysis_includes_methods_and_god_classes(self):
        reporter = JSONReporter()
        results = _project_with_entities()
        file_result = next(iter(results.files.values()))
        method = EntityAnalysisResult(
            "long_method", "method", MetricsResult("long_method", "method", {"lines_of_code": 100})
        )
        klass = EntityAnalysisResult(
            "God",
            "class",
            MetricsResult(
                "God",
                "class",
                {
                    "lcom4": 5,
                    "cyclomatic_complexity": 100,
                    "lines_of_code": 300,
                },
            ),
            children=[method],
        )
        file_result.entities.append(klass)
        patterns = reporter._generate_pattern_analysis(results)
        assert any(p["name"] == "God.long_method" for p in patterns["long_methods"])
        assert any(p["name"] == "God" for p in patterns["god_classes"])
        assert "feature_envy" not in patterns
