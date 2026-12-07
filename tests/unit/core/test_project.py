"""Tests unitarios para la clase Project de PyPex."""

import ast
from pathlib import Path
from unittest.mock import Mock

import pytest

from pypex.core.file_processor import FileProcessor
from pypex.core.interfaces import IASTParser, InvalidProjectError
from pypex.core.project import Project
from pypex.core.results import AnalysisError, ErrorSeverity
from pypex.parser.ast_parser import ASTParser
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
        parser.read_source.side_effect = lambda path: Path(path).read_text()
        parser.parse_with_astroid.side_effect = RuntimeError("astroid down")
        parser.parse_file.side_effect = lambda path, source: ast.parse(source)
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

    def test_fallback_counts_lines_like_the_astroid_visitor(self, tmp_path):
        source = '"""Doc.\n\nMás.\n"""\n# comentario\n\nx = 1\ny = 2  # fin\n'
        project = self._project(tmp_path, source)

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.line_end == 8
        assert module.docstring_sloc == 4
        assert module.comment_sloc == 1
        assert module.blank_lines_count == 1
        assert module.source_lines_of_code == 2

    def test_fallback_line_counts_reach_project_totals(self, tmp_path):
        project = self._project(tmp_path, "x = 1\n\n# c\n")
        project.parse_all_files()

        entity = project.to_entity()

        assert (entity.total_sloc_code, entity.total_sloc_comments) == (1, 1)
        assert (entity.total_blank_lines, entity.total_sloc_docstrings) == (1, 0)
        assert entity.line_end == 3

    def test_fallback_collects_ast_node_visitor_metrics(self, tmp_path):
        source = "import os\nclass A:\n    def __init__(self):\n        os.getcwd()\n"
        project = self._project(tmp_path, source)

        project.parse_file(tmp_path / "mod.py")

        metrics = project.basic_ast_data["mod.py"]
        assert metrics["import_count"] == 1
        assert (metrics["class_count"], metrics["function_count"]) == (1, 1)
        assert metrics["call_graph"] == {"A.__init__": {"getcwd"}}

    def test_fallback_without_tree_leaves_module_untouched(self, tmp_path):
        project = self._project(tmp_path, "x = 1\n")
        project.ast_parser.parse_file.side_effect = lambda path, source: None

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.ast_node is None and module.source_lines_of_code == 0
        assert project.basic_ast_data == {}


class TestModuleLineCount:
    def test_line_end_splits_only_on_newlines(self, tmp_path):
        # ``str.splitlines()`` también corta en ``\f``: el conteo se desalinearía con astroid
        (tmp_path / "mod.py").write_text("x = 1\x0c\ny = 2\n")
        project = Project(tmp_path, FileProcessor(), ASTParser())

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.line_end == 2

    def test_empty_file_has_no_lines(self, tmp_path):
        (tmp_path / "mod.py").write_text("")
        project = Project(tmp_path, FileProcessor(), ASTParser())

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.line_end == 0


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


# --- Cobertura del ciclo de vida completo con parser y procesador reales ---------------


def _real_project(root: Path, **kwargs) -> Project:
    return Project(root, FileProcessor(), ASTParser(), **kwargs)


class TestProjectInitValidation:
    def test_empty_path_is_rejected(self):
        with pytest.raises(ValueError, match="vacía"):
            Project("", FileProcessor(), ASTParser())

    def test_missing_collaborators_are_rejected(self, tmp_path):
        (tmp_path / "a.py").write_text("x = 1\n")
        with pytest.raises(ValueError, match="file_processor"):
            Project(tmp_path, None, ASTParser())
        with pytest.raises(ValueError, match="ast_parser"):
            Project(tmp_path, FileProcessor(), None)

    def test_missing_path_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            _real_project(tmp_path / "missing")

    def test_non_python_file_is_rejected(self, tmp_path):
        target = tmp_path / "notes.txt"
        target.write_text("hola\n")
        with pytest.raises(ValueError, match="no es un archivo Python"):
            _real_project(target)

    def test_directory_without_python_files_is_invalid(self, tmp_path):
        (tmp_path / "README.md").write_text("# nada\n")
        with pytest.raises(InvalidProjectError):
            _real_project(tmp_path)

    def test_unexpected_loading_error_is_wrapped(self, tmp_path):
        (tmp_path / "a.py").write_text("x = 1\n")
        processor = Mock(spec=FileProcessor)
        processor.find_python_files.side_effect = RuntimeError("disk on fire")
        with pytest.raises(InvalidProjectError, match="disk on fire"):
            Project(tmp_path, processor, ASTParser())

    def test_single_empty_file_project_uses_stem_as_name(self, tmp_path):
        target = tmp_path / "script.py"
        target.write_text("")

        project = _real_project(target)

        assert project.name == "script"
        assert project.python_files == [target.resolve()]
        assert project.get_module_name(target) == "script"

    def test_explicit_name_wins(self, tmp_path):
        (tmp_path / "a.py").write_text("x = 1\n")
        assert _real_project(tmp_path, name="custom").name == "custom"


class TestModuleNames:
    def test_package_init_and_nested_modules(self, tmp_path):
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        (pkg / "core.py").write_text("x = 1\n")
        (tmp_path / "__init__.py").write_text("")

        project = _real_project(tmp_path)

        assert project.get_module_name(pkg / "__init__.py") == "pkg"
        assert project.get_module_name(str(pkg / "core.py")) == "pkg.core"
        assert project.get_module_name(tmp_path / "__init__.py") == tmp_path.resolve().name


