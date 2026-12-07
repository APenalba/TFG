"""Procesador de archivos y directorios para análisis de código Python.

Este módulo implementa el procesamiento de archivos, incluyendo descoberta
de archivos Python, filtrado mediante patrones de exclusión, validación
de tamaños y lectura robusta de contenido con soporte multiplataforma.

Classes:
    FileProcessor: Procesador principal de archivos y directorios

Note:
    Utiliza patrones glob compilados para optimizar rendimiento. Todos los patrones
    se evalúan contra la ruta relativa a la raíz del escaneo, de modo que los
    directorios situados por encima de la raíz nunca provocan exclusiones.
"""

import os
import re
from pathlib import Path
from re import Pattern
from typing import Any

from pypex.core.interfaces import IFileProcessor, ParsingError
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

DEFAULT_IGNORE_PATTERNS = [
    "**/__pycache__/**",
    "**/.git/**",
    "**/.venv/**",
    "**/venv/**",
    "**/.tox/**",
    "**/.mypy_cache/**",
    "**/.pytest_cache/**",
    "**/node_modules/**",
    "**/.ipynb_checkpoints/**",
]


def _translate_bracket(pattern: str, start: int) -> tuple[str, int] | None:
    """Traduce una clase de caracteres glob (``[abc]``, ``[!abc]``) a regex.

    Args:
        pattern: Patrón glob completo.
        start: Índice del ``[`` de apertura.

    Returns:
        Tupla (regex, índice siguiente al ``]`` de cierre) o None si la clase no
        está cerrada (en cuyo caso el ``[`` se trata como literal).
    """
    n = len(pattern)
    i = start + 1
    negated = False
    if i < n and pattern[i] in "!^":
        negated = True
        i += 1
    content_start = i
    # Un ``]`` justo al abrir la clase es un literal.
    if i < n and pattern[i] == "]":
        i += 1
    while i < n and pattern[i] != "]":
        i += 1
    if i >= n:
        return None
    raw = pattern[content_start:i]
    if not raw:
        return None
    escaped = raw.replace("\\", "\\\\").replace("[", "\\[").replace("^", "\\^")
    prefix = "[^/" if negated else "["
    return f"{prefix}{escaped}]", i + 1


def _translate_wildcard(pattern: str, i: int) -> tuple[str, int]:
    """Traduce el comodín (``*``, ``?``, ``[...]``) o literal en ``pattern[i]``.

    Returns:
        Tupla (regex, índice siguiente).
    """
    ch = pattern[i]
    if ch == "*":
        translated = "[^/]*", _skip_stars(pattern, i)
    elif ch == "?":
        translated = "[^/]", i + 1
    else:
        bracket = _translate_bracket(pattern, i) if ch == "[" else None
        translated = bracket if bracket is not None else (re.escape(ch), i + 1)
    return translated


def _skip_stars(pattern: str, i: int) -> int:
    """Índice del primer carácter distinto de ``*`` desde ``i``."""
    n = len(pattern)
    while i < n and pattern[i] == "*":
        i += 1
    return i


def _translate_segment(pattern: str) -> str:
    """Traduce un patrón sin ``/`` (comodines y literales) a regex."""
    pieces: list[str] = []
    i = 0
    while i < len(pattern):
        piece, i = _translate_wildcard(pattern, i)
        pieces.append(piece)
    return "".join(pieces)


def _translate_path(pattern: str) -> str:
    """Traduce un patrón con ``/`` a regex, con la semántica de ``**`` de ``glob_to_regex``."""
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        if i == 0 and pattern.startswith("**/"):
            out.append("(?:.+/)?")
            i += 3
        elif pattern.startswith("/**/", i):
            out.append("(?:/.+/|/)")
            i += 4
        elif pattern.startswith("/**", i) and i + 3 == n:
            out.append("(?:/.*)?")
            i += 3
        else:
            piece, i = _translate_wildcard(pattern, i)
            out.append(piece)
    return "".join(out)


def _normalize_glob(pattern: str) -> tuple[str, bool, bool]:
    """Normaliza un patrón glob a formato POSIX sin ``./``, ``/`` inicial ni final.

    Returns:
        Tupla (patrón normalizado, solo directorios, anclado a la raíz).
    """
    normalized = pattern.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    dir_only = normalized.endswith("/")
    normalized = normalized.rstrip("/")
    anchored = normalized.startswith("/")
    return normalized.lstrip("/"), dir_only, anchored


