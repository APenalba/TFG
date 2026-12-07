"""Tests para el módulo FileProcessor."""

import os
import re
from pathlib import PureWindowsPath
from unittest.mock import patch

import pytest

from pypex.core.file_processor import FileProcessor, _normalize_glob, glob_to_regex
from pypex.core.interfaces import ParsingError


class TestFileProcessor:
    """Tests para la clase FileProcessor."""

    def test_init_default_patterns(self):
        """Test inicialización con patrones por defecto."""
        processor = FileProcessor()

        assert processor.max_file_size == 1024 * 1024
        assert len(processor.ignore_patterns) == 9
        assert "**/__pycache__/**" in processor.ignore_patterns
        assert "**/.git/**" in processor.ignore_patterns
        assert len(processor._compiled_patterns) == 9

    def test_init_custom_patterns(self):
        """Test inicialización con patrones personalizados."""
        custom_patterns = ["**/test/**", "*.tmp"]
        processor = FileProcessor(ignore_patterns=custom_patterns, max_file_size=512 * 1024)

        assert processor.ignore_patterns == custom_patterns
        assert processor.max_file_size == 512 * 1024

    def test_compile_patterns_absolute_double_star(self):
        """Test compilación de patrones con **/ al inicio y /** al final."""
        processor = FileProcessor(ignore_patterns=["**/__pycache__/**"])

        assert len(processor._compiled_patterns) == 1
        pattern = processor._compiled_patterns[0]
        assert pattern.search("some/path/__pycache__/file.pyc") is not None
        assert pattern.search("__pycache__/other/file.py") is not None
        assert pattern.search("some/path/__pycache__x/file.py") is None

    def test_compile_patterns_ending_with_triple_star(self):
        """Test compilación de patrones que terminan con /**."""
        processor = FileProcessor(ignore_patterns=[".git/**"])

        assert len(processor._compiled_patterns) == 1
        pattern = processor._compiled_patterns[0]
        assert pattern.search(".git") is not None
        assert pattern.search(".git/file") is not None
        assert pattern.search(".github/file") is None

    def test_compile_patterns_starting_with_double_star(self):
        """Test compilación de patrones que empiezan con **/."""
        processor = FileProcessor(ignore_patterns=["**/*.tmp"])

        pattern = processor._compiled_patterns[0]
        assert pattern.search("some/path/file.tmp") is not None
        assert pattern.search("file.tmp") is not None
        assert pattern.search("file.tmpx") is None

    def test_compile_patterns_relative(self):
        """Test compilación de patrones relativos."""
        processor = FileProcessor(ignore_patterns=["build/*", "test.py"])

        assert len(processor._compiled_patterns) == 2
        build_pattern, test_pattern = processor._compiled_patterns

        assert build_pattern.search("build/file.py") is not None
        assert build_pattern.search("other/build/file.py") is None
        assert test_pattern.search("test.py") is not None
        assert test_pattern.search("sub/test.py") is not None

    def test_empty_pattern_is_discarded(self):
        """Los patrones vacíos no generan regex (no deben excluir todo)."""
        processor = FileProcessor(ignore_patterns=["", "/", "./"])
        assert processor._compiled_patterns == []

    @patch("os.name", "nt")
    def test_compile_patterns_windows(self):
        """Test compilación de patrones en Windows (case insensitive)."""
        processor = FileProcessor(ignore_patterns=["Test/**"])

        pattern = processor._compiled_patterns[0]
        assert pattern.flags & re.IGNORECASE

    @patch("os.name", "posix")
    def test_compile_patterns_unix(self):
        """Test compilación de patrones en Unix (case sensitive)."""
        processor = FileProcessor(ignore_patterns=["Test/**"])

        pattern = processor._compiled_patterns[0]
        assert not (pattern.flags & re.IGNORECASE)

    def test_should_ignore_absolute_patterns(self, tmp_path):
        """Test should_ignore con patrones absolutos."""
        processor = FileProcessor(ignore_patterns=["**/__pycache__/**"])

        # Crear estructura de directorios
        cache_dir = tmp_path / "__pycache__"
        cache_dir.mkdir()
        cache_file = cache_dir / "test.pyc"
        cache_file.write_text("# cache file")

        assert processor.should_ignore(cache_file, tmp_path) is True

        # Archivo normal no debería ser ignorado
        normal_file = tmp_path / "test.py"
        normal_file.write_text("# normal file")
        assert processor.should_ignore(normal_file, tmp_path) is False

    def test_should_ignore_windows_path_normalization(self, tmp_path):
        """Test normalización de rutas y patrones de Windows (en cualquier plataforma)."""
        # Los patrones escritos con barras invertidas se normalizan a POSIX
        assert _normalize_glob("**\\__pycache__\\**") == ("**/__pycache__/**", False, False)
        assert _normalize_glob(".\\build\\") == ("build", True, False)
        assert _normalize_glob("\\dist\\*.py") == ("dist/*.py", False, True)

        processor = FileProcessor(ignore_patterns=["**\\__pycache__\\**"])

        cache_dir = tmp_path / "__pycache__"
        cache_dir.mkdir()
        cache_file = cache_dir / "test.pyc"
        cache_file.write_text("# cache file")
        assert processor.should_ignore(cache_file, tmp_path) is True

        # Una ruta de Windows relativa a la raíz se compara en formato POSIX (con /)
        windows_relative = PureWindowsPath(r"C:\proyecto\pkg\__pycache__\mod.pyc").relative_to(
            PureWindowsPath(r"C:\proyecto")
        )
        posix_relative = windows_relative.as_posix()
        assert posix_relative == "pkg/__pycache__/mod.pyc"
        assert any(regex.search(posix_relative) for regex in processor._compiled_patterns)

    def test_should_ignore_relative_patterns(self, tmp_path):
        """Test should_ignore con patrones relativos."""
        processor = FileProcessor(ignore_patterns=["build/*"])

        # Crear directorio build
        build_dir = tmp_path / "build"
        build_dir.mkdir()
        build_file = build_dir / "output.py"
        build_file.write_text("# build file")

        assert processor.should_ignore(build_file, tmp_path) is True

        # Archivo en raíz no debería ser ignorado
        root_file = tmp_path / "main.py"
        root_file.write_text("# main file")
        assert processor.should_ignore(root_file, tmp_path) is False

    def test_should_ignore_path_outside_scan_root(self, tmp_path):
        """Test should_ignore con ruta fuera del directorio de escaneo."""
        processor = FileProcessor(ignore_patterns=["build/*"])

        # Crear directorio temporal diferente
        other_tmp = tmp_path.parent / "other_tmp"
        other_tmp.mkdir(exist_ok=True)
        other_file = other_tmp / "test.py"
        other_file.write_text("# other file")

        # No debería ser ignorado porque está fuera del scan_root
        assert processor.should_ignore(other_file, tmp_path) is False

    def test_should_ignore_file_size_limit(self, tmp_path):
        """Test should_ignore con límite de tamaño de archivo."""
        processor = FileProcessor(max_file_size=10)  # 10 bytes

        # Archivo pequeño
        small_file = tmp_path / "small.py"
        small_file.write_text("x=1")  # < 10 bytes
        assert processor.should_ignore(small_file, tmp_path) is False

        # Archivo grande
        large_file = tmp_path / "large.py"
        large_file.write_text("x=" + "1" * 20)  # > 10 bytes
        assert processor.should_ignore(large_file, tmp_path) is True

    def test_should_ignore_directory_not_affected_by_size(self, tmp_path):
        """Test que los directorios no se ven afectados por el límite de tamaño."""
        processor = FileProcessor(max_file_size=10)

        # Directorio no debería ser ignorado por tamaño
        test_dir = tmp_path / "test_dir"
        test_dir.mkdir()
        assert processor.should_ignore(test_dir, tmp_path) is False

    def test_should_ignore_file_size_exceeds_limit_return_true(self, tmp_path):
        """Test para cubrir específicamente las líneas 144-145: when file size > max_file_size return True."""
        processor = FileProcessor(max_file_size=5)  # 5 bytes limit

        # Crear archivo que exceda el límite
        large_file = tmp_path / "large.py"
        large_file.write_text("print('Hello World')")  # > 5 bytes

        # Verificar que el archivo es efectivamente más grande que el límite
        assert large_file.stat().st_size > 5

        # El archivo debe ser ignorado por tamaño
        result = processor.should_ignore(large_file, tmp_path)
        assert result is True  # Esta línea cubre la línea 145 (return True)

    def test_find_python_files_nonexistent_path(self):
        """Test find_python_files con ruta inexistente."""
        processor = FileProcessor()

        with pytest.raises(FileNotFoundError, match="La ruta .* no existe"):
            processor.find_python_files("/nonexistent/path")

    def test_find_python_files_single_file(self, tmp_path):
        """Test find_python_files con un solo archivo Python."""
        processor = FileProcessor()

        # Crear archivo Python
        py_file = tmp_path / "test.py"
        py_file.write_text("# test file")

        files = processor.find_python_files(py_file)
        assert len(files) == 1
        assert files[0] == py_file.resolve()

    def test_find_python_files_single_non_python_file(self, tmp_path):
        """Test find_python_files con archivo no Python."""
        processor = FileProcessor()

        # Crear archivo no Python
        txt_file = tmp_path / "test.txt"
        txt_file.write_text("# test file")

        files = processor.find_python_files(txt_file)
        assert len(files) == 0

    def test_find_python_files_single_ignored_file(self, tmp_path):
        """Test find_python_files con archivo Python ignorado."""
        # Usar un patrón relativo que coincida exactamente
        processor = FileProcessor(ignore_patterns=["test.py"])

        # Crear archivo Python
        py_file = tmp_path / "test.py"
        py_file.write_text("# test file")

        # Necesitamos llamar con el directorio padre para que el patrón relativo funcione
        files = processor.find_python_files(tmp_path)
        assert len(files) == 0

    def test_find_python_files_directory_with_python_files(self, tmp_path):
        """Test find_python_files con directorio que contiene archivos Python."""
        processor = FileProcessor()

        # Crear varios archivos Python
        (tmp_path / "main.py").write_text("# main")
        (tmp_path / "utils.py").write_text("# utils")
        (tmp_path / "README.md").write_text("# readme")

        # Crear subdirectorio con más archivos
        subdir = tmp_path / "modules"
        subdir.mkdir()
        (subdir / "module1.py").write_text("# module1")
        (subdir / "module2.py").write_text("# module2")

        files = processor.find_python_files(tmp_path)
        python_files = [f.name for f in files]

        assert len(files) == 4
        assert "main.py" in python_files
        assert "utils.py" in python_files
        assert "module1.py" in python_files
        assert "module2.py" in python_files

    def test_find_python_files_directory_with_ignored_subdirs(self, tmp_path):
        """Test find_python_files con subdirectorios ignorados."""
        processor = FileProcessor(ignore_patterns=["**/__pycache__/**"])

        # Crear archivos normales
        (tmp_path / "main.py").write_text("# main")

        # Crear directorio __pycache__ con archivos
        cache_dir = tmp_path / "__pycache__"
        cache_dir.mkdir()
        (cache_dir / "main.cpython-39.pyc").write_text("# cached")
        (cache_dir / "test.py").write_text("# should be ignored")

        files = processor.find_python_files(tmp_path)
        python_files = [f.name for f in files]

        assert len(files) == 1
        assert "main.py" in python_files
        assert "test.py" not in python_files

    def test_find_python_files_with_ignored_files(self, tmp_path):
        """Test find_python_files con archivos ignorados."""
        processor = FileProcessor(ignore_patterns=["test_*.py"])

        # Crear archivos
        (tmp_path / "main.py").write_text("# main")
        (tmp_path / "test_unit.py").write_text("# test")
        (tmp_path / "test_integration.py").write_text("# test")
        (tmp_path / "utils.py").write_text("# utils")

        files = processor.find_python_files(tmp_path)
        python_files = [f.name for f in files]

        assert len(files) == 2
        assert "main.py" in python_files
        assert "utils.py" in python_files
        assert "test_unit.py" not in python_files
        assert "test_integration.py" not in python_files

    def test_read_file_success(self, tmp_path):
        """Test read_file con archivo válido."""
        processor = FileProcessor()

        test_file = tmp_path / "test.py"
        content = "def hello():\n    print('Hello World')"
        test_file.write_text(content, encoding="utf-8")

        result = processor.read_file(test_file)
        assert result == content

    def test_read_file_nonexistent(self):
        """Test read_file con archivo inexistente."""
        processor = FileProcessor()

        with pytest.raises(FileNotFoundError, match="El archivo .* no existe"):
            processor.read_file("/nonexistent/file.py")

    def test_read_file_directory(self, tmp_path):
        """Test read_file con directorio en lugar de archivo."""
        processor = FileProcessor()

        test_dir = tmp_path / "test_dir"
        test_dir.mkdir()

        with pytest.raises(FileNotFoundError, match="El archivo .* no existe"):
            processor.read_file(test_dir)

    def test_read_file_unicode_decode_error_fallback_success(self, tmp_path):
        """Test read_file con error de decodificación UTF-8 pero éxito con latin-1."""
        processor = FileProcessor()

        test_file = tmp_path / "test.py"
        # Escribir contenido con caracteres latin-1 que fallarán en UTF-8
        with open(test_file, "wb") as f:
            f.write(b"# Contenido con caracteres especiales \xff\xfe")

        # El método debería intentar latin-1 como fallback
        result = processor.read_file(test_file)
        assert isinstance(result, str)
        assert len(result) > 0

    @patch("builtins.open")
    def test_read_file_unicode_decode_error_fallback_failure(self, mock_open_func, tmp_path):
        """Test read_file cuando tanto UTF-8 como latin-1 fallan."""
        processor = FileProcessor()

        test_file = tmp_path / "test.py"
        test_file.write_text("dummy")  # Crear archivo real para que exists() pase

        # Configurar mock para que UTF-8 falle con UnicodeDecodeError
        # y latin-1 falle con otra excepción
        mock_open_func.side_effect = [
            UnicodeDecodeError("utf-8", b"", 0, 1, "invalid start byte"),
            Exception("Encoding error"),
        ]

        with pytest.raises(ValueError, match="No se puede leer el archivo"):
            processor.read_file(test_file)

    @patch("builtins.open")
    def test_read_file_general_exception(self, mock_open_func, tmp_path):
        """Test read_file con excepción general."""
        processor = FileProcessor()

        test_file = tmp_path / "test.py"
        test_file.write_text("dummy")  # Crear archivo real

        mock_open_func.side_effect = OSError("Disk error")

        with pytest.raises(ValueError, match="Error al leer el archivo"):
            processor.read_file(test_file)

    def test_process_file_success(self, tmp_path):
        """Test process_file con archivo válido."""
        processor = FileProcessor()

        test_file = tmp_path / "test.py"
        content = "def hello():\n    print('Hello World')\n    return True"
        test_file.write_text(content)

        result = processor.process_file(test_file)

        assert result["path"] == str(test_file)
        assert result["name"] == "test.py"
        assert result["size"] == test_file.stat().st_size
        assert result["lines"] == 3
        assert result["content"] == content

    def test_process_file_nonexistent(self):
        """Test process_file con archivo inexistente."""
        processor = FileProcessor()

        with pytest.raises(FileNotFoundError, match="El archivo .* no existe"):
            processor.process_file("/nonexistent/file.py")

    def test_process_file_directory(self, tmp_path):
        """Test process_file con directorio."""
        processor = FileProcessor()

        test_dir = tmp_path / "test_dir"
        test_dir.mkdir()

        with pytest.raises(FileNotFoundError, match="El archivo .* no existe"):
            processor.process_file(test_dir)

    def test_process_file_non_python(self, tmp_path):
        """Test process_file con archivo no Python."""
        processor = FileProcessor()

        test_file = tmp_path / "test.txt"
        test_file.write_text("Not Python code")

        with pytest.raises(ParsingError, match="no es un archivo Python"):
            processor.process_file(test_file)

    @patch.object(FileProcessor, "read_file")
    def test_process_file_read_error(self, mock_read_file, tmp_path):
        """Test process_file cuando read_file lanza excepción."""
        processor = FileProcessor()

        test_file = tmp_path / "test.py"
        test_file.write_text("dummy content")

        mock_read_file.side_effect = Exception("Read error")

        with pytest.raises(ParsingError, match="Error al procesar el archivo"):
            processor.process_file(test_file)

    def test_empty_file_processing(self, tmp_path):
        """Test procesamiento de archivo vacío."""
        processor = FileProcessor()

        test_file = tmp_path / "empty.py"
        test_file.write_text("")

        result = processor.process_file(test_file)

        assert result["lines"] == 0
        assert result["content"] == ""
        assert result["size"] == 0

    def test_file_with_only_whitespace(self, tmp_path):
        """Test procesamiento de archivo con solo espacios en blanco."""
        processor = FileProcessor()

        test_file = tmp_path / "whitespace.py"
        content = "   \n\n\t\n  "
        test_file.write_text(content)

        result = processor.process_file(test_file)

        assert result["lines"] == 4
        assert result["content"] == content

    def test_pattern_with_dots_and_special_chars(self):
        """Los puntos y metacaracteres regex se escapan como literales."""
        processor = FileProcessor(ignore_patterns=["*.pyc", "file.test.*"])

        assert len(processor._compiled_patterns) == 2
        pyc, file_test = processor._compiled_patterns
        assert pyc.search("a.pyc") is not None
        assert pyc.search("a_pyc") is None
        assert file_test.search("file.test.py") is not None
        assert file_test.search("fileXtestXpy") is None

    def test_pattern_with_complex_glob(self):
        """Test patrones glob complejos."""
        processor = FileProcessor(ignore_patterns=["src/**/test_*.py", "build/**"])

        assert len(processor._compiled_patterns) == 2
        deep, build = processor._compiled_patterns
        assert deep.search("src/test_a.py") is not None
        assert deep.search("src/x/y/test_a.py") is not None
        assert build.search("build") is not None
        assert build.search("build/x/y.py") is not None

    def test_very_long_path_handling(self, tmp_path):
        """Test manejo de rutas muy largas."""
        processor = FileProcessor()

        # Crear estructura de directorios profunda
        deep_path = tmp_path
        for i in range(10):
            deep_path = deep_path / f"level_{i}"
            deep_path.mkdir()

        test_file = deep_path / "deep_file.py"
        test_file.write_text("# Deep file")

        files = processor.find_python_files(tmp_path)
        assert len(files) == 1
        assert files[0].name == "deep_file.py"

    def test_should_ignore_signature_compatibility(self, tmp_path):
        """Test que should_ignore funciona con la signatura de la interfaz."""
        processor = FileProcessor()

        test_file = tmp_path / "test.py"
        test_file.write_text("# test")

        # La interfaz especifica solo un parámetro, pero la implementación necesita dos
        # Verificar que funciona cuando se llama desde find_python_files
        files = processor.find_python_files(tmp_path)
        assert len(files) == 1

    def test_complex_pattern_compilation_cases(self):
        """Test casos específicos de compilación de patrones."""
        processor1 = FileProcessor(ignore_patterns=["**/*test.py"])
        assert processor1._compiled_patterns[0].search("a/b/my_test.py") is not None

        processor2 = FileProcessor(ignore_patterns=["src/**/tests/*"])
        assert processor2._compiled_patterns[0].search("src/a/tests/x.py") is not None
        assert processor2._compiled_patterns[0].search("src/tests/x.py") is not None

        processor3 = FileProcessor(ignore_patterns=["build/temp/*"])
        assert processor3._compiled_patterns[0].search("build/temp/x.py") is not None
        assert processor3._compiled_patterns[0].search("build/temp/a/x.py") is None


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        # Patrones de segmento (sin '/')
        ("test_*.py", "test_a.py", True),
        ("test_*.py", "sub/test_a.py", True),
        ("test_*.py", "my_test_a.py", False),
        ("__pycache__", "__pycache__/a.pyc", True),
        ("__pycache__", "pkg/__pycache__", True),
        ("__pycache__", "pkg/my__pycache__/a.py", False),
        ("*.pyc", "a/b/c.pyc", True),
        ("foo+bar(1).py", "foo+bar(1).py", True),
        ("foo+bar(1).py", "fooobar(1).py", False),
        ("a$b.py", "a$b.py", True),
        ("file?.py", "file1.py", True),
        ("file?.py", "file12.py", False),
        ("file[0-9].py", "file3.py", True),
        ("file[!0-9].py", "file3.py", False),
        ("file[!0-9].py", "filex.py", True),
        ("file[.py", "file[.py", True),
        # Patrones con '/'
        ("**/venv/**", "venv", True),
        ("**/venv/**", "a/venv/b.py", True),
        ("**/venv/**", "venv/b.py", True),
        ("**/venv/**", "setup_venv.py", False),
        ("**/venv/**", "venv2/a.py", False),
        ("**/.git/**", ".git/config", True),
        ("**/.git/**", ".github/workflows/ci.py", False),
        ("**/.git/**", ".gitignore", False),
        ("foo/**/bar.py", "foo/bar.py", True),
        ("foo/**/bar.py", "foo/x/y/bar.py", True),
        ("foo/**/bar.py", "other/foo/bar.py", False),
        ("foo/**/bar.py", "foo/xbar.py", False),
        ("tests/*", "tests/a.py", True),
        ("tests/*", "tests/sub", True),
        ("tests/*", "x/tests/a.py", False),
        ("tests/*", "tests", False),
        ("**/*.md", "docs/a.md", True),
        ("**/*.md", "a.md", True),
        ("**/*.md", "a.mdx", False),
        ("**", "anything/at/all.py", True),
        ("build/", "build", True),
        ("build/", "build/a.py", True),
        ("build/", "src/build/a.py", True),
        ("build/", "rebuild/a.py", False),
        ("build/out/", "build/out/a.py", True),
        ("build/out/", "x/build/out/a.py", False),
        (".\\build\\*", "build/a.py", True),
        ("./build/*", "build/a.py", True),
        ("/build", "build", True),
        ("/build", "src/build/a.py", False),
        ("a+b/(c)/$d.py", "a+b/(c)/$d.py", True),
        ("a+b/(c)/$d.py", "aab/c/d.py", False),
    ],
)
def test_glob_to_regex_matching(pattern, path, expected):
    """Casos de borde de la traducción glob -> regex con fronteras de segmento."""
    regex = glob_to_regex(pattern)
    assert regex is not None
    assert (re.search(regex, path) is not None) is expected


