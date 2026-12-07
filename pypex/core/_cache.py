"""Caché en disco de los resultados del análisis de archivos, por hash de contenido.

``AnalysisCache`` guarda cada ``FileAnalysisResult`` como JSON (nunca ``pickle``: los
archivos de la caché no son de confianza) bajo una clave SHA-256. Las escrituras son
atómicas (archivo temporal + ``os.replace``) y una entrada corrupta, incompatible o
ilegible cuenta como fallo de caché: la caché nunca interrumpe el análisis.

La clave de un archivo no depende solo de su contenido. Las métricas infieren a través
de los imports (p. ej. la profundidad de herencia sigue las bases de otros módulos),
así que la clave incluye:

* La huella del análisis (``analysis_fingerprint``): versión de PyPex, de Python y de
  Astroid, el parser y las métricas en orden con sus umbrales activos.
* La ruta del archivo y la raíz del proyecto (dan nombre al módulo y a sus errores).
* El contenido del archivo y el de todos los archivos del proyecto a los que llega por
  imports, directa o transitivamente (``ProjectDependencies``). Así, editar un archivo
  invalida solo ese archivo y los que lo importan.

Las métricas de proyecto se guardan aparte, con una clave formada por las de todos los
archivos: si ningún archivo cambia se reutilizan sin volver a parsear nada.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.services.logging_service import get_logger

if TYPE_CHECKING:
    from pypex.metrics.base import IMetric

logger = get_logger(__name__)

# Versión del formato de las entradas: cambiarla invalida toda la caché anterior
CACHE_FORMAT_VERSION = 1

# Subdirectorio con las entradas: ``clear()`` solo borra este, nunca ``cache_dir`` entero
_ENTRIES_DIR = "entries"


# --- Claves ----------------------------------------------------------------------------


def _digest(*parts: str | bytes) -> str:
    """SHA-256 de ``parts``, cada una precedida de su longitud (sin ambigüedades)."""
    hasher = hashlib.sha256()
    for part in parts:
        data = part.encode("utf-8") if isinstance(part, str) else part
        hasher.update(len(data).to_bytes(8, "big"))
        hasher.update(data)
    return hasher.hexdigest()


def _package_version(name: str) -> str:
    """Versión instalada de ``name`` o ``"unknown"``."""
    try:
        return version(name)
    except PackageNotFoundError:
        return "unknown"


def _metric_identity(metric: IMetric) -> dict[str, Any]:
    """Nombre, clase y umbrales activos de una métrica (los umbrales afectan a valores)."""
    try:
        thresholds: Any = metric.get_thresholds()
    except Exception as e:
        thresholds = f"error: {e}"
    metric_type = type(metric)
    return {
        "name": metric.name,
        "class": f"{metric_type.__module__}.{metric_type.__qualname__}",
        "thresholds": thresholds,
    }


def analysis_fingerprint(parser: object, metrics: Iterable[IMetric]) -> str:
    """Huella de todo lo que, además del código, determina el resultado de un archivo.

    Las métricas se toman en su orden de aplicación (fija el orden de los resultados).
    """
    from pypex import __version__

    parser_type = type(parser)
    description = {
        "format": CACHE_FORMAT_VERSION,
        "pypex": __version__,
        "python": sys.version,
        "astroid": _package_version("astroid"),
        "parser": f"{parser_type.__module__}.{parser_type.__qualname__}",
        "metrics": [_metric_identity(metric) for metric in metrics],
    }
    return _digest(json.dumps(description, sort_keys=True, default=repr))


# --- Dependencias entre archivos del proyecto ------------------------------------------


def _module_names(root: Path, path: Path) -> set[str]:
    """Nombres con los que se puede importar ``path``: relativo a la raíz y de paquete."""
    names: set[str] = set()
    with contextlib.suppress(ValueError):
        names.add(_dotted(path.relative_to(root)))
    package_parts = [] if path.name == "__init__.py" else [path.stem]
    directory = path.parent
    while (directory / "__init__.py").is_file() and directory.parent != directory:
        package_parts.insert(0, directory.name)
        directory = directory.parent
    names.add(".".join(package_parts))
    return {name for name in names if name}


def _dotted(relative: Path) -> str:
    """Nombre de módulo de una ruta relativa (``a/b/__init__.py`` -> ``a.b``)."""
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _prefixes(dotted: str) -> list[str]:
    """``a.b.c`` -> ``a``, ``a.b``, ``a.b.c`` (importar un módulo ejecuta sus paquetes)."""
    parts = dotted.split(".")
    return [".".join(parts[: index + 1]) for index in range(len(parts))]


def _suffixes(dotted: str) -> list[str]:
    """``a.b.c`` -> ``a.b.c``, ``b.c``, ``c``."""
    parts = dotted.split(".")
    return [".".join(parts[index:]) for index in range(len(parts))]


def _relative_base(names: set[str], is_package: bool, level: int) -> list[str]:
    """Paquetes base de un import relativo de nivel ``level`` desde el módulo ``names``."""
    bases = []
    for name in names:
        parts = name.split(".") if is_package else name.split(".")[:-1]
        drop = level - 1
        if drop <= len(parts):
            bases.append(".".join(parts[: len(parts) - drop]))
    return bases


def _import_from_targets(node: ast.ImportFrom, names: set[str], is_package: bool) -> list[str]:
    """Módulos que puede cargar ``from x import a, b`` (``x`` y ``x.a``, ``x.b``)."""
    module = node.module or ""
    if node.level:
        bases = _relative_base(names, is_package, node.level) or [""]
        targets = [".".join(part for part in (base, module) if part) for base in bases]
    else:
        targets = [module]
    found = [target for target in targets if target]
    for target in targets:
        found.extend(".".join(p for p in (target, alias.name) if p) for alias in node.names)
    return found


def _imported_modules(source: bytes, names: set[str], is_package: bool) -> set[str]:
    """Módulos (y sus paquetes) que importa el código; vacío si no se puede parsear."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            targets = _import_from_targets(node, names, is_package)
        else:
            continue
        for target in targets:
            imported.update(_prefixes(target))
    return imported


