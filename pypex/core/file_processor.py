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
        n = len(pattern)
        while i < n and pattern[i] == "*":
            i += 1
        return "[^/]*", i
    if ch == "?":
        return "[^/]", i + 1
    if ch == "[":
        bracket = _translate_bracket(pattern, i)
        if bracket is not None:
            return bracket
    return re.escape(ch), i + 1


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
      y todo su contenido.

    Args:
        pattern: Patrón glob.

    Returns:
        str | None: Fuente de la regex, o None si el patrón está vacío.
    """
    normalized = pattern.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    dir_only = normalized.endswith("/")
    normalized = normalized.rstrip("/")
    anchored = normalized.startswith("/")
    normalized = normalized.lstrip("/")
    if not normalized:
        return None

    if "/" not in normalized and not anchored:
        segment: list[str] = []
        i = 0
        while i < len(normalized):
            piece, i = _translate_wildcard(normalized, i)
            segment.append(piece)
        return f"(?:^|/){''.join(segment)}(?:/|$)"

    if normalized == "**":
        return "^.*$"

    out: list[str] = []
    i = 0
    n = len(normalized)
    while i < n:
        if i == 0 and normalized.startswith("**/"):
            out.append("(?:.+/)?")
            i += 3
        elif normalized.startswith("/**/", i):
            out.append("(?:/.+/|/)")
            i += 4
        elif normalized.startswith("/**", i) and i + 3 == n:
            out.append("(?:/.*)?")
            i += 3
        else:
            piece, i = _translate_wildcard(normalized, i)
            out.append(piece)

    body = "".join(out)
    return f"^{body}(?:/.*)?$" if dir_only else f"^{body}$"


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

        self._compiled_patterns: list[Pattern] = self._compile_patterns()

        logger.debug(f"Compilados {len(self._compiled_patterns)} patrones de exclusión")

    def _compile_patterns(self) -> list[Pattern]:
        """Compila los patrones glob a expresiones regulares.

        Todos los patrones se evalúan con ``search`` sobre la ruta relativa a la raíz
        del escaneo en formato POSIX (ver :func:`glob_to_regex`).

        Returns:
            list[Pattern]: Patrones compilados (los patrones vacíos se descartan).
        """
        re_flags = re.IGNORECASE if os.name == "nt" else 0
        compiled: list[Pattern] = []
        for pattern_glob in self.ignore_patterns:
            regex_source = glob_to_regex(pattern_glob)
            if regex_source is not None:
                compiled.append(re.compile(regex_source, re_flags))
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
        relative_path_str = self._relative_to_scan_root(path_obj, Path(scan_root_abs))

        if relative_path_str is not None:
            for regex_pattern in self._compiled_patterns:
                if regex_pattern.search(relative_path_str):
                    return True

        # Límite de tamaño (solo archivos)
        if path_obj.is_file():
            try:
                if path_obj.stat().st_size > self.max_file_size:
                    return True
            except OSError:
                pass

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
        # Para un archivo suelto la raíz es su directorio, de modo que solo cuenta su nombre.
        scan_root_abs = path_obj.parent if path_obj.is_file() else path_obj

        logger.debug(f"Iniciando búsqueda de archivos Python en: {path_obj}")

        if not path_obj.exists():
            logger.error(f"La ruta {path} no existe")
            raise FileNotFoundError(f"La ruta {path} no existe")

        if path_obj.is_file():
            if path_obj.suffix == ".py" and not self.should_ignore(path_obj, scan_root_abs):
                logger.debug(f"Archivo Python individual encontrado: {path_obj}")
                return [path_obj]
            logger.debug(f"Archivo ignorado o no es Python: {path_obj}")
            return []

        python_files = []
        logger.debug(f"Explorando directorio recursivamente: {path_obj}")

        for root, dirs, files in os.walk(path_obj):
            current_root_path = Path(root)

            # Filtrar directorios a ignorar
            initial_dirs_count = len(dirs)
            dirs[:] = [
                d for d in dirs if not self.should_ignore(current_root_path / d, scan_root_abs)
            ]
            ignored_dirs_count = initial_dirs_count - len(dirs)
            if ignored_dirs_count > 0:
                logger.debug(f"Ignorados {ignored_dirs_count} directorios en {current_root_path}")

            # Añadir archivos Python no ignorados
            files_found_in_dir = 0
            for file in files:
                if file.endswith(".py"):
                    file_path = current_root_path / file
                    if not self.should_ignore(file_path, scan_root_abs):
                        python_files.append(file_path)
                        files_found_in_dir += 1

            if files_found_in_dir > 0:
                logger.debug(
                    f"Encontrados {files_found_in_dir} archivos Python en {current_root_path}"
                )

        logger.info(
            f"Búsqueda completada: {len(python_files)} archivos Python encontrados en total"
        )
        return python_files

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

        if not path.exists() or not path.is_file():
            logger.error(f"El archivo {file_path} no existe o no es un archivo")
            raise FileNotFoundError(f"El archivo {file_path} no existe")

        try:
            with open(path, encoding="utf-8") as f:
                content = f.read()
            logger.debug(f"Archivo leído correctamente con UTF-8: {len(content)} caracteres")
            return content
        except UnicodeDecodeError as e:
            logger.warning(f"Error de codificación UTF-8 en {path}: {e}. Intentando con latin-1")
            try:
                with open(path, encoding="latin-1") as f:
                    content = f.read()
                logger.debug(f"Archivo leído con latin-1: {len(content)} caracteres")
                return content
            except Exception as e:
                logger.error(
                    f"No se puede leer el archivo {file_path} con ninguna codificación: {str(e)}"
                )
                raise ValueError(f"No se puede leer el archivo {file_path}: {str(e)}") from e
        except Exception as e:
            logger.error(f"Error inesperado leyendo {file_path}: {str(e)}")
            raise ValueError(f"Error al leer el archivo {file_path}: {str(e)}") from e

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
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"El archivo {file_path} no existe")

        if path.suffix != ".py":
            raise ParsingError(f"El archivo {file_path} no es un archivo Python")

        try:
            content = self.read_file(file_path)
            lines = content.splitlines()

            # Información básica del archivo
            file_info = {
                "path": str(path),
                "name": path.name,
                "size": path.stat().st_size,
                "lines": len(lines),
                "content": content,
            }

            return file_info
        except Exception as e:
            raise ParsingError(f"Error al procesar el archivo {file_path}: {str(e)}") from e