class TestSegmentBoundariesEndToEnd:
    """Comprobaciones con should_ignore / find_python_files sobre el sistema de ficheros."""

    def test_basename_pattern_matches_subdirectories(self, tmp_path):
        _touch(tmp_path / "test_a.py")
        _touch(tmp_path / "sub" / "test_a.py")
        _touch(tmp_path / "my_test_a.py")
        files = FileProcessor(ignore_patterns=["test_*.py"]).find_python_files(tmp_path)
        assert sorted(f.relative_to(tmp_path).as_posix() for f in files) == ["my_test_a.py"]

    def test_default_patterns_do_not_overmatch(self, tmp_path):
        _touch(tmp_path / "setup_venv.py")
        _touch(tmp_path / "venv2" / "a.py")
        _touch(tmp_path / ".github" / "workflows" / "ci.py")
        _touch(tmp_path / "venv" / "lib.py")
        _touch(tmp_path / "pkg" / ".git" / "x.py")
        files = FileProcessor().find_python_files(tmp_path)
        assert sorted(f.relative_to(tmp_path).as_posix() for f in files) == [
            ".github/workflows/ci.py",
            "setup_venv.py",
            "venv2/a.py",
        ]

    def test_dir_only_pattern_prunes_directory(self, tmp_path):
        _touch(tmp_path / "build" / "a.py")
        _touch(tmp_path / "src" / "build" / "b.py")
        _touch(tmp_path / "src" / "c.py")
        files = FileProcessor(ignore_patterns=["build/"]).find_python_files(tmp_path)
        assert [f.relative_to(tmp_path).as_posix() for f in files] == ["src/c.py"]


