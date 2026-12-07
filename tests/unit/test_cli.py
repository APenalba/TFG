"""Tests unitarios completos para el módulo CLI de PyPex.

Estos tests cubren todas las funciones del CLI con casos de éxito,
error y edge cases siguiendo las mejores prácticas de testing.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import click
import pytest
import yaml
from click.testing import CliRunner

from pypex.cli import (
    _echo_description,
    _truncate_description,
    analyze,
    load_config_file,
    main,
    thresholds,
    validate_metrics_list,
)
from pypex.metrics.thresholds import get_threshold_config
from pypex.services.config_service import get_config
from pypex.services.logging_service import FallbackPresentationService, RichPresentationService


@pytest.fixture(autouse=True)
def _reset_global_cli_state():
    """El CLI modifica ConfigService y ThresholdConfig, que son singletons."""
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


@pytest.fixture
def temp_config_dir(tmp_path):
    """Crea un directorio temporal para archivos de configuración."""
    return tmp_path / "config"


@pytest.fixture
def valid_yaml_config(temp_config_dir):
    """Crea un archivo YAML de configuración válido."""
    temp_config_dir.mkdir(exist_ok=True)
    config_file = temp_config_dir / "valid_config.yaml"
    config_data = {
        "max_file_size": 2048 * 1024,
        "ignore_patterns": ["*.pyc", "__pycache__"],
        "metrics": ["cyclomatic_complexity", "cognitive_complexity"],
        "exclude_metrics": ["lcom4"],
        "thresholds_profile": "strict",
    }
    with open(config_file, "w") as f:
        yaml.dump(config_data, f)
    return config_file


@pytest.fixture
def valid_json_config(temp_config_dir):
    """Crea un archivo JSON de configuración válido."""
    temp_config_dir.mkdir(exist_ok=True)
    config_file = temp_config_dir / "valid_config.json"
    config_data = {
        "max_file_size": 1536 * 1024,
        "verbose": True,
        "output_format": "html",
    }
    with open(config_file, "w") as f:
        json.dump(config_data, f)
    return config_file


@pytest.fixture
def invalid_yaml_config(temp_config_dir):
    """Crea un archivo YAML con sintaxis inválida."""
    temp_config_dir.mkdir(exist_ok=True)
    config_file = temp_config_dir / "invalid_config.yaml"
    with open(config_file, "w") as f:
        f.write("invalid: yaml: content: [")
    return config_file


@pytest.fixture
def invalid_json_config(temp_config_dir):
    """Crea un archivo JSON con sintaxis inválida."""
    temp_config_dir.mkdir(exist_ok=True)
    config_file = temp_config_dir / "invalid_config.json"
    with open(config_file, "w") as f:
        f.write('{"invalid": json content}')
    return config_file


@pytest.fixture
def mock_registry():
    """Mock del registry de métricas."""
    mock_reg = Mock()
    mock_reg.get_available_metrics.return_value = [
        "cyclomatic_complexity",
        "cognitive_complexity",
        "lcom4",
        "design_complexity",
        "nesting_depth",
    ]

    # Mock para métricas individuales
    mock_metric = Mock()
    mock_metric.description = "Test metric description"
    mock_reg.get_metric.return_value = mock_metric

    return mock_reg


@pytest.fixture
def mock_analyzer():
    """Mock del analizador principal."""
    mock_analyzer = Mock()
    mock_results = Mock()
    mock_results.project_stats = {"total_files": 5, "total_functions": 20}
    mock_analyzer.analyze.return_value = mock_results
    return mock_analyzer


class TestLoadConfigFile:
    """Tests para la función load_config_file."""

    def test_load_yaml_config_success(self, valid_yaml_config):
        """Prueba la carga exitosa de un archivo YAML."""
        config = load_config_file(str(valid_yaml_config))

        assert config["max_file_size"] == 2048 * 1024
        assert config["ignore_patterns"] == ["*.pyc", "__pycache__"]
        assert "cyclomatic_complexity" in config["metrics"]
        assert config["thresholds_profile"] == "strict"

    def test_load_json_config_success(self, valid_json_config):
        """Prueba la carga exitosa de un archivo JSON."""
        config = load_config_file(str(valid_json_config))

        assert config["max_file_size"] == 1536 * 1024
        assert config["verbose"] is True
        assert config["output_format"] == "html"

    def test_load_nonexistent_file(self):
        """Prueba el error al cargar un archivo inexistente."""
        with pytest.raises(click.ClickException) as exc_info:
            load_config_file("nonexistent_file.yaml")

        assert "no encontrado" in str(exc_info.value)

    def test_load_invalid_yaml(self, invalid_yaml_config):
        """Prueba el error al cargar YAML inválido."""
        with pytest.raises(click.ClickException) as exc_info:
            load_config_file(str(invalid_yaml_config))

        assert "Error al parsear" in str(exc_info.value)

    def test_load_invalid_json(self, invalid_json_config):
        """Prueba el error al cargar JSON inválido."""
        with pytest.raises(click.ClickException) as exc_info:
            load_config_file(str(invalid_json_config))

        assert "Error al parsear" in str(exc_info.value)

    def test_load_unknown_extension_fallback_yaml(self, temp_config_dir):
        """Prueba que archivos con extensión desconocida se traten como YAML."""
        config_file = temp_config_dir / "config.unknown"
        temp_config_dir.mkdir(exist_ok=True)

        config_data = {"test_key": "test_value"}
        with open(config_file, "w") as f:
            yaml.dump(config_data, f)

        config = load_config_file(str(config_file))
        assert config["test_key"] == "test_value"

    def test_load_empty_yaml_file(self, temp_config_dir):
        """Prueba la carga de un archivo YAML vacío."""
        temp_config_dir.mkdir(exist_ok=True)
        config_file = temp_config_dir / "empty.yaml"

        with open(config_file, "w") as f:
            f.write("")

        config = load_config_file(str(config_file))
        assert config == {}

    @patch("pathlib.Path.exists", return_value=True)
    @patch("builtins.open", side_effect=PermissionError("Permission denied"))
    def test_load_permission_error_real(self, mock_open, mock_exists):
        """Prueba el error de permisos real al leer archivo."""
        with pytest.raises(click.ClickException) as exc_info:
            load_config_file("restricted_file.yaml")

        assert "Error al leer" in str(exc_info.value)


class TestValidateMetricsList:
    """Tests para la función validate_metrics_list."""

    @patch("pypex.cli.get_registry")
    def test_validate_specific_metrics_success(self, mock_get_registry, mock_registry):
        """Prueba la validación exitosa de métricas específicas."""
        mock_get_registry.return_value = mock_registry

        metrics = ["cyclomatic_complexity", "cognitive_complexity"]
        exclude_metrics = []

        result = validate_metrics_list(metrics, exclude_metrics)

        assert set(result) == set(metrics)

    @patch("pypex.cli.get_registry")
    def test_validate_all_metrics_when_none_specified(self, mock_get_registry, mock_registry):
        """Prueba que se usan todas las métricas cuando no se especifica ninguna."""
        mock_get_registry.return_value = mock_registry

        result = validate_metrics_list([], [])

        expected_metrics = mock_registry.get_available_metrics()
        assert set(result) == set(expected_metrics)

    @patch("pypex.cli.get_registry")
    def test_validate_exclude_metrics_success(self, mock_get_registry, mock_registry):
        """Prueba la exclusión exitosa de métricas."""
        mock_get_registry.return_value = mock_registry

        metrics = []  # Usar todas
        exclude_metrics = ["lcom4", "design_complexity"]

        result = validate_metrics_list(metrics, exclude_metrics)

        available = set(mock_registry.get_available_metrics())
        excluded = set(exclude_metrics)
        expected = available - excluded

        assert set(result) == expected

    @patch("pypex.cli.get_registry")
    def test_validate_invalid_metrics_error(self, mock_get_registry, mock_registry):
        """Prueba el error al especificar métricas inválidas."""
        mock_get_registry.return_value = mock_registry

        metrics = ["invalid_metric", "another_invalid"]
        exclude_metrics = []

        with pytest.raises(click.ClickException) as exc_info:
            validate_metrics_list(metrics, exclude_metrics)

        assert "Métricas no válidas especificadas" in str(exc_info.value)
        assert "invalid_metric" in str(exc_info.value)

    @patch("pypex.cli.get_registry")
    def test_validate_invalid_exclude_metrics_error(self, mock_get_registry, mock_registry):
        """Prueba el error al excluir métricas inválidas."""
        mock_get_registry.return_value = mock_registry

        metrics = []
        exclude_metrics = ["invalid_exclude"]

        with pytest.raises(click.ClickException) as exc_info:
            validate_metrics_list(metrics, exclude_metrics)

        assert "Métricas a excluir no válidas" in str(exc_info.value)

    @patch("pypex.cli.get_registry")
    def test_validate_no_metrics_left_after_exclusion(self, mock_get_registry, mock_registry):
        """Prueba el error cuando no quedan métricas después de la exclusión."""
        mock_get_registry.return_value = mock_registry

        # Excluir todas las métricas disponibles
        all_metrics = mock_registry.get_available_metrics()

        with pytest.raises(click.ClickException) as exc_info:
            validate_metrics_list([], all_metrics)

        assert "No quedan métricas válidas" in str(exc_info.value)

    @patch("pypex.cli.get_registry")
    def test_validate_duplicates_removed(self, mock_get_registry, mock_registry):
        """Prueba que se eliminan métricas duplicadas."""
        mock_get_registry.return_value = mock_registry

        metrics = ["cyclomatic_complexity", "cyclomatic_complexity", "cognitive_complexity"]

        result = validate_metrics_list(metrics, [])

        # No debe haber duplicados
        assert len(result) == len(set(result))
        assert "cyclomatic_complexity" in result
        assert "cognitive_complexity" in result

    @patch("pypex.cli.get_registry")
    def test_validate_metrics_follow_registry_order(self, mock_get_registry, mock_registry):
        """El orden de las métricas es el del registro, no el de un conjunto ni el pedido."""
        mock_get_registry.return_value = mock_registry
        registry_order = mock_registry.get_available_metrics()

        assert validate_metrics_list([], []) == registry_order
        assert validate_metrics_list(registry_order[::-1], []) == registry_order
        assert validate_metrics_list([], [registry_order[0]]) == registry_order[1:]


class TestMainCommand:
    """Tests para el comando principal main."""

    @patch("pypex.cli.configure_logging")
    @patch("pypex.cli.configure_presentation_service")
    @patch("pypex.cli.get_config")
    def test_main_command_default_options(
        self, mock_get_config, mock_configure_presentation, mock_configure_logging
    ):
        """Prueba la ejecución del comando principal con opciones por defecto."""
        mock_config = Mock()
        mock_get_config.return_value = mock_config

        from click.testing import CliRunner

        runner = CliRunner()

        # Ejecutar solo el comando principal (sin subcomandos)
        result = runner.invoke(main, ["--help"])

        assert result.exit_code == 0
        assert "PyPex: Analizador Avanzado" in result.output

    @patch("pypex.cli.configure_logging")
    @patch("pypex.cli.configure_presentation_service")
    @patch("pypex.cli.get_config")
    def test_main_command_verbose_option(
        self, mock_get_config, mock_configure_presentation, mock_configure_logging
    ):
        """Prueba la opción verbose del comando principal."""
        mock_config = Mock()
        mock_get_config.return_value = mock_config

        from click.testing import CliRunner

        runner = CliRunner()

        # Use a callback to trigger the main function
        runner.invoke(main, ["--verbose", "thresholds", "--help"])

        # Verificar que se llamó configure_logging
        mock_configure_logging.assert_called()

        # Verificar que se configuró con nivel DEBUG
        args, kwargs = mock_configure_logging.call_args
        import logging

        assert kwargs.get("console_level") == logging.DEBUG

    @patch("pypex.cli.configure_logging")
    @patch("pypex.cli.configure_presentation_service")
    @patch("pypex.cli.get_config")
    def test_main_command_log_file_option(
        self,
        mock_get_config,
        mock_configure_presentation,
        mock_configure_logging,
        tmp_path,
        monkeypatch,
    ):
        """Prueba la opción log-file del comando principal."""
        mock_config = Mock()
        mock_get_config.return_value = mock_config
        monkeypatch.chdir(tmp_path)

        from click.testing import CliRunner

        runner = CliRunner()
        runner.invoke(main, ["--log-file", "test.log", "thresholds", "--help"])

        # Verificar que se configuró el archivo de log
        mock_configure_logging.assert_called()
        args, kwargs = mock_configure_logging.call_args
        assert kwargs.get("log_file") == "test.log"


class TestAnalyzeCommand:
    """Tests para el comando analyze."""

    def setup_method(self):
        """Configuración inicial para cada test."""
        self.runner = pytest.importorskip("click.testing").CliRunner()

    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.FileProcessor")
    @patch("pypex.cli.ASTParser")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.reporters.console_reporter.ConsoleReporter")
    def test_analyze_basic_success(
        self,
        mock_console_reporter,
        mock_get_config,
        mock_get_registry,
        mock_ast_parser,
        mock_file_processor,
        mock_analyzer_class,
        mock_registry,
        tmp_path,
    ):
        """Prueba el análisis básico exitoso."""
        # Setup mocks
        mock_config = Mock()
        mock_config.get.return_value = []  # Para ignore_patterns
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        mock_analyzer = Mock()
        mock_results = Mock()
        mock_analyzer.analyze.return_value = mock_results
        mock_analyzer_class.return_value = mock_analyzer

        mock_reporter_instance = Mock()
        mock_console_reporter.return_value = mock_reporter_instance

        # Crear directorio de prueba
        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        result = self.runner.invoke(analyze, [str(test_dir)])

        assert result.exit_code == 0
        mock_analyzer.analyze.assert_called_once_with(str(test_dir))
        mock_reporter_instance.generate_report.assert_called_once()

    @patch("pypex.cli.load_config_file")
    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.reporters.console_reporter.ConsoleReporter")
    def test_analyze_with_config_file(
        self,
        mock_console_reporter,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_load_config,
        mock_registry,
        tmp_path,
    ):
        """Prueba el análisis con archivo de configuración."""
        # Setup mocks
        mock_config = Mock()
        mock_config.get.return_value = []  # Para ignore_patterns
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        mock_file_config = {
            "max_file_size": 2048 * 1024,
            "metrics": ["cyclomatic_complexity"],
        }
        mock_load_config.return_value = mock_file_config

        mock_analyzer = Mock()
        mock_analyzer.analyze.return_value = Mock()
        mock_analyzer_class.return_value = mock_analyzer

        mock_reporter_instance = Mock()
        mock_console_reporter.return_value = mock_reporter_instance

        # Crear archivos de prueba
        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        config_file = tmp_path / "config.yaml"
        config_file.write_text("max_file_size: 2097152")

        result = self.runner.invoke(analyze, [str(test_dir), "--config", str(config_file)])

        assert result.exit_code == 0
        mock_load_config.assert_called_once_with(str(config_file))

    @patch("pypex.cli.ReporterRegistry")
    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.FileProcessor")
    @patch("pypex.cli.ASTParser")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.cli.get_presentation_service")
    def test_analyze_html_output(
        self,
        mock_get_presentation_service,
        mock_get_config,
        mock_get_registry,
        mock_ast_parser,
        mock_file_processor,
        mock_analyzer_class,
        mock_reporter_registry,
        mock_registry,
        tmp_path,
    ):
        """Prueba la generación de reporte HTML."""
        # Setup mocks
        mock_config = Mock()
        mock_config.get.return_value = []  # Para ignore_patterns
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        # Mock presentation service
        mock_presentation = Mock()
        mock_get_presentation_service.return_value = mock_presentation

        mock_analyzer = Mock()
        mock_results = Mock()
        mock_analyzer.analyze.return_value = mock_results
        mock_analyzer_class.return_value = mock_analyzer

        # Mock reporter
        mock_reporter = Mock()
        mock_reporter_registry.get_reporter.return_value = Mock(return_value=mock_reporter)

        # Crear directorio de prueba
        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        output_file = tmp_path / "report.html"
        # Pre-crear el archivo para simular la generación exitosa
        output_file.write_text("<html>Test report</html>")

        result = self.runner.invoke(
            analyze,
            [
                str(test_dir),
                "--format",
                "html",
                "--output",
                str(output_file),
            ],
        )

        assert result.exit_code == 0
        mock_reporter.generate_report.assert_called_once_with(mock_results)

    def test_analyze_nonexistent_path(self):
        """Prueba el error al analizar una ruta inexistente."""
        result = self.runner.invoke(analyze, ["/nonexistent/path"])

        assert result.exit_code != 0
        assert "does not exist" in result.output or "no existe" in result.output

    @patch("pypex.cli.validate_metrics_list")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.reporters.console_reporter.ConsoleReporter")
    def test_analyze_invalid_metrics(
        self,
        mock_console_reporter,
        mock_get_config,
        mock_get_registry,
        mock_validate_metrics,
        tmp_path,
    ):
        """Prueba el error con métricas inválidas."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config

        mock_validate_metrics.side_effect = click.ClickException("Métricas inválidas")

        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        result = self.runner.invoke(analyze, [str(test_dir), "--metrics", "invalid_metric"])

        assert result.exit_code != 0
        assert "Métricas inválidas" in result.output

    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.reporters.console_reporter.ConsoleReporter")
    def test_analyze_with_ignore_patterns(
        self,
        mock_console_reporter,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_registry,
        tmp_path,
    ):
        """Prueba el análisis con patrones de exclusión."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        mock_analyzer = Mock()
        mock_analyzer.analyze.return_value = Mock()
        mock_analyzer_class.return_value = mock_analyzer

        mock_reporter_instance = Mock()
        mock_console_reporter.return_value = mock_reporter_instance

        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        result = self.runner.invoke(
            analyze,
            [
                str(test_dir),
                "--ignore",
                "*.pyc",
                "--ignore",
                "__pycache__",
            ],
        )

        assert result.exit_code == 0
        # Verificar que se configuraron los patrones de exclusión
        mock_config.set.assert_any_call("ignore_patterns", ["*.pyc", "__pycache__"])

    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.reporters.console_reporter.ConsoleReporter")
    def test_analyze_console_reporter_error(
        self,
        mock_console_reporter,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_registry,
        tmp_path,
    ):
        """Prueba el error al usar ConsoleReporter."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        mock_analyzer = Mock()
        mock_analyzer.analyze.return_value = Mock()
        mock_analyzer_class.return_value = mock_analyzer

        # Mock que falla al generar reporte
        mock_reporter_instance = Mock()
        mock_reporter_instance.generate_report.side_effect = Exception("Reporter error")
        mock_console_reporter.return_value = mock_reporter_instance

        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        result = self.runner.invoke(analyze, [str(test_dir)])

        assert result.exit_code != 0
        assert "Error al mostrar resultados en consola" in result.output

    @patch("pypex.cli.ReporterRegistry")
    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.cli.get_presentation_service")
    def test_analyze_reporter_error(
        self,
        mock_get_presentation_service,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_reporter_registry,
        mock_registry,
        tmp_path,
    ):
        """Prueba el error al generar reporte con ReporterRegistry."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        mock_presentation = Mock()
        mock_get_presentation_service.return_value = mock_presentation

        mock_analyzer = Mock()
        mock_results = Mock()
        mock_analyzer.analyze.return_value = mock_results
        mock_analyzer_class.return_value = mock_analyzer

        # Mock reporter que falla
        mock_reporter = Mock()
        mock_reporter.generate_report.side_effect = Exception("Report generation failed")
        mock_reporter_registry.get_reporter.return_value = Mock(return_value=mock_reporter)

        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        output_file = tmp_path / "report.html"

        result = self.runner.invoke(
            analyze,
            [
                str(test_dir),
                "--format",
                "html",
                "--output",
                str(output_file),
            ],
        )

        assert result.exit_code != 0
        assert "Error al generar reporte html" in result.output

    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.cli.get_presentation_service")
    def test_analyze_file_size_check(
        self,
        mock_get_presentation_service,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_registry,
        tmp_path,
    ):
        """Prueba la verificación del tamaño de archivo."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        mock_presentation = Mock()
        mock_get_presentation_service.return_value = mock_presentation

        mock_analyzer = Mock()
        mock_results = Mock()
        mock_analyzer.analyze.return_value = mock_results
        mock_analyzer_class.return_value = mock_analyzer

        # Mock reporter
        mock_reporter = Mock()

        with patch("pypex.cli.ReporterRegistry") as mock_reporter_registry:
            mock_reporter_registry.get_reporter.return_value = Mock(return_value=mock_reporter)

            test_dir = tmp_path / "test_project"
            test_dir.mkdir()
            (test_dir / "test_file.py").write_text("def hello(): pass")

            output_file = tmp_path / "report.html"
            # Crear archivo de tamaño 0 para probar el branch de tamaño
            output_file.write_text("")

            result = self.runner.invoke(
                analyze,
                [
                    str(test_dir),
                    "--format",
                    "html",
                    "--output",
                    str(output_file),
                ],
            )

            assert result.exit_code == 0
            # Verificar que no se llama print_info para el tamaño cuando es 0
            calls = [
                call
                for call in mock_presentation.print_info.call_args_list
                if "Tamaño:" in str(call)
            ]
            assert len(calls) == 0

    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.reporters.console_reporter.ConsoleReporter")
    def test_analyze_general_exception(
        self,
        mock_console_reporter,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_registry,
        tmp_path,
    ):
        """Prueba el manejo de excepciones generales."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        # Analyzer que lanza excepción general
        mock_analyzer_class.side_effect = RuntimeError("Unexpected error")

        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        result = self.runner.invoke(analyze, [str(test_dir)])

        assert result.exit_code != 0
        assert "Error durante el análisis: Unexpected error" in result.output

    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    def test_analyze_no_metrics_after_filter(
        self,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_registry,
        tmp_path,
    ):
        """Prueba el caso cuando no quedan métricas después de filtros."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        # Mock registry con métricas limitadas que serán todas excluidas
        mock_registry.get_available_metrics.return_value = ["metric1", "metric2"]

        test_dir = tmp_path / "test_project"
        test_dir.mkdir()
        (test_dir / "test_file.py").write_text("def hello(): pass")

        # Excluir todas las métricas disponibles
        result = self.runner.invoke(
            analyze, [str(test_dir), "--exclude-metrics", "metric1", "--exclude-metrics", "metric2"]
        )

        assert result.exit_code != 0
        assert "No quedan métricas válidas" in result.output

    @patch("pypex.cli.Analyzer")
    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_config")
    @patch("pypex.cli.get_presentation_service")
    def test_analyze_file_size_display(
        self,
        mock_get_presentation_service,
        mock_get_config,
        mock_get_registry,
        mock_analyzer_class,
        mock_registry,
        tmp_path,
    ):
        """Prueba la mostrar del tamaño de archivo cuando es > 0."""
        mock_config = Mock()
        mock_config.get.return_value = []
        mock_get_config.return_value = mock_config
        mock_get_registry.return_value = mock_registry

        mock_presentation = Mock()
        mock_get_presentation_service.return_value = mock_presentation

        mock_analyzer = Mock()
        mock_results = Mock()
        mock_analyzer.analyze.return_value = mock_results
        mock_analyzer_class.return_value = mock_analyzer

        # Mock reporter
        mock_reporter = Mock()

        with patch("pypex.cli.ReporterRegistry") as mock_reporter_registry:
            mock_reporter_registry.get_reporter.return_value = Mock(return_value=mock_reporter)

            test_dir = tmp_path / "test_project"
            test_dir.mkdir()
            (test_dir / "test_file.py").write_text("def hello(): pass")

            output_file = tmp_path / "report.html"
            # Crear archivo con contenido para que tenga tamaño > 0
            output_file.write_text("<html>Test report with content</html>")

            result = self.runner.invoke(
                analyze,
                [
                    str(test_dir),
                    "--format",
                    "html",
                    "--output",
                    str(output_file),
                ],
            )

            assert result.exit_code == 0
            # Verificar que sí se llama print_info para el tamaño cuando es > 0
            size_calls = [
                call
                for call in mock_presentation.print_info.call_args_list
                if "Tamaño:" in str(call)
            ]
            assert len(size_calls) > 0