@dataclass
class _ProjectFile:
    """Archivo del proyecto: ruta, hash de su contenido y módulos que importa."""

    path: Path
    content_hash: str
    names: set[str]
    imports: set[str] = field(default_factory=set)

    def identity(self) -> tuple[str, str, list[str]]:
        """Ruta, contenido y nombres de módulo (cambian al añadir un ``__init__.py``)."""
        return str(self.path), self.content_hash, sorted(self.names)


def _read_project_file(root: Path, path: Path) -> _ProjectFile:
    """Lee ``path`` y extrae sus imports; un archivo ilegible tiene hash propio."""
    names = _module_names(root, path.resolve())
    try:
        source = path.read_bytes()
    except OSError as e:
        return _ProjectFile(path, _digest("unreadable", str(e)), names)
    imports = _imported_modules(source, names, path.name == "__init__.py")
    return _ProjectFile(path, _digest(source), names, imports)


class ProjectDependencies:
    """Archivos del proyecto de los que depende el resultado de cada archivo.

    Un import se resuelve de forma conservadora contra todos los archivos del proyecto
    cuyo nombre de módulo coincide con él por sufijo (sobran dependencias, nunca
    faltan): así el análisis desde cualquier raíz (un paquete, ``src/``...) las halla.
    """

    def __init__(self, root: Path, python_files: list[Path]):
        self._files = [_read_project_file(root, path) for path in python_files]
        self._by_name: dict[str, set[int]] = {}
        self._by_suffix: dict[str, set[int]] = {}
        for index, project_file in enumerate(self._files):
            for name in project_file.names:
                self._by_name.setdefault(name, set()).add(index)
                for suffix in _suffixes(name):
                    self._by_suffix.setdefault(suffix, set()).add(index)
        self._edges = [self._resolve(project_file.imports) for project_file in self._files]

    def _resolve(self, imports: set[str]) -> set[int]:
        """Índices de los archivos que pueden corresponder a los módulos ``imports``."""
        matches: set[int] = set()
        for imported in imports:
            matches |= self._by_suffix.get(imported, set())
            for suffix in _suffixes(imported):
                matches |= self._by_name.get(suffix, set())
        return matches

    def _closure(self, start: int) -> set[int]:
        """``start`` y todos los archivos a los que llega por imports."""
        reached = {start}
        pending = [start]
        while pending:
            for target in self._edges[pending.pop()] - reached:
                reached.add(target)
                pending.append(target)
        return reached

    def digests(self) -> Iterator[tuple[Path, str]]:
        """Cada archivo con el hash de su identidad y la de sus dependencias."""
        for index, project_file in enumerate(self._files):
            closure = sorted(self._files[i].identity() for i in self._closure(index))
            yield project_file.path, _digest(json.dumps(closure))


