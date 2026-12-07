"""Servicio de configuración centralizado para PyPex."""

import copy
import json
from pathlib import Path
from typing import Any

import yaml


def _parse_config_file(path: Path) -> Any:
    """Contenido de un archivo JSON (``.json``) o YAML (cualquier otra extensión)."""
    with open(path, encoding="utf-8") as f:
        if path.suffix.lower() == ".json":
            return json.load(f)
        return yaml.safe_load(f)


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
        """Carga la configuración desde un archivo JSON o YAML.

        Args:
            file_path: Ruta al archivo de configuración (.json, .yaml o .yml).

        Raises:
            FileNotFoundError: Si el archivo no existe.
            json.JSONDecodeError: Si el archivo .json no es un JSON válido.
            ValueError: Si el contenido del archivo no es un diccionario.
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"El archivo de configuración {file_path} no existe")

        config_data = _parse_config_file(path)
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
