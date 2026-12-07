"""Servicio de configuración centralizado para PyPex."""

import copy
import json
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

# Archivos de configuración que se buscan automáticamente, en orden de preferencia
# dentro de cada directorio. ``pyproject.toml`` solo cuenta si tiene ``[tool.pypex]``.
CONFIG_FILE_NAMES = (".pypex.yaml", ".pypex.yml", "pypex.yaml", "pypex.yml")
PYPROJECT_FILE_NAME = "pyproject.toml"


def _read_toml(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def _pypex_table(document: dict[str, Any]) -> Any:
    """Tabla ``[tool.pypex]`` de un documento TOML, o None si no existe."""
    tool = document.get("tool")
    return tool.get("pypex") if isinstance(tool, dict) else None


def parse_config_file(path: Path) -> Any:
    """Contenido de un archivo de configuración según su extensión.

    ``.json`` se lee como JSON y ``.toml`` como la tabla ``[tool.pypex]`` (p. ej. de
    ``pyproject.toml``); cualquier otra extensión, como YAML.

    Raises:
        ValueError: Si el archivo no es válido (``json.JSONDecodeError`` y
            ``tomllib.TOMLDecodeError`` son subclases) o si un ``.toml`` no tiene
            la tabla ``[tool.pypex]``.
        yaml.YAMLError: Si el YAML no es válido.
    """
    suffix = path.suffix.lower()
    if suffix == ".toml":
        table = _pypex_table(_read_toml(path))
        if table is None:
            raise ValueError(f"{path} no contiene una tabla [tool.pypex]")
        return table
    with open(path, encoding="utf-8") as f:
        return json.load(f) if suffix == ".json" else yaml.safe_load(f)


def has_pypex_table(path: Path) -> bool:
    """Indica si el TOML de ``path`` se puede leer y define ``[tool.pypex]``."""
    try:
        document = _read_toml(path)
    except (OSError, tomllib.TOMLDecodeError):
        document = {}
    return _pypex_table(document) is not None


def _config_in_directory(directory: Path) -> Path | None:
    """Primer archivo de configuración de PyPex en ``directory``, o None."""
    candidates = (directory / name for name in CONFIG_FILE_NAMES)
    found = next((candidate for candidate in candidates if candidate.is_file()), None)
    pyproject = directory / PYPROJECT_FILE_NAME
    if found is None and pyproject.is_file() and has_pypex_table(pyproject):
        found = pyproject
    return found


def _search_directories(start: Path) -> Iterator[Path]:
    """``start`` (o su directorio) y sus padres hasta la raíz git o la del sistema.

    La raíz del repositorio (el directorio con ``.git``, que en un worktree es un
    archivo) se incluye y es el último directorio que se recorre.
    """
    directory = start if start.is_dir() else start.parent
    for candidate in (directory, *directory.parents):
        yield candidate
        if (candidate / ".git").exists():
            break


def discover_config_file(start: str | Path) -> Path | None:
    """Busca hacia arriba desde ``start`` el primer archivo de configuración de PyPex.

    En cada directorio se prueban, en orden, ``CONFIG_FILE_NAMES`` y después
    ``pyproject.toml`` si tiene la tabla ``[tool.pypex]``. La búsqueda se detiene en
    la raíz del repositorio git (incluida) o en la raíz del sistema de archivos.

    Returns:
        Ruta del archivo encontrado, o None si no hay ninguno.
    """
    directories = _search_directories(Path(start).resolve())
    found = (_config_in_directory(directory) for directory in directories)
    return next((path for path in found if path is not None), None)


def _detached(value: Any) -> Any:
    """Copia profunda de ``value`` si es un contenedor mutable; si no, el propio valor."""
    return copy.deepcopy(value) if isinstance(value, dict | list | set) else value


# Singleton para el servicio de configuración
class ConfigService:
    """Servicio de configuración centralizado con patrón Singleton."""

    _instance = None

    def __new__(cls):
        """Implementación del patrón Singleton."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        """Inicializa el servicio de configuración si no está inicializado."""
        if getattr(self, "_initialized", False):
            return

        self._set_defaults()
        self._initialized = True

    def _set_defaults(self) -> None:
        """Restablece la configuración a sus valores predeterminados."""
        # Configuración por defecto
        self._config: dict[str, Any] = {
            # Configuración general
            "verbose": False,
            "log_file": None,
            "output_format": "console",
            # Configuración de análisis
            "max_file_size": 1024 * 1024,  # 1MB exactamente
            "ignore_patterns": [
                "**/__pycache__/**",
                "**/.git/**",
                "**/.venv/**",
                "**/venv/**",
                "**/.tox/**",
                "**/.mypy_cache/**",
                "**/.pytest_cache/**",
                "**/node_modules/**",
                "**/.ipynb_checkpoints/**",
            ],
            # Configuración de logging
            "logging": {
                "console_level": "INFO",
                "file_level": "INFO",
                "format": "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
                "date_format": "%Y-%m-%d %H:%M:%S",
            },
            # Umbrales de métricas - Se obtienen dinámicamente de cada métrica
            # Los usuarios pueden personalizar estos valores via configuración
            "thresholds": {},
        }

    def load_from_file(self, file_path: str | Path) -> None:
        """Carga la configuración desde un archivo JSON, YAML o TOML.

        Args:
            file_path: Ruta al archivo de configuración (.json, .yaml, .yml o un
                ``.toml`` como ``pyproject.toml``, del que se lee ``[tool.pypex]``).

        Raises:
            FileNotFoundError: Si el archivo no existe.
            json.JSONDecodeError: Si el archivo .json no es un JSON válido.
            tomllib.TOMLDecodeError: Si el archivo .toml no es un TOML válido.
            ValueError: Si el contenido del archivo no es un diccionario o un
                ``.toml`` no tiene la tabla ``[tool.pypex]``.
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"El archivo de configuración {file_path} no existe")

        config_data = parse_config_file(path)
        if config_data is None:
            config_data = {}
        if not isinstance(config_data, dict):
            raise ValueError(
                f"El archivo de configuración {file_path} debe contener un diccionario"
            )

        # Actualizar configuración con los valores del archivo
        self._update_config(config_data)

    def update_from_dict(self, config_dict: dict[str, Any]) -> None:
        """Actualiza la configuración desde un diccionario.

        Args:
            config_dict: Diccionario con valores de configuración.
        """
        self._update_config(config_dict)

    def _update_config(self, new_config: dict[str, Any]) -> None:
        """Actualización recursiva de la configuración.

        Args:
            new_config: Nuevos valores de configuración.
        """
        self._update_config_dict(self._config, new_config)

    def _update_config_dict(self, target: dict[str, Any], source: dict[str, Any]) -> None:
        """Actualiza un diccionario de configuración de forma recursiva.

        Los valores mutables (listas, diccionarios...) se copian para que modificar
        después el diccionario de origen no altere la configuración.

        Args:
            target: Diccionario destino.
            source: Diccionario origen.
        """
        for key, value in source.items():
            if isinstance(value, dict) and key in target and isinstance(target[key], dict):
                self._update_config_dict(target[key], value)
            else:
                target[key] = copy.deepcopy(value)

    def get(self, key: str, default: Any = None) -> Any:
        """Obtiene un valor de configuración.

        Args:
            key: Clave de configuración (puede usar notación con puntos).
            default: Valor por defecto si la clave no existe.

        Returns:
            Any: Valor de configuración o default si no existe. Los contenedores
                mutables (listas, diccionarios, conjuntos) se devuelven como copia: para
                cambiar la configuración hay que usar ``set()``.
        """
        # Soporte para notación con puntos (ej: "thresholds.cyclomatic_complexity.high")
        value: Any = self._config
        for part in key.split(".") if "." in key else (key,):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return _detached(value)

    def set(self, key: str, value: Any) -> None:
        """Establece un valor de configuración.

        Args:
            key: Clave de configuración (puede usar notación con puntos).
            value: Valor a establecer (los contenedores mutables se guardan como copia).
        """
        # Soporte para notación con puntos
        if "." in key:
            parts = key.split(".")
            config: dict[str, Any] = self._config

            # Navegar hasta el último nivel
            for part in parts[:-1]:
                if part not in config or not isinstance(config[part], dict):
                    config[part] = {}
                config = config[part]

            # Establecer el valor en el último nivel
            config[parts[-1]] = _detached(value)
        else:
            self._config[key] = _detached(value)

    def get_all(self) -> dict[str, Any]:
        """Obtiene toda la configuración.

        Returns:
            Dict[str, Any]: Diccionario con toda la configuración.
        """
        return copy.deepcopy(self._config)

    def reset_for_testing(self) -> None:
        """Reinicia la configuración a sus valores predeterminados.

        Este método solo debe utilizarse durante las pruebas para
        asegurarse de que cada test tenga un estado limpio.
        """
        self._set_defaults()


# Función para obtener la instancia del servicio
def get_config() -> ConfigService:
    """Obtiene la instancia del servicio de configuración.

    Returns:
        ConfigService: Instancia del servicio de configuración.
    """
    return ConfigService()