# --- Serialización ---------------------------------------------------------------------


def _error_to_json(error: AnalysisError) -> dict[str, Any]:
    return {
        "message": error.message,
        "severity": error.severity.value,
        "component": error.component,
        "file_path": error.file_path,
        "line_number": error.line_number,
    }


def _error_from_json(data: dict[str, Any]) -> AnalysisError:
    return AnalysisError(
        message=data["message"],
        severity=ErrorSeverity(data["severity"]),
        component=data["component"],
        file_path=data["file_path"],
        line_number=data["line_number"],
    )


def _metrics_to_json(metrics: MetricsResult | None) -> dict[str, Any] | None:
    if metrics is None:
        return None
    return {
        "entity_name": metrics.entity_name,
        "entity_type": metrics.entity_type,
        "metrics": metrics.metrics,
        "errors": [_error_to_json(error) for error in metrics.errors],
        "metadata": metrics.metadata,
    }


def _metrics_from_json(data: dict[str, Any] | None) -> MetricsResult | None:
    if data is None:
        return None
    return MetricsResult(
        entity_name=data["entity_name"],
        entity_type=data["entity_type"],
        metrics=data["metrics"],
        errors=[_error_from_json(error) for error in data["errors"]],
        metadata=data["metadata"],
    )


def _entity_to_json(entity: EntityAnalysisResult) -> dict[str, Any]:
    return {
        "name": entity.name,
        "entity_type": entity.entity_type,
        "metrics": _metrics_to_json(entity.metrics),
        "children": [_entity_to_json(child) for child in entity.children],
        "source_info": entity.source_info,
    }


def _entity_from_json(data: dict[str, Any]) -> EntityAnalysisResult:
    metrics = _metrics_from_json(data["metrics"])
    if metrics is None:
        raise ValueError("entidad sin métricas")
    return EntityAnalysisResult(
        name=data["name"],
        entity_type=data["entity_type"],
        metrics=metrics,
        children=[_entity_from_json(child) for child in data["children"]],
        source_info=data["source_info"],
    )


def _project_entry_to_json(metrics: MetricsResult | None) -> dict[str, Any]:
    return {"project_metrics": _metrics_to_json(metrics)}


def _project_entry_from_json(data: dict[str, Any]) -> MetricsResult | None:
    return _metrics_from_json(data["project_metrics"])


def file_result_to_json(result: FileAnalysisResult) -> dict[str, Any]:
    """``FileAnalysisResult`` como datos JSON (incluidas las entidades anidadas)."""
    return {
        "file_path": str(result.file_path),
        "module_name": result.module_name,
        "file_size": result.file_size,
        "line_count": result.line_count,
        "module_metrics": _metrics_to_json(result.module_metrics),
        "entities": [_entity_to_json(entity) for entity in result.entities],
        "analysis_time_ms": result.analysis_time_ms,
        "errors": [_error_to_json(error) for error in result.errors],
        "warnings": [_error_to_json(error) for error in result.warnings],
        "basic_ast_data": result.basic_ast_data,
    }


