"""Tests unitarios completos para el módulo Analyzer de PyPex.

Estos tests cubren todas las funcionalidades del analizador principal
con casos de éxito, error y edge cases siguiendo las mejores prácticas de testing.
"""

import time
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import astroid
import pytest

from pypex.core import _file_analysis
from pypex.core.analyzer import Analyzer, _forget_project_modules
from pypex.core.file_processor import FileProcessor
from pypex.core.interfaces import (
    FileAnalysisResult,
    IASTParser,
    IFileProcessor,
    InvalidProjectError,
    IProject,
    ProjectAnalysisResult,
)
from pypex.core.results import AnalysisError, ErrorSeverity
from pypex.metrics import IMetric
from pypex.parser.ast_parser import ASTParser
from pypex.parser.code_entities import Module as ModuleEntity


@pytest.fixture
def mock_file_processor():
    """Mock del procesador de archivos."""
    mock_processor = Mock(spec=IFileProcessor)
    mock_processor.max_file_size = 1024 * 1024  # 1MB
    mock_processor.ignore_patterns = ["*.pyc", "__pycache__"]
    return mock_processor


@pytest.fixture
def mock_parser():
    """Mock del parser AST."""
    mock_parser = Mock(spec=IASTParser)

    # Mock para parse_with_astroid
    mock_astroid_tree = Mock()
    mock_parser.parse_with_astroid.return_value = mock_astroid_tree

    # Mock para parse_file (fallback)
    mock_ast_tree = Mock()
    mock_parser.parse_file.return_value = mock_ast_tree

    return mock_parser


@pytest.fixture
def mock_project_class():
    """Mock de la clase Project."""
    mock_project = Mock(spec=IProject)
    mock_project.python_files = []
    mock_project_class = Mock(return_value=mock_project)
    return mock_project_class


@pytest.fixture
def mock_metrics():
    """Mock de métricas para testing."""
    metrics = []
    for i in range(3):
        metric = Mock(spec=IMetric)
        metric.name = f"test_metric_{i}"
        metric.description = f"Test metric {i} description"
        metrics.append(metric)
    return metrics


@pytest.fixture
def sample_config():
    """Configuración de ejemplo para tests."""
    return {
        "max_file_size": 2048 * 1024,
        "ignore_patterns": ["*.pyc", "test_*.py"],
        "output_format": "console",
        "no_progress_bar": False,
    }


@pytest.fixture
def temp_python_file(tmp_path):
    """Archivo Python temporal para tests."""
    python_file = tmp_path / "sample.py"
    python_content = '''"""Archivo de ejemplo para tests."""

def hello_world():
    """Función de saludo."""
    print("Hello, World!")
    return "Hello, World!"

class Calculator:
    """Calculadora simple."""

    def add(self, a, b):
        """Suma dos números."""
        return a + b

    def multiply(self, a, b):
        """Multiplica dos números."""
        result = a * b
        return result
'''
    python_file.write_text(python_content)
    return python_file


@pytest.fixture
def temp_project_dir(tmp_path):
    """Directorio de proyecto temporal con archivos Python."""
    project_dir = tmp_path / "test_project"
    project_dir.mkdir()

    # Crear algunos archivos Python
    (project_dir / "__init__.py").write_text("")
    (project_dir / "module1.py").write_text("def func1(): pass")
    (project_dir / "module2.py").write_text("class Class1: pass")

    # Crear subdirectorio
    subdir = project_dir / "subpackage"
    subdir.mkdir()
    (subdir / "__init__.py").write_text("")
    (subdir / "submodule.py").write_text("def sub_func(): pass")

    return project_dir


class TestAnalyzerInitialization:
    """Tests para la inicialización del Analyzer."""

    def test_analyzer_init_default_config(self, mock_file_processor, mock_parser):
        """Prueba la inicialización con configuración por defecto."""
        analyzer = Analyzer(parser=mock_parser, file_processor=mock_file_processor)

        assert analyzer.file_processor == mock_file_processor
        assert analyzer.parser == mock_parser
        assert analyzer.config is not None  # Config comes from service
        assert hasattr(analyzer, "project_class")
        assert analyzer.metrics_engine is not None

    def test_analyzer_init_with_specific_metrics(
        self, mock_file_processor, mock_parser, mock_metrics
    ):
        """Prueba la inicialización con métricas específicas."""
        analyzer = Analyzer(
            parser=mock_parser, file_processor=mock_file_processor, specific_metrics=mock_metrics
        )

        assert analyzer.metrics_engine is not None

    @patch("pypex.core.analyzer.logger")
    def test_analyzer_init_logging(self, mock_logger, mock_file_processor, mock_parser):
        """Prueba que se registre la inicialización en logs."""
        Analyzer(parser=mock_parser, file_processor=mock_file_processor)

        mock_logger.debug.assert_called()
        # Check that initialization was logged
        log_calls = [
            call for call in mock_logger.debug.call_args_list if "inicializado" in str(call).lower()
        ]
        assert len(log_calls) > 0


class TestAnalyzerOptions:
    """Opciones por nombre del constructor: ``max_workers`` y ``cache_dir``."""

    def test_defaults(self, mock_file_processor, mock_parser):
        analyzer = Analyzer(parser=mock_parser, file_processor=mock_file_processor)
        assert analyzer.max_workers == 1
        assert analyzer.cache is None

    @pytest.mark.parametrize("as_text", [False, True])
    def test_cache_dir_enables_cache(self, mock_file_processor, mock_parser, tmp_path, as_text):
        cache_dir = tmp_path / "cache"
        analyzer = Analyzer(
            parser=mock_parser,
            file_processor=mock_file_processor,
            cache_dir=str(cache_dir) if as_text else cache_dir,
        )
        assert analyzer.cache is not None
        assert analyzer.cache.cache_dir == cache_dir
        assert (analyzer.cache.hits, analyzer.cache.misses) == (0, 0)
        assert not cache_dir.exists()  # no se crea hasta guardar algo

    def test_explicit_none_disables_cache(self, mock_file_processor, mock_parser):
        analyzer = Analyzer(mock_parser, mock_file_processor, None, max_workers=2, cache_dir=None)
        assert analyzer.cache is None
        assert analyzer.max_workers == 2

    def test_unknown_option_is_rejected(self, mock_file_processor, mock_parser):
        with pytest.raises(TypeError, match="cache_path"):
            Analyzer(mock_parser, mock_file_processor, cache_path="x")  # type: ignore[call-arg]

    def test_cache_keeps_results_identical(self, tmp_path):
        """Con caché, el segundo análisis sale de la caché y es igual al primero."""
        project = tmp_path / "project"
        project.mkdir()
        (project / "a.py").write_text("def f(x):\n    return x + 1 if x else 0\n")
        (project / "b.py").write_text("from a import f\n\n\ndef g():\n    return f(1)\n")

        def run():
            analyzer = Analyzer(ASTParser(), FileProcessor(), cache_dir=tmp_path / "cache")
            result = analyzer.analyze_project(project, {"no_progress_bar": True})
            return result, analyzer.cache

        cold, cold_cache = run()
        warm, warm_cache = run()

        assert (cold_cache.misses, warm_cache.hits) == (2, 2)
        assert warm.project_metrics == cold.project_metrics
        for name, file_result in cold.files.items():
            cached = warm.files[name]
            assert cached.entities == file_result.entities
            assert cached.module_metrics == file_result.module_metrics


