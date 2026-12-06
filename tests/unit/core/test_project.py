"""Tests unitarios para la clase Project de PyPex."""

import ast
from pathlib import Path
from unittest.mock import Mock

import pytest

from pypex.core.file_processor import FileProcessor
from pypex.core.interfaces import IASTParser
from pypex.core.project import Project
from pypex.core.results import AnalysisError, ErrorSeverity
from pypex.parser.code_entities import Import
from pypex.parser.code_entities import Module as ModuleEntity


@pytest.fixture
def project(tmp_path):
    (tmp_path / "mod.py").write_text("x = 1\n")
    return Project(tmp_path, FileProcessor(), Mock(spec=IASTParser))


class TestIsStandardLibraryImport:
    @pytest.mark.parametrize(
        "module_name",
        ["asyncio", "tomllib", "hashlib", "urllib.parse", "os.path", "builtins", "sys"],
    )
    def test_standard_library(self, project, module_name):
        assert project._is_standard_library_import(module_name) is True

    @pytest.mark.parametrize("module_name", ["click", "astroid", "astroid.nodes", "pypex"])
    def test_third_party(self, project, module_name):
        assert project._is_standard_library_import(module_name) is False

    def test_empty_module_name(self, project):
        assert project._is_standard_library_import("") is False


class TestParseFileAstFallback:
    @staticmethod
    def _project(tmp_path, source):
        (tmp_path / "mod.py").write_text(source)
        parser = Mock(spec=IASTParser)
        parser.parse_with_astroid.side_effect = RuntimeError("astroid down")
        parser.parse_file.side_effect = lambda path: ast.parse(Path(path).read_text())
        return Project(tmp_path, FileProcessor(), parser)

    def test_docstring_extracted_with_ast_get_docstring(self, tmp_path):
        project = self._project(tmp_path, '"""Docstring del módulo."""\nx = 1\n')

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.docstring == "Docstring del módulo."

    def test_first_statement_that_is_not_a_docstring_is_ignored(self, tmp_path):
        project = self._project(tmp_path, "x = 'not a docstring'\n")

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.docstring is None

    def test_fallback_records_warning(self, tmp_path):
        project = self._project(tmp_path, "x = 1\n")

        project.parse_file(tmp_path / "mod.py")

        assert project.has_errors(ErrorSeverity.WARNING)
        assert not project.has_errors(ErrorSeverity.ERROR)


class TestToEntityExternalDependencies:
    def test_skips_relative_empty_stdlib_and_project_imports(self, project):
        module = ModuleEntity(name="mod", line_start=1, line_end=1)
        module.imports = [
            Import(module="os", line=1),
            Import(module="urllib.parse", line=2, is_from=True),
            Import(module="sibling", line=3, is_from=True, level=1),
            Import(module="", line=4, is_from=True, level=1),
            Import(module="", line=5, is_from=True),
            Import(module="mod", line=6),
            Import(module="click", line=7),
            Import(module="astroid.nodes", line=8, is_from=True),
        ]
        project.modules = {"mod": module}

        entity = project.to_entity()

        assert entity.external_dependencies == {"click", "astroid.nodes"}


class TestHasErrors:
    @staticmethod
    def _error(severity):
        return AnalysisError("msg", severity, "project")

    def test_no_errors(self, project):
        assert project.has_errors() is False

    @pytest.mark.parametrize(
        ("severity", "min_severity", "expected"),
        [
            (ErrorSeverity.WARNING, ErrorSeverity.WARNING, True),
            (ErrorSeverity.WARNING, ErrorSeverity.ERROR, False),
            (ErrorSeverity.ERROR, ErrorSeverity.ERROR, True),
            (ErrorSeverity.ERROR, ErrorSeverity.CRITICAL, False),
            (ErrorSeverity.CRITICAL, ErrorSeverity.WARNING, True),
            (ErrorSeverity.CRITICAL, ErrorSeverity.CRITICAL, True),
        ],
    )
    def test_min_severity(self, project, severity, min_severity, expected):
        project.errors.append(self._error(severity))

        assert project.has_errors(min_severity) is expected


class TestGetModuleNameResolution:
    def test_relative_path_is_resolved_against_project(self, tmp_path, monkeypatch):
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "mod.py").write_text("x = 1\n")
        (pkg / "__init__.py").write_text("")
        project = Project(tmp_path, FileProcessor(), Mock(spec=IASTParser))

        monkeypatch.chdir(tmp_path)

        assert project.get_module_name(Path("pkg/mod.py")) == "pkg.mod"
        assert project.get_module_name(Path("pkg/__init__.py")) == "pkg"

    def test_outside_path_still_raises(self, tmp_path):
        (tmp_path / "mod.py").write_text("x = 1\n")
        project = Project(tmp_path, FileProcessor(), Mock(spec=IASTParser))

        with pytest.raises(ValueError, match="no está dentro del proyecto"):
            project.get_module_name(Path("/definitely/elsewhere/x.py"))


class TestParseAllFilesDuplicateNames:
    def test_duplicate_module_names_do_not_overwrite(self, tmp_path):
        (tmp_path / "pkg").mkdir()
        (tmp_path / "pkg.py").write_text("x = 1\n")
        (tmp_path / "pkg" / "__init__.py").write_text("y = 2\n")
        project = Project(tmp_path, FileProcessor(), Mock(spec=IASTParser))

        def fake_parse(file_path):
            module = Mock()
            module.name = "pkg"
            module.source = Path(file_path).name
            return module

        project.parse_file = fake_parse  # type: ignore[method-assign]
        project.parse_all_files()

        assert len(project.modules) == 2
        assert "pkg" in project.modules
        assert any(key.startswith("pkg#") for key in project.modules)