def file_result_from_json(data: dict[str, Any]) -> FileAnalysisResult:
    """Inversa de ``file_result_to_json``; lanza ``KeyError``/``ValueError``/... si no encaja."""
    return FileAnalysisResult(
        file_path=Path(data["file_path"]),
        module_name=data["module_name"],
        file_size=data["file_size"],
        line_count=data["line_count"],
        module_metrics=_metrics_from_json(data["module_metrics"]),
        entities=[_entity_from_json(entity) for entity in data["entities"]],
        analysis_time_ms=data["analysis_time_ms"],
        errors=[_error_from_json(error) for error in data["errors"]],
        warnings=[_error_from_json(error) for error in data["warnings"]],
        basic_ast_data=data["basic_ast_data"],
    )


def _entry_text(
    key: str, value: Any, encode: Callable[[Any], Any], decode: Callable[[Any], Any]
) -> str | None:
    """Texto JSON de la entrada de ``value`` si al leerla se recupera el mismo valor.

    Evita guardar algo que no sobreviva intacto a JSON (conjuntos, tuplas, claves no
    textuales, NaN...): ese resultado simplemente no se cachea.
    """
    entry = {"format": CACHE_FORMAT_VERSION, "key": key, "data": None}
    try:
        entry["data"] = encode(value)
        text = json.dumps(entry, ensure_ascii=False)
        restored = decode(json.loads(text)["data"])
    except (TypeError, ValueError, KeyError, RecursionError) as e:
        logger.debug(f"Resultado no representable en la caché ({e}); no se guarda")
        return None
    return text if restored == value else None


# --- Almacén ---------------------------------------------------------------------------