class TestThresholdsCommand:
    """Tests para el comando thresholds."""

    def setup_method(self):
        """Configuración inicial para cada test."""
        self.runner = pytest.importorskip("click.testing").CliRunner()

    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_threshold_config")
    def test_thresholds_error_handling(
        self,
        mock_get_threshold_config,
        mock_get_registry,
    ):
        """Prueba el manejo de errores en el comando thresholds."""
        mock_get_registry.side_effect = Exception("Registry error")

        result = self.runner.invoke(thresholds)

        assert result.exit_code != 0
        assert "Error al cargar umbrales: Registry error" in result.output

    @patch("pypex.cli.get_registry")
    @patch("pypex.cli.get_threshold_config")
    @patch("pypex.cli.get_presentation_service")
    def test_thresholds_general_exception_handling(
        self,
        mock_get_presentation,
        mock_get_threshold_config,
        mock_get_registry,
    ):
        """Prueba el manejo de excepciones generales en thresholds."""
        # Simular error al obtener el registry
        mock_get_registry.side_effect = Exception("Registry loading error")

        mock_presentation = Mock()
        mock_get_presentation.return_value = mock_presentation

        result = self.runner.invoke(thresholds)

        assert result.exit_code != 0
        assert "Error al cargar umbrales: Registry loading error" in result.output

    def test_thresholds_fallback_mode_without_rich_markup_or_duplicate_header(self, monkeypatch):
        """En FallbackPresentationService se imprime texto plano una sola vez sin tags Rich."""
        from pypex.services.logging_service import FallbackPresentationService

        monkeypatch.setattr(
            "pypex.cli.get_presentation_service", lambda: FallbackPresentationService()
        )

        result = self.runner.invoke(thresholds)

        assert result.exit_code == 0, result.output
        assert result.output.count("UMBRALES CONFIGURADOS PARA PYPEX") == 1
        assert "Sistema de Umbrales" not in result.output
        for rich_tag in ("[bold cyan]", "[yellow]", "[bold magenta]", "[dim]", "[/bold"):
            assert rich_tag not in result.output
        assert "Cyclomatic Complexity" in result.output

    def test_thresholds_rich_mode_renders_table_and_panels(self):
        """Con Rich activo el comando thresholds muestra la tabla completa sin errores."""
        result = self.runner.invoke(thresholds)

        assert result.exit_code == 0, result.output
        assert "Sistema de Umbrales" in result.output
        assert "Umbrales Detallados por Métrica" in result.output


class TestThresholdsHelpers:
    """Tests para el formateo de la tabla de umbrales."""

    def test_short_description_is_not_truncated(self):
        assert _truncate_description("a" * 180) == "a" * 180

    def test_long_description_is_cut_at_sentence_end(self):
        description = "a" * 160 + ". " + "b" * 60

        assert _truncate_description(description) == "a" * 160 + "...."

    def test_long_description_without_sentence_end_is_cut_by_length(self):
        assert _truncate_description("a" * 250) == "a" * 180 + "..."

    def test_long_plain_description_is_limited_to_three_lines(self, capsys):
        _echo_description(" ".join(["palabra"] * 40))

        lines = capsys.readouterr().out.splitlines()
        assert lines[0].startswith("     📖 palabra")
        assert len(lines) == 4
        assert lines[-1] == "        ..."

    @pytest.mark.parametrize(
        ("renderer", "expected"),
        [
            ("rich", "Error: sin métrica"),
            ("plain", "❌ lcom4 - Error: sin métrica"),
        ],
    )
    def test_failing_metric_is_reported_without_aborting(self, renderer, expected):
        registry = Mock()
        registry.get_available_metrics.return_value = ["lcom4"]
        registry.get_metric.side_effect = KeyError("sin métrica")
        service = RichPresentationService() if renderer == "rich" else FallbackPresentationService()

        with (
            patch("pypex.cli.get_registry", return_value=registry),
            patch("pypex.cli.get_presentation_service", return_value=service),
            patch("pypex.cli.configure_presentation_service"),
        ):
            result = CliRunner().invoke(main, ["thresholds"], env={"COLUMNS": "140"})

        assert result.exit_code == 0, result.output
        assert expected.replace("sin métrica", "'sin métrica'") in result.output


# Tests de integración básicos
class TestCLIIntegration:
    """Tests de integración para el CLI completo."""

    def setup_method(self):
        """Configuración inicial para cada test."""
        self.runner = pytest.importorskip("click.testing").CliRunner()

    def test_help_command(self):
        """Prueba que el comando help funciona correctamente."""
        result = self.runner.invoke(main, ["--help"])

        assert result.exit_code == 0
        assert "PyPex: Analizador Avanzado" in result.output
        assert "analyze" in result.output
        assert "thresholds" in result.output

    def test_version_option(self):
        """Prueba que la opción version funciona."""
        result = self.runner.invoke(main, ["--version"])

        assert result.exit_code == 0
        # Debe mostrar alguna información de versión
        assert len(result.output.strip()) > 0

    def test_analyze_help(self):
        """Prueba el help del comando analyze."""
        result = self.runner.invoke(analyze, ["--help"])

        assert result.exit_code == 0
        assert "Analiza código Python" in result.output
        assert "--format" in result.output
        assert "--output" in result.output

    def test_thresholds_help(self):
        """Prueba el help del comando thresholds."""
        result = self.runner.invoke(thresholds, ["--help"])

        assert result.exit_code == 0
        assert "umbrales configurados" in result.output

    @pytest.mark.parametrize("output_format", ["html", "json", "sarif", "markdown"])
    def test_analyze_creates_missing_output_directory(self, tmp_path, output_format):
        """El reporte se escribe aunque su directorio aún no exista."""
        source = tmp_path / "src"
        source.mkdir()
        (source / "module.py").write_text("def add(a, b):\n    return a + b\n")
        output = tmp_path / "reports" / "nested" / f"report.{output_format}"

        result = self.runner.invoke(
            main, ["analyze", "--format", output_format, "--output", str(output), str(source)]
        )

        assert result.exit_code == 0, result.output
        assert output.stat().st_size > 0

    def test_analyze_fails_when_report_cannot_be_written(self, tmp_path):
        """Un error al escribir el reporte HTML no se presenta como éxito."""
        source = tmp_path / "src"
        source.mkdir()
        (source / "module.py").write_text("x = 1\n")
        blocker = tmp_path / "blocker"
        blocker.write_text("no es un directorio")

        result = self.runner.invoke(
            main,
            ["analyze", "--format", "html", "--output", str(blocker / "r.html"), str(source)],
        )

        assert result.exit_code != 0
        assert "exitosamente" not in result.output


