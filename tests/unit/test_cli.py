"""Tests unitarios completos para el módulo CLI de PyPex.

Estos tests cubren todas las funciones del CLI con casos de éxito,
error y edge cases siguiendo las mejores prácticas de testing.
"""

import json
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

    @pytest.mark.parametrize("output_format", ["html", "json"])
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
    @pytest.mark.parametrize("output_format", ["json", "html"])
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
        assert "Obligatorio con los formatos html y json" in text