class TestAnalyzerConfiguration:
    """Tests para la configuración del Analyzer."""

    def test_set_reporters(self, mock_file_processor, mock_parser):
        """Prueba la configuración de reporteros."""
        analyzer = Analyzer(mock_parser, mock_file_processor)

        mock_reporters = [Mock(), Mock()]
        analyzer.set_reporters(mock_reporters)

        assert analyzer.reporters == mock_reporters

    @patch("pypex.core.analyzer.logger")
    def test_set_metrics(self, mock_logger, mock_file_processor, mock_parser, mock_metrics):
        """Prueba la configuración de métricas."""
        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.set_metrics(mock_metrics)

        assert analyzer.metrics == mock_metrics
        assert analyzer.metrics_engine is not None
        mock_logger.debug.assert_called()

    def test_ensure_metrics_engine_returns_existing(self, mock_file_processor, mock_parser):
        """Prueba que se devuelva el motor existente si ya está configurado."""
        analyzer = Analyzer(mock_parser, mock_file_processor)

        result = analyzer._ensure_metrics_engine()

        assert result is not None
        assert result == analyzer.metrics_engine


class TestAnalyzeFile:
    """Tests para el método analyze_file."""

    @patch("pypex.core._file_analysis.AstroidNodeVisitor")
    @patch("pypex.core.analyzer.logger")
    def test_analyze_file_success_with_astroid(
        self,
        mock_logger,
        mock_astroid_visitor_class,
        mock_file_processor,
        mock_parser,
        temp_python_file,
    ):
        """Prueba el análisis exitoso de archivo con Astroid."""
        # Setup mocks
        mock_module_entity = Mock(spec=ModuleEntity)
        mock_visitor = Mock()
        mock_visitor.analyze.return_value = mock_module_entity
        mock_astroid_visitor_class.return_value = mock_visitor

        mock_engine = Mock()
        mock_engine.calculate_all_for_module.return_value = {"complexity": 5}
        mock_engine.get_entities_from_module.return_value = []

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.metrics_engine = mock_engine

        # Execute
        result = analyzer.analyze_file(temp_python_file)

        # Verify
        assert isinstance(result, FileAnalysisResult)
        assert result.file_path == temp_python_file
        assert result.module_name == temp_python_file.stem
        assert result.file_size > 0
        assert result.line_count > 0
        assert result.analysis_time_ms >= 0
        # Note: Since the mock returns data, there should be no errors for successful analysis
        # but there might be warnings from the actual implementation

        # Verify astroid analysis was called
        mock_parser.parse_with_astroid.assert_called_once_with(str(temp_python_file))
        mock_engine.calculate_all_for_module.assert_called_once_with(mock_module_entity)

    def test_analyze_file_nonexistent(self, mock_file_processor, mock_parser):
        """Prueba el análisis de archivo inexistente."""
        nonexistent_file = Path("/nonexistent/file.py")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(nonexistent_file)

        assert isinstance(result, FileAnalysisResult)
        assert len(result.errors) == 1
        assert result.errors[0].severity == ErrorSeverity.CRITICAL
        assert "no existe" in result.errors[0].message
        assert result.analysis_time_ms >= 0  # Changed from > 0 to >= 0

    def test_analyze_file_non_python(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis de archivo que no es Python."""
        text_file = tmp_path / "not_python.txt"
        text_file.write_text("This is not Python code")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(text_file)

        assert isinstance(result, FileAnalysisResult)
        assert len(result.errors) == 1
        assert result.errors[0].severity == ErrorSeverity.CRITICAL
        assert "no es un archivo Python" in result.errors[0].message

    @patch("pypex.core._file_analysis.AstroidNodeVisitor")
    @patch("pypex.core._file_analysis.ASTNodeVisitor")
    @patch("pypex.core.analyzer.logger")
    def test_analyze_file_astroid_fallback_to_ast(
        self,
        mock_logger,
        mock_ast_visitor_class,
        mock_astroid_visitor_class,
        mock_file_processor,
        mock_parser,
        temp_python_file,
    ):
        """Prueba el fallback a AST cuando Astroid falla."""
        # Setup astroid to fail
        mock_parser.parse_with_astroid.side_effect = Exception("Astroid error")

        # Setup AST fallback
        mock_ast_visitor = Mock()
        mock_ast_visitor.get_metrics.return_value = {"lines": 10}
        mock_ast_visitor_class.return_value = mock_ast_visitor

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(temp_python_file)

        # Verify fallback was used
        assert isinstance(result, FileAnalysisResult)
        assert len(result.errors) >= 1  # Warning about astroid failure
        assert any(
            result.errors[i].severity == ErrorSeverity.WARNING for i in range(len(result.errors))
        )
        assert any(
            "Astroid analysis failed" in result.errors[i].message for i in range(len(result.errors))
        )

        # Verify AST fallback was called
        mock_parser.parse_file.assert_called_once_with(str(temp_python_file))
        mock_ast_visitor.visit.assert_called_once()

    @patch("pypex.core.analyzer.logger")
    def test_analyze_file_critical_error(
        self, mock_logger, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el manejo de errores críticos durante el análisis."""
        # Setup parser to fail critically - simular que el bloque try/except principal capture una excepción
        mock_parser.parse_with_astroid.side_effect = Exception("Critical error")
        mock_parser.parse_file.side_effect = Exception("AST also failed")

        # Mock del visitor de astroid para que también falle
        with patch("pypex.core._file_analysis.AstroidNodeVisitor") as mock_visitor_class:
            mock_visitor_class.side_effect = Exception("Visitor failed")

            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze_file(temp_python_file)

        assert isinstance(result, FileAnalysisResult)
        assert len(result.errors) >= 1
        # Should have at least a warning from astroid failure
        warning_errors = [e for e in result.errors if e.severity == ErrorSeverity.WARNING]
        assert len(warning_errors) >= 1

    def test_analyze_file_with_custom_config(
        self, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el análisis con configuración personalizada."""
        custom_config = {"custom_option": "value"}

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(temp_python_file, config=custom_config)

        assert isinstance(result, FileAnalysisResult)
        # Config should not affect basic file analysis directly
        assert result.file_path == temp_python_file


class TestAnalyzeProject:
    """Tests para el método analyze_project."""

    def setup_method(self):
        """Setup para cada test."""
        self.mock_progress_manager = Mock()
        self.mock_progress_bar = Mock()
        self.mock_progress_bar.__enter__ = Mock(return_value=self.mock_progress_bar)
        self.mock_progress_bar.__exit__ = Mock(return_value=None)
        self.mock_progress_manager.create_progress_bar.return_value = self.mock_progress_bar

    @patch("pypex.core._project_analysis.get_progress_manager")
    @patch("pypex.core.analyzer.logger")
    def test_analyze_project_success(
        self,
        mock_logger,
        mock_get_progress_manager,
        mock_file_processor,
        mock_parser,
        mock_project_class,
        temp_project_dir,
    ):
        """Prueba el análisis exitoso de un proyecto."""
        # Setup mocks
        mock_get_progress_manager.return_value = self.mock_progress_manager

        mock_project = Mock()
        mock_project.python_files = [
            temp_project_dir / "module1.py",
            temp_project_dir / "module2.py",
        ]
        mock_project_class.return_value = mock_project

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class

        # Mock analyze_file to return successful results
        successful_result = FileAnalysisResult(
            file_path=temp_project_dir / "module1.py",
            module_name="module1",
            file_size=100,
            line_count=10,
        )
        # No errors = successful by default

        with patch.object(analyzer, "analyze_file", return_value=successful_result):
            result = analyzer.analyze_project(temp_project_dir)

        assert isinstance(result, ProjectAnalysisResult)
        assert result.project_name == temp_project_dir.name
        assert result.root_path == temp_project_dir
        assert result.total_files == 2
        assert result.successful_files == 2
        assert result.failed_files == 0
        assert result.analysis_time_ms >= 0  # Changed from > 0 to >= 0

    def test_analyze_project_nonexistent_directory(self, mock_file_processor, mock_parser):
        """Prueba el análisis de directorio inexistente."""
        nonexistent_dir = Path("/nonexistent/directory")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_project(nonexistent_dir)

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "no existe" in result.global_errors[0].message

    def test_analyze_project_not_directory(
        self, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el análisis cuando la ruta no es un directorio."""
        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_project(temp_python_file)  # File instead of directory

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL

    @patch("pypex.core.analyzer.logger")
    def test_analyze_project_invalid_project_error(
        self, mock_logger, mock_file_processor, mock_parser, mock_project_class, temp_project_dir
    ):
        """Prueba el manejo de InvalidProjectError."""
        # Setup project class to raise InvalidProjectError
        mock_project_class.side_effect = InvalidProjectError("No Python files found")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class
        result = analyzer.analyze_project(temp_project_dir)

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "No Python files found" in result.global_errors[0].message

    @patch("pypex.core._project_analysis.get_progress_manager")
    def test_analyze_project_with_mixed_results(
        self,
        mock_get_progress_manager,
        mock_file_processor,
        mock_parser,
        mock_project_class,
        temp_project_dir,
    ):
        """Prueba el análisis con resultados mixtos (éxito y fallo)."""
        mock_get_progress_manager.return_value = self.mock_progress_manager

        mock_project = Mock()
        mock_project.python_files = [temp_project_dir / "good.py", temp_project_dir / "bad.py"]
        mock_project_class.return_value = mock_project

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class

        def mock_analyze_file(file_path, config=None):
            result = FileAnalysisResult(
                file_path=file_path, module_name=file_path.stem, file_size=100, line_count=10
            )
            if "bad" in str(file_path):
                # Add error to make it unsuccessful
                result.errors.append(AnalysisError("Parse error", ErrorSeverity.CRITICAL, "test"))
            # No need to set was_successful - it's determined by errors
            return result

        with patch.object(analyzer, "analyze_file", side_effect=mock_analyze_file):
            result = analyzer.analyze_project(temp_project_dir)

        assert result.total_files == 2
        assert result.successful_files == 1
        assert result.failed_files == 1

    @patch("pypex.core._project_analysis.get_progress_manager")
    @patch("pypex.core._project_analysis.ProjectEntity")
    def test_analyze_project_with_project_metrics(
        self,
        mock_project_entity_class,
        mock_get_progress_manager,
        mock_file_processor,
        mock_parser,
        mock_project_class,
        temp_project_dir,
    ):
        """Prueba el cálculo de métricas a nivel de proyecto."""
        mock_get_progress_manager.return_value = self.mock_progress_manager

        mock_project = Mock()
        mock_project.python_files = [temp_project_dir / "module1.py"]
        mock_project_class.return_value = mock_project

        # Setup metrics engine mock
        mock_engine = Mock()
        mock_engine.calculate_all_for_project.return_value = {"project_complexity": 15}

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class
        analyzer.metrics_engine = mock_engine

        # Mock successful file analysis and module entity collection
        successful_result = FileAnalysisResult(
            file_path=temp_project_dir / "module1.py",
            module_name="module1",
            file_size=100,
            line_count=10,
        )
        # No errors = successful by default

        mock_module_entity = Mock(spec=ModuleEntity)

        with (
            patch.object(analyzer, "analyze_file", return_value=successful_result),
            patch.object(analyzer, "_collect_module_entity") as mock_collect,
        ):

            def side_effect(file_path, file_result, module_entities):
                module_entities.append(mock_module_entity)

            mock_collect.side_effect = side_effect

            result = analyzer.analyze_project(temp_project_dir)

        assert result.project_metrics == {"project_complexity": 15}
        mock_engine.calculate_all_for_project.assert_called_once()


class TestAnalyzeMethod:
    """Tests para el método principal analyze."""

    def test_analyze_single_file(self, mock_file_processor, mock_parser, temp_python_file):
        """Prueba el análisis de un archivo único."""
        analyzer = Analyzer(mock_parser, mock_file_processor)

        with patch.object(analyzer, "analyze_file") as mock_analyze_file:
            mock_file_result = FileAnalysisResult(
                file_path=temp_python_file,
                module_name=temp_python_file.stem,
                file_size=100,
                line_count=10,
            )
            # No errors = successful by default
            mock_file_result.analysis_time_ms = 50.0
            mock_analyze_file.return_value = mock_file_result

            result = analyzer.analyze(temp_python_file)

        assert isinstance(result, ProjectAnalysisResult)
        assert result.project_name == temp_python_file.stem
        assert result.root_path == temp_python_file.parent
        assert result.total_files == 1
        assert result.successful_files == 1
        assert result.failed_files == 0
        assert result.analysis_time_ms == 50.0

    def test_analyze_directory(self, mock_file_processor, mock_parser, temp_project_dir):
        """Prueba el análisis de un directorio."""
        analyzer = Analyzer(mock_parser, mock_file_processor)

        with patch.object(analyzer, "analyze_project") as mock_analyze_project:
            mock_project_result = ProjectAnalysisResult(
                project_name=temp_project_dir.name,
                root_path=temp_project_dir,
                analysis_timestamp=datetime.now().isoformat(),
            )
            mock_analyze_project.return_value = mock_project_result

            result = analyzer.analyze(temp_project_dir)

        assert result == mock_project_result
        # Verify the call was made - config will be the full config object, not empty dict
        mock_analyze_project.assert_called_once()
        call_args = mock_analyze_project.call_args
        assert call_args[0][0] == temp_project_dir  # First positional arg should be the path
        assert isinstance(call_args[0][1], dict)  # Second arg should be config dict

    def test_analyze_nonexistent_path(self, mock_file_processor, mock_parser):
        """Prueba el análisis de ruta inexistente."""
        nonexistent_path = Path("/nonexistent/path")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze(nonexistent_path)

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "no existe" in result.global_errors[0].message

    def test_analyze_unsupported_path_type(self, mock_file_processor, mock_parser):
        """Prueba el análisis de tipo de ruta no soportada."""
        # En sistemas Unix esto podría ser un socket o pipe, pero para el test
        # simularemos con un path que existe pero no es file ni directory
        analyzer = Analyzer(mock_parser, mock_file_processor)

        with (
            patch("pathlib.Path.exists", return_value=True),
            patch("pathlib.Path.is_file", return_value=False),
            patch("pathlib.Path.is_dir", return_value=False),
        ):
            result = analyzer.analyze(Path("/special/path"))

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "no es un archivo o directorio analizable" in result.global_errors[0].message

    def test_analyze_with_custom_config(self, mock_file_processor, mock_parser, temp_python_file):
        """Prueba el análisis con configuración personalizada."""
        custom_config = {"test_option": "test_value"}

        analyzer = Analyzer(mock_parser, mock_file_processor)

        with patch.object(analyzer, "analyze_file") as mock_analyze_file:
            mock_file_result = FileAnalysisResult(
                file_path=temp_python_file,
                module_name=temp_python_file.stem,
                file_size=100,
                line_count=10,
            )
            mock_analyze_file.return_value = mock_file_result

            analyzer.analyze(temp_python_file, config=custom_config)

        # Verify custom config was passed to analyze_file
        mock_analyze_file.assert_called_once_with(temp_python_file, custom_config)


class TestCollectModuleEntity:
    """Tests para el método _collect_module_entity."""

    @patch("pypex.core._file_analysis.AstroidNodeVisitor")
    @patch("pypex.core.analyzer.logger")
    def test_collect_module_entity_success(
        self,
        mock_logger,
        mock_astroid_visitor_class,
        mock_file_processor,
        mock_parser,
        temp_python_file,
    ):
        """Prueba la recopilación exitosa de entidad de módulo."""
        # Setup mocks
        mock_module_entity = Mock(spec=ModuleEntity)
        mock_visitor = Mock()
        mock_visitor.analyze.return_value = mock_module_entity
        mock_astroid_visitor_class.return_value = mock_visitor

        analyzer = Analyzer(mock_parser, mock_file_processor)

        file_result = FileAnalysisResult(
            file_path=temp_python_file,
            module_name=temp_python_file.stem,
            file_size=100,
            line_count=10,
        )

        module_entities = []
        analyzer._collect_module_entity(temp_python_file, file_result, module_entities)

        assert len(module_entities) == 1
        assert module_entities[0] == mock_module_entity
        mock_parser.parse_with_astroid.assert_called_once_with(str(temp_python_file))

    @patch("pypex.core._file_analysis.logger")
    def test_collect_module_entity_failure(
        self, mock_logger, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el manejo de errores en la recopilación de entidad."""
        # Setup parser to fail
        mock_parser.parse_with_astroid.side_effect = Exception("Parse error")

        analyzer = Analyzer(mock_parser, mock_file_processor)

        file_result = FileAnalysisResult(
            file_path=temp_python_file,
            module_name=temp_python_file.stem,
            file_size=100,
            line_count=10,
        )

        module_entities = []
        analyzer._collect_module_entity(temp_python_file, file_result, module_entities)

        # Should not add any entities on failure
        assert len(module_entities) == 0
        mock_logger.warning.assert_called_once()
        assert "No se pudo recopilar entidad de módulo" in mock_logger.warning.call_args[0][0]


class TestAnalyzerEdgeCases:
    """Tests para casos edge y situaciones especiales."""

    def setup_method(self):
        """Setup para cada test."""
        self.mock_progress_manager = Mock()
        self.mock_progress_bar = Mock()
        self.mock_progress_bar.__enter__ = Mock(return_value=self.mock_progress_bar)
        self.mock_progress_bar.__exit__ = Mock(return_value=None)
        self.mock_progress_manager.create_progress_bar.return_value = self.mock_progress_bar

    def test_analyze_file_with_encoding_issues(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis de archivo con problemas de codificación."""
        # Crear archivo con contenido que podría causar problemas de encoding
        problematic_file = tmp_path / "encoding_issue.py"
        with open(problematic_file, "wb") as f:
            f.write("# -*- coding: utf-8 -*-\ndef función(): pass".encode("latin1"))

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(problematic_file)

        # Should handle encoding gracefully
        assert isinstance(result, FileAnalysisResult)
        assert result.file_path == problematic_file

    def test_analyze_very_large_file_line_count(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis de archivo con muchas líneas."""
        large_file = tmp_path / "large_file.py"

        # Crear archivo con muchas líneas
        content = "\n".join([f"# Line {i}" for i in range(1000)])
        large_file.write_text(content)

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(large_file)

        assert isinstance(result, FileAnalysisResult)
        assert result.line_count == 1000
        assert result.file_size > 0

    @patch("pypex.core._project_analysis.get_progress_manager")
    def test_analyze_project_without_progress_bar(
        self,
        mock_get_progress_manager,
        mock_file_processor,
        mock_parser,
        mock_project_class,
        temp_project_dir,
    ):
        """Prueba el análisis de proyecto sin barra de progreso."""
        mock_get_progress_manager.return_value = self.mock_progress_manager

        mock_project = Mock()
        mock_project.python_files = [temp_project_dir / "module1.py"]
        mock_project_class.return_value = mock_project

        # Configure no progress bar
        config = {"no_progress_bar": True}

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class

        with patch.object(analyzer, "analyze_file") as mock_analyze_file:
            mock_file_result = FileAnalysisResult(
                file_path=temp_project_dir / "module1.py",
                module_name="module1",
                file_size=100,
                line_count=10,
            )
            # No errors = successful by default
            mock_analyze_file.return_value = mock_file_result

            analyzer.analyze_project(temp_project_dir, config=config)

        # Progress bar should be disabled
        self.mock_progress_manager.create_progress_bar.assert_called_once()
        call_args = self.mock_progress_manager.create_progress_bar.call_args
        assert call_args[1]["disable"] is True

    def test_analyzer_memory_cleanup(self, mock_file_processor, mock_parser):
        """Prueba que el analizador no mantenga referencias innecesarias."""
        analyzer = Analyzer(mock_parser, mock_file_processor)

        # Set some data
        large_data = [Mock() for _ in range(100)]
        analyzer.set_metrics(large_data)

        # Clear data
        analyzer.set_metrics([])

        assert len(analyzer.metrics) == 0
        # metrics_engine should be recreated with empty metrics
        assert analyzer.metrics_engine is not None

    @patch("pypex.core.analyzer.time")
    def test_analyze_file_timing_accuracy(
        self, mock_time_module, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba la precisión del timing de análisis."""
        # El tiempo transcurrido se mide con time.perf_counter() (monótono)
        mock_time_module.perf_counter.side_effect = [1000.0, 1000.5]  # 500ms difference

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(temp_python_file)

        assert result.analysis_time_ms == 500.0  # 500ms in milliseconds

    def test_analyze_file_with_very_long_lines(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis de archivo con líneas muy largas."""
        long_line_file = tmp_path / "long_lines.py"
        # Create a file with very long lines
        long_line = "def very_long_function_name_" + "x" * 1000 + "(): pass"
        long_line_file.write_text(long_line)

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(long_line_file)

        assert isinstance(result, FileAnalysisResult)
        assert result.line_count == 1
        assert result.file_size > 1000

    def test_analyze_file_critical_error_in_main_analysis_block(
        self, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el manejo de error crítico en el bloque principal de análisis."""
        # Mock both astroid and AST parsing to fail, and also mock the visitor creation to fail
        mock_parser.parse_with_astroid.side_effect = Exception("Astroid critical error")
        mock_parser.parse_file.side_effect = Exception("AST critical error")

        with patch(
            "pypex.core._file_analysis.AstroidNodeVisitor",
            side_effect=Exception("Visitor creation failed"),
        ):
            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze_file(temp_python_file)

        assert isinstance(result, FileAnalysisResult)
        # Should have at least one error from the critical error handling
        assert len(result.errors) >= 1
        # Should contain warning from astroid failure and potentially critical error
        error_severities = [e.severity for e in result.errors]
        assert ErrorSeverity.WARNING in error_severities

    def test_analyze_last_return_path(self, mock_file_processor, mock_parser):
        """Prueba el último path de return en el método analyze."""
        # Create a mock path that exists but is neither file nor directory
        with patch("pypex.core.analyzer.Path") as mock_path_class:
            mock_path = Mock()
            mock_path.exists.return_value = True
            mock_path.is_file.return_value = False
            mock_path.is_dir.return_value = False
            mock_path.__str__ = Mock(return_value="/special/path")
            mock_path_class.return_value = mock_path

            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze("/special/path")

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "no es un archivo o directorio analizable" in result.global_errors[0].message


# Performance and integration tests
class TestAnalyzerPerformance:
    """Tests de rendimiento para el Analyzer."""

    def test_multiple_file_analysis_performance(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el rendimiento con múltiples archivos."""
        # Create multiple Python files
        files = []
        for i in range(10):
            file_path = tmp_path / f"test_file_{i}.py"
            file_path.write_text(f"def function_{i}(): pass")
            files.append(file_path)

        analyzer = Analyzer(mock_parser, mock_file_processor)

        start_time = time.time()
        results = []
        for file_path in files:
            result = analyzer.analyze_file(file_path)
            results.append(result)
        end_time = time.time()

        # Should complete within reasonable time (adjust threshold as needed)
        assert (end_time - start_time) < 5.0  # 5 seconds max
        assert len(results) == 10
        assert all(isinstance(r, FileAnalysisResult) for r in results)

    def test_metrics_engine_reuse(self, mock_file_processor, mock_parser, mock_metrics):
        """Prueba que el motor de métricas se reutilice eficientemente."""
        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.set_metrics(mock_metrics)

        engine1 = analyzer._ensure_metrics_engine()
        engine2 = analyzer._ensure_metrics_engine()

        # Should return the same instance
        assert engine1 is engine2


class TestAnalyzerEdgeCasesAdditional:
    """Tests adicionales para casos edge no cubiertos previamente."""

    def setup_method(self):
        """Setup para cada test."""
        self.mock_progress_manager = Mock()
        self.mock_progress_bar = Mock()
        self.mock_progress_bar.__enter__ = Mock(return_value=self.mock_progress_bar)
        self.mock_progress_bar.__exit__ = Mock(return_value=None)
        self.mock_progress_manager.create_progress_bar.return_value = self.mock_progress_bar

    def test_analyze_file_io_error_reading_file(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el manejo de errores de I/O al leer archivo."""
        python_file = tmp_path / "test.py"
        python_file.write_text("def test(): pass")

        # Mock only the line counting part that could fail with I/O error
        with patch("builtins.open", side_effect=OSError("I/O Error")):
            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze_file(python_file)

        assert isinstance(result, FileAnalysisResult)
        # Should still analyze the file even with I/O error during line counting
        assert result.file_path == python_file
        assert result.line_count == 0  # Default when reading fails

    def test_analyze_file_astroid_success_without_detailed_entity(
        self, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el caso donde astroid funciona pero no genera entidad detallada."""
        # Setup astroid to succeed but visitor returns None
        with patch("pypex.core._file_analysis.AstroidNodeVisitor") as mock_visitor_class:
            mock_visitor = Mock()
            mock_visitor.analyze.return_value = None  # No detailed entity
            mock_visitor_class.return_value = mock_visitor

            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze_file(temp_python_file)

        assert isinstance(result, FileAnalysisResult)
        assert result.module_metrics is None
        assert len(result.entities) == 0

    @patch("pypex.core._project_analysis.get_progress_manager")
    @patch("pypex.core._project_analysis.logger")
    def test_analyze_project_with_logging_when_no_progress_bar(
        self,
        mock_logger,
        mock_get_progress_manager,
        mock_file_processor,
        mock_parser,
        mock_project_class,
        temp_project_dir,
    ):
        """Prueba el logging periódico cuando no hay barra de progreso."""
        mock_get_progress_manager.return_value = self.mock_progress_manager

        # Create a project with 15 files to trigger periodic logging
        files = [temp_project_dir / f"module{i}.py" for i in range(15)]
        mock_project = Mock()
        mock_project.python_files = files
        mock_project_class.return_value = mock_project

        config = {"no_progress_bar": True}
        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class

        with patch.object(analyzer, "analyze_file") as mock_analyze_file:
            mock_file_result = FileAnalysisResult(
                file_path=files[0], module_name="module0", file_size=100, line_count=10
            )
            mock_analyze_file.return_value = mock_file_result

            analyzer.analyze_project(temp_project_dir, config=config)

        # Should have logged progress at file 10 and 15
        info_calls = [
            call for call in mock_logger.info.call_args_list if "Procesando archivo" in str(call)
        ]
        assert len(info_calls) >= 2  # At least 2 progress logs

    def test_analyze_project_general_project_manager_error(
        self, mock_file_processor, mock_parser, mock_project_class, temp_project_dir
    ):
        """Prueba el manejo de errores generales al inicializar project_manager."""
        # Setup project class to raise a general exception (not InvalidProjectError)
        mock_project_class.side_effect = RuntimeError("General initialization error")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class
        result = analyzer.analyze_project(temp_project_dir)

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "Error al inicializar el gestor de proyecto" in result.global_errors[0].message

    @patch("pypex.core._project_analysis.get_progress_manager")
    def test_analyze_project_metrics_calculation_error(
        self,
        mock_get_progress_manager,
        mock_file_processor,
        mock_parser,
        mock_project_class,
        temp_project_dir,
    ):
        """Prueba el manejo de errores al calcular métricas de proyecto."""
        mock_get_progress_manager.return_value = self.mock_progress_manager

        mock_project = Mock()
        mock_project.python_files = [temp_project_dir / "module1.py"]
        mock_project_class.return_value = mock_project

        # Setup metrics engine to fail when calculating project metrics
        mock_engine = Mock()
        mock_engine.calculate_all_for_project.side_effect = Exception("Metrics calculation failed")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class
        analyzer.metrics_engine = mock_engine

        with (
            patch.object(analyzer, "analyze_file") as mock_analyze_file,
            patch.object(analyzer, "_collect_module_entity") as mock_collect,
        ):
            mock_file_result = FileAnalysisResult(
                file_path=temp_project_dir / "module1.py",
                module_name="module1",
                file_size=100,
                line_count=10,
            )
            mock_analyze_file.return_value = mock_file_result

            def side_effect(file_path, file_result, module_entities):
                module_entities.append(Mock(spec=ModuleEntity))

            mock_collect.side_effect = side_effect

            result = analyzer.analyze_project(temp_project_dir)

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.WARNING
        assert "Error calculando métricas de proyecto" in result.global_errors[0].message

    def test_analyze_file_with_permission_error(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis de archivo con errores de permisos."""
        python_file = tmp_path / "restricted.py"
        python_file.write_text("def test(): pass")

        # Mock open to raise PermissionError when reading for line count
        with patch("builtins.open", side_effect=PermissionError("Permission denied")):
            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze_file(python_file)

        assert isinstance(result, FileAnalysisResult)
        # Should handle permission error gracefully
        assert result.line_count == 0

    def test_analyze_file_with_unicode_decode_error(
        self, mock_file_processor, mock_parser, tmp_path
    ):
        """Prueba el análisis de archivo con errores de codificación."""
        binary_file = tmp_path / "binary.py"
        # Write some binary content that might cause decode issues
        with open(binary_file, "wb") as f:
            f.write(b"\x80\x81\x82def test(): pass")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(binary_file)

        assert isinstance(result, FileAnalysisResult)
        # Should handle encoding issues gracefully with errors="ignore"
        assert result.file_path == binary_file

    def test_analyze_empty_python_file(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis de archivo Python vacío."""
        empty_file = tmp_path / "empty.py"
        empty_file.write_text("")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(empty_file)

        assert isinstance(result, FileAnalysisResult)
        assert result.file_size == 0
        assert result.line_count == 0
        assert result.file_path == empty_file

    def test_analyze_project_with_no_python_files_found(
        self, mock_file_processor, mock_parser, mock_project_class, temp_project_dir
    ):
        """Prueba el análisis de proyecto sin archivos Python."""
        # Setup project manager with empty python_files list
        mock_project = Mock()
        mock_project.python_files = []
        mock_project_class.return_value = mock_project

        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = mock_project_class
        result = analyzer.analyze_project(temp_project_dir)

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "no contiene archivos Python válidos" in result.global_errors[0].message

    def test_analyze_with_symlink_file(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis con archivos symlink (si el sistema lo soporta)."""
        real_file = tmp_path / "real.py"
        real_file.write_text("def test(): pass")

        try:
            symlink_file = tmp_path / "symlink.py"
            symlink_file.symlink_to(real_file)

            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze(symlink_file)

            assert isinstance(result, ProjectAnalysisResult)
            assert result.total_files == 1
        except (OSError, NotImplementedError):
            # Skip if symlinks not supported on this system
            pytest.skip("Symlinks not supported on this system")

    def test_analyze_with_very_long_path(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis con rutas muy largas."""
        # Create a nested path structure
        nested_path = tmp_path
        for i in range(5):  # Moderate nesting to avoid path length issues
            nested_path = nested_path / f"very_long_directory_name_with_lots_of_characters_{i}"

        try:
            nested_path.mkdir(parents=True, exist_ok=True)
            python_file = nested_path / "test.py"
            python_file.write_text("def test(): pass")

            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze(python_file)

            assert isinstance(result, ProjectAnalysisResult)
            assert result.total_files == 1
        except OSError:
            # Skip if path too long for this system
            pytest.skip("Path too long for this system")

    def test_analyze_file_with_astroid_returning_empty_module(
        self, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el caso donde astroid devuelve un módulo pero analyze() devuelve None."""
        with patch("pypex.core._file_analysis.AstroidNodeVisitor") as mock_visitor_class:
            mock_visitor = Mock()
            mock_visitor.analyze.return_value = None  # Simulate empty analysis
            mock_visitor_class.return_value = mock_visitor

            mock_engine = Mock()
            analyzer = Analyzer(mock_parser, mock_file_processor)
            analyzer.metrics_engine = mock_engine

            result = analyzer.analyze_file(temp_python_file)

        assert isinstance(result, FileAnalysisResult)
        # Engine methods should not be called if no module entity
        mock_engine.calculate_all_for_module.assert_not_called()
        mock_engine.get_entities_from_module.assert_not_called()

    def test_set_metrics_with_empty_list(self, mock_file_processor, mock_parser):
        """Prueba la configuración de métricas con lista vacía."""
        analyzer = Analyzer(mock_parser, mock_file_processor)

        analyzer.set_metrics([])

        assert analyzer.metrics == []
        assert analyzer.metrics_engine is not None

    def test_analyze_with_path_that_becomes_invalid_during_analysis(
        self, mock_file_processor, mock_parser
    ):
        """Prueba el análisis cuando un path se vuelve inválido durante el análisis."""
        # This tests the edge case where a path exists when checked but becomes invalid
        fake_path = Path("/tmp/this/will/not/exist/file.py")

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze(fake_path)

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "no existe" in result.global_errors[0].message


class TestAnalyzerConcurrencyAndPerformance:
    """Tests para casos de concurrencia y rendimiento."""

    def test_analyze_multiple_files_different_sizes(
        self, mock_file_processor, mock_parser, tmp_path
    ):
        """Prueba el análisis de archivos de diferentes tamaños."""
        # Create files of different sizes
        small_file = tmp_path / "small.py"
        small_file.write_text("def small(): pass")

        medium_file = tmp_path / "medium.py"
        medium_content = "\n".join([f"def function_{i}(): pass" for i in range(50)])
        medium_file.write_text(medium_content)

        large_file = tmp_path / "large.py"
        large_content = "\n".join([f"def function_{i}(): pass" for i in range(200)])
        large_file.write_text(large_content)

        analyzer = Analyzer(mock_parser, mock_file_processor)

        results = []
        for file_path in [small_file, medium_file, large_file]:
            result = analyzer.analyze_file(file_path)
            results.append(result)

        assert len(results) == 3
        assert all(isinstance(r, FileAnalysisResult) for r in results)

        # Verify files have different line counts
        line_counts = [r.line_count for r in results]
        assert line_counts[0] < line_counts[1] < line_counts[2]

    def test_analyze_file_with_very_long_lines(self, mock_file_processor, mock_parser, tmp_path):
        """Prueba el análisis de archivo con líneas muy largas."""
        long_line_file = tmp_path / "long_lines.py"
        # Create a file with very long lines
        long_line = "def very_long_function_name_" + "x" * 1000 + "(): pass"
        long_line_file.write_text(long_line)

        analyzer = Analyzer(mock_parser, mock_file_processor)
        result = analyzer.analyze_file(long_line_file)

        assert isinstance(result, FileAnalysisResult)
        assert result.line_count == 1
        assert result.file_size > 1000

    def test_analyze_file_critical_error_in_main_analysis_block(
        self, mock_file_processor, mock_parser, temp_python_file
    ):
        """Prueba el manejo de error crítico en el bloque principal de análisis."""
        # Mock both astroid and AST parsing to fail, and also mock the visitor creation to fail
        mock_parser.parse_with_astroid.side_effect = Exception("Astroid critical error")
        mock_parser.parse_file.side_effect = Exception("AST critical error")

        with patch(
            "pypex.core._file_analysis.AstroidNodeVisitor",
            side_effect=Exception("Visitor creation failed"),
        ):
            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze_file(temp_python_file)

        assert isinstance(result, FileAnalysisResult)
        # Should have at least one error from the critical error handling
        assert len(result.errors) >= 1
        # Should contain warning from astroid failure and potentially critical error
        error_severities = [e.severity for e in result.errors]
        assert ErrorSeverity.WARNING in error_severities

    def test_analyze_last_return_path(self, mock_file_processor, mock_parser):
        """Prueba el último path de return en el método analyze."""
        # Create a mock path that exists but is neither file nor directory
        with patch("pypex.core.analyzer.Path") as mock_path_class:
            mock_path = Mock()
            mock_path.exists.return_value = True
            mock_path.is_file.return_value = False
            mock_path.is_dir.return_value = False
            mock_path.__str__ = Mock(return_value="/special/path")
            mock_path_class.return_value = mock_path

            analyzer = Analyzer(mock_parser, mock_file_processor)
            result = analyzer.analyze("/special/path")

        assert isinstance(result, ProjectAnalysisResult)
        assert len(result.global_errors) == 1
        assert result.global_errors[0].severity == ErrorSeverity.CRITICAL
        assert "no es un archivo o directorio analizable" in result.global_errors[0].message


# ... existing TestAnalyzerPerformance class ...


class _SpyParser(ASTParser):
    """ASTParser real que registra las llamadas a parse_with_astroid."""

    def __init__(self):
        super().__init__()
        self.astroid_calls: list[str] = []
        self.read_calls: list[str] = []

    def read_source(self, file_path):
        self.read_calls.append(str(file_path))
        return super().read_source(file_path)

    def parse_with_astroid(self, file_path, source=None, project_root=None):
        self.astroid_calls.append(str(file_path))
        return super().parse_with_astroid(file_path, source=source, project_root=project_root)


class TestAnalyzeProjectSingleParse:
    """Cada archivo se parsea una sola vez con Astroid durante analyze_project."""

    def test_parse_with_astroid_called_once_per_file(self, temp_project_dir):
        parser = _SpyParser()
        analyzer = Analyzer(parser, FileProcessor())

        result = analyzer.analyze_project(temp_project_dir, {"no_progress_bar": True})

        assert result.successful_files == result.total_files == 5
        assert len(parser.astroid_calls) == 5
        assert sorted(parser.astroid_calls) == sorted(set(parser.astroid_calls))
        assert result.project_metrics is not None
        assert analyzer._module_cache is None

    def test_each_file_is_read_from_disk_once(self, temp_project_dir):
        parser = _SpyParser()
        analyzer = Analyzer(parser, FileProcessor())

        result = analyzer.analyze_project(temp_project_dir, {"no_progress_bar": True})

        assert result.successful_files == 5
        assert sorted(parser.read_calls) == sorted(set(parser.read_calls))
        assert len(parser.read_calls) == 5

    def test_syntax_error_file_is_not_reparsed(self, temp_project_dir):
        broken = temp_project_dir / "broken.py"
        broken.write_text("def broken(:\n    pass\n")
        parser = _SpyParser()
        analyzer = Analyzer(parser, FileProcessor())

        with patch.object(
            analyzer, "_collect_module_entity", wraps=analyzer._collect_module_entity
        ) as collect:
            result = analyzer.analyze_project(temp_project_dir, {"no_progress_bar": True})

        collect.assert_not_called()
        assert parser.astroid_calls.count(str(broken)) == 1
        assert result.project_metrics is not None

    def test_mocked_analyze_file_falls_back_to_collect_module_entity(
        self, mock_file_processor, mock_parser, temp_project_dir
    ):
        analyzer = Analyzer(mock_parser, mock_file_processor)
        file_result = FileAnalysisResult(
            file_path=temp_project_dir / "module1.py",
            module_name="module1",
            file_size=1,
            line_count=1,
        )
        analyzer.project_class = Mock(
            return_value=Mock(python_files=[temp_project_dir / "module1.py"])
        )

        with (
            patch.object(analyzer, "analyze_file", return_value=file_result),
            patch.object(analyzer, "_collect_module_entity") as collect,
        ):
            analyzer.analyze_project(temp_project_dir, {"no_progress_bar": True})

        collect.assert_called_once()
        assert analyzer._module_cache is None

    def test_module_cache_is_cleared_when_analysis_fails(
        self, mock_file_processor, mock_parser, temp_project_dir
    ):
        analyzer = Analyzer(mock_parser, mock_file_processor)
        analyzer.project_class = Mock(
            return_value=Mock(python_files=[temp_project_dir / "module1.py"])
        )

        with patch.object(analyzer, "analyze_file", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError):
                analyzer.analyze_project(temp_project_dir, {"no_progress_bar": True})

        assert analyzer._module_cache is None


class TestAnalyzeProjectName:
    def test_current_directory_uses_real_project_name(
        self, mock_file_processor, mock_parser, temp_project_dir, monkeypatch
    ):
        monkeypatch.chdir(temp_project_dir)
        analyzer = Analyzer(ASTParser(), FileProcessor())

        result = analyzer.analyze_project(".", {"no_progress_bar": True})

        assert result.project_name == temp_project_dir.name
        assert result.root_path == temp_project_dir.resolve()
        assert result.project_metrics is not None


class TestRealParsingOutcomes:
    """Regresión: errores de sintaxis cuentan como fallo; fallback AST exitoso no."""

    @staticmethod
    def _analyzer():
        return Analyzer(ASTParser(), FileProcessor())

    def test_syntax_error_counts_as_failed_file(self, tmp_path):
        (tmp_path / "good.py").write_text("def ok():\n    return 1\n")
        (tmp_path / "bad.py").write_text("def broken(:\n    pass\n")

        result = self._analyzer().analyze_project(tmp_path)

        bad = next(r for p, r in result.files.items() if p.endswith("bad.py"))
        assert bad.was_successful is False
        assert any(e.severity >= ErrorSeverity.ERROR for e in bad.errors)
        assert result.failed_files == 1
        assert result.successful_files == 1

    def test_single_file_syntax_error_counts_as_failed(self, tmp_path):
        bad = tmp_path / "bad.py"
        bad.write_text("x = (\n")

        result = self._analyzer().analyze(bad)

        assert result.failed_files == 1
        assert result.successful_files == 0

    def test_astroid_failure_with_ast_fallback_is_successful(
        self, mock_file_processor, temp_python_file
    ):
        parser = Mock(spec=IASTParser)
        parser.parse_with_astroid.side_effect = RuntimeError("astroid down")
        parser.parse_file.return_value = __import__("ast").parse("x = 1\n")

        result = Analyzer(parser, mock_file_processor).analyze_file(temp_python_file)

        assert result.errors
        assert all(e.severity == ErrorSeverity.WARNING for e in result.errors)
        assert result.was_successful is True


class TestSingleFileRespectsFileProcessor:
    """analyze() sobre un archivo .py respeta --ignore y --max-file-size."""

    def test_ignored_single_file_is_not_analyzed(self, tmp_path):
        target = tmp_path / "test_a.py"
        target.write_text("x = 1\n")
        analyzer = Analyzer(ASTParser(), FileProcessor(ignore_patterns=["test_*.py"]))

        result = analyzer.analyze(target)

        assert result.files == {}
        assert result.total_files == 0
        assert result.successful_files == 0
        assert result.failed_files == 0
        assert result.global_errors
        assert "patrón de exclusión" in result.global_errors[0].message

    def test_oversized_single_file_is_not_analyzed(self, tmp_path):
        target = tmp_path / "big.py"
        target.write_text("x = 1\n" * 100)
        analyzer = Analyzer(ASTParser(), FileProcessor(max_file_size=10))

        result = analyzer.analyze(target)

        assert result.files == {}
        assert result.total_files == 0
        assert "tamaño" in result.global_errors[0].message

    def test_regular_single_file_is_still_analyzed(self, tmp_path):
        target = tmp_path / "ok.py"
        target.write_text("x = 1\n")

        result = Analyzer(ASTParser(), FileProcessor()).analyze(target)

        assert result.total_files == 1
        assert len(result.files) == 1
        assert result.global_errors == []


class TestSourceLineHelpers:
    """El conteo y la división de líneas solo cortan en ``\\n`` (como readlines)."""

    def test_count_lines_matches_file_iteration(self):
        from pypex.core._file_analysis import count_lines as _count_lines

        assert _count_lines("") == 0
        assert _count_lines("a\n") == 1
        assert _count_lines("a\nb") == 2
        assert _count_lines("a\fb\x1cc\n") == 1

    def test_split_lines_keeps_form_feed_inside_line(self):
        from pypex.core._file_analysis import _split_lines

        assert _split_lines("a\fb\nc") == ["a\fb\n", "c"]

    def test_line_count_with_form_feed(self, tmp_path):
        target = tmp_path / "ff.py"
        target.write_text("x = 1\n\x0c\ny = 2\n", encoding="utf-8")

        result = Analyzer(ASTParser(), FileProcessor()).analyze_file(target)

        assert result.line_count == 3
        assert result.was_successful

    def test_unreadable_encoding_falls_back_to_lossy_line_count(self, tmp_path):
        target = tmp_path / "bad.py"
        target.write_bytes(b"# -*- coding: bogus -*-\nx = 1\n")

        result = Analyzer(ASTParser(), FileProcessor()).analyze_file(target)

        assert result.line_count == 2
        assert not result.was_successful


class TestAnalyzeFileValidationBeforeRead:
    """Los archivos que no superan la validación no se leen."""

    def test_non_python_file_is_not_read(self, tmp_path):
        binary = tmp_path / "huge.bin"
        binary.write_bytes(b"\x00\xff" * 50_000)
        parser = _SpyParser()

        with patch("pypex.core._file_analysis.new_file_result") as new_file_result:
            result = Analyzer(parser, FileProcessor()).analyze_file(binary)

        new_file_result.assert_not_called()
        assert parser.read_calls == []
        assert result.file_size == 100_000
        assert result.line_count == 0
        assert result.errors[0].severity == ErrorSeverity.CRITICAL
        assert "no es un archivo Python" in result.errors[0].message

    def test_missing_file_result(self, tmp_path):
        result = Analyzer(_SpyParser(), FileProcessor()).analyze_file(tmp_path / "nope.py")

        assert result.file_size == 0
        assert result.line_count == 0
        assert not result.was_successful

    def test_directory_named_like_python_file(self, tmp_path):
        folder = tmp_path / "pkg.py"
        folder.mkdir()

        result = Analyzer(_SpyParser(), FileProcessor()).analyze_file(folder)

        assert result.file_size == 0
        assert result.errors[0].severity == ErrorSeverity.CRITICAL


class _RootRecordingParser(ASTParser):
    """ASTParser que registra la raíz de proyecto recibida en cada parseo."""

    def __init__(self):
        super().__init__()
        self.roots: list = []

    def parse_with_astroid(self, file_path, source=None, project_root=None):
        self.roots.append(project_root)
        return super().parse_with_astroid(file_path, source=source, project_root=project_root)


class TestProjectRootPropagation:
    def test_analyze_project_passes_project_root(self, tmp_path):
        (tmp_path / "ns").mkdir()
        (tmp_path / "ns" / "tools.py").write_text("def use():\n    return 1\n")
        (tmp_path / "app.py").write_text("from ns import tools\n")
        parser = _RootRecordingParser()

        result = Analyzer(parser, FileProcessor()).analyze_project(
            tmp_path, {"no_progress_bar": True}
        )

        assert result.successful_files == 2
        assert parser.roots == [tmp_path.resolve()] * 2

    def test_analyze_file_alone_has_no_project_root(self, temp_python_file):
        parser = _RootRecordingParser()
        Analyzer(parser, FileProcessor()).analyze_file(temp_python_file)
        assert parser.roots == [None]

    def test_rebuilt_module_entity_uses_project_root(self, tmp_path):
        (tmp_path / "ns").mkdir()
        target = tmp_path / "ns" / "tools.py"
        target.write_text("def use():\n    return 1\n")
        analyzer = Analyzer(ASTParser(), FileProcessor())
        analyzer._project_root = tmp_path
        file_result, _ = _file_analysis.new_file_result(analyzer.parser, target)
        entities: list = []

        analyzer._collect_module_entity(target, file_result, entities)

        assert entities[0].astroid_node.name == "ns.tools"


class TestAstroidCacheBetweenAnalyses:
    """Un análisis no depende de los módulos que Astroid cargó en análisis anteriores."""

    @staticmethod
    def _project(root: Path) -> Path:
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        (root / "pkg" / "base.py").write_text("class Base:\n    def run(self):\n        return 1\n")
        (root / "pkg" / "child.py").write_text(
            "from pkg.base import Base\n\n\nclass Child(Base):\n"
            "    def run(self):\n        return super().run() + Base().run()\n"
        )
        return root

    @staticmethod
    def _metrics(result: ProjectAnalysisResult) -> dict:
        return {
            Path(path).relative_to(result.root_path).as_posix(): [
                (entity.name, entity.metrics.metrics) for entity in file_result.entities
            ]
            for path, file_result in result.files.items()
        }

    def test_same_project_at_another_path_gives_same_metrics(self, tmp_path):
        first = self._project(tmp_path / "first")
        second = self._project(tmp_path / "second")
        config = {"no_progress_bar": True}

        Analyzer(ASTParser(), FileProcessor()).analyze_project(first, config)
        after_first = Analyzer(ASTParser(), FileProcessor()).analyze_project(second, config)
        astroid.MANAGER.clear_cache()
        from_clean_cache = Analyzer(ASTParser(), FileProcessor()).analyze_project(second, config)

        assert self._metrics(after_first) == self._metrics(from_clean_cache)
        cached_base = astroid.MANAGER.astroid_cache.get("pkg.base")
        assert cached_base is None or str(second.resolve()) in str(cached_base.file)

    def test_library_modules_are_kept(self):
        astroid.MANAGER.ast_from_module_name("json")
        _forget_project_modules()
        assert "json" in astroid.MANAGER.astroid_cache
        assert "builtins" in astroid.MANAGER.astroid_cache