# Fixtures adicionales para casos edge
@pytest.fixture
def corrupted_config_file(temp_config_dir):
    """Crea un archivo de configuración corrupto/binario."""
    temp_config_dir.mkdir(exist_ok=True)
    config_file = temp_config_dir / "corrupted.yaml"

    with open(config_file, "wb") as f:
        f.write(b"\x00\x01\x02\x03")  # Datos binarios

    return config_file


class TestEdgeCases:
    """Tests para casos edge y situaciones especiales."""

    def test_load_config_corrupted_file(self, corrupted_config_file):
        """Prueba la carga de un archivo corrupto."""
        with pytest.raises(click.ClickException):
            load_config_file(str(corrupted_config_file))

    @patch("pypex.cli.get_registry")
    def test_validate_metrics_empty_registry(self, mock_get_registry):
        """Prueba la validación cuando el registry está vacío."""
        mock_registry = Mock()
        mock_registry.get_available_metrics.return_value = []
        mock_get_registry.return_value = mock_registry

        with pytest.raises(click.ClickException):
            validate_metrics_list(["any_metric"], [])


# Test para el punto de entrada principal
class TestMainExecution:
    """Tests para la ejecución principal del script."""

    @patch("pypex.cli.main")
    def test_main_script_execution(self, mock_main):
        """Prueba la ejecución del script principal."""
        # Simular la ejecución del script como módulo principal
        import pypex.cli

        # Guardar el valor original de __name__
        original_name = pypex.cli.__name__

        try:
            # Cambiar temporalmente __name__ para simular ejecución como script
            pypex.cli.__name__ = "__main__"

            # Simular la importación que ejecutaría main()
            # Esto no se puede probar directamente porque está al final del módulo
            # pero podemos verificar que la función main existe y es llamable
            assert callable(pypex.cli.main)

        finally:
            # Restaurar el valor original
            pypex.cli.__name__ = original_name


class TestAnalyzeNoPythonFiles:
    """Tests de la CLI real (sin mocks) cuando no hay archivos Python que analizar."""

    def setup_method(self):
        """Configuración inicial para cada test."""
        self.runner = pytest.importorskip("click.testing").CliRunner()

    def test_analyze_project_under_venv_directory(self, tmp_path):
        proj = tmp_path / "venv" / "proj"
        (proj / ".venv" / "lib").mkdir(parents=True)
        (proj / "mod.py").write_text("def add(a, b):\n    return a + b\n")
        (proj / ".venv" / "lib" / "dep.py").write_text("x = 1\n")
        output = tmp_path / "r.json"

        result = self.runner.invoke(
            main, ["analyze", str(proj), "--format", "json", "--output", str(output)]
        )

        assert result.exit_code == 0, result.output
        report = json.loads(output.read_text())
        assert report["project"]["summary_stats"]["total_files"] == 1
        assert not any(".venv" in key for key in report["files"])

    def test_analyze_directory_without_python_files_fails(self, tmp_path):
        proj = tmp_path / "docs"
        proj.mkdir()
        (proj / "README.md").write_text("# Docs\n")
        output = tmp_path / "out.json"

        result = self.runner.invoke(
            main, ["analyze", str(proj), "--format", "json", "-o", str(output)]
        )

        assert result.exit_code == 1
        assert "No se encontraron archivos Python" in result.output
        assert not output.exists()

    def test_analyze_directory_with_all_files_ignored_fails(self, tmp_path):
        proj = tmp_path / "proj"
        (proj / ".venv").mkdir(parents=True)
        (proj / "node_modules").mkdir()
        (proj / ".venv" / "x.py").write_text("x = 1\n")
        (proj / "node_modules" / "y.py").write_text("y = 1\n")

        result = self.runner.invoke(main, ["analyze", str(proj)])

        assert result.exit_code == 1
        assert "No se encontraron archivos Python" in result.output
        assert "exitosamente" not in result.output

    def test_analyze_custom_ignore_excluding_everything_fails(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "a.py").write_text("x = 1\n")

        result = self.runner.invoke(main, ["analyze", str(proj), "--ignore", "*.py"])

        assert result.exit_code == 1

    def test_analyze_non_python_file_fails(self, tmp_path):
        notes = tmp_path / "notes.txt"
        notes.write_text("hola\n")

        result = self.runner.invoke(main, ["analyze", str(notes)])

        assert result.exit_code == 1
        assert "no es un archivo Python" in result.output


class TestAnalyzeConfigPrecedence:
    """Tests de la CLI real (sin mocks) sobre precedencia CLI > archivo > defecto."""

    def setup_method(self):
        self.runner = pytest.importorskip("click.testing").CliRunner()

    @staticmethod
    def _project(tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "mod.py").write_text("def add(a, b):\n    return a + b\n")
        (proj / "skip_me.py").write_text("x = 1\n")
        return proj

    @staticmethod
    def _yaml(tmp_path, data):
        path = tmp_path / "pypex.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return path

    def test_yaml_overrides_click_default(self, tmp_path):
        proj = self._project(tmp_path)
        cfg = self._yaml(tmp_path, {"format": "json", "output_path": str(tmp_path / "r.json")})

        result = self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        assert json.loads((tmp_path / "r.json").read_text())["files"]

    def test_cli_overrides_yaml(self, tmp_path):
        proj = self._project(tmp_path)
        cfg = self._yaml(
            tmp_path,
            {"format": "json", "output_path": str(tmp_path / "yaml.json"), "max_file_size": 1},
        )
        out = tmp_path / "cli.json"

        result = self.runner.invoke(
            main,
            ["analyze", str(proj), "-c", str(cfg), "-f", "json", "-o", str(out), "-s", "100000"],
        )

        assert result.exit_code == 0, result.output
        assert out.exists()
        assert not (tmp_path / "yaml.json").exists()
        assert get_config().get("max_file_size") == 100000

    def test_yaml_max_file_size_applies(self, tmp_path):
        proj = self._project(tmp_path)
        cfg = self._yaml(tmp_path, {"max_file_size": 1})

        result = self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

        assert get_config().get("max_file_size") == 1
        assert result.exit_code == 1

    def test_default_ignore_patterns_preserved_without_ignore(self, tmp_path):
        proj = self._project(tmp_path)
        (proj / ".venv").mkdir()
        (proj / ".venv" / "dep.py").write_text("y = 1\n")
        out = tmp_path / "r.json"

        result = self.runner.invoke(main, ["analyze", str(proj), "-f", "json", "-o", str(out)])

        assert result.exit_code == 0, result.output
        assert len(get_config().get("ignore_patterns")) == 9
        assert not any(".venv" in key for key in json.loads(out.read_text())["files"])

    def test_cli_ignore_overrides_defaults(self, tmp_path):
        proj = self._project(tmp_path)
        out = tmp_path / "r.json"

        result = self.runner.invoke(
            main, ["analyze", str(proj), "-f", "json", "-o", str(out), "-i", "**/skip_me.py"]
        )

        assert result.exit_code == 0, result.output
        assert get_config().get("ignore_patterns") == ["**/skip_me.py"]
        assert not any("skip_me" in key for key in json.loads(out.read_text())["files"])

    def test_empty_ignore_patterns_in_yaml_disables_ignores(self, tmp_path):
        proj = self._project(tmp_path)
        (proj / ".venv").mkdir()
        (proj / ".venv" / "dep.py").write_text("y = 1\n")
        cfg = self._yaml(tmp_path, {"ignore_patterns": []})
        out = tmp_path / "r.json"

        result = self.runner.invoke(
            main, ["analyze", str(proj), "-c", str(cfg), "-f", "json", "-o", str(out)]
        )

        assert result.exit_code == 0, result.output
        assert get_config().get("ignore_patterns") == []
        assert any(".venv" in key for key in json.loads(out.read_text())["files"])

    def test_thresholds_profile_from_cli(self, tmp_path):
        proj = self._project(tmp_path)

        result = self.runner.invoke(main, ["analyze", str(proj), "--thresholds-profile", "strict"])

        assert result.exit_code == 0, result.output
        assert get_threshold_config()._active_profile == "strict"

    def test_thresholds_profile_from_yaml(self, tmp_path):
        proj = self._project(tmp_path)
        cfg = self._yaml(tmp_path, {"thresholds_profile": "strict"})

        result = self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        assert get_threshold_config()._active_profile == "strict"

    def test_cli_thresholds_profile_overrides_yaml(self, tmp_path):
        proj = self._project(tmp_path)
        cfg = self._yaml(tmp_path, {"thresholds_profile": "strict"})

        result = self.runner.invoke(
            main, ["analyze", str(proj), "-c", str(cfg), "-t", "permissive"]
        )

        assert result.exit_code == 0, result.output
        assert get_threshold_config()._active_profile == "permissive"

    @pytest.mark.parametrize(
        "data",
        [{"format": "xml"}, {"thresholds_profile": "extreme"}, {"verbosity": "loud"}],
    )
    def test_invalid_yaml_values_rejected(self, tmp_path, data):
        proj = self._project(tmp_path)
        cfg = self._yaml(tmp_path, data)

        result = self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

        assert result.exit_code != 0
        assert "inválid" in result.output

    @pytest.mark.parametrize("content", ["- a\n- b\n", "just text\n"])
    def test_non_dict_yaml_rejected(self, tmp_path, content):
        proj = self._project(tmp_path)
        cfg = tmp_path / "bad.yaml"
        cfg.write_text(content, encoding="utf-8")

        result = self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

        assert result.exit_code != 0
        assert "diccionario" in result.output

    def test_yaml_output_format_key_honored_and_cli_overrides(self, tmp_path):
        proj = self._project(tmp_path)
        json_out = tmp_path / "r.json"
        cfg = self._yaml(tmp_path, {"output_format": "json", "output_path": str(json_out)})

        result = self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        assert json.loads(json_out.read_text(encoding="utf-8"))["files"]

        html_out = tmp_path / "r.html"
        result_cli = self.runner.invoke(
            main, ["analyze", str(proj), "-c", str(cfg), "-f", "html", "-o", str(html_out)]
        )

        assert result_cli.exit_code == 0, result_cli.output
        assert "<html" in html_out.read_text(encoding="utf-8").lower()

    def test_yaml_null_values_fall_back_to_defaults(self, tmp_path):
        proj = self._project(tmp_path)
        (proj / ".venv").mkdir()
        (proj / ".venv" / "dep.py").write_text("y = 1\n")
        cfg = self._yaml(
            tmp_path,
            {
                "output_format": None,
                "max_file_size": None,
                "thresholds_profile": None,
                "verbosity": None,
                "ignore_patterns": None,
                "output_path": None,
            },
        )

        result = self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        assert get_config().get("output_format") == "console"
        assert get_config().get("max_file_size") == 1024 * 1024
        assert get_threshold_config()._active_profile == "normal"
        assert len(get_config().get("ignore_patterns")) == 9


class TestAnalyzeConsoleToFile:
    """`-f console -o archivo` escribe el reporte de consola en un archivo."""

    def setup_method(self):
        self.runner = pytest.importorskip("click.testing").CliRunner()

    @staticmethod
    def _project(tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "mod.py").write_text("def add(a, b):\n    return a + b\n")
        return proj

    def test_console_output_file(self, tmp_path):
        proj = self._project(tmp_path)
        out = tmp_path / "nested" / "deeper" / "out.txt"

        result = self.runner.invoke(main, ["analyze", str(proj), "-f", "console", "-o", str(out)])

        assert result.exit_code == 0, result.output
        text = out.read_text(encoding="utf-8")
        assert text.strip()
        assert "\x1b[" not in text
        assert "Reporte generado exitosamente" in result.output
        assert "CONSOLE" in result.output

    def test_console_output_respects_verbosity(self, tmp_path):
        proj = self._project(tmp_path)
        quiet = tmp_path / "quiet.txt"
        verbose = tmp_path / "verbose.txt"

        for out, level in ((quiet, "quiet"), (verbose, "verbose")):
            result = self.runner.invoke(
                main,
                ["analyze", str(proj), "-f", "console", "-o", str(out), "--verbosity", level],
            )
            assert result.exit_code == 0, result.output

        assert 0 < len(quiet.read_text(encoding="utf-8")) < len(verbose.read_text(encoding="utf-8"))


class TestConfigFieldTypeValidation:
    """Los campos del archivo de configuración con tipo incorrecto se rechazan con claridad."""

    def setup_method(self):
        self.runner = pytest.importorskip("click.testing").CliRunner()

    @staticmethod
    def _project(tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "mod.py").write_text("def add(a, b):\n    return a + b\n")
        return proj

    def _run(self, tmp_path, data):
        proj = self._project(tmp_path)
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
        return self.runner.invoke(main, ["analyze", str(proj), "-c", str(cfg)])

    @pytest.mark.parametrize(
        ("data", "field"),
        [
            ({"max_file_size": "big"}, "max_file_size"),
            ({"max_file_size": True}, "max_file_size"),
            ({"max_file_size": 0}, "max_file_size"),
            ({"max_file_size": -5}, "max_file_size"),
            ({"max_file_size": 1.5}, "max_file_size"),
            ({"ignore_patterns": "**/tests/**"}, "ignore_patterns"),
            ({"ignore_patterns": ["ok", 3]}, "ignore_patterns"),
            ({"metrics": "cyclomatic_complexity"}, "metrics"),
            ({"exclude_metrics": [1]}, "exclude_metrics"),
            ({"output_path": 5}, "output_path"),
            ({"output": ["a"]}, "output"),
            ({"output_format": 3}, "output_format"),
            ({"format": ["json"]}, "format"),
            ({"thresholds_profile": 1}, "thresholds_profile"),
            ({"verbosity": True}, "verbosity"),
            ({"thresholds": ["x"]}, "thresholds"),
        ],
    )
    def test_invalid_types_are_rejected(self, tmp_path, data, field):
        result = self._run(tmp_path, data)

        assert result.exit_code == 1
        assert f"'{field}'" in result.output
        assert "Configuración inválida" in result.output

    def test_valid_types_are_accepted(self, tmp_path):
        result = self._run(
            tmp_path,
            {
                "max_file_size": 1048576,
                "ignore_patterns": ["**/skip/**"],
                "metrics": ["cyclomatic_complexity"],
                "exclude_metrics": [],
                "thresholds_profile": "normal",
                "verbosity": "quiet",
                "thresholds": {},
            },
        )

        assert result.exit_code == 0, result.output

    def test_validate_config_types_accepts_null_values(self):
        from pypex.cli import validate_config_types

        validate_config_types({"max_file_size": None, "ignore_patterns": None}, "cfg.yaml")


class TestAnalyzeSingleFileFilters:
    def setup_method(self):
        self.runner = pytest.importorskip("click.testing").CliRunner()

    def test_ignored_single_file_gives_clean_error(self, tmp_path):
        target = tmp_path / "test_a.py"
        target.write_text("x = 1\n")

        result = self.runner.invoke(main, ["analyze", str(target), "--ignore", "test_*.py"])

        assert result.exit_code == 1
        assert "No se encontraron archivos Python" in result.output
        assert "patrón de exclusión" in result.output

    def test_oversized_single_file_gives_clean_error(self, tmp_path):
        target = tmp_path / "big.py"
        target.write_text("x = 1\n" * 50)

        result = self.runner.invoke(main, ["analyze", str(target), "--max-file-size", "10"])

        assert result.exit_code == 1
        assert "No se encontraron archivos Python" in result.output
        assert "tamaño" in result.output


