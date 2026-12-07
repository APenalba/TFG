"""Tests unitarios para el módulo ast_parser."""

import ast

import astroid
import pytest

from pypex.core.interfaces import ParsingError
from pypex.parser.ast_parser import ASTParser, resolve_module_name


@pytest.fixture
def valid_python_file(tmp_path):
    """Crea un archivo Python válido para pruebas."""
    file_path = tmp_path / "valid.py"
    with open(file_path, "w") as f:
        f.write(
            """
def hello(name):
    print(f"Hello, {name}!")

class Person:
    def __init__(self, name):
        self.name = name

    def greet(self):
        print(f"Hi, I'm {self.name}")

import os
from pathlib import Path
        """
        )
    return file_path


@pytest.fixture
def invalid_python_file(tmp_path):
    """Crea un archivo Python con errores de sintaxis."""
    file_path = tmp_path / "invalid.py"
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(
            """
def hello(name:
    print(f"Hello, {name}!")  # Error: falta un parentesis
        """
        )
    return file_path


@pytest.fixture
def ast_parser():
    """Crea una instancia de ASTParser para pruebas."""
    return ASTParser()


class TestASTParser:
    """Pruebas para la clase ASTParser."""

    def test_parse_file_valid(self, ast_parser, valid_python_file):
        """Prueba el parseo de un archivo Python válido."""
        ast_tree = ast_parser.parse_file(valid_python_file)

        # Verificar que es un AST válido
        assert isinstance(ast_tree, ast.Module)

        # Verificar que contiene las estructuras esperadas
        functions = [node for node in ast.walk(ast_tree) if isinstance(node, ast.FunctionDef)]
        classes = [node for node in ast.walk(ast_tree) if isinstance(node, ast.ClassDef)]
        imports = [
            node for node in ast.walk(ast_tree) if isinstance(node, (ast.Import, ast.ImportFrom))
        ]

        assert len(functions) == 3  # hello, __init__, greet
        assert len(classes) == 1  # Person
        assert len(imports) == 2  # import os, from pathlib import Path

    def test_parse_file_invalid(self, ast_parser, invalid_python_file):
        """Prueba el parseo de un archivo Python con errores de sintaxis."""
        with pytest.raises(ParsingError):
            ast_parser.parse_file(invalid_python_file)

    def test_parse_with_astroid_invalid(self, ast_parser, invalid_python_file):
        """Los errores de sintaxis con astroid también se reportan como ParsingError."""
        with pytest.raises(ParsingError):
            ast_parser.parse_with_astroid(invalid_python_file)

    def test_parse_file_pep263_latin1(self, ast_parser, tmp_path):
        """Se respeta la declaración de codificación PEP 263."""
        file_path = tmp_path / "latin.py"
        file_path.write_bytes("# -*- coding: latin-1 -*-\nname = 'ñandú'\n".encode("latin-1"))

        tree = ast_parser.parse_file(file_path)
        assign = tree.body[0]
        assert isinstance(assign, ast.Assign)
        assert isinstance(assign.value, ast.Constant)
        assert assign.value.value == "ñandú"

        astroid_tree = ast_parser.parse_with_astroid(file_path)
        assert isinstance(astroid_tree, astroid.nodes.Module)

    def test_parse_file_undecodable_raises_parsing_error(self, ast_parser, tmp_path):
        """Bytes no UTF-8 sin cookie de codificación -> ParsingError, no UnicodeDecodeError."""
        file_path = tmp_path / "bad_bytes.py"
        file_path.write_bytes(b"x = '\xff\xfe'\n")

        with pytest.raises(ParsingError):
            ast_parser.parse_file(file_path)
        with pytest.raises(ParsingError):
            ast_parser.parse_with_astroid(file_path)

    def test_parse_file_unknown_encoding_raises_parsing_error(self, ast_parser, tmp_path):
        file_path = tmp_path / "unknown_enc.py"
        file_path.write_bytes(b"# -*- coding: not-a-codec -*-\nx = 1\n")

        with pytest.raises(ParsingError):
            ast_parser.parse_file(file_path)

    def test_parse_file_nonexistent(self, ast_parser):
        """Prueba el parseo de un archivo que no existe."""
        with pytest.raises(FileNotFoundError):
            ast_parser.parse_file("nonexistent_file.py")

    def test_parse_with_astroid_valid(self, ast_parser, valid_python_file):
        """Prueba el parseo con astroid de un archivo válido."""
        astroid_tree = ast_parser.parse_with_astroid(valid_python_file)

        # Verificar que es un módulo astroid válido
        assert isinstance(astroid_tree, astroid.nodes.Module)

        # Verificar que contiene las estructuras esperadas
        functions = list(astroid_tree.nodes_of_class(astroid.nodes.FunctionDef))
        classes = list(astroid_tree.nodes_of_class(astroid.nodes.ClassDef))
        imports = list(astroid_tree.nodes_of_class(astroid.nodes.Import))
        imports_from = list(astroid_tree.nodes_of_class(astroid.nodes.ImportFrom))

        assert len(functions) == 3  # hello, __init__, greet
        assert len(classes) == 1  # Person
        assert len(imports) == 1  # import os
        assert len(imports_from) == 1  # from pathlib import Path

    def test_parse_with_astroid_nonexistent(self, ast_parser):
        """Prueba el parseo con astroid de un archivo que no existe."""
        with pytest.raises(FileNotFoundError):
            ast_parser.parse_with_astroid("nonexistent_file.py")

    def test_extract_functions(self, ast_parser, valid_python_file):
        """Prueba la extracción de funciones de un AST."""
        ast_tree = ast_parser.parse_file(valid_python_file)
        functions = ast_parser.extract_functions(ast_tree)

        assert len(functions) == 3
        assert functions[0].name == "hello"
        assert functions[1].name == "__init__"
        assert functions[2].name == "greet"

    def test_extract_classes(self, ast_parser, valid_python_file):
        """Prueba la extracción de clases de un AST."""
        ast_tree = ast_parser.parse_file(valid_python_file)
        classes = ast_parser.extract_classes(ast_tree)

        assert len(classes) == 1
        assert classes[0].name == "Person"

    def test_extract_imports(self, ast_parser, valid_python_file):
        """Prueba la extracción de imports de un AST."""
        ast_tree = ast_parser.parse_file(valid_python_file)
        imports = ast_parser.extract_imports(ast_tree)

        assert len(imports) == 2
        assert "os" in imports
        assert "pathlib" in imports

    def test_resolve_module_name_uses_package_path(self, tmp_path):
        package = tmp_path / "pypex" / "core"
        package.mkdir(parents=True)
        (tmp_path / "pypex" / "__init__.py").touch()
        (package / "__init__.py").touch()
        assert resolve_module_name(package / "analyzer.py") == "pypex.core.analyzer"
        assert resolve_module_name(tmp_path / "pypex" / "__init__.py") == "pypex"

    def test_resolve_module_name_project_root_and_fallback(self, tmp_path):
        file_path = tmp_path / "flat" / "consumer.py"
        file_path.parent.mkdir()
        file_path.touch()
        assert resolve_module_name(file_path, tmp_path) == "flat.consumer"
        assert resolve_module_name(file_path) == "consumer"

    def test_parse_with_astroid_sets_dotted_package_name(self, ast_parser, tmp_path):
        package = tmp_path / "pkg"
        package.mkdir()
        (package / "__init__.py").touch()
        module_path = package / "consumer.py"
        module_path.write_text("def run(): pass\n", encoding="utf-8")
        assert ast_parser.parse_with_astroid(module_path).name == "pkg.consumer"

    def test_parse_with_astroid_uses_project_root_for_namespace_packages(
        self, ast_parser, tmp_path
    ):
        """Un módulo de un paquete PEP 420 (sin __init__.py) se nombra desde la raíz."""
        module_path = tmp_path / "ns" / "sub" / "tools.py"
        module_path.parent.mkdir(parents=True)
        module_path.write_text("def use(): pass\n", encoding="utf-8")

        assert ast_parser.parse_with_astroid(module_path).name == "tools"
        named = ast_parser.parse_with_astroid(module_path, project_root=tmp_path)
        assert named.name == "ns.sub.tools"
        as_text = ast_parser.parse_with_astroid(str(module_path), project_root=str(tmp_path))
        assert as_text.name == "ns.sub.tools"

    def test_parse_with_astroid_project_root_keeps_classic_package_name(self, ast_parser, tmp_path):
        package = tmp_path / "src" / "pkg"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        module_path = package / "consumer.py"
        module_path.write_text("x = 1\n", encoding="utf-8")

        tree = ast_parser.parse_with_astroid(module_path, project_root=tmp_path)

        assert tree.name == "pkg.consumer"

    def test_extract_functions_includes_async_functions(self, ast_parser, tmp_path):
        file_path = tmp_path / "async_mod.py"
        file_path.write_text(
            "def sync_one():\n    pass\n\n"
            "async def async_one():\n    pass\n\n"
            "class Service:\n"
            "    async def fetch(self):\n"
            "        async def inner():\n"
            "            pass\n",
            encoding="utf-8",
        )

        functions = ast_parser.extract_functions(ast_parser.parse_file(file_path))

        assert sorted(f.name for f in functions) == ["async_one", "fetch", "inner", "sync_one"]
        assert sum(isinstance(f, ast.AsyncFunctionDef) for f in functions) == 3