class AnalysisCache:
    """Caché en disco de resultados de análisis, direccionada por hash de contenido.

    Attributes:
        cache_dir: Directorio de la caché (se crea al guardar la primera entrada).
        hits: Resultados de archivo servidos desde la caché.
        misses: Resultados de archivo buscados y no encontrados (o no válidos).

    Example:
        >>> cache = AnalysisCache(Path(".pypex_cache"))
        >>> result = cache.get_file(key)  # None si no está o no es válida
    """

    def __init__(self, cache_dir: Path | str):
        self.cache_dir = Path(cache_dir)
        self.hits = 0
        self.misses = 0

    @property
    def _entries(self) -> Path:
        return self.cache_dir / _ENTRIES_DIR

    def _entry_path(self, kind: str, key: str) -> Path:
        return self._entries / kind / key[:2] / f"{key}.json"

    def _read(self, kind: str, key: str) -> Any:
        """Datos de la entrada; ``None`` si falta, es ilegible o no es de esta clave."""
        try:
            text = self._entry_path(kind, key).read_text(encoding="utf-8")
            entry = json.loads(text)
        except (OSError, ValueError) as e:
            if not isinstance(e, FileNotFoundError):
                logger.debug(f"Entrada de caché ilegible {key}: {e}")
            return None
        valid = isinstance(entry, dict) and entry.get("key") == key
        valid = valid and entry.get("format") == CACHE_FORMAT_VERSION
        return entry.get("data") if valid else None

    def _write(self, kind: str, key: str, text: str) -> None:
        """Escribe la entrada de forma atómica; un error de E/S solo se registra."""
        path = self._entry_path(kind, key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(path, text)
        except OSError as e:
            logger.warning(f"No se pudo escribir la caché de análisis en {path}: {e}")

    def get_file(self, key: str) -> FileAnalysisResult | None:
        """Resultado de archivo guardado con ``key`` o ``None`` (fallo de caché)."""
        data = self._read("files", key)
        result = None
        if data is not None:
            try:
                result = file_result_from_json(data)
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                logger.debug(f"Entrada de caché incompatible {key}: {e}")
        if result is None:
            self.misses += 1
        else:
            self.hits += 1
        return result

    def put_file(self, key: str, result: FileAnalysisResult) -> bool:
        """Guarda ``result`` con ``key``; False si no se puede representar en JSON."""
        text = _entry_text(key, result, file_result_to_json, file_result_from_json)
        if text is not None:
            self._write("files", key, text)
        return text is not None

    def get_project_metrics(self, key: str) -> tuple[bool, MetricsResult | None]:
        """``(encontrado, métricas)`` de proyecto guardadas con ``key``."""
        data = self._read("projects", key)
        try:
            return True, _project_entry_from_json(data)
        except (KeyError, TypeError, ValueError, AttributeError):
            return False, None

    def put_project_metrics(self, key: str, metrics: MetricsResult | None) -> None:
        """Guarda las métricas de proyecto (``None``: el proyecto no tiene)."""
        text = _entry_text(key, metrics, _project_entry_to_json, _project_entry_from_json)
        if text is not None:
            self._write("projects", key, text)

    def clear(self) -> None:
        """Borra todas las entradas y reinicia las estadísticas."""
        shutil.rmtree(self._entries, ignore_errors=True)
        self.hits = 0
        self.misses = 0

    def open_project(
        self, fingerprint: str, result: ProjectAnalysisResult, python_files: list[Path]
    ) -> ProjectCacheSession:
        """Sesión con las claves de los archivos del proyecto de ``result``."""
        root = result.root_path
        file_keys = {
            path: _digest(fingerprint, str(path), str(root), dependencies)
            for path, dependencies in ProjectDependencies(root, python_files).digests()
        }
        project_key = _digest(
            fingerprint,
            result.project_name,
            str(root),
            json.dumps([(str(path), file_keys[path]) for path in python_files]),
        )
        return ProjectCacheSession(self, file_keys, project_key)


def _atomic_write(path: Path, text: str) -> None:
    """Escribe ``text`` en un temporal del mismo directorio y lo mueve a ``path``."""
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(temp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise


class ProjectCacheSession:
    """Uso de la caché durante el análisis de un proyecto.

    Busca cada archivo una sola vez (las estadísticas cuentan cada archivo una vez) y
    no guarda resultados con errores críticos, que pueden ser transitorios (un proceso
    caído, un error inesperado).
    """

    def __init__(self, cache: AnalysisCache, file_keys: dict[Path, str], project_key: str):
        self._cache = cache
        self._file_keys = file_keys
        self._project_key = project_key
        self._lookups: dict[Path, FileAnalysisResult | None] = {}
        self._project_entry: tuple[bool, MetricsResult | None] | None = None

    def cached(self, path: Path) -> FileAnalysisResult | None:
        """Resultado en caché de ``path`` o ``None``."""
        if path not in self._lookups:
            key = self._file_keys.get(path)
            self._lookups[path] = self._cache.get_file(key) if key else None
        return self._lookups[path]

    def misses(self, python_files: list[Path]) -> list[Path]:
        """Archivos de ``python_files`` que hay que analizar."""
        return [path for path in python_files if self.cached(path) is None]

    def store(self, path: Path, result: FileAnalysisResult) -> None:
        """Guarda el resultado de ``path`` salvo que tenga errores críticos."""
        key = self._file_keys.get(path)
        critical = any(error.severity is ErrorSeverity.CRITICAL for error in result.errors)
        if key and not critical:
            self._cache.put_file(key, result)

    def _cached_project_metrics(self) -> tuple[bool, MetricsResult | None]:
        """``(encontrado, métricas)`` de proyecto en caché (se lee una sola vez)."""
        if self._project_entry is None:
            self._project_entry = self._cache.get_project_metrics(self._project_key)
        return self._project_entry

    def has_project_metrics(self) -> bool:
        """Indica si las métricas de proyecto están en caché."""
        return self._cached_project_metrics()[0]

    def restore_project_metrics(self, result: ProjectAnalysisResult) -> bool:
        """Copia en ``result`` las métricas de proyecto en caché; False si no hay."""
        found, metrics = self._cached_project_metrics()
        if found:
            result.project_metrics = metrics
        return found

    def store_project_metrics(self, result: ProjectAnalysisResult) -> None:
        """Guarda las métricas de proyecto si se calcularon sin errores."""
        if not any(error.component == "project_metrics" for error in result.global_errors):
            self._cache.put_project_metrics(self._project_key, result.project_metrics)
