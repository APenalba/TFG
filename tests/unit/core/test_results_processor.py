"""Tests unitarios para el procesador de resultados."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from pypex.core._problems import ThresholdChecker, entities_above_threshold
from pypex.core._quality_reports import calculate_quality_score
from pypex.core._recommendations import generate_recommendations
from pypex.core._thresholds import quality_thresholds, registered_metrics
from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import METRIC_LABELS, ResultsProcessor
from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config


def _check_thresholds(entity, thresholds):
    """Entidades que alcanzan cada umbral tras evaluar ``entity``."""
    checker = ThresholdChecker(thresholds)
    checker.check(entity)
    return checker.problematic


@pytest.fixture
def mock_config():
    """Mock del servicio de configuración."""
    config = Mock()
    config.get.return_value = "normal"  # threshold_profile por defecto
    return config


@pytest.fixture
def mock_threshold_config():
    """Mock de la configuración de thresholds."""
    threshold_config = Mock()
    threshold_config.get_thresholds.return_value = {"low": 5, "medium": 10, "high": 20}
    return threshold_config


@pytest.fixture
def mock_registry():
    """Mock del registry de métricas."""
    registry = Mock()
    registry.get_available_metrics.return_value = [
        "cyclomatic_complexity",
        "cognitive_complexity",
        "fan_in_out",
        "lcom4",
        "nesting_depth",
    ]

    mock_metric = Mock()
    mock_metric.interpret.return_value = "High complexity"
    registry.get_metric.return_value = mock_metric

    return registry


@pytest.fixture
def mock_entity():
    """Crea una entidad mock para testing."""
    entity = Mock(spec=EntityAnalysisResult)
    entity.source_info = {}
    entity.name = "test_function"
    entity.entity_type = "function"
    entity.children = []

    # Mock del contenedor de métricas
    metrics = Mock(spec=MetricsResult)
    metrics.get_metric_value.return_value = 15  # valor por defecto
    entity.metrics = metrics

    return entity


def _walk(entities):
    """Entidades mock y sus descendientes (``children``) en preorden."""
    for entity in entities:
        yield entity
        yield from _walk(entity.children)


@pytest.fixture
def mock_file_result():
    """Crea un resultado de archivo mock."""
    file_result = Mock(spec=FileAnalysisResult)
    file_result.was_successful = True
    file_result.line_count = 100
    file_result.errors = []
    file_result.entities = []
    # Recorre ``entities`` en preorden, como ``FileAnalysisResult.iter_entities``
    file_result.iter_entities.side_effect = lambda: _walk(file_result.entities)
    return file_result


@pytest.fixture
def mock_project_result():
    """Crea un resultado de proyecto mock."""
    project_result = Mock(spec=ProjectAnalysisResult)
    project_result.files = {}
    project_result.successful_files = 1
    project_result.failed_files = 0
    project_result.analysis_time_ms = 1000
    project_result.total_lines_of_code = 100
    project_result.get_all_errors.return_value = []
    return project_result


class TestResultsProcessor:
    """Tests para la clase ResultsProcessor."""

    @patch("pypex.core.results_processor.get_config")
    def test_init(self, mock_get_config, mock_config):
        """Prueba la inicialización del ResultsProcessor."""
        mock_get_config.return_value = mock_config

        processor = ResultsProcessor()

        assert processor.config == mock_config
        assert "sum" in processor.aggregation_functions
        assert "avg" in processor.aggregation_functions
        assert "max" in processor.aggregation_functions
        assert "min" in processor.aggregation_functions
        assert "count" in processor.aggregation_functions

    @patch("pypex.core.results_processor.get_config")
    def test_aggregation_functions(self, mock_get_config, mock_config):
        """Prueba las funciones de agregación."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        values = [1, 2, 3, 4, 5]

        assert processor.aggregation_functions["sum"](values) == 15
        assert processor.aggregation_functions["avg"](values) == 3.0
        assert processor.aggregation_functions["max"](values) == 5
        assert processor.aggregation_functions["min"](values) == 1
        assert processor.aggregation_functions["count"](values) == 5

        # Test con lista vacía
        assert processor.aggregation_functions["avg"]([]) == 0
        assert processor.aggregation_functions["max"]([]) == 0
        assert processor.aggregation_functions["min"]([]) == 0

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_success(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result, mock_entity
    ):
        """Prueba la agregación exitosa de métricas."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Configurar entidad con valor de métrica
        mock_entity.metrics.get_metric_value.return_value = 10
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        result = processor.aggregate_metrics(mock_project_result, "cyclomatic_complexity", "sum")

        assert result["project_total"] == 10
        assert result["files_count"] == 1
        assert result["average_per_file"] == 10
        assert "file_test" in result

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_invalid_type(
        self, mock_get_config, mock_config, mock_project_result
    ):
        """Prueba error con tipo de agregación inválido."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        with pytest.raises(ValueError) as exc_info:
            processor.aggregate_metrics(
                mock_project_result, "cyclomatic_complexity", "invalid_type"
            )

        assert "Tipo de agregación no soportado" in str(exc_info.value)

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_with_children(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result, mock_entity
    ):
        """Prueba agregación incluyendo entidades hijas."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        child_entity = Mock(spec=EntityAnalysisResult)

        child_entity.source_info = {}
        child_entity.name = "method_1"
        child_entity.entity_type = "method"
        child_entity.children = []
        child_metrics = Mock(spec=MetricsResult)
        child_metrics.get_metric_value.return_value = 5
        child_entity.metrics = child_metrics

        mock_entity.children = [child_entity]
        mock_entity.metrics.get_metric_value.return_value = 10

        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        result = processor.aggregate_metrics(mock_project_result, "cyclomatic_complexity", "sum")

        assert result["project_total"] == 15  # 10 + 5

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_failed_file(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result, mock_entity
    ):
        """Prueba que archivos fallidos se ignoran."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        mock_file_result.was_successful = False
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        result = processor.aggregate_metrics(mock_project_result, "cyclomatic_complexity", "sum")

        assert result["project_total"] == 0
        assert result["files_count"] == 0

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_none_values(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result, mock_entity
    ):
        """Prueba manejo de valores None en métricas."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        mock_entity.metrics.get_metric_value.return_value = None
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        result = processor.aggregate_metrics(mock_project_result, "cyclomatic_complexity", "sum")

        assert result["project_total"] == 0

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_different_types(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba agregación con diferentes tipos de agregación."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Crear múltiples entidades con valores diferentes
        entities = []
        for value in [5, 10, 15, 20]:
            entity = Mock(spec=EntityAnalysisResult)
            entity.source_info = {}
            entity.entity_type = "function"
            entity.children = []
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = value
            entity.metrics = metrics
            entities.append(entity)

        mock_file_result.entities = entities
        mock_project_result.files = {"test.py": mock_file_result}

        # Test diferentes tipos de agregación
        result_sum = processor.aggregate_metrics(mock_project_result, "metric", "sum")
        result_avg = processor.aggregate_metrics(mock_project_result, "metric", "avg")
        result_max = processor.aggregate_metrics(mock_project_result, "metric", "max")
        result_min = processor.aggregate_metrics(mock_project_result, "metric", "min")
        result_count = processor.aggregate_metrics(mock_project_result, "metric", "count")

        assert result_sum["project_total"] == 50
        assert result_avg["project_total"] == 12.5
        assert result_max["project_total"] == 20
        assert result_min["project_total"] == 5
        assert result_count["project_total"] == 4

    @patch("pypex.core.results_processor.get_config")
    def test_find_problematic_entities_success(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result, mock_entity
    ):
        """Prueba la detección exitosa de entidades problemáticas."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_metric.return_value = Mock()  # Mock de métrica
            mock_get_registry.return_value = mock_registry

            processor = ResultsProcessor()

            # Configurar entidad con valor sobre threshold
            mock_entity.metrics.get_metric_value.return_value = 25
            mock_file_result.entities = [mock_entity]
            mock_project_result.files = {"test.py": mock_file_result}

            thresholds = {"cyclomatic_complexity": 20}

            result = processor.find_problematic_entities(mock_project_result, thresholds)

            assert "cyclomatic_complexity" in result
            assert len(result["cyclomatic_complexity"]) == 1

    @patch("pypex.core.results_processor.get_config")
    def test_find_problematic_entities_below_threshold(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result, mock_entity
    ):
        """Prueba que entidades bajo el threshold no se detectan."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_metric.return_value = Mock()
            mock_get_registry.return_value = mock_registry

            processor = ResultsProcessor()

            # Configurar entidad con valor bajo threshold
            mock_entity.metrics.get_metric_value.return_value = 5
            mock_file_result.entities = [mock_entity]
            mock_project_result.files = {"test.py": mock_file_result}

            thresholds = {"cyclomatic_complexity": 10}

            result = processor.find_problematic_entities(mock_project_result, thresholds)

            assert "cyclomatic_complexity" in result
            assert len(result["cyclomatic_complexity"]) == 0

    @patch("pypex.core.results_processor.get_config")
    def test_check_entity_thresholds_dict_value_with_total(self, mock_get_config, mock_config):
        """Prueba _check_entity_thresholds con valor de diccionario que tiene 'total'."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_metric.return_value = Mock()
            mock_get_registry.return_value = mock_registry

            entity = Mock(spec=EntityAnalysisResult)

            entity.source_info = {}
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = {"total": 25, "other": 5}
            entity.metrics = metrics

            thresholds = {"test_metric": 20}

            problematic = _check_thresholds(entity, thresholds)

            assert len(problematic["test_metric"]) == 1

    @patch("pypex.core.results_processor.get_config")
    def test_check_entity_thresholds_dict_value_with_sum(self, mock_get_config, mock_config):
        """Prueba _check_entity_thresholds con valor de diccionario que tiene 'sum'."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_metric.return_value = Mock()
            mock_get_registry.return_value = mock_registry

            entity = Mock(spec=EntityAnalysisResult)

            entity.source_info = {}
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = {"sum": 25, "other": 5}
            entity.metrics = metrics

            thresholds = {"test_metric": 20}

            problematic = _check_thresholds(entity, thresholds)

            assert len(problematic["test_metric"]) == 1

    @patch("pypex.core.results_processor.get_config")
    def test_check_entity_thresholds_dict_value_numeric_sum(self, mock_get_config, mock_config):
        """Prueba _check_entity_thresholds con diccionario sin claves especiales."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_metric.return_value = Mock()
            mock_get_registry.return_value = mock_registry

            entity = Mock(spec=EntityAnalysisResult)

            entity.source_info = {}
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = {"val1": 15, "val2": 10, "string": "text"}
            entity.metrics = metrics

            thresholds = {"test_metric": 20}

            problematic = _check_thresholds(entity, thresholds)

            assert len(problematic["test_metric"]) == 1  # 15 + 10 = 25 > 20

    @patch("pypex.core.results_processor.get_config")
    def test_check_entity_thresholds_exception_handling(self, mock_get_config, mock_config):
        """Prueba manejo de excepciones en _check_entity_thresholds."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_metric.side_effect = Exception("Registry error")
            mock_get_registry.return_value = mock_registry

            entity = Mock(spec=EntityAnalysisResult)

            entity.source_info = {}
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = None
            entity.metrics = metrics

            thresholds = {"test_metric": 20}

            # No debería lanzar excepción
            problematic = _check_thresholds(entity, thresholds)

            assert len(problematic["test_metric"]) == 0

    @patch("pypex.core.results_processor.get_config")
    def test_get_all_registered_metrics_success(self, mock_get_config, mock_config, mock_registry):
        """Prueba obtención exitosa de métricas registradas."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            result = registered_metrics()

            assert result == [
                "cyclomatic_complexity",
                "cognitive_complexity",
                "fan_in_out",
                "lcom4",
                "nesting_depth",
            ]
            mock_registry.get_available_metrics.assert_called_once()

    @patch("pypex.core.results_processor.get_config")
    def test_get_all_registered_metrics_fallback(self, mock_get_config, mock_config):
        """Prueba fallback cuando falla obtener métricas del registry."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.side_effect = Exception("Registry error")

            result = registered_metrics()

            # Debe devolver métricas por defecto
            expected = [
                "cyclomatic_complexity",
                "cognitive_complexity",
                "fan_in_out",
                "lcom4",
                "nesting_depth",
            ]
            assert result == expected

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_quality_metrics_config_success(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_registry,
    ):
        """Prueba obtención exitosa de configuración de métricas de calidad."""
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            result = quality_thresholds("medium")

            assert isinstance(result, dict)
            mock_threshold_config.get_thresholds.assert_called()

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_quality_metrics_config_exception_fallback(
        self, mock_get_threshold_config, mock_get_config, mock_config, mock_registry
    ):
        """Prueba fallback cuando falla obtener thresholds."""
        mock_get_config.return_value = mock_config

        threshold_config = Mock()
        threshold_config.get_thresholds.side_effect = Exception("Threshold error")
        mock_get_threshold_config.return_value = threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            result = quality_thresholds("medium")

            assert isinstance(result, dict)
            # Debe usar valores por defecto
            for metric_name in mock_registry.get_available_metrics.return_value:
                assert metric_name in result
                assert result[metric_name] == 10  # valor por defecto para "medium"

    @patch("pypex.core.results_processor.get_config")
    def test_generate_quality_report_strict_profile(self, mock_get_config, mock_project_result):
        """Prueba que profile 'strict' retorna None."""
        mock_config = Mock()
        mock_config.get.return_value = "strict"
        mock_get_config.return_value = mock_config

        processor = ResultsProcessor()

        result = processor.generate_quality_report(mock_project_result)

        assert result is None

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_generate_quality_report_permissive_profile(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_project_result,
        mock_file_result,
        mock_entity,
        mock_threshold_config,
        mock_registry,
    ):
        """Prueba reporte de calidad con profile 'permissive'."""
        mock_config = Mock()
        mock_config.get.return_value = "permissive"
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            processor = ResultsProcessor()

            # Configurar datos de prueba
            mock_entity.metrics.get_metric_value.return_value = 3  # Bajo threshold
            mock_file_result.entities = [mock_entity]
            mock_project_result.files = {"test.py": mock_file_result}

            result = processor.generate_quality_report(mock_project_result)

            assert result is not None
            assert result["analysis_type"] == "basic"
            assert result["threshold_profile"] == "permissive"
            assert result["threshold_level"] == "medium"
            assert "overall_quality_score" in result

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_generate_quality_report_normal_profile(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_project_result,
        mock_file_result,
        mock_entity,
        mock_threshold_config,
        mock_registry,
    ):
        """Prueba reporte de calidad con profile 'normal'."""
        mock_config = Mock()
        mock_config.get.return_value = "normal"
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            processor = ResultsProcessor()

            # Configurar datos de prueba
            mock_entity.metrics.get_metric_value.return_value = 8  # Medium threshold
            mock_file_result.entities = [mock_entity]
            mock_project_result.files = {"test.py": mock_file_result}

            result = processor.generate_quality_report(mock_project_result)

            assert result is not None
            assert result["analysis_type"] == "basic"
            assert result["threshold_profile"] == "normal"
            assert result["threshold_level"] == "medium"

    @patch("pypex.core.results_processor.get_config")
    def test_calculate_quality_score_no_entities(
        self, mock_get_config, mock_config, mock_project_result
    ):
        """Prueba cálculo de score con 0 entidades."""
        mock_get_config.return_value = mock_config
        mock_project_result.files = {}

        score = calculate_quality_score(mock_project_result, {})

        assert score == 100.0

    @patch("pypex.core.results_processor.get_config")
    def test_calculate_quality_score_with_errors(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result, mock_entity
    ):
        """Prueba cálculo de score con errores críticos."""
        mock_get_config.return_value = mock_config
        # Configurar entidad
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        # Configurar errores críticos
        critical_error = Mock(spec=AnalysisError)
        critical_error.severity = ErrorSeverity.CRITICAL
        mock_project_result.get_all_errors.return_value = [critical_error, critical_error]

        problematic = {"metric1": [mock_entity]}

        score = calculate_quality_score(mock_project_result, problematic)

        # Score base sería 0 (100% problematic), menos 20 por 2 errores críticos
        assert score == 0  # max(0, 0 - 20)

    @patch("pypex.core.results_processor.get_config")
    def test_generate_dynamic_recommendations_list_input(self, mock_get_config, mock_config):
        """Prueba generación de recomendaciones con lista de entidades."""
        mock_get_config.return_value = mock_config
        problematic = {"cyclomatic_complexity": [Mock(), Mock()], "cognitive_complexity": [Mock()]}

        recommendations = generate_recommendations(problematic)

        assert len(recommendations) >= 2
        assert any("complejidad ciclomática" in rec.lower() for rec in recommendations)
        assert any("complejidad cognitiva" in rec.lower() for rec in recommendations)

    @patch("pypex.core.results_processor.get_config")
    def test_generate_dynamic_recommendations_int_input(self, mock_get_config, mock_config):
        """Prueba generación de recomendaciones con conteos enteros."""
        mock_get_config.return_value = mock_config
        problematic = {
            "cyclomatic_complexity": 5,
            "cognitive_complexity": 3,
            "fan_in_out": 0,  # Debe ignorarse
        }

        recommendations = generate_recommendations(problematic)

        assert len(recommendations) >= 2
        assert any("5" in rec for rec in recommendations)
        assert any("3" in rec for rec in recommendations)

    @patch("pypex.core.results_processor.get_config")
    def test_generate_dynamic_recommendations_many_issues(self, mock_get_config, mock_config):
        """Prueba recomendación general cuando hay muchos problemas."""
        mock_get_config.return_value = mock_config
        problematic = {"cyclomatic_complexity": 6, "cognitive_complexity": 5}

        recommendations = generate_recommendations(problematic)

        # Total issues = 11 > 10, debe incluir recomendación general
        assert any("11" in rec and "proceso de revisión" in rec.lower() for rec in recommendations)

    def test_general_recommendation_counts_distinct_entities_not_metric_hits(self):
        """4 entidades que fallan 3 métricas cada una son 4 entidades, no 12."""
        entities = [Mock() for _ in range(4)]
        problematic = {
            "cyclomatic_complexity": list(entities),
            "cognitive_complexity": list(entities),
            "nesting_depth": list(entities),
        }

        recommendations = generate_recommendations(problematic)

        assert len(recommendations) == 3  # Solo las de cada métrica: 4 <= 10
        assert not any("Recomendación General" in rec for rec in recommendations)

    def test_general_recommendation_reports_distinct_entity_count(self):
        """Con listas, el total de la recomendación general son entidades distintas."""
        shared = [Mock() for _ in range(6)]
        problematic = {
            "cyclomatic_complexity": shared + [Mock() for _ in range(5)],
            "cognitive_complexity": list(shared),
        }

        general = generate_recommendations(problematic)[-1]

        assert general.startswith(
            "📋 Recomendación General: Con 11 entidades problemáticas distintas, "
        )

    def test_general_recommendation_with_counts_talks_about_incidences(self):
        """Con solo conteos no se pueden deduplicar entidades: se habla de incidencias."""
        recommendations = generate_recommendations(
            {"cyclomatic_complexity": 4, "cognitive_complexity": 4, "nesting_depth": 4}
        )

        assert recommendations[-1].startswith(
            "📋 Recomendación General: Con 12 incidencias en 3 métricas, "
        )
        assert not any("entidades problemáticas" in rec for rec in recommendations)

    @patch("pypex.core.results_processor.get_config")
    def test_create_performance_report(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba creación de reporte de rendimiento."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Configurar datos de proyecto
        mock_project_result.files = {"test1.py": mock_file_result, "test2.py": mock_file_result}
        mock_project_result.successful_files = 2
        mock_project_result.failed_files = 0
        mock_project_result.analysis_time_ms = 2000
        mock_project_result.total_lines_of_code = 200

        error_file_result = Mock(spec=FileAnalysisResult)
        error_file_result.errors = [Mock()]
        error_file_result.line_count = 50  # Add missing line_count
        mock_project_result.files["error.py"] = error_file_result

        report = processor.create_performance_report(mock_project_result)

        assert report["analysis_performance"]["total_analysis_time_ms"] == 2000
        assert report["analysis_performance"]["total_files_processed"] == 3
        assert report["analysis_performance"]["successful_files"] == 2
        assert report["analysis_performance"]["failed_files"] == 0
        assert report["analysis_performance"]["success_rate_percent"] == (2 / 3 * 100)
        assert report["file_statistics"]["files_with_errors"] == 1

    @patch("pypex.core.results_processor.get_config")
    def test_create_performance_report_no_files(
        self, mock_get_config, mock_config, mock_project_result
    ):
        """Prueba reporte de rendimiento sin archivos."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        mock_project_result.files = {}
        mock_project_result.total_lines_of_code = 0

        report = processor.create_performance_report(mock_project_result)

        assert report["analysis_performance"]["success_rate_percent"] == 0
        assert report["file_statistics"]["average_file_size_lines"] == 0

    @patch("pypex.core.results_processor.get_config")
    def test_get_top_entities_by_metric(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba obtención de entidades top por métrica."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Crear múltiples entidades con valores diferentes
        entities = []
        for i, value in enumerate([30, 10, 20]):
            entity = Mock(spec=EntityAnalysisResult)
            entity.source_info = {}
            entity.name = f"function_{i}"
            entity.entity_type = "function"
            entity.children = []
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = value
            entity.metrics = metrics
            entities.append(entity)

        mock_file_result.entities = entities
        mock_project_result.files = {"test.py": mock_file_result}

        top_entities = processor.get_top_entities_by_metric(
            mock_project_result, "cyclomatic_complexity", limit=2
        )

        assert len(top_entities) == 2
        assert top_entities[0]["metric_value"] == 30  # Ordenado descendente
        assert top_entities[1]["metric_value"] == 20
        assert top_entities[0]["entity_name"] == "function_0"

    @patch("pypex.core.results_processor.get_config")
    def test_get_top_entities_by_metric_with_children(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba obtención de entidades top incluyendo hijos."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Crear entidad padre con método hijo
        parent_entity = Mock(spec=EntityAnalysisResult)
        parent_entity.source_info = {}
        parent_entity.name = "TestClass"
        parent_entity.entity_type = "class"
        parent_metrics = Mock(spec=MetricsResult)
        parent_metrics.get_metric_value.return_value = 15
        parent_entity.metrics = parent_metrics

        child_entity = Mock(spec=EntityAnalysisResult)

        child_entity.source_info = {}
        child_entity.name = "method_1"
        child_entity.entity_type = "method"
        child_metrics = Mock(spec=MetricsResult)
        child_metrics.get_metric_value.return_value = 25
        child_entity.metrics = child_metrics

        parent_entity.children = [child_entity]

        mock_file_result.entities = [parent_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        top_entities = processor.get_top_entities_by_metric(
            mock_project_result, "cyclomatic_complexity"
        )

        assert len(top_entities) == 2
        assert top_entities[0]["metric_value"] == 25  # Método hijo primero
        assert top_entities[1]["metric_value"] == 15  # Clase padre segundo

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_entities_by_threshold_level_success(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_project_result,
        mock_file_result,
        mock_entity,
    ):
        """Prueba obtención de entidades por nivel de threshold."""
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        processor = ResultsProcessor()

        # Configurar entidad que supera threshold
        mock_entity.metrics.get_metric_value.return_value = 25
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        entities = processor.get_entities_by_threshold_level(
            mock_project_result,
            "cyclomatic_complexity",
            "high",  # threshold = 20
        )

        assert len(entities) == 1
        assert entities[0] == mock_entity

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_entities_by_threshold_level_exception_fallback(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_project_result,
        mock_file_result,
        mock_entity,
    ):
        """Prueba fallback cuando falla obtener thresholds."""
        mock_get_config.return_value = mock_config

        threshold_config = Mock()
        threshold_config.get_thresholds.side_effect = Exception("Threshold error")
        mock_get_threshold_config.return_value = threshold_config

        processor = ResultsProcessor()

        # Configurar entidad
        mock_entity.metrics.get_metric_value.return_value = 25
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        entities = processor.get_entities_by_threshold_level(
            mock_project_result,
            "cyclomatic_complexity",
            "high",  # fallback threshold = 20
        )

        assert len(entities) == 1

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_entities_with_file_info(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_project_result,
        mock_file_result,
        mock_entity,
    ):
        """Prueba obtención de entidades con información de archivo."""
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        # Configurar entidad
        mock_entity.metrics.get_metric_value.return_value = 25
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        entities_with_file = entities_above_threshold(
            mock_project_result, "cyclomatic_complexity", "high"
        )

        assert len(entities_with_file) == 1
        assert entities_with_file[0]["entity"] == mock_entity
        assert entities_with_file[0]["file_path"] == "test.py"
        assert entities_with_file[0]["metric_value"] == 25

    @patch("pypex.core.results_processor.get_config")
    def test_generate_detailed_quality_report_permissive_profile(
        self, mock_get_config, mock_project_result
    ):
        """Prueba que profile 'permissive' retorna None para reporte detallado."""
        mock_config = Mock()
        mock_config.get.return_value = "permissive"
        mock_get_config.return_value = mock_config

        processor = ResultsProcessor()

        result = processor.generate_detailed_quality_report(mock_project_result)

        assert result is None

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_generate_detailed_quality_report_normal_profile(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_registry,
        mock_project_result,
        mock_file_result,
        mock_entity,
    ):
        """Prueba reporte detallado con profile 'normal'."""
        mock_config = Mock()
        mock_config.get.return_value = "normal"
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            processor = ResultsProcessor()

            # Configurar entidad
            mock_entity.metrics.get_metric_value.return_value = 25
            mock_file_result.entities = [mock_entity]
            mock_project_result.files = {"test.py": mock_file_result}

            result = processor.generate_detailed_quality_report(mock_project_result)

            assert result is not None
            assert result["analysis_type"] == "advanced"
            assert result["threshold_profile"] == "normal"
            assert "metrics_analysis" in result

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_generate_detailed_quality_report_with_metric_error(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_project_result,
        mock_file_result,
        mock_entity,
    ):
        """Prueba reporte detallado cuando hay error con una métrica."""
        mock_config = Mock()
        mock_config.get.return_value = "strict"
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_registry = Mock()
            mock_registry.get_available_metrics.return_value = ["bad_metric"]
            mock_registry.get_metric.side_effect = Exception("Metric error")
            mock_get_registry.return_value = mock_registry

            processor = ResultsProcessor()

            result = processor.generate_detailed_quality_report(mock_project_result)

            assert result is not None
            assert "bad_metric" in result["metrics_analysis"]
            assert "error" in result["metrics_analysis"]["bad_metric"]


# Tests adicionales para mejorar coverage


class TestResultsProcessorAdditionalCoverage:
    """Tests adicionales para alcanzar mayor coverage."""

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_custom_entity_types(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba agregación con tipos de entidad específicos."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Crear entidades de diferentes tipos
        class_entity = Mock(spec=EntityAnalysisResult)
        class_entity.source_info = {}
        class_entity.entity_type = "class"
        class_entity.children = []
        class_metrics = Mock(spec=MetricsResult)
        class_metrics.get_metric_value.return_value = 5
        class_entity.metrics = class_metrics

        function_entity = Mock(spec=EntityAnalysisResult)

        function_entity.source_info = {}
        function_entity.entity_type = "function"
        function_entity.children = []
        function_metrics = Mock(spec=MetricsResult)
        function_metrics.get_metric_value.return_value = 10
        function_entity.metrics = function_metrics

        mock_file_result.entities = [class_entity, function_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        # Solo incluir clases
        result = processor.aggregate_metrics(
            mock_project_result, "metric", "sum", entity_types=["class"]
        )

        assert result["project_total"] == 5  # Solo la clase

    @patch("pypex.core.results_processor.get_config")
    def test_aggregate_metrics_empty_project(
        self, mock_get_config, mock_config, mock_project_result
    ):
        """Prueba agregación con proyecto vacío."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        mock_project_result.files = {}

        result = processor.aggregate_metrics(mock_project_result, "metric", "sum")

        assert result["project_total"] == 0
        assert result["files_count"] == 0
        assert result["average_per_file"] == 0

    @patch("pypex.core.results_processor.get_config")
    def test_check_entity_thresholds_none_value(self, mock_get_config, mock_config):
        """Prueba _check_entity_thresholds con valor None."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = Mock()

            entity = Mock(spec=EntityAnalysisResult)

            entity.source_info = {}
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = None
            entity.metrics = metrics

            thresholds = {"test_metric": 20}

            problematic = _check_thresholds(entity, thresholds)

            assert len(problematic["test_metric"]) == 0

    @patch("pypex.core.results_processor.get_config")
    def test_check_entity_thresholds_non_numeric_value(self, mock_get_config, mock_config):
        """Prueba _check_entity_thresholds con valor no numérico."""
        mock_get_config.return_value = mock_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = Mock()

            entity = Mock(spec=EntityAnalysisResult)

            entity.source_info = {}
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = "not_a_number"
            entity.metrics = metrics

            thresholds = {"test_metric": 20}

            problematic = _check_thresholds(entity, thresholds)

            assert len(problematic["test_metric"]) == 0

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_quality_metrics_config_all_levels(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_registry,
    ):
        """Prueba obtención de configuración para todos los niveles."""
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            # Test todos los niveles
            for level in ["low", "medium", "high"]:
                config = quality_thresholds(level)
                assert "cyclomatic_complexity" in config

    @patch("pypex.core.results_processor.get_config")
    def test_calculate_quality_score_partial_problematic(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba cálculo de score con algunas entidades problemáticas."""
        mock_get_config.return_value = mock_config
        # Crear múltiples entidades
        entities = []
        for _ in range(10):
            entity = Mock(spec=EntityAnalysisResult)
            entity.source_info = {}
            entity.children = []
            entities.append(entity)

        mock_file_result.entities = entities
        mock_project_result.files = {"test.py": mock_file_result}

        # 3 de 10 son problemáticas (30%)
        problematic = {"metric1": entities[:3]}

        score = calculate_quality_score(mock_project_result, problematic)

        # Score base: 100 - (3/10 * 100) = 70
        assert score == 70.0

    @patch("pypex.core.results_processor.get_config")
    def test_generate_dynamic_recommendations_empty_input(self, mock_get_config, mock_config):
        """Prueba recomendaciones con entrada vacía."""
        mock_get_config.return_value = mock_config
        problematic = {}

        recommendations = generate_recommendations(problematic)

        # Debe retornar lista vacía pero no fallar
        assert isinstance(recommendations, list)

    @patch("pypex.core.results_processor.get_config")
    def test_generate_dynamic_recommendations_unknown_metric(self, mock_get_config, mock_config):
        """Prueba recomendaciones con métrica desconocida."""
        mock_get_config.return_value = mock_config
        problematic = {"unknown_metric": [Mock(), Mock(), Mock()]}

        recommendations = generate_recommendations(problematic)

        assert len(recommendations) >= 1
        # Para métricas desconocidas, se reemplaza _ con espacio en la descripción
        assert any("unknown metric" in rec for rec in recommendations)

    @pytest.mark.parametrize(
        ("metric_name", "display_name"),
        [
            ("essential_complexity", "complejidad esencial"),
            ("lines_of_code", "líneas de código"),
            ("halstead", "Halstead"),
        ],
    )
    def test_recommendations_use_spanish_metric_names(self, metric_name, display_name):
        """Las recomendaciones genéricas nombran la métrica en español."""
        recommendations = generate_recommendations({metric_name: 2})

        assert recommendations == [
            f"⚠️ Prioridad Media: Revisar 2 entidad(es) con valores altos en {display_name}."
        ]

    def test_every_registered_metric_has_a_spanish_label(self):
        assert set(get_registry().get_available_metrics()) <= set(METRIC_LABELS)

    @patch("pypex.core.results_processor.get_config")
    def test_get_top_entities_by_metric_none_values(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba obtención de top entities con valores None."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Entidad con valor None (debe ignorarse)
        entity_none = Mock(spec=EntityAnalysisResult)
        entity_none.source_info = {}
        entity_none.entity_type = "function"
        entity_none.children = []
        metrics_none = Mock(spec=MetricsResult)
        metrics_none.get_metric_value.return_value = None
        entity_none.metrics = metrics_none

        # Entidad con valor válido
        entity_valid = Mock(spec=EntityAnalysisResult)
        entity_valid.source_info = {}
        entity_valid.name = "valid_function"
        entity_valid.entity_type = "function"
        entity_valid.children = []
        metrics_valid = Mock(spec=MetricsResult)
        metrics_valid.get_metric_value.return_value = 15
        entity_valid.metrics = metrics_valid

        mock_file_result.entities = [entity_none, entity_valid]
        mock_project_result.files = {"test.py": mock_file_result}

        top_entities = processor.get_top_entities_by_metric(
            mock_project_result, "cyclomatic_complexity"
        )

        # Solo debe incluir la entidad válida
        assert len(top_entities) == 1
        assert top_entities[0]["entity_name"] == "valid_function"

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_entities_by_threshold_level_all_levels(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_project_result,
        mock_file_result,
    ):
        """Prueba obtención de entidades para todos los niveles de threshold."""
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        processor = ResultsProcessor()

        # Crear entidad mock manualmente para este test
        test_entity = Mock(spec=EntityAnalysisResult)
        test_entity.source_info = {}
        test_entity.children = []
        test_metrics = Mock(spec=MetricsResult)
        test_metrics.get_metric_value.return_value = 25
        test_entity.metrics = test_metrics

        mock_file_result.entities = [test_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        # Test todos los niveles
        for level in ["low", "medium", "high", "very_high"]:
            entities = processor.get_entities_by_threshold_level(
                mock_project_result, "cyclomatic_complexity", level
            )
            # Todas deberían incluir la entidad ya que tiene valor 25 > todos los thresholds
            assert len(entities) == 1

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_entities_with_file_info_all_levels(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_project_result,
        mock_file_result,
        mock_entity,
    ):
        """Prueba obtención de entidades con info de archivo para todos los niveles."""
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        # Configurar entidad
        mock_entity.metrics.get_metric_value.return_value = 25
        mock_file_result.entities = [mock_entity]
        mock_project_result.files = {"test.py": mock_file_result}

        # Test todos los niveles
        for level in ["low", "medium", "high", "very_high"]:
            entities_with_file = entities_above_threshold(
                mock_project_result, "cyclomatic_complexity", level
            )

            assert len(entities_with_file) == 1
            assert entities_with_file[0]["entity"] == mock_entity

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_generate_detailed_quality_report_strict_profile(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_registry,
        mock_project_result,
        mock_file_result,
        mock_entity,
    ):
        """Prueba reporte detallado con profile 'strict'."""
        mock_config = Mock()
        mock_config.get.return_value = "strict"
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        with patch("pypex.metrics.get_registry") as mock_get_registry:
            mock_get_registry.return_value = mock_registry

            processor = ResultsProcessor()

            # Configurar entidad
            mock_entity.metrics.get_metric_value.return_value = 25
            mock_file_result.entities = [mock_entity]
            mock_project_result.files = {"test.py": mock_file_result}

            result = processor.generate_detailed_quality_report(mock_project_result)

            assert result is not None
            assert result["analysis_type"] == "advanced"
            assert result["threshold_profile"] == "strict"

    @patch("pypex.core.results_processor.get_config")
    def test_create_performance_report_max_file_size(
        self, mock_get_config, mock_config, mock_project_result
    ):
        """Prueba reporte de rendimiento con archivos de diferentes tamaños."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Crear archivos con diferentes tamaños
        file1 = Mock(spec=FileAnalysisResult)
        file1.line_count = 50
        file1.errors = []

        file2 = Mock(spec=FileAnalysisResult)
        file2.line_count = 200  # Archivo más grande
        file2.errors = []

        file3 = Mock(spec=FileAnalysisResult)
        file3.line_count = 100
        file3.errors = []

        mock_project_result.files = {"file1.py": file1, "file2.py": file2, "file3.py": file3}
        mock_project_result.total_lines_of_code = 350

        report = processor.create_performance_report(mock_project_result)

        assert report["file_statistics"]["largest_file_lines"] == 200
        assert report["file_statistics"]["average_file_size_lines"] == (350 / 3)

    @patch("pypex.core.results_processor.get_config")
    def test_get_top_entities_by_metric_sorted_correctly(
        self, mock_get_config, mock_config, mock_project_result, mock_file_result
    ):
        """Prueba que las entidades se ordenan correctamente por valor de métrica."""
        mock_get_config.return_value = mock_config
        processor = ResultsProcessor()

        # Crear entidades con valores en orden no secuencial
        values = [15, 30, 5, 25, 10]
        entities = []

        for i, value in enumerate(values):
            entity = Mock(spec=EntityAnalysisResult)
            entity.source_info = {}
            entity.name = f"entity_{i}"
            entity.entity_type = "function"
            entity.children = []
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = value
            entity.metrics = metrics
            entities.append(entity)

        mock_file_result.entities = entities
        mock_project_result.files = {"test.py": mock_file_result}

        top_entities = processor.get_top_entities_by_metric(mock_project_result, "metric", limit=3)

        # Debe estar ordenado descendente: 30, 25, 15
        assert len(top_entities) == 3
        assert top_entities[0]["metric_value"] == 30
        assert top_entities[1]["metric_value"] == 25
        assert top_entities[2]["metric_value"] == 15

    @patch("pypex.core.results_processor.get_config")
    @patch("pypex.core._thresholds.get_threshold_config")
    def test_get_entities_by_threshold_level_sorted(
        self,
        mock_get_threshold_config,
        mock_get_config,
        mock_config,
        mock_threshold_config,
        mock_project_result,
        mock_file_result,
    ):
        """Prueba que las entidades problemáticas se ordenan por valor."""
        mock_get_config.return_value = mock_config
        mock_get_threshold_config.return_value = mock_threshold_config

        processor = ResultsProcessor()

        # Crear entidades con valores diferentes por encima del threshold
        values = [25, 35, 30]  # Todos > 20 (threshold high)
        entities = []

        for value in values:
            entity = Mock(spec=EntityAnalysisResult)
            entity.source_info = {}
            entity.children = []
            metrics = Mock(spec=MetricsResult)
            metrics.get_metric_value.return_value = value
            entity.metrics = metrics
            entities.append(entity)

        mock_file_result.entities = entities
        mock_project_result.files = {"test.py": mock_file_result}

        problematic_entities = processor.get_entities_by_threshold_level(
            mock_project_result, "cyclomatic_complexity", "high"
        )

        # Debe estar ordenado descendente: 35, 30, 25
        assert len(problematic_entities) == 3
        assert problematic_entities[0].metrics.get_metric_value.return_value == 35
        assert problematic_entities[1].metrics.get_metric_value.return_value == 30
        assert problematic_entities[2].metrics.get_metric_value.return_value == 25


def _entity(name, entity_type, value, line_start=1, children=None):
    """Crea una entidad real con un único valor de complejidad ciclomática."""
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(
            entity_name=name,
            entity_type=entity_type,
            metrics={"cyclomatic_complexity": value},
        ),
        children=children or [],
        source_info={"line_start": line_start, "line_end": line_start + 5},
    )


def _project_with_entities():
    """Proyecto con un fichero vacío y una clase que no es la última entidad."""
    empty = FileAnalysisResult(
        file_path="pkg/__init__.py", module_name="pkg", file_size=0, line_count=0
    )
    module = FileAnalysisResult(
        file_path="pkg/module.py",
        module_name="pkg.module",
        file_size=100,
        line_count=40,
        entities=[
            _entity("Service", "class", 3, 1, [_entity("run", "method", 9, 3)]),
            _entity("helper", "function", 4, 30),
        ],
    )
    return ProjectAnalysisResult(
        project_name="pkg",
        root_path="pkg",
        analysis_timestamp="2026-01-01T00:00:00",
        files={"pkg/__init__.py": empty, "pkg/module.py": module},
    )


class TestGetTopEntitiesByMetricRegression:
    """Regresión: entidades vacías y métodos de clases que no son la última entidad."""

    def test_includes_methods_of_every_class_and_skips_empty_files(self):
        top = ResultsProcessor().get_top_entities_by_metric(
            _project_with_entities(), "cyclomatic_complexity"
        )

        assert [e["entity_name"] for e in top] == ["Service.run", "helper", "Service"]
        assert top[0] == {
            "entity_name": "Service.run",
            "entity_type": "method",
            "file_path": "pkg/module.py",
            "line_start": 3,
            "metric_value": 9,
        }

    def test_filters_by_entity_type(self):
        top = ResultsProcessor().get_top_entities_by_metric(
            _project_with_entities(),
            "cyclomatic_complexity",
            entity_types=["function", "method"],
        )

        assert [e["entity_name"] for e in top] == ["Service.run", "helper"]


class TestCreateProjectReport:
    """Distribuciones y totales usados por el reporter de consola."""

    def test_distributions_and_totals(self):
        project = _project_with_entities()
        project.files["pkg/big.py"] = FileAnalysisResult(
            file_path="pkg/big.py",
            module_name="pkg.big",
            file_size=0,
            line_count=600,
            entities=[_entity("tangled", "function", 25)],
        )
        project.total_lines_of_code = 640

        report = ResultsProcessor().create_project_report(project)

        assert report["file_size_distribution"] == {"small": 2, "medium": 0, "large": 1}
        # Umbrales por defecto de complejidad ciclomática: low=10, medium=20
        assert report["complexity_distribution"] == {"low": 2, "medium": 0, "high": 1}
        assert report["totals"] == {
            "cyclomatic_complexity": 9 + 4 + 25,
            "cognitive_complexity": 0,
            "lines_of_code": 640,
        }


class TestGetEntitiesWithFileInfoRegression:
    """Regresión: los hijos se recorren por cada entidad, no solo por la última."""

    @pytest.fixture(autouse=True)
    def _thresholds(self, monkeypatch):
        thresholds = Mock()
        thresholds.get_thresholds.return_value = {"low": 5, "medium": 10, "high": 20}
        monkeypatch.setattr("pypex.core._thresholds.get_threshold_config", lambda: thresholds)

    @staticmethod
    def _file(path, entities):
        return FileAnalysisResult(
            file_path=path, module_name=path, file_size=0, line_count=0, entities=entities
        )

    @staticmethod
    def _project(*files):
        return ProjectAnalysisResult(
            project_name="pkg",
            root_path="pkg",
            analysis_timestamp="2026-01-01T00:00:00",
            files={f.file_path: f for f in files},
        )

    def test_children_of_every_class_in_the_same_file(self):
        module = self._file(
            "a.py",
            [
                _entity("First", "class", 1, 1, [_entity("first_method", "method", 30, 2)]),
                _entity("Second", "class", 1, 10, [_entity("second_method", "method", 40, 11)]),
            ],
        )

        found = entities_above_threshold(self._project(module), "cyclomatic_complexity", "low")

        assert [e["entity"].name for e in found] == ["second_method", "first_method"]
        assert {e["file_path"] for e in found} == {"a.py"}

    def test_file_without_entities_does_not_raise(self):
        found = entities_above_threshold(
            self._project(self._file("empty.py", [])), "cyclomatic_complexity", "low"
        )

        assert found == []

    def test_empty_file_after_file_with_entities_does_not_leak_children(self):
        module = self._file(
            "a.py", [_entity("Service", "class", 1, 1, [_entity("run", "method", 30, 2)])]
        )
        empty = self._file("empty.py", [])

        found = entities_above_threshold(
            self._project(module, empty), "cyclomatic_complexity", "low"
        )

        assert [(e["entity"].name, e["file_path"]) for e in found] == [("run", "a.py")]


class TestGetTopEntitiesByMetricMultipleClasses:
    def test_methods_of_all_classes_are_included_with_parent_prefix(self):
        module = FileAnalysisResult(
            file_path="a.py",
            module_name="a",
            file_size=0,
            line_count=0,
            entities=[
                _entity("First", "class", 1, 1, [_entity("one", "method", 7, 2)]),
                _entity("Second", "class", 2, 10, [_entity("two", "method", 9, 11)]),
            ],
        )
        project = ProjectAnalysisResult(
            project_name="pkg",
            root_path="pkg",
            analysis_timestamp="2026-01-01T00:00:00",
            files={"a.py": module},
        )

        top = ResultsProcessor().get_top_entities_by_metric(project, "cyclomatic_complexity")

        assert [e["entity_name"] for e in top] == ["Second.two", "First.one", "Second", "First"]


def _scalar_entity(name, metrics, entity_type="function"):
    """Entidad real con un diccionario arbitrario de métricas."""
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(entity_name=name, entity_type=entity_type, metrics=metrics),
        source_info={"line_start": 1, "line_end": 2},
    )


def _project_of(*files):
    return ProjectAnalysisResult(
        project_name="pkg",
        root_path="/proj",
        analysis_timestamp="2026-01-01T00:00:00",
        files={f.file_path: f for f in files},
    )


def _file(path, entities):
    return FileAnalysisResult(
        file_path=path, module_name=path, file_size=1, line_count=1, entities=entities
    )


class TestExtractMetricScalar:
    """_extract_metric_scalar: valores simples y métricas compuestas."""

    def setup_method(self):
        self.processor = ResultsProcessor()

    def test_simple_value_is_converted_to_float(self):
        entity = _scalar_entity("f", {"cyclomatic_complexity": 7})
        value = self.processor.get_metric_scalar(entity, "cyclomatic_complexity")
        assert value == 7.0
        assert isinstance(value, float)

    def test_missing_metric_returns_none(self):
        entity = _scalar_entity("f", {"cyclomatic_complexity": 7})
        assert self.processor.get_metric_scalar(entity, "nope") is None

    def test_bool_is_not_a_number(self):
        entity = _scalar_entity("f", {"flag": True})
        assert self.processor.get_metric_scalar(entity, "flag") is None

    def test_dict_prefers_total(self):
        entity = _scalar_entity("c", {"x_metric": {"avg_calls": 3, "total": 9, "other": 1}})
        assert self.processor.get_metric_scalar(entity, "x_metric") == 9.0

    def test_dict_uses_priority_order(self):
        entity = _scalar_entity("c", {"x_metric": {"max_depth": 4, "other": 100, "lcom4": 2}})
        assert self.processor.get_metric_scalar(entity, "x_metric") == 2.0

    def test_dict_falls_back_to_sum_of_numeric_values(self):
        entity = _scalar_entity("c", {"x_metric": {"a": 1, "b": 2.5, "c": "text", "d": True}})
        assert self.processor.get_metric_scalar(entity, "x_metric") == 3.5

    def test_dict_without_numbers_returns_none(self):
        entity = _scalar_entity("c", {"x_metric": {"a": "text"}})
        assert self.processor.get_metric_scalar(entity, "x_metric") is None

    def test_uses_registered_metric_aggregate_result(self):
        entity = _scalar_entity("c", {"x_metric": {"a": 1, "b": 2}})
        metric = Mock()
        metric.aggregate_result.return_value = 42
        registry = Mock()
        registry.get_metric.return_value = metric
        with patch("pypex.metrics.get_registry", return_value=registry):
            assert self.processor.get_metric_scalar(entity, "x_metric") == 42.0

    def test_mock_metrics_result_is_supported(self):
        entity = Mock(spec=EntityAnalysisResult)
        entity.metrics = Mock(spec=MetricsResult)
        entity.metrics.get_metric_value.return_value = None
        assert self.processor.get_metric_scalar(entity, "x") is None

    def test_composite_metric_is_used_for_thresholds_and_ranking(self):
        heavy = _scalar_entity("heavy", {"x_metric": {"total": 30}})
        light = _scalar_entity("light", {"x_metric": {"total": 2}})
        project = _project_of(_file("a.py", [heavy, light]))

        problematic = self.processor.find_problematic_entities(project, {"x_metric": 10})
        assert [e.name for e in problematic["x_metric"]] == ["heavy"]

        top = self.processor.get_top_entities_by_metric(project, "x_metric")
        assert [e["entity_name"] for e in top] == ["heavy", "light"]
        assert top[0]["metric_value"] == 30.0

        agg = self.processor.aggregate_metrics(project, "x_metric", "sum")
        assert agg["project_total"] == 32.0


class TestAggregateFileKeys:
    def test_unique_stems_keep_simple_key(self):
        project = _project_of(
            _file("test.py", [_scalar_entity("f", {"cyclomatic_complexity": 3})]),
            _file("other.py", [_scalar_entity("g", {"cyclomatic_complexity": 5})]),
        )
        result = ResultsProcessor().aggregate_metrics(project, "cyclomatic_complexity", "sum")
        assert result["file_test"] == 3
        assert result["file_other"] == 5

    def test_colliding_stems_do_not_overwrite_each_other(self):
        project = _project_of(
            _file("/proj/a/utils.py", [_scalar_entity("f", {"cyclomatic_complexity": 3})]),
            _file("/proj/b/utils.py", [_scalar_entity("g", {"cyclomatic_complexity": 5})]),
            _file("/proj/main.py", [_scalar_entity("h", {"cyclomatic_complexity": 7})]),
        )
        result = ResultsProcessor().aggregate_metrics(project, "cyclomatic_complexity", "sum")
        assert result["file_a/utils"] == 3
        assert result["file_b/utils"] == 5
        assert result["file_main"] == 7
        assert "file_utils" not in result
        assert result["files_count"] == 3


class TestProfileHonoredByThresholdLevel:
    """strict >= normal >= permissive en número de entidades marcadas."""

    VALUES = (5, 8, 12, 20, 40)

    def _project(self):
        entities = [_scalar_entity(f"f{v}", {"cyclomatic_complexity": v}) for v in self.VALUES]
        return _project_of(_file("a.py", entities))

    def _with_profile(self, profile):
        from pypex.metrics.thresholds import ThresholdConfig

        cfg = ThresholdConfig()
        cfg.set_active_profile(profile)
        return patch("pypex.core._thresholds.get_threshold_config", return_value=cfg)

    def test_entities_by_threshold_level_follow_active_profile(self):
        counts = {}
        for profile in ("strict", "normal", "permissive"):
            with self._with_profile(profile):
                found = ResultsProcessor().get_entities_by_threshold_level(
                    self._project(), "cyclomatic_complexity", "low"
                )
            counts[profile] = len(found)
        assert counts["strict"] >= counts["normal"] >= counts["permissive"]
        assert counts["strict"] > counts["permissive"]

    def test_entities_with_file_info_follow_active_profile(self):
        counts = {}
        for profile in ("strict", "normal", "permissive"):
            with self._with_profile(profile):
                found = entities_above_threshold(self._project(), "cyclomatic_complexity", "low")
            counts[profile] = len(found)
        assert counts["strict"] >= counts["normal"] >= counts["permissive"]
        assert counts["strict"] > counts["permissive"]

    def test_explicit_profile_overrides_active_profile(self):
        with self._with_profile("permissive"):
            processor = ResultsProcessor()
            strict = processor.get_entities_by_threshold_level(
                self._project(), "cyclomatic_complexity", "low", profile="strict"
            )
            active = processor.get_entities_by_threshold_level(
                self._project(), "cyclomatic_complexity", "low"
            )
        assert len(strict) > len(active)

    def test_quality_report_normal_flags_at_least_as_many_as_permissive(self):
        problematic = {}
        for profile in ("normal", "permissive"):
            with (
                self._with_profile(profile),
                patch("pypex.core.results_processor.get_config") as cfg,
            ):
                cfg.return_value.get.return_value = profile
                report = ResultsProcessor().generate_quality_report(self._project())
            assert report is not None
            assert report["threshold_level"] == "medium"
            problematic[profile] = report["problematic_entities"]["cyclomatic_complexity"]
        assert problematic["normal"] >= problematic["permissive"]


class TestProjectReportBoundaries:
    def test_value_equal_to_threshold_moves_to_next_level(self):
        """Coherente con ThresholdConfig.interpret_value: value == low ya no es 'low'."""
        low = 10  # umbral por defecto de cyclomatic_complexity (perfil normal)
        project = _project_of(
            _file(
                "a.py",
                [
                    _scalar_entity("below", {"cyclomatic_complexity": low - 1}),
                    _scalar_entity("at", {"cyclomatic_complexity": low}),
                ],
            )
        )
        from pypex.metrics.thresholds import ThresholdConfig

        with patch("pypex.core._thresholds.get_threshold_config", return_value=ThresholdConfig()):
            report = ResultsProcessor().create_project_report(project)
        assert report["complexity_distribution"] == {"low": 1, "medium": 1, "high": 0}


def _project_with_entities_list(*entities):
    module = FileAnalysisResult(
        file_path="pkg/mod.py",
        module_name="pkg.mod",
        file_size=1,
        line_count=1,
        entities=list(entities),
    )
    return ProjectAnalysisResult(
        project_name="pkg",
        root_path="pkg",
        analysis_timestamp="2026-01-01T00:00:00",
        files={"pkg/mod.py": module},
    )


class TestQualityEvaluationRegressions:
    """Score y entidades problemáticas: tipo de entidad, umbrales por escala y frontera."""

    def setup_method(self):
        self.processor = ResultsProcessor()

    def test_composite_metric_uses_entity_type_component(self):
        halstead = {"volume": 120.0, "effort": 90000.0, "time": 5000.0, "difficulty": 9.0}
        function = _scalar_entity("f", {"halstead": halstead}, "function")
        method = _scalar_entity("m", {"halstead": halstead}, "method")

        assert self.processor.get_metric_scalar(function, "halstead") == 120.0
        assert self.processor.get_metric_scalar(method, "halstead") == 120.0

    def test_class_coupling_uses_cbo_not_the_sum_of_components(self):
        coupling = {"cbo": 2.0, "rfc": 30.0, "mpc": 25.0, "external_methods_called": 20.0}
        cls = _scalar_entity("C", {"advanced_coupling": coupling}, "class")

        assert self.processor.get_metric_scalar(cls, "advanced_coupling") == 2.0

    def test_class_lines_of_code_use_class_scale_thresholds(self):
        cls = _scalar_entity("Big", {"lines_of_code": 120.0}, "class")
        func = _scalar_entity("long", {"lines_of_code": 120.0}, "function")
        thresholds = {"lines_of_code": 75.0}  # escala de función (nivel medium)

        problematic = self.processor.find_problematic_entities(
            _project_with_entities_list(cls, func), thresholds, "medium"
        )

        assert [e.name for e in problematic["lines_of_code"]] == ["long"]

    def test_value_equal_to_threshold_is_problematic(self):
        entity = _scalar_entity("f", {"cyclomatic_complexity": 20.0}, "function")

        problematic = self.processor.find_problematic_entities(
            _project_with_entities_list(entity), {"cyclomatic_complexity": 20.0}
        )

        assert problematic["cyclomatic_complexity"] == [entity]

    def test_score_counts_each_entity_once(self):
        bad = _scalar_entity("bad", {"a": 50.0, "b": 50.0, "c": 50.0}, "function")
        good = _scalar_entity("good", {"a": 1.0, "b": 1.0, "c": 1.0}, "function")
        project = _project_with_entities_list(bad, good)
        problematic = self.processor.find_problematic_entities(
            project, {"a": 10.0, "b": 10.0, "c": 10.0}
        )

        assert sum(len(v) for v in problematic.values()) == 3
        assert calculate_quality_score(project, problematic) == 50.0


class TestClassLevelEvaluation:
    """Las clases solo se evalúan con métricas de clase; sus métodos, con todas."""

    def setup_method(self):
        self.processor = ResultsProcessor()

    def _class_with_complex_method(self):
        method = _scalar_entity(
            "run", {"design_complexity": 30.0, "cyclomatic_complexity": 60.0}, "method"
        )
        cls = _scalar_entity(
            "Service",
            {
                # Resumen de sus métodos: no debe volver a señalar la clase
                "design_complexity": {"average": 30.0, "max": 30.0, "method_count": 1.0},
                "cyclomatic_complexity": {"average": 60.0, "max": 60.0},
                "lcom4": {"lcom4": 5.0, "total": 5.0},
            },
            "class",
        )
        cls.children = [method]
        return cls, method

    def test_class_is_not_flagged_for_its_methods_complexity(self):
        cls, method = self._class_with_complex_method()
        problematic = self.processor.find_problematic_entities(
            _project_with_entities_list(cls),
            {"design_complexity": 10.0, "cyclomatic_complexity": 20.0, "lcom4": 3.0},
        )

        assert problematic["design_complexity"] == [method]
        assert problematic["cyclomatic_complexity"] == [method]
        assert problematic["lcom4"] == [cls]

    def test_threshold_level_lookup_skips_method_metrics_on_classes(self):
        cls, method = self._class_with_complex_method()
        project = _project_with_entities_list(cls)

        found = self.processor.get_entities_by_threshold_level(
            project, "cyclomatic_complexity", "high"
        )
        lcom4 = self.processor.get_entities_by_threshold_level(project, "lcom4", "high")

        assert found == [method]
        assert lcom4 == [cls]

    def test_file_info_uses_class_scale_for_lines_of_code(self):
        cls = _scalar_entity("Big", {"lines_of_code": 300.0}, "class")
        func = _scalar_entity("long", {"lines_of_code": 300.0}, "function")

        found = entities_above_threshold(
            _project_with_entities_list(cls, func), "lines_of_code", "high"
        )

        # 300 >= 150 (umbral high de función) pero < 1000 (umbral high de clase)
        assert [info["entity"].name for info in found] == ["long"]


class TestIssueClassifier:
    """``build_issue_classifier`` usa la misma frontera que los scores."""

    def setup_method(self):
        self.processor = ResultsProcessor()
        self.thresholds = get_threshold_config().get_thresholds("cyclomatic_complexity")

    def test_levels_follow_medium_and_high_thresholds(self):
        classify = self.processor.build_issue_classifier()
        medium, high = self.thresholds["medium"], self.thresholds["high"]

        below = _scalar_entity("a", {"cyclomatic_complexity": medium - 1}, "function")
        alta = _scalar_entity("b", {"cyclomatic_complexity": medium}, "function")
        muy_alta = _scalar_entity("c", {"cyclomatic_complexity": high}, "method")

        assert classify(below) == {}
        assert classify(alta) == {"cyclomatic_complexity": (medium, "high")}
        assert classify(muy_alta) == {"cyclomatic_complexity": (high, "very_high")}

    def test_classes_only_use_class_level_metrics(self):
        classify = self.processor.build_issue_classifier()
        cls = _scalar_entity(
            "Service",
            {"cyclomatic_complexity": {"max": 500.0}, "lcom4": {"lcom4": 50.0, "total": 50.0}},
            "class",
        )

        assert set(classify(cls)) == {"lcom4"}

    def test_matches_basic_problematic_entities(self):
        cls, method = TestClassLevelEvaluation()._class_with_complex_method()
        project = _project_with_entities_list(cls)
        classify = self.processor.build_issue_classifier()

        report = self.processor.generate_quality_report(project)

        flagged = sum(1 for entity in (cls, method) if classify(entity))
        assert flagged == report["unique_problematic_entities"]

    def test_get_metric_scalar_reduces_composite_metrics(self):
        entity = _scalar_entity("f", {"cyclomatic_complexity": 4.0}, "function")

        assert self.processor.get_metric_scalar(entity, "cyclomatic_complexity") == 4.0
        assert self.processor.get_metric_scalar(entity, "missing") is None


class TestDetailedQualityScore:
    """El score avanzado cuenta entidades distintas ponderadas por su nivel más grave."""

    def setup_method(self):
        from pypex.metrics.thresholds import ThresholdConfig

        self.processor = ResultsProcessor()
        self.processor.config = {"thresholds_profile": "normal"}
        # Umbrales por defecto (perfil normal): cyclomatic medium 20 / high 50,
        # cognitive medium 25 / high 50
        self._patch = patch(
            "pypex.core._thresholds.get_threshold_config", return_value=ThresholdConfig()
        )
        self._patch.start()

    def teardown_method(self):
        self._patch.stop()

    def _project(self):
        return _project_with_entities_list(
            # VERY_HIGH en dos métricas: cuenta una sola vez, con peso 1
            _scalar_entity("critical", {"cyclomatic_complexity": 60, "cognitive_complexity": 60}),
            # Solo HIGH: peso 0.5
            _scalar_entity("high", {"cyclomatic_complexity": 25, "cognitive_complexity": 5}),
            _scalar_entity("ok", {"cyclomatic_complexity": 1, "cognitive_complexity": 0}),
            _scalar_entity("ok2", {"cyclomatic_complexity": 2, "cognitive_complexity": 1}),
        )

    def test_score_weights_unique_entities_by_worst_level(self):
        report = self.processor.generate_detailed_quality_report(self._project())

        # 100 * (1 - (1 * 1.0 + 1 * 0.5) / 4)
        assert report["overall_score"] == pytest.approx(62.5)
        assert report["total_problems"] == 1
        assert report["total_entities_analyzed"] == 4

    def test_score_is_never_below_basic_score(self):
        project = self._project()

        basic = self.processor.generate_quality_report(project)
        advanced = self.processor.generate_detailed_quality_report(project)

        assert basic["overall_quality_score"] == pytest.approx(50.0)
        assert advanced["overall_score"] >= basic["overall_quality_score"]

    def test_scores_match_when_every_problem_is_very_high(self):
        project = _project_with_entities_list(
            _scalar_entity("critical", {"cyclomatic_complexity": 60, "cognitive_complexity": 60}),
            _scalar_entity("ok", {"cyclomatic_complexity": 1, "cognitive_complexity": 0}),
        )

        basic = self.processor.generate_quality_report(project)
        advanced = self.processor.generate_detailed_quality_report(project)

        assert advanced["overall_score"] == pytest.approx(basic["overall_quality_score"])
        assert advanced["overall_score"] == pytest.approx(50.0)

    def test_score_is_independent_of_metric_count(self):
        # Antes, 100 - 30 * pares/entidades: 3 pares en 2 entidades daban 55
        bad = _scalar_entity(
            "bad", {"cyclomatic_complexity": 60, "cognitive_complexity": 60, "nesting_depth": 12}
        )
        good = _scalar_entity("good", {"cyclomatic_complexity": 1}, "function")

        report = self.processor.generate_detailed_quality_report(
            _project_with_entities_list(bad, good)
        )

        assert report["overall_score"] == pytest.approx(50.0)


def _new_entity(name, entity_type, metrics, children=None):
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(entity_name=name, entity_type=entity_type, metrics=metrics),
        children=children or [],
    )


def _new_file(path, entities, errors=None):
    return FileAnalysisResult(
        file_path=Path(path),
        module_name=Path(path).stem,
        file_size=10,
        line_count=10,
        entities=entities,
        errors=errors or [],
    )


def _new_project(*files):
    return ProjectAnalysisResult(
        project_name="p",
        root_path=Path("/p"),
        analysis_timestamp="now",
        files={str(f.file_path): f for f in files},
    )


class TestExplicitEmptyEntityTypes:
    """``entity_types=[]`` se respeta: no se agrega ningún tipo de entidad."""

    @pytest.fixture
    def project(self):
        return _new_project(
            _new_file("/p/a.py", [_new_entity("f", "function", {"cyclomatic_complexity": 7})])
        )

    def test_aggregate_metrics_with_empty_entity_types(self, project):
        result = ResultsProcessor().aggregate_metrics(
            project, "cyclomatic_complexity", "sum", entity_types=[]
        )
        assert result["project_total"] == 0
        assert result["files_count"] == 0

    def test_aggregate_metrics_none_uses_defaults(self, project):
        result = ResultsProcessor().aggregate_metrics(project, "cyclomatic_complexity", "sum")
        assert result["project_total"] == 7

    def test_top_entities_with_empty_entity_types(self, project):
        top = ResultsProcessor.get_top_entities_by_metric(
            project, "cyclomatic_complexity", entity_types=[]
        )
        assert top == []

    def test_top_entities_none_uses_defaults(self, project):
        top = ResultsProcessor.get_top_entities_by_metric(project, "cyclomatic_complexity")
        assert [row["entity_name"] for row in top] == ["f"]


class TestProjectReportComplexitySummary:
    def test_failed_files_are_skipped(self):
        failed_error = AnalysisError(
            message="boom", severity=ErrorSeverity.ERROR, component="ast_parser"
        )
        project = _new_project(
            _new_file("/p/ok.py", [_new_entity("ok", "function", {"cyclomatic_complexity": 2})]),
            _new_file(
                "/p/bad.py",
                [_new_entity("bad", "function", {"cyclomatic_complexity": 50})],
                errors=[failed_error],
            ),
        )

        report = ResultsProcessor.create_project_report(project)

        assert report["totals"]["cyclomatic_complexity"] == 2
        assert sum(report["complexity_distribution"].values()) == 1

    def test_composite_and_nested_values_use_metric_scalar(self):
        method = _new_entity(
            "m", "method", {"cyclomatic_complexity": 3, "cognitive_complexity": {"total": 4}}
        )
        cls = _new_entity("C", "class", {"cyclomatic_complexity": 99}, children=[method])
        project = _new_project(_new_file("/p/c.py", [cls]))

        report = ResultsProcessor.create_project_report(project)

        assert report["totals"]["cyclomatic_complexity"] == 3
        assert report["totals"]["cognitive_complexity"] == 4
        assert report["complexity_distribution"]["low"] == 1