def _touch(path):
    """Crea un archivo Python mínimo, incluyendo los directorios padre."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x = 1\n")
    return path


class TestScanRootRelativeMatching:
    """Los patrones se evalúan contra la ruta relativa a la raíz del escaneo."""

    def test_project_under_venv_directory_is_scanned(self, tmp_path):
        proj = tmp_path / "venv" / "proj"
        _touch(proj / "main.py")
        _touch(proj / "pkg" / "mod.py")

        files = FileProcessor().find_python_files(proj)

        assert len(files) == 2

    @pytest.mark.parametrize(
        "name",
        ["venv", ".venv", "node_modules", ".git", "__pycache__", ".tox", ".mypy_cache"],
    )
    def test_ancestor_directory_names_do_not_exclude_project(self, tmp_path, name):
        proj = tmp_path / name / "proj"
        _touch(proj / "app.py")

        files = FileProcessor().find_python_files(proj)

        assert len(files) == 1

    def test_default_patterns_still_exclude_inside_project(self, tmp_path):
        proj = tmp_path / "venv" / "proj"
        _touch(proj / ".venv" / "x.py")
        _touch(proj / "venv" / "lib" / "y.py")
        _touch(proj / "node_modules" / "z.py")
        _touch(proj / ".git" / "hooks" / "h.py")
        _touch(proj / "pkg" / "__pycache__" / "c.py")
        _touch(proj / ".tox" / "t.py")
        _touch(proj / "pkg" / "ok.py")

        files = FileProcessor().find_python_files(proj)

        assert {f.name for f in files} == {"ok.py"}

    def test_custom_build_pattern_excludes_only_inside_project(self, tmp_path):
        proj = tmp_path / "build" / "proj"
        _touch(proj / "src" / "a.py")
        _touch(proj / "build" / "gen.py")
        _touch(proj / "sub" / "build" / "gen2.py")

        files = FileProcessor(ignore_patterns=["build/**"]).find_python_files(proj)
        # Un patrón con '/' se ancla a la raíz del proyecto (como gitignore).
        assert {f.name for f in files} == {"a.py", "gen2.py"}

        files = FileProcessor(ignore_patterns=["**/build/**"]).find_python_files(proj)
        assert {f.name for f in files} == {"a.py"}

    def test_relative_pattern_ignores_ancestors(self, tmp_path):
        proj = tmp_path / "build" / "proj"
        _touch(proj / "x.py")
        _touch(proj / "build" / "y.py")
        processor = FileProcessor(ignore_patterns=["build/*"])

        assert processor.should_ignore(proj / "x.py", proj) is False
        assert processor.should_ignore(proj / "build" / "y.py", proj) is True

    def test_should_ignore_scan_root_itself_is_never_ignored(self, tmp_path):
        root = tmp_path / ".venv"
        root.mkdir()

        assert FileProcessor().should_ignore(root, root) is False

    def test_find_python_files_single_file_under_ignored_ancestor(self, tmp_path):
        file = _touch(tmp_path / ".venv" / "tool.py")

        files = FileProcessor().find_python_files(file)

        assert files == [file.resolve()]

    @pytest.mark.skipif(
        os.name == "nt", reason="Los enlaces simbólicos requieren permisos en Windows"
    )
    def test_should_ignore_symlink_inside_project_pointing_outside(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        _touch(tmp_path / "real_env" / "x.py")
        (proj / ".venv").symlink_to(tmp_path / "real_env", target_is_directory=True)

        assert FileProcessor().should_ignore(proj / ".venv", proj) is True


class TestIgnorePatternsDefaults:
    def test_empty_ignore_patterns_disables_exclusions(self, tmp_path):
        _touch(tmp_path / ".venv" / "lib.py")
        _touch(tmp_path / "__pycache__" / "m.py")

        processor = FileProcessor(ignore_patterns=[])

        assert processor.ignore_patterns == []
        assert processor.should_ignore(tmp_path / ".venv" / "lib.py", tmp_path) is False
        assert processor.should_ignore(tmp_path / "__pycache__" / "m.py", tmp_path) is False

    def test_none_ignore_patterns_keeps_defaults(self):
        processor = FileProcessor(ignore_patterns=None)

        assert len(processor.ignore_patterns) == 9
        assert "**/.venv/**" in processor.ignore_patterns

    def test_defaults_are_not_shared_between_instances(self):
        first = FileProcessor()
        first.ignore_patterns.append("**/extra/**")

        assert len(FileProcessor().ignore_patterns) == 9


class TestInvalidIgnorePatterns:
    def test_invalid_regex_raises_descriptive_value_error(self):
        with pytest.raises(ValueError, match=r"Patrón de exclusión inválido '\[z-a\]\.py'"):
            FileProcessor(ignore_patterns=["ok/**", "[z-a].py"])

    def test_value_error_chains_original_re_error(self):
        with pytest.raises(ValueError) as exc_info:
            FileProcessor(ignore_patterns=["[z-a]"])

        assert isinstance(exc_info.value.__cause__, re.error)


class TestGlobToRegexDoubleStar:
    def test_bare_double_star_uses_dedicated_branch(self):
        assert glob_to_regex("**") == "^.*$"
        assert glob_to_regex("./**/") == "^.*$"

    def test_bare_double_star_ignores_everything(self, tmp_path):
        _touch(tmp_path / "a.py")
        _touch(tmp_path / "pkg" / "b.py")

        assert FileProcessor(ignore_patterns=["**"]).find_python_files(tmp_path) == []


class TestDirOnlyPatterns:
    def test_dir_only_pattern_does_not_ignore_file_with_same_name(self, tmp_path):
        _touch(tmp_path / "build.py")
        _touch(tmp_path / "pkg" / "build.py")

        files = FileProcessor(ignore_patterns=["build.py/"]).find_python_files(tmp_path)

        assert sorted(p.relative_to(tmp_path).as_posix() for p in files) == [
            "build.py",
            "pkg/build.py",
        ]

    def test_dir_only_pattern_ignores_directory_with_that_name(self, tmp_path):
        _touch(tmp_path / "keep.py")
        _touch(tmp_path / "gen.py" / "inner.py")

        files = FileProcessor(ignore_patterns=["gen.py/"]).find_python_files(tmp_path)

        assert [p.relative_to(tmp_path).as_posix() for p in files] == ["keep.py"]

    def test_should_ignore_dir_only_pattern_checks_files_by_parent(self, tmp_path):
        _touch(tmp_path / "build" / "a.py")
        _touch(tmp_path / "src" / "build")  # archivo regular llamado "build"
        processor = FileProcessor(ignore_patterns=["build/"])

        assert processor.should_ignore(tmp_path / "build", tmp_path) is True
        assert processor.should_ignore(tmp_path / "build" / "a.py", tmp_path) is True
        assert processor.should_ignore(tmp_path / "src" / "build", tmp_path) is False

    def test_anchored_dir_only_pattern_does_not_ignore_regular_file(self, tmp_path):
        _touch(tmp_path / "build" / "out")  # archivo regular, no directorio
        _touch(tmp_path / "build" / "keep.py")
        processor = FileProcessor(ignore_patterns=["build/out/"])

        assert processor.should_ignore(tmp_path / "build" / "out", tmp_path) is False
        assert processor.find_python_files(tmp_path) == [tmp_path / "build" / "keep.py"]

    def test_file_pattern_without_trailing_slash_still_matches_files(self, tmp_path):
        _touch(tmp_path / "build.py")

        processor = FileProcessor(ignore_patterns=["build.py"])

        assert processor.should_ignore(tmp_path / "build.py", tmp_path) is True


class TestBrokenSymlinks:
    @pytest.mark.skipif(os.name == "nt", reason="los enlaces simbólicos requieren privilegios")
    def test_broken_python_symlink_is_skipped(self, tmp_path):
        _touch(tmp_path / "real.py")
        (tmp_path / "dangling.py").symlink_to(tmp_path / "missing.py")

        files = FileProcessor(ignore_patterns=[]).find_python_files(tmp_path)

        assert files == [tmp_path / "real.py"]

    @pytest.mark.skipif(os.name == "nt", reason="los enlaces simbólicos requieren privilegios")
    def test_valid_python_symlink_is_kept(self, tmp_path):
        _touch(tmp_path / "target" / "real.py")
        (tmp_path / "link.py").symlink_to(tmp_path / "target" / "real.py")

        files = FileProcessor(ignore_patterns=["target/"]).find_python_files(tmp_path)

        assert files == [tmp_path / "link.py"]