class TestParseFileWithRealParser:
    def test_successful_parse_merges_detailed_data(self, tmp_path):
        (tmp_path / "mod.py").write_text(
            '"""Doc."""\n\nimport os\n\n\nclass A:\n    def m(self):\n        return os.sep\n\n\n'
            'def f():\n    return 1\n\n\nif __name__ == "__main__":\n    f()\n'
        )
        project = _real_project(tmp_path)

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.name == "mod"
        assert module.docstring == "Doc."
        assert [c.name for c in module.classes] == ["A"]
        assert [f.name for f in module.functions] == ["f"]
        assert module.has_main_block is True
        assert module.astroid_node is not None
        assert module.source_lines_of_code > 0
        assert project.errors == []

    def test_missing_file_and_directory_are_reported(self, tmp_path):
        (tmp_path / "mod.py").write_text("x = 1\n")
        (tmp_path / "sub").mkdir()
        project = _real_project(tmp_path)

        assert project.parse_file(tmp_path / "ghost.py") is None
        assert project.parse_file(tmp_path / "sub") is None
        assert len(project.get_errors_by_severity(ErrorSeverity.ERROR)) == 2

    def test_read_error_is_reported(self, tmp_path, monkeypatch):
        (tmp_path / "mod.py").write_text("x = 1\n")
        project = _real_project(tmp_path)
        monkeypatch.setattr(project.ast_parser, "read_source", Mock(side_effect=OSError("denied")))

        assert project.parse_file(tmp_path / "mod.py") is None
        assert "denied" in project.errors[0].message

    def test_undecodable_file_is_reported(self, tmp_path):
        (tmp_path / "mod.py").write_text("x = 1\n")
        (tmp_path / "bad.py").write_bytes(b"x = '\xff'\n")
        project = _real_project(tmp_path)

        assert project.parse_file(tmp_path / "bad.py") is None
        assert [e.severity for e in project.errors] == [ErrorSeverity.ERROR]

    def test_source_is_read_once_and_reused(self, tmp_path, monkeypatch):
        source = "def f():\n    return 1\n"
        (tmp_path / "mod.py").write_text(source)
        project = _real_project(tmp_path)
        read_source = Mock(wraps=project.ast_parser.read_source)
        parse_with_astroid = Mock(wraps=project.ast_parser.parse_with_astroid)
        monkeypatch.setattr(project.ast_parser, "read_source", read_source)
        monkeypatch.setattr(project.ast_parser, "parse_with_astroid", parse_with_astroid)

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert [f.name for f in module.functions] == ["f"]
        read_source.assert_called_once_with(tmp_path / "mod.py")
        parse_with_astroid.assert_called_once_with(str(tmp_path / "mod.py"), source=source)

    def test_pep263_encoding_is_used_for_line_metrics(self, tmp_path):
        (tmp_path / "mod.py").write_text("x = 1\n")
        (tmp_path / "latin.py").write_bytes(
            b"# -*- coding: latin-1 -*-\ndef f():\n    return '\xf1'\n"
        )
        project = _real_project(tmp_path)

        module = project.parse_file(tmp_path / "latin.py")

        assert module is not None
        assert module.functions[0].source_lines_of_code == 2
        assert project.errors == []

    def test_astroid_returning_nothing_keeps_basic_module(self, tmp_path):
        (tmp_path / "mod.py").write_text("x = 1\ny = 2\n")
        parser = Mock(spec=IASTParser)
        parser.read_source.side_effect = lambda path: Path(path).read_text()
        parser.parse_with_astroid.return_value = None
        project = Project(tmp_path, FileProcessor(), parser)

        module = project.parse_file(tmp_path / "mod.py")

        assert module is not None
        assert module.line_end == 2
        assert module.functions == []

    def test_syntax_error_falls_back_and_records_both_failures(self, tmp_path):
        (tmp_path / "broken.py").write_text("def broken(:\n    pass\n")
        project = _real_project(tmp_path)

        module = project.parse_file(tmp_path / "broken.py")

        assert module is not None  # módulo básico con el conteo de líneas
        severities = sorted(e.severity for e in project.errors)
        assert severities == [ErrorSeverity.WARNING, ErrorSeverity.ERROR]
        assert project.has_errors(ErrorSeverity.ERROR)


class TestParseAllFilesAndSummary:
    def test_parse_all_files_counts_failures_and_summary(self, tmp_path):
        (tmp_path / "ok.py").write_text(
            "class A:\n    def m(self):\n        pass\n\n\ndef f():\n    pass\n"
        )
        (tmp_path / "other.py").write_text("import json\n")
        project = _real_project(tmp_path)
        original = project.parse_file

        def flaky(path):
            if path.name == "other.py":
                return None
            return original(path)

        project.parse_file = flaky
        project.parse_all_files()

        summary = project.get_summary()
        assert summary["modules"] == ["ok"]
        assert summary["files_count"] == 2
        assert summary["total_functions"] == 1
        assert summary["total_classes"] == 1
        assert summary["total_methods"] == 1
        assert summary["errors_count"] == 0
        assert "modules=1" in str(project)
        assert "Project(" in repr(project)

    def test_parse_all_files_survives_unexpected_exceptions(self, tmp_path):
        (tmp_path / "a.py").write_text("x = 1\n")
        project = _real_project(tmp_path)
        project.parse_file = Mock(side_effect=RuntimeError("boom"))

        project.parse_all_files()

        assert project.modules == {}
        assert project.get_errors_by_severity(ErrorSeverity.ERROR)[0].message.endswith("boom")
        assert project.get_summary()["critical_errors"] == 0