def _mini_project(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "mod.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    return proj


class TestConfigFileFalsyValues:
    """Solo un YAML vacío equivale a ``{}``; el resto de valores no-dict se rechazan."""

    @pytest.mark.parametrize("content", ["[]", "false", "0", '""', "- a\n"])
    def test_non_dict_yaml_is_rejected(self, tmp_path, content):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(content, encoding="utf-8")

        with pytest.raises(click.ClickException, match="debe contener un diccionario"):
            load_config_file(str(cfg))

    @pytest.mark.parametrize("content", ["", "# solo comentarios\n", "~\n", "null\n"])
    def test_empty_yaml_is_empty_config(self, tmp_path, content):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(content, encoding="utf-8")

        assert load_config_file(str(cfg)) == {}

    @pytest.mark.parametrize("content", ["[]", "false", "0", '""', "null"])
    def test_non_dict_json_is_rejected(self, tmp_path, content):
        cfg = tmp_path / "pypex.json"
        cfg.write_text(content, encoding="utf-8")

        with pytest.raises(click.ClickException, match="debe contener un diccionario"):
            load_config_file(str(cfg))

    def test_analyze_with_falsy_yaml_fails_cleanly(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text("false\n", encoding="utf-8")

        result = CliRunner().invoke(main, ["analyze", str(_mini_project(tmp_path)), "-c", str(cfg)])

        assert result.exit_code == 1
        assert "debe contener un diccionario" in result.output


class TestLoggingSectionValidation:
    @pytest.mark.parametrize(
        ("section", "message"),
        [
            ("INFO", "'logging' debe ser un diccionario"),
            (["INFO"], "'logging' debe ser un diccionario"),
            ({"level": "INFO"}, "clave desconocida 'level'"),
            ({"console_level": 10}, "'console_level' debe ser una cadena"),
            ({"format": ["%(message)s"]}, "'format' debe ser una cadena"),
            ({"file_level": "LOUD"}, "'file_level' no es un nivel de logging válido"),
        ],
    )
    def test_invalid_logging_section_is_rejected(self, section, message):
        from pypex.cli import validate_config_types

        with pytest.raises(click.ClickException, match=message) as exc_info:
            validate_config_types({"logging": section}, "cfg.yaml")

        assert "Configuración inválida en cfg.yaml" in exc_info.value.message

    def test_valid_logging_section_is_accepted(self):
        from pypex.cli import validate_config_types

        validate_config_types(
            {
                "logging": {
                    "console_level": "warning",
                    "file_level": "DEBUG",
                    "format": "%(levelname)s %(message)s",
                    "date_format": None,
                },
                "log_file": "pypex.log",
            },
            "cfg.yaml",
        )

    def test_log_file_must_be_string(self):
        from pypex.cli import validate_config_types

        with pytest.raises(click.ClickException, match="'log_file' debe ser una cadena"):
            validate_config_types({"log_file": 3}, "cfg.yaml")


class TestLoggingConfigApplied:
    """La sección ``logging`` y ``log_file`` del archivo se aplican respetando el CLI."""

    @pytest.fixture(autouse=True)
    def _restore_logging(self):
        import logging

        from pypex.services.logging_service import configure_logging

        yield
        get_config().reset_for_testing()
        configure_logging(console_level=logging.INFO, file_level="INFO", log_file=None)

    @staticmethod
    def _parent_handlers():
        import logging

        parent = logging.getLogger("pypex")
        console = [h for h in parent.handlers if not isinstance(h, logging.FileHandler)]
        files = [h for h in parent.handlers if isinstance(h, logging.FileHandler)]
        return console, files

    def _run(self, tmp_path, data, *cli_args, group_args=()):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
        out = tmp_path / "r.json"
        return CliRunner().invoke(
            main,
            [
                *group_args,
                "analyze",
                str(_mini_project(tmp_path)),
                "-c",
                str(cfg),
                "-f",
                "json",
                "-o",
                str(out),
                *cli_args,
            ],
        )

    def test_yaml_levels_and_log_file_are_applied(self, tmp_path):
        import logging

        log_file = tmp_path / "logs" / "pypex.log"
        result = self._run(
            tmp_path,
            {
                "log_file": str(log_file),
                "logging": {
                    "console_level": "ERROR",
                    "file_level": "DEBUG",
                    "format": "CUSTOM|%(levelname)s|%(message)s",
                },
            },
        )

        assert result.exit_code == 0, result.output
        console, files = self._parent_handlers()
        assert [h.level for h in console] == [logging.ERROR]
        assert [h.baseFilename for h in files] == [str(log_file)]
        assert files[0].level == logging.DEBUG
        for handler in files:
            handler.flush()
        assert "CUSTOM|INFO|" in log_file.read_text(encoding="utf-8")
        assert get_config().get("log_file") == str(log_file)

    def test_cli_log_file_wins_over_yaml(self, tmp_path):
        cli_log = tmp_path / "cli.log"
        yaml_log = tmp_path / "yaml.log"

        result = self._run(
            tmp_path, {"log_file": str(yaml_log)}, group_args=("--log-file", str(cli_log))
        )

        assert result.exit_code == 0, result.output
        _, files = self._parent_handlers()
        assert [h.baseFilename for h in files] == [str(cli_log)]
        assert not yaml_log.exists()
        assert get_config().get("log_file") == str(cli_log)

    def test_cli_verbose_wins_over_yaml_console_level(self, tmp_path):
        import logging

        result = self._run(
            tmp_path, {"logging": {"console_level": "ERROR"}}, group_args=("--verbose",)
        )

        assert result.exit_code == 0, result.output
        console, _ = self._parent_handlers()
        assert [h.level for h in console] == [logging.DEBUG]
        assert get_config().get("verbose") is True

    def test_console_format_defaults_to_warning_without_yaml_level(self, tmp_path):
        import logging

        result = CliRunner().invoke(main, ["analyze", str(_mini_project(tmp_path))])

        assert result.exit_code == 0, result.output
        console, _ = self._parent_handlers()
        assert [h.level for h in console] == [logging.WARNING]

    def test_yaml_console_level_wins_over_console_format_default(self, tmp_path):
        import logging

        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"logging": {"console_level": "ERROR"}}), encoding="utf-8")

        result = CliRunner().invoke(main, ["analyze", str(_mini_project(tmp_path)), "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        console, _ = self._parent_handlers()
        assert [h.level for h in console] == [logging.ERROR]

    def test_null_values_in_logging_section_are_ignored(self, tmp_path):
        result = self._run(tmp_path, {"logging": {"format": None, "console_level": None}})

        assert result.exit_code == 0, result.output
        assert get_config().get("logging.format") is not None


class TestOutputRequiredFailFast:
    @pytest.mark.parametrize("output_format", ["json", "html", "sarif", "junit"])
    def test_missing_output_fails_before_analysis(self, tmp_path, output_format):
        with patch("pypex.cli._run_analysis") as run_analysis:
            result = CliRunner().invoke(
                main, ["analyze", str(_mini_project(tmp_path)), "-f", output_format]
            )

        assert result.exit_code == 1
        assert "requiere especificar --output" in result.output
        run_analysis.assert_not_called()

    def test_missing_output_does_not_touch_global_config(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"format": "json", "verbosity": "quiet"}), encoding="utf-8")

        result = CliRunner().invoke(main, ["analyze", str(_mini_project(tmp_path)), "-c", str(cfg)])

        assert result.exit_code == 1
        assert "requiere especificar --output" in result.output
        assert get_config().get("verbosity") is None

    def test_output_from_config_file_satisfies_requirement(self, tmp_path):
        out = tmp_path / "r.json"
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"format": "json", "output_path": str(out)}), "utf-8")

        result = CliRunner().invoke(main, ["analyze", str(_mini_project(tmp_path)), "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        assert out.exists()


class TestMaxFileSizeOption:
    @pytest.mark.parametrize("value", ["0", "-5"])
    def test_non_positive_values_are_usage_errors(self, tmp_path, value):
        result = CliRunner().invoke(
            main, ["analyze", str(_mini_project(tmp_path)), "--max-file-size", value]
        )

        assert result.exit_code == 2
        assert "--max-file-size" in result.output

    def test_positive_value_is_accepted(self, tmp_path):
        result = CliRunner().invoke(
            main, ["analyze", str(_mini_project(tmp_path)), "--max-file-size", "1"]
        )

        # El único archivo supera 1 byte: se excluye, pero la opción es válida
        assert result.exit_code == 1
        assert "No se encontraron archivos Python" in result.output


class TestInvalidIgnorePatternCli:
    def test_invalid_ignore_pattern_is_click_error(self, tmp_path):
        result = CliRunner().invoke(
            main, ["analyze", str(_mini_project(tmp_path)), "--ignore", "[z-a].py"]
        )

        assert result.exit_code == 1
        assert "Patrón de exclusión inválido '[z-a].py'" in result.output
        assert "Error durante el análisis" not in result.output

    def test_invalid_ignore_pattern_from_config_file(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"ignore_patterns": ["[z-a]"]}), encoding="utf-8")

        result = CliRunner().invoke(main, ["analyze", str(_mini_project(tmp_path)), "-c", str(cfg)])

        assert result.exit_code == 1
        assert "Patrón de exclusión inválido '[z-a]'" in result.output