def glob_to_regex(pattern: str) -> str | None:
    """Convierte un patrón glob de exclusión en una expresión regular.

    El patrón se evalúa contra rutas relativas en formato POSIX (``a/b/c.py``) con
    ``re.search``; las fronteras de segmento (``/``) se respetan siempre:

    * Sin ``/`` (``"test_*.py"``, ``"__pycache__"``): coincide con cualquier segmento
      completo de la ruta, a cualquier profundidad.
    * Con ``/`` (``"**/venv/**"``, ``"foo/**/bar.py"``, ``"tests/*"``): se ancla a la
      ruta completa. ``**/`` inicial -> cero o más directorios, ``/**/`` intermedio ->
      cero o más directorios, ``/**`` final -> el propio directorio y todo su
      contenido, ``**`` suelto -> cualquier ruta.
    * Una ``/`` final (``"build/"``) indica solo directorios: se excluye el directorio
      y todo su contenido. La regex coincide con la ruta del directorio; es
      ``FileProcessor`` quien evita que se aplique a archivos con ese nombre.

    Args:
        pattern: Patrón glob.

    Returns:
        str | None: Fuente de la regex, o None si el patrón está vacío.
    """
    normalized, dir_only, anchored = _normalize_glob(pattern)
    if not normalized:
        regex = None
    elif normalized == "**":
        regex = "^.*$"
    elif "/" not in normalized and not anchored:
        regex = f"(?:^|/){_translate_segment(normalized)}(?:/|$)"
    else:
        body = _translate_path(normalized)
        regex = f"^{body}(?:/.*)?$" if dir_only else f"^{body}$"
    return regex


def _is_broken_symlink(path: Path) -> bool:
    """True si ``path`` es un enlace simbólico cuyo destino no existe."""
    return path.is_symlink() and not path.exists()


def _ensure_existing_file(path: Path, file_path: str | Path) -> None:
    """Lanza ``FileNotFoundError`` si ``path`` no existe o no es un archivo."""
    if not path.exists() or not path.is_file():
        logger.error(f"El archivo {file_path} no existe o no es un archivo")
        raise FileNotFoundError(f"El archivo {file_path} no existe")


def _read_text(path: Path, encoding: str) -> str:
    """Lee el archivo completo con ``encoding``."""
    with open(path, encoding=encoding) as f:
        content = f.read()
    logger.debug(f"Archivo leído con {encoding}: {len(content)} caracteres")
    return content


def _read_latin1(path: Path, file_path: str | Path) -> str:
    """Relee con latin-1 un archivo que no es UTF-8 válido.

    Raises:
        ValueError: Si tampoco se puede leer con latin-1.
    """
    try:
        return _read_text(path, "latin-1")
    except Exception as e:
        logger.error(f"No se puede leer el archivo {file_path} con ninguna codificación: {e}")
        raise ValueError(f"No se puede leer el archivo {file_path}: {e}") from e