class TestThresholdsCommandOptions:
    @pytest.fixture(autouse=True)
    def _plain_output(self, monkeypatch):
        monkeypatch.setattr(
            "pypex.cli.get_presentation_service", lambda: FallbackPresentationService()
        )

    def test_default_profile_is_normal(self):
        result = CliRunner().invoke(main, ["thresholds"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: normal" in result.output

    @pytest.mark.parametrize("profile", ["strict", "permissive"])
    def test_cli_profile_is_shown_and_applied(self, profile):
        result = CliRunner().invoke(main, ["thresholds", "--thresholds-profile", profile])

        assert result.exit_code == 0, result.output
        assert f"Perfil activo: {profile}" in result.output
        assert get_threshold_config().active_profile == profile

    def test_profile_from_config_file(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"thresholds_profile": "permissive"}), encoding="utf-8")

        result = CliRunner().invoke(main, ["thresholds", "--config", str(cfg)])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: permissive" in result.output

    def test_cli_profile_wins_over_config_file(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"thresholds_profile": "permissive"}), encoding="utf-8")

        result = CliRunner().invoke(main, ["thresholds", "-c", str(cfg), "-t", "strict"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: strict" in result.output

    def test_custom_thresholds_from_config_file_are_shown(self, tmp_path, monkeypatch):
        # Otros tests sustituyen el singleton de ConfigService: que ThresholdConfig
        # vuelva a resolverlo en lugar de usar una instancia antigua cacheada
        monkeypatch.setattr(get_threshold_config(), "_config_service", None)
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(
            yaml.safe_dump(
                {"thresholds": {"cyclomatic_complexity": {"low": 111, "medium": 222, "high": 333}}}
            ),
            encoding="utf-8",
        )

        result = CliRunner().invoke(main, ["thresholds", "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        assert "Bajo: 111.0" in result.output
        assert "Alto: 333.0" in result.output

    def test_invalid_profile_in_config_file_is_rejected(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"thresholds_profile": "extreme"}), encoding="utf-8")

        result = CliRunner().invoke(main, ["thresholds", "-c", str(cfg)])

        assert result.exit_code == 1
        assert "Perfil de umbrales inválido: 'extreme'" in result.output

    def test_invalid_config_types_are_rejected(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"thresholds": ["x"]}), encoding="utf-8")

        result = CliRunner().invoke(main, ["thresholds", "-c", str(cfg)])

        assert result.exit_code == 1
        assert "Configuración inválida" in result.output

    def test_plain_footer_lists_all_bands(self):
        result = CliRunner().invoke(main, ["thresholds"])

        assert "medio..alto: Alta" in result.output
        assert ">= alto: Muy Alta" in result.output
        assert "github.com/APenalba/pypex" in result.output

    def test_reads_public_active_profile(self):
        with patch("pypex.cli.get_threshold_config") as get_cfg:
            get_cfg.return_value.active_profile = "strict"
            get_cfg.return_value.get_thresholds.return_value = {
                "low": 1,
                "medium": 2,
                "high": 3,
            }
            del get_cfg.return_value._active_profile
            result = CliRunner().invoke(main, ["thresholds", "-t", "strict"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: strict" in result.output


class TestThresholdsRichFooter:
    def test_rich_footer_lists_high_band_and_new_url(self):
        result = CliRunner().invoke(main, ["thresholds"], env={"COLUMNS": "200"})

        assert result.exit_code == 0, result.output
        text = " ".join(result.output.split())
        assert "Desde el umbral medio hasta el alto (Alta)" in text
        assert "Desde el umbral alto (Muy Alta)" in text
        assert "APenalba/pypex" in text


class TestRepositoryUrls:
    def test_no_stale_repository_urls(self):
        import inspect

        import pypex.cli as cli_module

        source = inspect.getsource(cli_module)
        assert "APenalba/TFG" not in source
        assert source.count("https://github.com/APenalba/pypex") == 3

    def test_main_help_points_to_pypex_repository(self):
        result = CliRunner().invoke(main, ["--help"])

        assert "https://github.com/APenalba/pypex" in result.output

    def test_output_help_mentions_required_formats(self):
        result = CliRunner().invoke(main, ["analyze", "--help"], env={"COLUMNS": "200"})

        text = " ".join(result.output.split())
        assert "Obligatorio con los formatos html, json, sarif y junit" in text
        assert "markdown" in text


class TestSarifAndMarkdownFormats:
    """``-f sarif`` exige ``--output``; ``-f markdown`` va a stdout si no lo hay."""

    def test_format_choice_lists_new_formats(self):
        from pypex.cli import _FORMATS

        assert _FORMATS == ("html", "json", "console", "sarif", "markdown", "junit")

    def test_sarif_writes_valid_sarif_log(self, tmp_path):
        out = tmp_path / "pypex.sarif"

        result = CliRunner().invoke(
            main, ["analyze", str(_mini_project(tmp_path)), "-f", "sarif", "-o", str(out)]
        )

        assert result.exit_code == 0, result.output
        log = json.loads(out.read_text(encoding="utf-8"))
        assert log["version"] == "2.1.0"
        assert log["runs"][0]["tool"]["driver"]["name"].lower() == "pypex"
        assert "Formato: SARIF" in result.output

    def test_markdown_without_output_prints_only_markdown_to_stdout(self, tmp_path):
        result = CliRunner().invoke(
            main, ["analyze", str(_mini_project(tmp_path)), "-f", "markdown"]
        )

        assert result.exit_code == 0, result.output
        assert result.stdout.lstrip().startswith("#")
        assert "PyPex" in result.stdout
        assert "Reporte generado" not in result.stdout
        assert not list(tmp_path.glob("*.md"))

    def test_markdown_stdout_matches_reporter_output(self, tmp_path):
        from pypex.reporters.markdown_reporter import MarkdownReporter

        captured = {}
        original = MarkdownReporter.build_markdown

        def spy(self, results):
            captured["text"] = original(self, results)
            return captured["text"]

        with patch.object(MarkdownReporter, "build_markdown", spy):
            result = CliRunner().invoke(
                main, ["analyze", str(_mini_project(tmp_path)), "-f", "markdown"]
            )

        assert result.exit_code == 0, result.output
        assert result.stdout.rstrip("\n") == captured["text"].rstrip("\n")

    def test_markdown_with_output_writes_file(self, tmp_path):
        out = tmp_path / "summary.md"

        result = CliRunner().invoke(
            main, ["analyze", str(_mini_project(tmp_path)), "-f", "markdown", "-o", str(out)]
        )

        assert result.exit_code == 0, result.output
        content = out.read_text(encoding="utf-8")
        assert content.lstrip().startswith("#")
        assert content not in result.stdout
        assert "Formato: MARKDOWN" in result.output

    def test_markdown_stdout_uses_warning_console_logging(self, tmp_path):
        import logging

        result = CliRunner().invoke(
            main, ["analyze", str(_mini_project(tmp_path)), "-f", "markdown"]
        )

        assert result.exit_code == 0, result.output
        console = [
            h for h in logging.getLogger("pypex").handlers if not isinstance(h, logging.FileHandler)
        ]
        assert [h.level for h in console] == [logging.WARNING]

    def test_markdown_format_from_config_file_prints_to_stdout(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(yaml.safe_dump({"output_format": "markdown"}), encoding="utf-8")

        result = CliRunner().invoke(main, ["analyze", str(_mini_project(tmp_path)), "-c", str(cfg)])

        assert result.exit_code == 0, result.output
        assert result.stdout.lstrip().startswith("#")

    def test_markdown_report_errors_are_click_errors(self, tmp_path):
        with patch(
            "pypex.reporters.markdown_reporter.MarkdownReporter.build_markdown",
            side_effect=RuntimeError("boom"),
        ):
            result = CliRunner().invoke(
                main, ["analyze", str(_mini_project(tmp_path)), "-f", "markdown"]
            )

        assert result.exit_code == 1
        assert "Error al generar reporte markdown: boom" in result.output


# --- Puertas de calidad y búsqueda automática de configuración -----------------------

# ``parameter_count`` (umbrales normal: low 3, medium 5, high 7) fija el nivel exacto
# de cada función: 2 parámetros -> Baja, 4 -> Media, 6 -> Alta y 8 -> Muy alta.
_CLEAN_SOURCE = "def add(a, b):\n    return a + b\n"
_LEVEL_SOURCES = {
    "medium": "def four(a, b, c, d):\n    return a\n",
    "high": "def six(a, b, c, d, e, f):\n    return a\n",
    "very_high": "def eight(a, b, c, d, e, f, g, h):\n    return a\n",
}
_BROKEN_SOURCE = "def broken(:\n    pass\n"


def _gate_project(tmp_path, *sources: str):
    """Proyecto en ``tmp_path/repo/src`` acotado por un ``.git`` (sin configs ajenas)."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    src = repo / "src"
    src.mkdir()
    for index, source in enumerate((_CLEAN_SOURCE, *sources)):
        (src / f"mod_{index}.py").write_text(source, encoding="utf-8")
    return src


def _run_analyze(*args: str):
    return CliRunner().invoke(main, ["analyze", "--verbosity", "quiet", *args])


class TestFailOnGate:
    @pytest.mark.parametrize(
        ("entity_level", "fail_on", "expected_exit"),
        [
            ("medium", "medium", 1),
            ("medium", "high", 0),
            ("medium", "very_high", 0),
            ("high", "medium", 1),
            ("high", "high", 1),
            ("high", "very_high", 0),
            ("very_high", "medium", 1),
            ("very_high", "high", 1),
            ("very_high", "very_high", 1),
        ],
    )
    def test_exit_code_follows_level(self, tmp_path, entity_level, fail_on, expected_exit):
        src = _gate_project(tmp_path, _LEVEL_SOURCES[entity_level])

        result = _run_analyze(str(src), "--fail-on", fail_on)

        assert result.exit_code == expected_exit, result.output

    @pytest.mark.parametrize("fail_on", ["medium", "high", "very_high"])
    def test_clean_project_passes(self, tmp_path, fail_on):
        result = _run_analyze(str(_gate_project(tmp_path)), "--fail-on", fail_on)

        assert result.exit_code == 0, result.output
        assert "Puertas de calidad" not in result.stderr

    def test_failure_summary_goes_to_stderr(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        result = _run_analyze(str(src), "--fail-on", "high")

        assert result.exit_code == 1
        assert "Puertas de calidad no superadas" in result.stderr
        assert "--fail-on high: 1 entidad(es)" in result.stderr
        assert "eight (parameter_count = 8) mod_1.py:1" in result.stderr
        assert "Puertas de calidad" not in result.stdout
        # El reporte se genera igualmente
        assert "Calidad" in result.stdout

    def test_choice_is_case_insensitive(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["high"])

        result = _run_analyze(str(src), "--fail-on", "HIGH")

        assert result.exit_code == 1
        assert "--fail-on high" in result.stderr

    def test_invalid_choice_is_usage_error(self, tmp_path):
        result = _run_analyze(str(_gate_project(tmp_path)), "--fail-on", "extreme")

        assert result.exit_code == 2
        assert "extreme" in result.output

    def test_excluded_metrics_do_not_fail(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        result = _run_analyze(str(src), "--fail-on", "medium", "-x", "parameter_count")

        assert result.exit_code == 0, result.output

    def test_threshold_profile_is_respected(self, tmp_path):
        # permissive escala los umbrales x1.5: 6 parámetros < medium (7.5)
        src = _gate_project(tmp_path, _LEVEL_SOURCES["high"])

        assert _run_analyze(str(src), "--fail-on", "high", "-t", "permissive").exit_code == 0
        assert _run_analyze(str(src), "--fail-on", "high", "-t", "normal").exit_code == 1

    def test_lists_at_most_five_entities(self, tmp_path):
        sources = [f"def f{i}(a, b, c, d, e, f, g, h):\n    return a\n" for i in range(7)]
        src = _gate_project(tmp_path, *sources)

        result = _run_analyze(str(src), "--fail-on", "very_high")

        assert result.exit_code == 1
        assert "7 entidad(es)" in result.stderr
        assert result.stderr.count("(parameter_count = 8)") == 5
        assert "... y 2 más" in result.stderr

    def test_entity_reported_once_across_metrics(self, tmp_path):
        source = (
            "def busy(a, b, c, d, e, f, g, h):\n"
            + "".join(f"    if a == {i}:\n        return {i}\n" for i in range(60))
            + "    return a\n"
        )
        src = _gate_project(tmp_path, source)

        result = _run_analyze(str(src), "--fail-on", "very_high")

        assert result.exit_code == 1
        assert "1 entidad(es)" in result.stderr
        assert result.stderr.count("busy (") == 1

    def test_report_file_is_written_before_failing(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])
        out = tmp_path / "report.json"

        result = _run_analyze(str(src), "--fail-on", "high", "-f", "json", "-o", str(out))

        assert result.exit_code == 1
        assert json.loads(out.read_text(encoding="utf-8"))["files"]

    def test_non_finite_values_are_not_alerts(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        with patch(
            "pypex.cli.ResultsProcessor.get_metric_scalar", return_value=float("inf")
        ) as scalar:
            result = _run_analyze(str(src), "--fail-on", "medium")

        assert scalar.called
        assert result.exit_code == 0, result.output


class TestMinScoreGate:
    def test_score_below_minimum_fails(self, tmp_path):
        # 1 de 2 entidades con problemas -> 50
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        result = _run_analyze(str(src), "--min-score", "60")

        assert result.exit_code == 1
        assert "--min-score 60: la puntuación de calidad (50.0) es inferior" in result.stderr

    @pytest.mark.parametrize("min_score", ["0", "50", "49.9"])
    def test_score_at_or_above_minimum_passes(self, tmp_path, min_score):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        result = _run_analyze(str(src), "--min-score", min_score)

        assert result.exit_code == 0, result.output

    def test_perfect_score_passes_min_100(self, tmp_path):
        result = _run_analyze(str(_gate_project(tmp_path)), "--min-score", "100")

        assert result.exit_code == 0, result.output

    def test_strict_profile_uses_advanced_score(self, tmp_path):
        # strict (x0.7): 4 parámetros >= medium (3.5) -> Alta, peso 0.5 -> 75
        src = _gate_project(tmp_path, _LEVEL_SOURCES["medium"])

        failing = _run_analyze(str(src), "-t", "strict", "--min-score", "80")
        passing = _run_analyze(str(src), "-t", "strict", "--min-score", "75")

        assert failing.exit_code == 1
        assert "(75.0)" in failing.stderr
        assert passing.exit_code == 0, passing.output

    @pytest.mark.parametrize("value", ["-1", "100.5", "abc"])
    def test_out_of_range_is_usage_error(self, tmp_path, value):
        result = _run_analyze(str(_gate_project(tmp_path)), "--min-score", value)

        assert result.exit_code == 2

    def test_non_finite_score_fails(self, tmp_path):
        with patch("pypex.cli._quality_score", return_value=float("nan")):
            result = _run_analyze(str(_gate_project(tmp_path)), "--min-score", "0")

        assert result.exit_code == 1
        assert "(N/D)" in result.stderr


class TestStrictParseGate:
    def test_broken_file_fails(self, tmp_path):
        src = _gate_project(tmp_path, _BROKEN_SOURCE)

        result = _run_analyze(str(src), "--strict-parse")

        assert result.exit_code == 1
        assert "--strict-parse: 1 archivo(s) no se pudieron analizar" in result.stderr
        assert "mod_1.py" in result.stderr

    def test_broken_file_passes_without_flag(self, tmp_path):
        result = _run_analyze(str(_gate_project(tmp_path, _BROKEN_SOURCE)))

        assert result.exit_code == 0, result.output

    def test_valid_project_passes(self, tmp_path):
        result = _run_analyze(str(_gate_project(tmp_path)), "--strict-parse")

        assert result.exit_code == 0, result.output

    def test_analysis_warnings_fail(self, tmp_path):
        from pypex.core.results import AnalysisError, ErrorSeverity

        warning = AnalysisError(
            message="aviso de prueba", severity=ErrorSeverity.WARNING, component="test"
        )
        with patch(
            "pypex.core.results.ProjectAnalysisResult.get_all_errors", return_value=[warning]
        ):
            result = _run_analyze(str(_gate_project(tmp_path)), "--strict-parse")

        assert result.exit_code == 1
        assert "0 archivo(s)" in result.stderr
        assert "1 error(es)" in result.stderr
        assert "aviso de prueba" in result.stderr


class TestCombinedGates:
    def test_all_failures_are_reported_together(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"], _BROKEN_SOURCE)

        result = _run_analyze(str(src), "--fail-on", "high", "--min-score", "90", "--strict-parse")

        assert result.exit_code == 1
        assert "--fail-on high" in result.stderr
        assert "--min-score 90" in result.stderr
        assert "--strict-parse" in result.stderr

    def test_no_gates_never_fail(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"], _BROKEN_SOURCE)

        result = _run_analyze(str(src))

        assert result.exit_code == 0, result.output
        assert "Puertas de calidad" not in result.stderr

    def test_gates_are_not_evaluated_when_disabled(self, tmp_path):
        with (
            patch("pypex.cli._quality_score") as score,
            patch("pypex.cli._entities_at_level") as entities,
        ):
            result = _run_analyze(str(_gate_project(tmp_path)))

        assert result.exit_code == 0, result.output
        score.assert_not_called()
        entities.assert_not_called()


class TestGateConfigPrecedence:
    """CLI > archivo de configuración > desactivadas."""

    @staticmethod
    def _config(tmp_path, data):
        path = tmp_path / "gates.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return str(path)

    def test_fail_on_from_config(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["high"])
        cfg = self._config(tmp_path, {"fail_on": "high"})

        result = _run_analyze(str(src), "-c", cfg)

        assert result.exit_code == 1
        assert "--fail-on high" in result.stderr

    def test_fail_on_from_config_is_case_insensitive(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["high"])
        cfg = self._config(tmp_path, {"fail_on": "HIGH"})

        assert _run_analyze(str(src), "-c", cfg).exit_code == 1

    @pytest.mark.parametrize(
        ("config_level", "cli_level", "expected_exit"),
        [("very_high", "high", 1), ("high", "very_high", 0), ("medium", "very_high", 0)],
    )
    def test_cli_fail_on_overrides_config(self, tmp_path, config_level, cli_level, expected_exit):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["high"])
        cfg = self._config(tmp_path, {"fail_on": config_level})

        result = _run_analyze(str(src), "-c", cfg, "--fail-on", cli_level)

        assert result.exit_code == expected_exit, result.output

    def test_min_score_from_config(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        assert (
            _run_analyze(str(src), "-c", self._config(tmp_path, {"min_score": 60})).exit_code == 1
        )
        assert (
            _run_analyze(str(src), "-c", self._config(tmp_path, {"min_score": 50})).exit_code == 0
        )

    def test_cli_min_score_overrides_config(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])
        cfg = self._config(tmp_path, {"min_score": 60.5})

        assert _run_analyze(str(src), "-c", cfg, "--min-score", "40").exit_code == 0
        stricter = _run_analyze(
            str(src), "-c", self._config(tmp_path, {"min_score": 10}), "--min-score", "60"
        )
        assert stricter.exit_code == 1

    def test_strict_parse_from_config(self, tmp_path):
        src = _gate_project(tmp_path, _BROKEN_SOURCE)
        cfg = self._config(tmp_path, {"strict_parse": True})

        assert _run_analyze(str(src), "-c", cfg).exit_code == 1

    def test_cli_no_strict_parse_overrides_config(self, tmp_path):
        src = _gate_project(tmp_path, _BROKEN_SOURCE)
        cfg = self._config(tmp_path, {"strict_parse": True})

        result = _run_analyze(str(src), "-c", cfg, "--no-strict-parse")

        assert result.exit_code == 0, result.output

    def test_cli_strict_parse_overrides_config_false(self, tmp_path):
        src = _gate_project(tmp_path, _BROKEN_SOURCE)
        cfg = self._config(tmp_path, {"strict_parse": False})

        assert _run_analyze(str(src), "-c", cfg, "--strict-parse").exit_code == 1

    def test_null_values_keep_gates_disabled(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"], _BROKEN_SOURCE)
        cfg = self._config(tmp_path, {"fail_on": None, "min_score": None, "strict_parse": None})

        result = _run_analyze(str(src), "-c", cfg)

        assert result.exit_code == 0, result.output

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            ({"fail_on": 3}, "'fail_on' debe ser una cadena de texto"),
            ({"fail_on": "extreme"}, "Nivel de fail_on inválido: 'extreme'"),
            ({"min_score": 150}, "'min_score' debe ser un número entre 0 y 100"),
            ({"min_score": -0.5}, "'min_score' debe ser un número entre 0 y 100"),
            ({"min_score": "80"}, "'min_score' debe ser un número entre 0 y 100"),
            ({"min_score": True}, "'min_score' debe ser un número entre 0 y 100"),
            ({"min_score": float("nan")}, "'min_score' debe ser un número entre 0 y 100"),
            ({"strict_parse": "yes"}, "'strict_parse' debe ser un booleano"),
            ({"strict_parse": 1}, "'strict_parse' debe ser un booleano"),
        ],
    )
    def test_invalid_config_values_are_rejected(self, tmp_path, data, message):
        src = _gate_project(tmp_path)

        result = _run_analyze(str(src), "-c", self._config(tmp_path, data))

        assert result.exit_code == 1
        assert message in result.output

    @pytest.mark.parametrize("value", [0, 100, 99.9])
    def test_valid_min_score_bounds(self, tmp_path, value):
        result = _run_analyze(
            str(_gate_project(tmp_path)), "-c", self._config(tmp_path, {"min_score": value})
        )

        assert result.exit_code == 0, result.output


_PYPROJECT_GATES = """\
[project]
name = "demo"

[tool.pypex]
fail_on = "high"
"""


class TestConfigAutoDiscovery:
    @pytest.fixture
    def src(self, tmp_path):
        return _gate_project(tmp_path, _LEVEL_SOURCES["high"])

    @pytest.mark.parametrize("name", [".pypex.yaml", ".pypex.yml", "pypex.yaml", "pypex.yml"])
    def test_yaml_config_in_repo_root_is_used(self, src, name):
        (src.parent / name).write_text("fail_on: high\n", encoding="utf-8")

        result = _run_analyze(str(src))

        assert result.exit_code == 1
        assert "--fail-on high" in result.stderr

    def test_config_is_found_from_single_file(self, src):
        (src.parent / ".pypex.yaml").write_text("fail_on: high\n", encoding="utf-8")

        assert _run_analyze(str(src / "mod_1.py")).exit_code == 1
        assert _run_analyze(str(src / "mod_0.py")).exit_code == 0

    def test_config_in_target_directory_is_used(self, src):
        (src / ".pypex.yaml").write_text("fail_on: high\n", encoding="utf-8")

        assert _run_analyze(str(src)).exit_code == 1

    def test_pyproject_tool_pypex_is_used(self, src):
        (src.parent / "pyproject.toml").write_text(_PYPROJECT_GATES, encoding="utf-8")

        result = _run_analyze(str(src))

        assert result.exit_code == 1
        assert "--fail-on high" in result.stderr

    def test_pyproject_without_tool_pypex_is_ignored(self, src):
        (src.parent / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")

        assert _run_analyze(str(src)).exit_code == 0

    def test_yaml_beats_pyproject_in_same_directory(self, src):
        (src.parent / "pyproject.toml").write_text(_PYPROJECT_GATES, encoding="utf-8")
        (src.parent / ".pypex.yaml").write_text("fail_on: very_high\n", encoding="utf-8")

        assert _run_analyze(str(src)).exit_code == 0

    def test_nearest_config_wins(self, src):
        (src.parent / ".pypex.yaml").write_text("fail_on: high\n", encoding="utf-8")
        (src / "pypex.yml").write_text("fail_on: very_high\n", encoding="utf-8")

        assert _run_analyze(str(src)).exit_code == 0

    def test_search_stops_at_git_root(self, tmp_path, src):
        (tmp_path / ".pypex.yaml").write_text("fail_on: high\n", encoding="utf-8")

        assert _run_analyze(str(src)).exit_code == 0

    def test_no_config_skips_discovery(self, src):
        (src.parent / ".pypex.yaml").write_text("fail_on: high\n", encoding="utf-8")

        result = _run_analyze(str(src), "--no-config")

        assert result.exit_code == 0, result.output

    def test_explicit_config_wins_over_discovery(self, tmp_path, src):
        (src.parent / ".pypex.yaml").write_text("fail_on: high\n", encoding="utf-8")
        explicit = tmp_path / "explicit.yaml"
        explicit.write_text("fail_on: very_high\n", encoding="utf-8")

        assert _run_analyze(str(src), "-c", str(explicit)).exit_code == 0
        assert _run_analyze(str(src), "-c", str(explicit), "--no-config").exit_code == 0

    def test_cli_overrides_discovered_config(self, src):
        (src.parent / ".pypex.yaml").write_text("fail_on: high\n", encoding="utf-8")

        assert _run_analyze(str(src), "--fail-on", "very_high").exit_code == 0

    def test_discovered_config_applies_other_options(self, tmp_path, src):
        out = tmp_path / "discovered.json"
        (src.parent / ".pypex.yaml").write_text(
            yaml.safe_dump({"format": "json", "output_path": str(out)}), encoding="utf-8"
        )

        result = _run_analyze(str(src))

        assert result.exit_code == 0, result.output
        assert json.loads(out.read_text(encoding="utf-8"))["files"]

    def test_invalid_discovered_config_is_an_error(self, src):
        bad = src.parent / ".pypex.yaml"
        bad.write_text("fail_on: [unclosed\n", encoding="utf-8")

        result = _run_analyze(str(src))

        assert result.exit_code == 1
        assert "Error al parsear" in result.output
        assert ".pypex.yaml" in result.output

    def test_invalid_discovered_values_are_validated(self, src):
        (src.parent / ".pypex.yaml").write_text("min_score: 500\n", encoding="utf-8")

        result = _run_analyze(str(src))

        assert result.exit_code == 1
        assert "'min_score' debe ser un número entre 0 y 100" in result.output

    def test_explicit_pyproject_config(self, tmp_path, src):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(_PYPROJECT_GATES, encoding="utf-8")

        assert _run_analyze(str(src), "-c", str(pyproject)).exit_code == 1

    def test_explicit_pyproject_without_table_is_an_error(self, tmp_path, src):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text("[project]\nname = 'demo'\n", encoding="utf-8")

        result = _run_analyze(str(src), "-c", str(pyproject))

        assert result.exit_code == 1
        assert "[tool.pypex]" in result.output

    def test_explicit_invalid_toml_is_a_parse_error(self, tmp_path, src):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text("[tool.pypex\n", encoding="utf-8")

        result = _run_analyze(str(src), "-c", str(pyproject))

        assert result.exit_code == 1
        assert "Error al parsear" in result.output


class TestLoadConfigFileToml:
    def test_load_pyproject_table(self, tmp_path):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(
            '[tool.pypex]\nthresholds_profile = "strict"\nmin_score = 80\n', encoding="utf-8"
        )

        assert load_config_file(str(pyproject)) == {"thresholds_profile": "strict", "min_score": 80}

    def test_empty_pypex_table_is_empty_config(self, tmp_path):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text("[tool.pypex]\n", encoding="utf-8")

        assert load_config_file(str(pyproject)) == {}

    def test_non_table_value_is_rejected(self, tmp_path):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text("[tool]\npypex = 3\n", encoding="utf-8")

        with pytest.raises(click.ClickException, match="debe contener un diccionario"):
            load_config_file(str(pyproject))

    def test_null_json_is_still_rejected(self, tmp_path):
        cfg = tmp_path / "pypex.json"
        cfg.write_text("null", encoding="utf-8")

        with pytest.raises(click.ClickException, match="debe contener un diccionario"):
            load_config_file(str(cfg))


class TestThresholdsConfigDiscovery:
    @pytest.fixture(autouse=True)
    def _plain_output(self, monkeypatch):
        monkeypatch.setattr(
            "pypex.cli.get_presentation_service", lambda: FallbackPresentationService()
        )

    @pytest.fixture
    def repo(self, tmp_path, monkeypatch):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "sub").mkdir()
        monkeypatch.chdir(repo / "sub")
        return repo

    def test_discovers_config_from_cwd(self, repo):
        (repo / ".pypex.yaml").write_text("thresholds_profile: strict\n", encoding="utf-8")

        result = CliRunner().invoke(main, ["thresholds"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: strict" in result.output

    def test_discovers_pyproject_from_cwd(self, repo):
        (repo / "pyproject.toml").write_text(
            '[tool.pypex]\nthresholds_profile = "permissive"\n', encoding="utf-8"
        )

        result = CliRunner().invoke(main, ["thresholds"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: permissive" in result.output

    def test_no_config_skips_discovery(self, repo):
        (repo / ".pypex.yaml").write_text("thresholds_profile: strict\n", encoding="utf-8")

        result = CliRunner().invoke(main, ["thresholds", "--no-config"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: normal" in result.output

    def test_without_config_uses_default(self, repo):
        result = CliRunner().invoke(main, ["thresholds"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: normal" in result.output

    def test_cli_profile_wins_over_discovered(self, repo):
        (repo / ".pypex.yaml").write_text("thresholds_profile: strict\n", encoding="utf-8")

        result = CliRunner().invoke(main, ["thresholds", "-t", "permissive"])

        assert result.exit_code == 0, result.output
        assert "Perfil activo: permissive" in result.output

    def test_discovered_custom_thresholds_are_shown(self, repo):
        (repo / ".pypex.yaml").write_text(
            yaml.safe_dump(
                {"thresholds": {"cyclomatic_complexity": {"low": 11, "medium": 22, "high": 33}}}
            ),
            encoding="utf-8",
        )

        result = CliRunner().invoke(main, ["thresholds"])

        assert result.exit_code == 0, result.output
        assert "Bajo: 11" in result.output


# --- Análisis en paralelo (--jobs) ----------------------------------------------------


class TestJobsOption:
    """``-j/--jobs``: CLI explícito > ``jobs`` del archivo > 1 (secuencial)."""

    @staticmethod
    def _config(tmp_path, data):
        path = tmp_path / "jobs.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return str(path)

    @staticmethod
    def _max_workers(tmp_path, *args):
        """Ejecuta ``analyze`` con el ``Analyzer`` real y devuelve su ``max_workers``."""
        from pypex.core.analyzer import Analyzer

        src = _gate_project(tmp_path)
        with patch("pypex.cli.Analyzer", wraps=Analyzer) as spy:
            result = _run_analyze(str(src), *args)
        assert result.exit_code == 0, result.output
        spy.assert_called_once()
        return spy.call_args.kwargs["max_workers"]

    def test_default_is_sequential(self, tmp_path):
        assert self._max_workers(tmp_path) == 1
        assert get_config().get("jobs") == 1

    @pytest.mark.parametrize(("flag", "value"), [("-j", 3), ("--jobs", 2), ("--jobs", 1)])
    def test_cli_value_is_passed_to_analyzer(self, tmp_path, flag, value):
        assert self._max_workers(tmp_path, flag, str(value)) == value
        assert get_config().get("jobs") == value

    def test_value_from_config_file(self, tmp_path):
        cfg = self._config(tmp_path, {"jobs": 4})

        assert self._max_workers(tmp_path, "-c", cfg) == 4

    def test_cli_overrides_config_file(self, tmp_path):
        cfg = self._config(tmp_path, {"jobs": 4})

        assert self._max_workers(tmp_path, "-c", cfg, "-j", "2") == 2

    def test_cli_one_overrides_config_file(self, tmp_path):
        cfg = self._config(tmp_path, {"jobs": 4})

        assert self._max_workers(tmp_path, "-c", cfg, "--jobs", "1") == 1

    def test_null_config_value_falls_back_to_one(self, tmp_path):
        cfg = self._config(tmp_path, {"jobs": None})

        assert self._max_workers(tmp_path, "-c", cfg) == 1

    def test_value_from_discovered_config(self, tmp_path):
        src = _gate_project(tmp_path)
        (src.parent / ".pypex.yaml").write_text("jobs: 3\n", encoding="utf-8")
        from pypex.core.analyzer import Analyzer

        with patch("pypex.cli.Analyzer", wraps=Analyzer) as spy:
            result = _run_analyze(str(src))

        assert result.exit_code == 0, result.output
        assert spy.call_args.kwargs["max_workers"] == 3

    @pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5"])
    def test_invalid_cli_values_are_usage_errors(self, tmp_path, value):
        result = _run_analyze(str(_gate_project(tmp_path)), "--jobs", value)

        assert result.exit_code == 2
        assert "--jobs" in result.output

    @pytest.mark.parametrize("value", [0, -3, True, False, "2", 1.5, [2]])
    def test_invalid_config_values_are_rejected(self, tmp_path, value):
        cfg = self._config(tmp_path, {"jobs": value})

        result = _run_analyze(str(_gate_project(tmp_path)), "-c", cfg)

        assert result.exit_code == 1
        assert "Configuración inválida" in result.output
        assert "'jobs' debe ser un entero positivo" in result.output

    def test_invalid_config_value_fails_before_analysis(self, tmp_path):
        cfg = self._config(tmp_path, {"jobs": 0})

        with patch("pypex.cli.Analyzer") as analyzer_cls:
            result = _run_analyze(str(_gate_project(tmp_path)), "-c", cfg)

        assert result.exit_code == 1
        analyzer_cls.assert_not_called()

    def test_validate_config_types_accepts_jobs(self):
        from pypex.cli import validate_config_types

        validate_config_types({"jobs": 8}, "cfg.yaml")
        validate_config_types({"jobs": None}, "cfg.yaml")

    def test_parallel_results_match_sequential(self, tmp_path):
        src = _gate_project(
            tmp_path, _LEVEL_SOURCES["medium"], _LEVEL_SOURCES["high"], _LEVEL_SOURCES["very_high"]
        )

        def files_report(*args):
            out = tmp_path / f"report{len(args)}.json"
            result = _run_analyze(str(src), "-f", "json", "-o", str(out), *args)
            assert result.exit_code == 0, result.output
            files = json.loads(out.read_text(encoding="utf-8"))["files"]
            for entry in files.values():
                entry["file_info"].pop("analysis_time_ms", None)
            return files

        assert files_report("--jobs", "3") == files_report()

    def test_parallel_analysis_still_applies_gates(self, tmp_path):
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        result = _run_analyze(str(src), "-j", "2", "--fail-on", "very_high")

        assert result.exit_code == 1
        assert "eight (parameter_count = 8) mod_1.py:1" in result.stderr

    def test_help_documents_option(self):
        result = CliRunner().invoke(main, ["analyze", "--help"])

        assert "-j, --jobs N" in result.output
        assert "--sarif-min-level" in result.output
        assert "--junit-min-level" in result.output


# --- Nivel mínimo del reporte SARIF (--sarif-min-level) -------------------------------


class TestSarifMinLevelOption:
    """``--sarif-min-level``: filtra los resultados de métricas del reporte SARIF."""

    @staticmethod
    def _levels_project(tmp_path):
        return _gate_project(
            tmp_path, _LEVEL_SOURCES["medium"], _LEVEL_SOURCES["high"], _LEVEL_SOURCES["very_high"]
        )

    @staticmethod
    def _sarif(tmp_path, *args):
        """Ejecuta ``-f sarif`` (solo ``parameter_count``) y devuelve el run del log."""
        out = tmp_path / "pypex.sarif"
        src = TestSarifMinLevelOption._levels_project(tmp_path)
        result = _run_analyze(
            str(src), "-f", "sarif", "-o", str(out), "-m", "parameter_count", *args
        )
        assert result.exit_code == 0, result.output
        return json.loads(out.read_text(encoding="utf-8"))["runs"][0]

    @staticmethod
    def _result_levels(run):
        return sorted(
            result["level"]
            for result in run["results"]
            if result["ruleId"] == "pypex/parameter_count"
        )

    def test_default_reports_from_medium(self, tmp_path):
        run = self._sarif(tmp_path)

        assert run["properties"]["minLevel"] == "medium"
        assert self._result_levels(run) == ["error", "note", "warning"]

    @pytest.mark.parametrize(
        ("level", "expected"),
        [
            ("medium", ["error", "note", "warning"]),
            ("high", ["error", "warning"]),
            ("very_high", ["error"]),
        ],
    )
    def test_level_filters_results(self, tmp_path, level, expected):
        run = self._sarif(tmp_path, "--sarif-min-level", level)

        assert run["properties"]["minLevel"] == level
        assert self._result_levels(run) == expected

    def test_choice_is_case_insensitive(self, tmp_path):
        run = self._sarif(tmp_path, "--sarif-min-level", "HIGH")

        assert run["properties"]["minLevel"] == "high"

    @pytest.mark.parametrize("value", ["low", "critical", ""])
    def test_invalid_choice_is_usage_error(self, tmp_path, value):
        result = _run_analyze(
            str(_gate_project(tmp_path)),
            "-f",
            "sarif",
            "-o",
            str(tmp_path / "x.sarif"),
            "--sarif-min-level",
            value,
        )

        assert result.exit_code == 2
        assert "--sarif-min-level" in result.output

    def test_value_from_config_file(self, tmp_path):
        cfg = tmp_path / "sarif.yaml"
        cfg.write_text("sarif_min_level: very_high\n", encoding="utf-8")

        run = self._sarif(tmp_path, "-c", str(cfg))

        assert run["properties"]["minLevel"] == "very_high"

    def test_config_value_is_case_insensitive(self, tmp_path):
        cfg = tmp_path / "sarif.yaml"
        cfg.write_text("sarif_min_level: High\n", encoding="utf-8")

        assert self._sarif(tmp_path, "-c", str(cfg))["properties"]["minLevel"] == "high"

    def test_cli_overrides_config_file(self, tmp_path):
        cfg = tmp_path / "sarif.yaml"
        cfg.write_text("sarif_min_level: very_high\n", encoding="utf-8")

        run = self._sarif(tmp_path, "-c", str(cfg), "--sarif-min-level", "medium")

        assert run["properties"]["minLevel"] == "medium"

    @pytest.mark.parametrize(
        ("value", "message"),
        [
            ("low", "Nivel de sarif_min_level inválido"),
            (3, "'sarif_min_level' debe ser una cadena de texto"),
        ],
    )
    def test_invalid_config_values_are_rejected(self, tmp_path, value, message):
        cfg = tmp_path / "sarif.yaml"
        cfg.write_text(yaml.safe_dump({"sarif_min_level": value}), encoding="utf-8")

        result = _run_analyze(
            str(_gate_project(tmp_path)),
            "-f",
            "sarif",
            "-o",
            str(tmp_path / "x.sarif"),
            "-c",
            str(cfg),
        )

        assert result.exit_code == 1
        assert message in result.output

    def test_ignored_with_other_formats(self, tmp_path):
        import pypex.cli as cli_module

        out = tmp_path / "report.json"
        with patch.object(cli_module.logger, "warning") as warning:
            result = _run_analyze(
                str(_gate_project(tmp_path)),
                "-f",
                "json",
                "-o",
                str(out),
                "--sarif-min-level",
                "high",
            )

        assert result.exit_code == 0, result.output
        assert json.loads(out.read_text(encoding="utf-8"))["files"]
        messages = [str(call.args[0]) for call in warning.call_args_list]
        assert any("--sarif-min-level solo aplica al formato sarif" in m for m in messages)

    def test_no_warning_with_sarif_format(self, tmp_path):
        import pypex.cli as cli_module

        with patch.object(cli_module.logger, "warning") as warning:
            self._sarif(tmp_path, "--sarif-min-level", "high")

        messages = [str(call.args[0]) for call in warning.call_args_list]
        assert not any("--sarif-min-level" in m for m in messages)

    def test_combines_with_jobs(self, tmp_path):
        run = self._sarif(tmp_path, "--sarif-min-level", "high", "--jobs", "2")

        assert self._result_levels(run) == ["error", "warning"]


class TestReporterOptions:
    """``_reporter_options`` solo pasa ``min_level`` al reporter SARIF."""

    @staticmethod
    def _settings(output_format, sarif_min_level, junit_min_level=None):
        from pypex.cli import _AnalysisSettings

        return _AnalysisSettings(
            output_format=output_format,
            max_file_size=1,
            thresholds_profile="normal",
            verbosity="normal",
            output="out",
            sarif_min_level=sarif_min_level,
            junit_min_level=junit_min_level,
        )

    @pytest.mark.parametrize(
        ("output_format", "level", "expected"),
        [
            ("sarif", "high", {"min_level": "high"}),
            ("sarif", None, {}),
            ("json", "high", {}),
            ("html", None, {}),
            ("markdown", "very_high", {}),
            ("junit", "high", {}),
        ],
    )
    def test_options(self, output_format, level, expected):
        from pypex.cli import _reporter_options

        assert _reporter_options(self._settings(output_format, level)) == expected

    @pytest.mark.parametrize(
        ("output_format", "sarif_level", "junit_level", "expected"),
        [
            ("junit", None, "medium", {"min_level": "medium"}),
            ("junit", "very_high", "medium", {"min_level": "medium"}),
            ("junit", "high", None, {}),
            ("junit", None, None, {}),
            ("sarif", "very_high", "medium", {"min_level": "very_high"}),
            ("json", None, "medium", {}),
            ("console", None, "high", {}),
        ],
    )
    def test_junit_options(self, output_format, sarif_level, junit_level, expected):
        from pypex.cli import _reporter_options

        settings = self._settings(output_format, sarif_level, junit_level)
        assert _reporter_options(settings) == expected

    @pytest.mark.parametrize(
        ("output_format", "expected"),
        [("sarif", "high"), ("junit", "medium"), ("json", None), ("console", None)],
    )
    def test_min_level_for(self, output_format, expected):
        settings = self._settings("json", "high", "medium")

        assert settings.min_level_for(output_format) == expected

    def test_settings_default_to_sequential_without_min_levels(self):
        settings = self._settings("json", None)

        assert settings.jobs == 1
        assert settings.sarif_min_level is None
        assert settings.junit_min_level is None


# --- Formato JUnit XML (-f junit) y --junit-min-level ---------------------------------


def _junit_failures(root):
    """Nombres de los testcases con ``<failure>`` del reporte JUnit."""
    return sorted(
        case.get("name") for case in root.iter("testcase") if case.find("failure") is not None
    )


class TestJunitFormat:
    """``-f junit``: informe JUnit XML con un testcase por entidad."""

    @staticmethod
    def _junit(tmp_path, *args, src=None):
        """Ejecuta ``-f junit`` (solo ``parameter_count``) y devuelve la raíz del XML."""
        import xml.etree.ElementTree as ET

        out = tmp_path / "reports" / "pypex-junit.xml"
        src = src or _gate_project(
            tmp_path, _LEVEL_SOURCES["medium"], _LEVEL_SOURCES["high"], _LEVEL_SOURCES["very_high"]
        )
        result = _run_analyze(
            str(src), "-f", "junit", "-o", str(out), "-m", "parameter_count", *args
        )
        assert result.exit_code == 0, result.output
        return ET.parse(out).getroot()

    def test_writes_valid_junit_xml(self, tmp_path):
        root = self._junit(tmp_path)

        assert root.tag == "testsuites"
        assert root.get("name") == "PyPex"
        suites = root.findall("testsuite")
        assert len(suites) == 4
        assert root.get("tests") == "4"
        assert sorted(case.get("name") for case in root.iter("testcase")) == [
            "add",
            "eight",
            "four",
            "six",
        ]

    def test_default_level_is_high(self, tmp_path):
        root = self._junit(tmp_path)

        assert _junit_failures(root) == ["eight", "six"]
        assert root.get("failures") == "2"
        assert root.get("errors") == "0"

    def test_format_is_case_insensitive(self, tmp_path):
        import xml.etree.ElementTree as ET

        out = tmp_path / "r.xml"
        result = _run_analyze(str(_gate_project(tmp_path)), "-f", "JUNIT", "-o", str(out))

        assert result.exit_code == 0, result.output
        assert ET.parse(out).getroot().tag == "testsuites"

    def test_parse_errors_are_junit_errors(self, tmp_path):
        root = self._junit(tmp_path, src=_gate_project(tmp_path, _BROKEN_SOURCE))

        assert root.get("errors") == "1"
        error = next(root.iter("error"))
        assert error.get("type") == "parse_error"

    def test_announces_generated_report(self, tmp_path):
        out = tmp_path / "r.xml"
        result = CliRunner().invoke(
            main, ["analyze", str(_gate_project(tmp_path)), "-f", "junit", "-o", str(out)]
        )

        assert result.exit_code == 0, result.output
        assert "Reporte generado exitosamente" in result.output
        assert "Formato: JUNIT" in result.output

    def test_missing_output_fails_before_analysis(self, tmp_path):
        with patch("pypex.cli._run_analysis") as run_analysis:
            result = _run_analyze(str(_gate_project(tmp_path)), "-f", "junit")

        assert result.exit_code == 1
        assert "Formato 'junit' requiere especificar --output/-o" in result.output
        run_analysis.assert_not_called()

    def test_format_and_output_from_config_file(self, tmp_path):
        import xml.etree.ElementTree as ET

        out = tmp_path / "cfg-junit.xml"
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text(
            yaml.safe_dump({"format": "junit", "output_path": str(out)}), encoding="utf-8"
        )

        result = _run_analyze(str(_gate_project(tmp_path)), "-c", str(cfg))

        assert result.exit_code == 0, result.output
        assert ET.parse(out).getroot().tag == "testsuites"

    def test_config_format_without_output_fails(self, tmp_path):
        cfg = tmp_path / "pypex.yaml"
        cfg.write_text("output_format: junit\n", encoding="utf-8")

        result = _run_analyze(str(_gate_project(tmp_path)), "-c", str(cfg))

        assert result.exit_code == 1
        assert "requiere especificar --output" in result.output

    def test_gates_still_apply(self, tmp_path):
        out = tmp_path / "r.xml"
        src = _gate_project(tmp_path, _LEVEL_SOURCES["very_high"])

        result = _run_analyze(str(src), "-f", "junit", "-o", str(out), "--fail-on", "very_high")

        assert result.exit_code == 1
        assert out.exists()

    def test_reporter_error_is_clean_click_error(self, tmp_path):
        with patch(
            "pypex.reporters.junit_reporter.JUnitReporter.to_xml",
            side_effect=RuntimeError("boom"),
        ):
            result = _run_analyze(
                str(_gate_project(tmp_path)), "-f", "junit", "-o", str(tmp_path / "r.xml")
            )

        assert result.exit_code == 1
        assert "Error al generar reporte junit: boom" in result.output

    def test_help_documents_format(self):
        result = CliRunner().invoke(main, ["analyze", "--help"])

        assert "junit" in result.output
        assert "pypex analyze -f junit" in result.output


class TestJunitMinLevelOption:
    """``--junit-min-level``: nivel mínimo de los testcases fallidos del reporte JUnit."""

    _junit = staticmethod(TestJunitFormat._junit)

    @pytest.mark.parametrize(
        ("level", "expected"),
        [
            ("medium", ["eight", "four", "six"]),
            ("high", ["eight", "six"]),
            ("very_high", ["eight"]),
        ],
    )
    def test_level_filters_failures(self, tmp_path, level, expected):
        root = self._junit(tmp_path, "--junit-min-level", level)

        assert _junit_failures(root) == expected
        assert root.get("failures") == str(len(expected))

    def test_failure_message_names_level(self, tmp_path):
        root = self._junit(tmp_path, "--junit-min-level", "medium")

        messages = [failure.get("message") for failure in root.iter("failure")]
        assert messages and all("nivel media o superior" in m for m in messages)

    def test_choice_is_case_insensitive(self, tmp_path):
        root = self._junit(tmp_path, "--junit-min-level", "VERY_HIGH")

        assert _junit_failures(root) == ["eight"]

    @pytest.mark.parametrize("value", ["low", "critical", ""])
    def test_invalid_choice_is_usage_error(self, tmp_path, value):
        result = _run_analyze(
            str(_gate_project(tmp_path)),
            "-f",
            "junit",
            "-o",
            str(tmp_path / "x.xml"),
            "--junit-min-level",
            value,
        )

        assert result.exit_code == 2
        assert "--junit-min-level" in result.output

    def test_value_from_config_file(self, tmp_path):
        cfg = tmp_path / "junit.yaml"
        cfg.write_text("junit_min_level: medium\n", encoding="utf-8")

        root = self._junit(tmp_path, "-c", str(cfg))

        assert _junit_failures(root) == ["eight", "four", "six"]

    def test_config_value_is_case_insensitive(self, tmp_path):
        cfg = tmp_path / "junit.yaml"
        cfg.write_text("junit_min_level: Very_High\n", encoding="utf-8")

        assert _junit_failures(self._junit(tmp_path, "-c", str(cfg))) == ["eight"]

    def test_cli_overrides_config_file(self, tmp_path):
        cfg = tmp_path / "junit.yaml"
        cfg.write_text("junit_min_level: very_high\n", encoding="utf-8")

        root = self._junit(tmp_path, "-c", str(cfg), "--junit-min-level", "medium")

        assert _junit_failures(root) == ["eight", "four", "six"]

    def test_null_config_value_keeps_default(self, tmp_path):
        cfg = tmp_path / "junit.yaml"
        cfg.write_text("junit_min_level: null\n", encoding="utf-8")

        assert _junit_failures(self._junit(tmp_path, "-c", str(cfg))) == ["eight", "six"]

    def test_sarif_min_level_does_not_affect_junit(self, tmp_path):
        import pypex.cli as cli_module

        with patch.object(cli_module.logger, "warning") as warning:
            root = self._junit(tmp_path, "--sarif-min-level", "medium")

        assert _junit_failures(root) == ["eight", "six"]
        messages = [str(call.args[0]) for call in warning.call_args_list]
        assert any("--sarif-min-level solo aplica al formato sarif" in m for m in messages)
        assert not any("--junit-min-level" in m for m in messages)

    def test_junit_min_level_does_not_affect_sarif(self, tmp_path):
        import pypex.cli as cli_module

        with patch.object(cli_module.logger, "warning") as warning:
            run = TestSarifMinLevelOption._sarif(tmp_path, "--junit-min-level", "very_high")

        assert run["properties"]["minLevel"] == "medium"
        messages = [str(call.args[0]) for call in warning.call_args_list]
        assert any("--junit-min-level solo aplica al formato junit" in m for m in messages)
        assert not any("--sarif-min-level" in m for m in messages)

    @pytest.mark.parametrize(
        ("value", "message"),
        [
            ("low", "Nivel de junit_min_level inválido: 'low'"),
            ("critical", "Nivel de junit_min_level inválido"),
            (3, "'junit_min_level' debe ser una cadena de texto"),
            (True, "'junit_min_level' debe ser una cadena de texto"),
            (["high"], "'junit_min_level' debe ser una cadena de texto"),
        ],
    )
    def test_invalid_config_values_are_rejected(self, tmp_path, value, message):
        cfg = tmp_path / "junit.yaml"
        cfg.write_text(yaml.safe_dump({"junit_min_level": value}), encoding="utf-8")

        result = _run_analyze(
            str(_gate_project(tmp_path)),
            "-f",
            "junit",
            "-o",
            str(tmp_path / "x.xml"),
            "-c",
            str(cfg),
        )

        assert result.exit_code == 1
        assert message in result.output
        assert "Traceback" not in result.output

    def test_invalid_config_value_rejected_with_other_formats(self, tmp_path):
        cfg = tmp_path / "junit.yaml"
        cfg.write_text("junit_min_level: low\n", encoding="utf-8")

        result = _run_analyze(str(_gate_project(tmp_path)), "-c", str(cfg))

        assert result.exit_code == 1
        assert "Nivel de junit_min_level inválido" in result.output

    @pytest.mark.parametrize("output_format", ["json", "sarif", "html"])
    def test_ignored_with_other_formats(self, tmp_path, output_format):
        import pypex.cli as cli_module

        out = tmp_path / f"report.{output_format}"
        with patch.object(cli_module.logger, "warning") as warning:
            result = _run_analyze(
                str(_gate_project(tmp_path)),
                "-f",
                output_format,
                "-o",
                str(out),
                "--junit-min-level",
                "high",
            )

        assert result.exit_code == 0, result.output
        assert out.exists()
        messages = [str(call.args[0]) for call in warning.call_args_list]
        assert any(
            f"--junit-min-level solo aplica al formato junit; se ignora con '{output_format}'" in m
            for m in messages
        )

    def test_ignored_with_console_format(self, tmp_path):
        import pypex.cli as cli_module

        with patch.object(cli_module.logger, "warning") as warning:
            result = _run_analyze(str(_gate_project(tmp_path)), "--junit-min-level", "high")

        assert result.exit_code == 0, result.output
        messages = [str(call.args[0]) for call in warning.call_args_list]
        assert any("--junit-min-level solo aplica al formato junit" in m for m in messages)

    def test_no_warning_with_junit_format(self, tmp_path):
        import pypex.cli as cli_module

        with patch.object(cli_module.logger, "warning") as warning:
            self._junit(tmp_path, "--junit-min-level", "high")

        messages = [str(call.args[0]) for call in warning.call_args_list]
        assert not any("min-level" in m for m in messages)

    def test_reporter_receives_min_level(self, tmp_path):
        from pypex.reporters import JUnitReporter, ReporterRegistry

        out = tmp_path / "r.xml"
        with patch.dict(ReporterRegistry._registry, {"junit": Mock(wraps=JUnitReporter)}):
            reporter_cls = ReporterRegistry._registry["junit"]
            result = _run_analyze(
                str(_gate_project(tmp_path)),
                "-f",
                "junit",
                "-o",
                str(out),
                "--junit-min-level",
                "very_high",
            )

        assert result.exit_code == 0, result.output
        reporter_cls.assert_called_once_with(out, min_level="very_high")

    def test_reporter_default_without_level(self, tmp_path):
        from pypex.reporters import JUnitReporter, ReporterRegistry

        out = tmp_path / "r.xml"
        with patch.dict(ReporterRegistry._registry, {"junit": Mock(wraps=JUnitReporter)}):
            reporter_cls = ReporterRegistry._registry["junit"]
            result = _run_analyze(str(_gate_project(tmp_path)), "-f", "junit", "-o", str(out))

        assert result.exit_code == 0, result.output
        reporter_cls.assert_called_once_with(out)

    def test_combines_with_jobs(self, tmp_path):
        root = self._junit(tmp_path, "--junit-min-level", "medium", "--jobs", "2")

        assert _junit_failures(root) == ["eight", "four", "six"]

    def test_help_documents_option(self):
        result = CliRunner().invoke(main, ["analyze", "--help"])

        assert "--junit-min-level" in result.output
        assert "Solo aplica con --format junit" in " ".join(result.output.split())


def _report_without_timings(report_path):
    """Secciones deterministas de un reporte JSON (sin tiempos ni marcas de fecha)."""
    report = json.loads(report_path.read_text(encoding="utf-8"))
    for entry in report["files"].values():
        entry["file_info"].pop("analysis_time_ms", None)
    return {key: report[key] for key in ("files", "quality_reports", "hot_spots")}


class TestCacheDirOption:
    """``--cache-dir`` / ``--no-cache`` / ``cache_dir``.

    Precedencia: ``--no-cache`` > ``--cache-dir`` > ``cache_dir`` del archivo > sin caché.
    """

    @staticmethod
    def _config(directory, data, name="cache.yaml"):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return str(path)

    @staticmethod
    def _cache_dir(src, *args):
        """Ejecuta ``analyze`` con el ``Analyzer`` real y devuelve su ``cache_dir``."""
        from pypex.core.analyzer import Analyzer

        with patch("pypex.cli.Analyzer", wraps=Analyzer) as spy:
            result = _run_analyze(str(src), *args)
        assert result.exit_code == 0, result.output
        spy.assert_called_once()
        return spy.call_args.kwargs["cache_dir"]

    @staticmethod
    def _has_entries(cache_dir):
        return any((cache_dir / "entries").rglob("*.json"))

    def test_default_is_no_cache(self, tmp_path):
        assert self._cache_dir(_gate_project(tmp_path)) is None

    def test_cli_value_is_passed_to_analyzer_and_populated(self, tmp_path):
        cache = tmp_path / "cli-cache"

        assert self._cache_dir(_gate_project(tmp_path), "--cache-dir", str(cache)) == cache
        assert self._has_entries(cache)

    def test_cli_relative_path_is_relative_to_cwd(self, tmp_path, monkeypatch):
        src = _gate_project(tmp_path)
        monkeypatch.chdir(tmp_path)

        cache_dir = self._cache_dir(src, "--cache-dir", "rel-cache")

        assert cache_dir == Path("rel-cache")
        assert self._has_entries(tmp_path / "rel-cache")

    def test_value_from_config_file_is_relative_to_config(self, tmp_path, monkeypatch):
        src = _gate_project(tmp_path)
        cfg = self._config(tmp_path / "conf", {"cache_dir": ".pypex_cache"})
        monkeypatch.chdir(src)

        cache_dir = self._cache_dir(src, "-c", cfg)

        assert cache_dir == tmp_path / "conf" / ".pypex_cache"
        assert self._has_entries(cache_dir)
        assert not (src / ".pypex_cache").exists()

    def test_absolute_config_value_is_kept(self, tmp_path):
        cache = tmp_path / "abs-cache"
        cfg = self._config(tmp_path / "conf", {"cache_dir": str(cache)})

        assert self._cache_dir(_gate_project(tmp_path), "-c", cfg) == cache

    def test_value_from_discovered_config(self, tmp_path):
        src = _gate_project(tmp_path)
        (src.parent / ".pypex.yaml").write_text("cache_dir: .cache/pypex\n", encoding="utf-8")

        assert self._cache_dir(src) == src.parent / ".cache" / "pypex"

    def test_value_from_pyproject(self, tmp_path):
        src = _gate_project(tmp_path)
        (src.parent / "pyproject.toml").write_text(
            '[tool.pypex]\ncache_dir = "build/pypex-cache"\n', encoding="utf-8"
        )

        assert self._cache_dir(src) == src.parent / "build" / "pypex-cache"

    def test_cli_overrides_config_file(self, tmp_path):
        cli_cache = tmp_path / "cli-cache"
        cfg = self._config(tmp_path / "conf", {"cache_dir": "from-config"})

        assert self._cache_dir(
            _gate_project(tmp_path), "-c", cfg, "--cache-dir", str(cli_cache)
        ) == (cli_cache)
        assert not (tmp_path / "conf" / "from-config").exists()

    def test_no_cache_overrides_config_file(self, tmp_path):
        cfg = self._config(tmp_path / "conf", {"cache_dir": "from-config"})

        assert self._cache_dir(_gate_project(tmp_path), "-c", cfg, "--no-cache") is None
        assert not (tmp_path / "conf" / "from-config").exists()

    def test_no_cache_overrides_cli_cache_dir(self, tmp_path):
        cache = tmp_path / "cli-cache"

        cache_dir = self._cache_dir(
            _gate_project(tmp_path), "--cache-dir", str(cache), "--no-cache"
        )

        assert cache_dir is None
        assert not cache.exists()

    def test_null_config_value_means_no_cache(self, tmp_path):
        cfg = self._config(tmp_path / "conf", {"cache_dir": None})

        assert self._cache_dir(_gate_project(tmp_path), "-c", cfg) is None

    def test_no_config_ignores_discovered_cache_dir(self, tmp_path):
        src = _gate_project(tmp_path)
        (src.parent / ".pypex.yaml").write_text("cache_dir: .pypex_cache\n", encoding="utf-8")

        assert self._cache_dir(src, "--no-config") is None
        assert not (src.parent / ".pypex_cache").exists()

    @pytest.mark.parametrize("value", [3, 1.5, True, False, [".cache"], {"dir": "x"}, "", "   "])
    def test_invalid_config_values_are_rejected(self, tmp_path, value):
        cfg = self._config(tmp_path / "conf", {"cache_dir": value})

        result = _run_analyze(str(_gate_project(tmp_path)), "-c", cfg)

        assert result.exit_code == 1
        assert "Configuración inválida" in result.output
        assert "'cache_dir' debe ser una ruta de directorio" in result.output

    def test_invalid_config_value_fails_before_analysis(self, tmp_path):
        cfg = self._config(tmp_path / "conf", {"cache_dir": 7})

        with patch("pypex.cli.Analyzer") as analyzer_cls:
            result = _run_analyze(str(_gate_project(tmp_path)), "-c", cfg)

        assert result.exit_code == 1
        analyzer_cls.assert_not_called()

    def test_cli_cache_dir_must_not_be_a_file(self, tmp_path):
        not_a_dir = tmp_path / "file.txt"
        not_a_dir.write_text("x", encoding="utf-8")

        result = _run_analyze(str(_gate_project(tmp_path)), "--cache-dir", str(not_a_dir))

        assert result.exit_code == 2
        assert "--cache-dir" in result.output

    def test_config_cache_dir_must_not_be_a_file(self, tmp_path):
        conf = tmp_path / "conf"
        cfg = self._config(conf, {"cache_dir": "file.txt"})
        (conf / "file.txt").write_text("x", encoding="utf-8")

        with patch("pypex.cli.Analyzer") as analyzer_cls:
            result = _run_analyze(str(_gate_project(tmp_path)), "-c", cfg)

        assert result.exit_code == 1
        assert "no es un directorio" in result.output
        analyzer_cls.assert_not_called()

    def test_validate_config_types_accepts_cache_dir(self):
        from pypex.cli import validate_config_types

        validate_config_types({"cache_dir": ".pypex_cache"}, "cfg.yaml")
        validate_config_types({"cache_dir": None}, "cfg.yaml")

    def test_warm_cache_matches_uncached_analysis(self, tmp_path):
        src = _gate_project(
            tmp_path, _LEVEL_SOURCES["medium"], _LEVEL_SOURCES["high"], _LEVEL_SOURCES["very_high"]
        )
        cache = tmp_path / "cache"

        def report(name, *args):
            out = tmp_path / f"{name}.json"
            result = _run_analyze(str(src), "-f", "json", "-o", str(out), *args)
            assert result.exit_code == 0, result.output
            return _report_without_timings(out)

        uncached = report("uncached", "--no-cache")
        cold = report("cold", "--cache-dir", str(cache))
        warm = report("warm", "--cache-dir", str(cache))

        assert cold == uncached
        assert warm == uncached

    def test_warm_cache_serves_files_without_reanalysis(self, tmp_path):
        from pypex.core.analyzer import Analyzer

        src = _gate_project(tmp_path, _LEVEL_SOURCES["high"])
        cache = tmp_path / "cache"
        assert _run_analyze(str(src), "--cache-dir", str(cache)).exit_code == 0

        with patch.object(Analyzer, "analyze_file", autospec=True) as analyze_file:
            result = _run_analyze(str(src), "--cache-dir", str(cache))

        assert result.exit_code == 0, result.output
        analyze_file.assert_not_called()

    def test_logs_cache_location(self, tmp_path):
        import pypex.cli as cli_module

        cache = tmp_path / "cache"

        with patch.object(cli_module.logger, "info") as info:
            _run_analyze(str(_gate_project(tmp_path)), "--cache-dir", str(cache))

        messages = [str(call.args[0]) for call in info.call_args_list]
        assert any("caché de análisis" in m and str(cache) in m for m in messages)

    def test_help_documents_options(self):
        result = CliRunner().invoke(main, ["analyze", "--help"])
        output = " ".join(result.output.split())

        assert "--cache-dir" in output
        assert "--no-cache" in output
        assert "'cache_dir'" in output


class TestModuleMetricsMemoization:
    """``apply_module_metrics`` calcula módulo y entidades en un mismo ámbito de memoización."""

    @staticmethod
    def _result():
        from pypex.core.results import FileAnalysisResult

        return FileAnalysisResult(
            file_path=Path("mod.py"), module_name="mod", file_size=0, line_count=0
        )

    def test_both_calls_share_one_memoization_scope(self):
        from pypex.core._file_analysis import apply_module_metrics
        from pypex.metrics._memo import memoization_active
        from pypex.metrics.engine import MetricsEngine

        engine = MetricsEngine([])
        seen = []
        with (
            patch.object(
                engine,
                "calculate_all_for_module",
                side_effect=lambda _m: seen.append(memoization_active()) or {},
            ),
            patch.object(
                engine,
                "get_entities_from_module",
                side_effect=lambda _m: seen.append(memoization_active()) or [],
            ),
            patch.object(engine, "memoization_scope", wraps=engine.memoization_scope) as scope,
        ):
            apply_module_metrics(engine, Mock(), self._result())

        scope.assert_called_once_with()
        assert seen == [True, True]
        assert not memoization_active()

    def test_each_metric_computes_each_entity_once_per_file(self, tmp_path):
        from pypex.core._file_analysis import apply_module_metrics, build_module_entity
        from pypex.metrics.complexity.halstead import HalsteadMetric
        from pypex.metrics.engine import MetricsEngine
        from pypex.parser.ast_parser import ASTParser

        calls: list[str] = []

        class CountingHalstead(HalsteadMetric):
            # ``BaseMetric.__init_subclass__`` memoiza este ``calculate_function``
            def calculate_function(self, function):
                calls.append(function.name)
                return super().calculate_function(function)

        source = (
            "class Box:\n"
            "    def get(self, a):\n"
            "        return a if a else 0\n\n"
            "def helper(x):\n"
            "    return x\n"
        )
        path = tmp_path / "box.py"
        path.write_text(source, encoding="utf-8")
        module = build_module_entity(ASTParser(), path, source)
        assert module is not None
        result = self._result()

        # Halstead agrega el módulo a partir de sus funciones y métodos: sin un ámbito
        # compartido, cada uno se calcularía de nuevo al recorrer las entidades.
        apply_module_metrics(MetricsEngine([CountingHalstead()]), module, result)

        assert sorted(calls) == ["get", "helper"]
        assert {entity.name for entity in result.entities} == {"Box", "helper"}

    @pytest.mark.parametrize(
        "engine",
        [
            Mock(spec=["calculate_all_for_module", "get_entities_from_module"]),
            Mock(),  # ``memoization_scope()`` devuelve un Mock, no un gestor de contexto
        ],
        ids=["without-scope", "plain-mock"],
    )
    def test_engine_without_scope_is_used_without_memoization(self, engine):
        from pypex.core._file_analysis import apply_module_metrics

        engine.calculate_all_for_module.return_value = {"m": 1}
        engine.get_entities_from_module.return_value = []
        result = self._result()

        apply_module_metrics(engine, Mock(), result)

        assert result.module_metrics == {"m": 1}
        assert result.entities == []