class FileProcessor(IFileProcessor):
    """Procesador robusto de archivos y directorios de código Python.

    Esta clase implementa la interfaz IFileProcessor y proporciona funcionalidades
    completas para el manejo de archivos Python en proyectos de análisis estático.

    Gestiona patrones de exclusión complejos usando sintaxis glob. Todos los patrones
    se evalúan contra la ruta relativa a la raíz del escaneo. Incluye validación de
    tamaños de archivo, manejo de permisos y lectura robusta con múltiples encodings.

    Attributes:
        ignore_patterns: Lista de patrones glob para ignorar archivos/directorios
        max_file_size: Tamaño máximo de archivo a procesar en bytes

    Example:
        >>> processor = FileProcessor(
        ...     ignore_patterns=["**/tests/**", "**/*.pyc"],
        ...     max_file_size=2 * 1024 * 1024  # 2MB
        ... )
        >>> files = processor.find_python_files("/mi/proyecto")
        >>> content = processor.read_file(files[0])
    """

    def __init__(
        self,
        ignore_patterns: list[str] | None = None,
        max_file_size: int = 1024 * 1024,  # 1MB por defecto
    ):
        """Inicializa el procesador de archivos.

        Args:
            ignore_patterns: Lista de patrones glob para ignorar archivos/directorios.
                Si es None se usan los patrones por defecto; una lista vacía desactiva
                las exclusiones.
            max_file_size: Tamaño máximo de archivo a procesar en bytes.
        """
        self.ignore_patterns = (
            list(DEFAULT_IGNORE_PATTERNS) if ignore_patterns is None else list(ignore_patterns)
        )
        self.max_file_size = max_file_size

        logger.debug(
            f"FileProcessor inicializado con {len(self.ignore_patterns)} patrones de exclusión"
        )
        logger.debug(f"Tamaño máximo de archivo: {max_file_size / (1024 * 1024):.1f}MB")

        compiled = self._compile_patterns()
        self._compiled_patterns: list[Pattern] = [regex for regex, _ in compiled]
        # Paralela a ``_compiled_patterns``: True si el patrón es de solo directorios
        self._dir_only_flags: list[bool] = [dir_only for _, dir_only in compiled]

        logger.debug(f"Compilados {len(self._compiled_patterns)} patrones de exclusión")

    def _compile_patterns(self) -> list[tuple[Pattern, bool]]:
        """Compila los patrones glob a expresiones regulares.

        Todos los patrones se evalúan con ``search`` sobre la ruta relativa a la raíz
        del escaneo en formato POSIX (ver :func:`glob_to_regex`).

        Returns:
            list[tuple[Pattern, bool]]: Patrones compilados y si solo aplican a
                directorios (los patrones vacíos se descartan).

        Raises:
            ValueError: Si algún patrón no se puede convertir en una regex válida
                (p. ej. un rango de caracteres invertido como ``[z-a]``).
        """
        re_flags = re.IGNORECASE if os.name == "nt" else 0
        compiled: list[tuple[Pattern, bool]] = []
        for pattern_glob in self.ignore_patterns:
            regex_source = glob_to_regex(pattern_glob)
            if regex_source is None:
                continue
            try:
                regex = re.compile(regex_source, re_flags)
            except re.error as e:
                raise ValueError(f"Patrón de exclusión inválido '{pattern_glob}': {e}") from e
            compiled.append((regex, _normalize_glob(pattern_glob)[1]))
        return compiled

    @staticmethod
    def _relative_to_scan_root(path: Path, scan_root: Path) -> str | None:
        """Devuelve la ruta de ``path`` relativa a ``scan_root`` en formato POSIX.

        Se intenta primero de forma léxica (sin resolver enlaces simbólicos) y después
        con rutas resueltas. Devuelve None si ``path`` está fuera de ``scan_root`` o es
        la propia raíz: los componentes por encima de la raíz nunca deben provocar exclusión.
        """
        candidates = (
            (Path(os.path.abspath(path)), Path(os.path.abspath(scan_root))),
            (path.resolve(), scan_root.resolve()),
        )
        for candidate, root in candidates:
            try:
                relative = candidate.relative_to(root)
            except ValueError:
                continue
            return relative.as_posix() if relative.parts else None
        return None

    def should_ignore(self, path_to_check: str | Path, scan_root_abs: Path) -> bool:
        """Determina si un archivo o directorio debe ser ignorado.

        Args:
            path_to_check: Ruta del archivo o directorio.
            scan_root_abs: Raíz del escaneo; todos los patrones se evalúan contra la
                ruta relativa a ella.

        Returns:
            bool: True si el archivo debe ser ignorado, False en caso contrario.
        """
        path_obj = Path(path_to_check)
        if self._matches_ignore_pattern(path_obj, Path(scan_root_abs)):
            return True

        # Límite de tamaño (solo archivos)
        if path_obj.is_file():
            try:
                if path_obj.stat().st_size > self.max_file_size:
                    return True
            except OSError:
                pass

        return False

    def _matches_ignore_pattern(self, path_obj: Path, scan_root: Path) -> bool:
        """Indica si algún patrón de exclusión coincide con ``path_obj``.

        Los patrones de solo directorios (``"build/"``) se comprueban contra la ruta
        del propio directorio o, si ``path_obj`` no es un directorio, contra la de su
        directorio padre: así excluyen el contenido del directorio pero nunca un
        archivo que se llame igual.
        """
        relative = self._relative_to_scan_root(path_obj, scan_root)
        if relative is None:
            return False
        is_dir = path_obj.is_dir()
        parent = relative.rpartition("/")[0]
        for regex_pattern, dir_only in zip(
            self._compiled_patterns, self._dir_only_flags, strict=True
        ):
            target = parent if dir_only and not is_dir else relative
            if target and regex_pattern.search(target):
                return True
        return False

    def find_python_files(self, path: str | Path) -> list[Path]:
        """Encuentra todos los archivos Python en una ruta.

        Args:
            path: Ruta del archivo o directorio.

        Returns:
            List[Path]: Lista de archivos Python encontrados.

        Raises:
            FileNotFoundError: Si la ruta no existe.
        """
        path_obj = Path(path).resolve()
        logger.debug(f"Iniciando búsqueda de archivos Python en: {path_obj}")

        if not path_obj.exists():
            logger.error(f"La ruta {path} no existe")
            raise FileNotFoundError(f"La ruta {path} no existe")

        if path_obj.is_file():
            python_files = self._single_python_file(path_obj)
        else:
            python_files = self._walk_python_files(path_obj)
        return python_files

    def _single_python_file(self, file_path: Path) -> list[Path]:
        """``[file_path]`` si es un archivo Python no ignorado; si no, lista vacía.

        Para un archivo suelto la raíz del escaneo es su directorio, de modo que solo
        cuenta su nombre.
        """
        if file_path.suffix == ".py" and not self.should_ignore(file_path, file_path.parent):
            logger.debug(f"Archivo Python individual encontrado: {file_path}")
            return [file_path]
        logger.debug(f"Archivo ignorado o no es Python: {file_path}")
        return []

    def _walk_python_files(self, scan_root: Path) -> list[Path]:
        """Archivos Python no ignorados bajo ``scan_root``, sin entrar en directorios ignorados."""
        logger.debug(f"Explorando directorio recursivamente: {scan_root}")
        python_files: list[Path] = []
        for root, dirs, files in os.walk(scan_root):
            current_root = Path(root)
            # Filtrar en sitio para que os.walk no descienda a los directorios ignorados
            dirs[:] = self._kept_directories(current_root, dirs, scan_root)
            python_files.extend(self._python_files_in(current_root, files, scan_root))
        logger.info(
            f"Búsqueda completada: {len(python_files)} archivos Python encontrados en total"
        )
        return python_files

    def _kept_directories(self, current_root: Path, dirs: list[str], scan_root: Path) -> list[str]:
        """Subdirectorios de ``current_root`` que no se ignoran."""
        kept = [d for d in dirs if not self.should_ignore(current_root / d, scan_root)]
        ignored_count = len(dirs) - len(kept)
        if ignored_count > 0:
            logger.debug(f"Ignorados {ignored_count} directorios en {current_root}")
        return kept

    def _python_files_in(self, current_root: Path, files: list[str], scan_root: Path) -> list[Path]:
        """Archivos Python de ``current_root`` que no se ignoran.

        Los enlaces simbólicos rotos (``.py`` que apuntan a un destino inexistente) se
        omiten: no hay contenido que analizar.
        """
        candidates = (
            current_root / name
            for name in files
            if name.endswith(".py") and not _is_broken_symlink(current_root / name)
        )
        found = [path for path in candidates if not self.should_ignore(path, scan_root)]
        if found:
            logger.debug(f"Encontrados {len(found)} archivos Python en {current_root}")
        return found

    def read_file(self, file_path: str | Path) -> str:
        """Lee el contenido de un archivo.

        Args:
            file_path: Ruta al archivo.

        Returns:
            str: Contenido del archivo.

        Raises:
            FileNotFoundError: Si el archivo no existe.
        """
        path = Path(file_path)
        logger.debug(f"Leyendo archivo: {path}")
        _ensure_existing_file(path, file_path)

        try:
            return _read_text(path, "utf-8")
        except UnicodeDecodeError as e:
            logger.warning(f"Error de codificación UTF-8 en {path}: {e}. Intentando con latin-1")
            return _read_latin1(path, file_path)
        except Exception as e:
            logger.error(f"Error inesperado leyendo {file_path}: {e}")
            raise ValueError(f"Error al leer el archivo {file_path}: {e}") from e

    def process_file(self, file_path: str | Path) -> dict[str, Any]:
        """Procesa un archivo Python y extrae su información estructural.

        Args:
            file_path: Ruta al archivo Python

        Returns:
            Información estructural del archivo

        Raises:
            FileNotFoundError: Si el archivo no existe
            ParsingError: Si hay errores al parsear el archivo
        """
        path = Path(file_path)
        _ensure_existing_file(path, file_path)
        if path.suffix != ".py":
            raise ParsingError(f"El archivo {file_path} no es un archivo Python")

        try:
            content = self.read_file(file_path)
            return {
                "path": str(path),
                "name": path.name,
                "size": path.stat().st_size,
                "lines": len(content.splitlines()),
                "content": content,
            }
        except Exception as e:
            raise ParsingError(f"Error al procesar el archivo {file_path}: {e}") from e
