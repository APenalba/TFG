"""Memoización acotada de los cálculos de métricas por entidad.

Durante un análisis, una misma métrica calcula varias veces el mismo método: al
analizar su clase (``calculate_class`` recorre los métodos), al analizar el método
en sí y al agregar el módulo o el proyecto. Este módulo evita esos recorridos
repetidos del AST con una caché que solo existe dentro de ``memoization_scope()``.

Fuera de un ámbito activo no se memoiza nada: cada llamada calcula de nuevo, como
siempre. Al salir del ámbito la caché se vacía, de modo que no retiene entidades
(ni sus nodos de Astroid) ni devuelve valores obsoletos si la entidad cambia entre
análisis. La caché vive en una ``ContextVar``, así que cada hilo o tarea tiene la suya.

Functions:
    memoization_scope: Ámbito (reentrante) en el que se memoizan los cálculos.
    memoized_calculation: Decorador que memoiza un ``calculate_*`` de una métrica.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from types import FunctionType
from typing import Any

# Métodos de IMetric que se memoizan automáticamente en cada subclase.
MEMOIZED_METHODS = ("calculate_function", "calculate_class", "calculate_module")

# Marca de las funciones ya envueltas, para no envolverlas dos veces.
_MEMOIZED_FLAG = "__pypex_memoized__"

_CacheKey = tuple[int, int, int]
# Cada entrada guarda la métrica y la entidad para fijar sus ``id`` mientras dure el ámbito.
_CacheEntry = tuple[object, object, Any]
_ACTIVE_CACHE: ContextVar[dict[_CacheKey, _CacheEntry] | None] = ContextVar(
    "pypex_metric_memo", default=None
)


@contextmanager
def memoization_scope() -> Iterator[None]:
    """Activa la memoización de los cálculos de métricas mientras dure el bloque.

    Es reentrante: un ámbito anidado comparte la caché del exterior, y solo el ámbito
    más externo la crea y la vacía al salir (también si se produce una excepción).
    """
    if _ACTIVE_CACHE.get() is not None:
        yield
        return
    cache: dict[_CacheKey, _CacheEntry] = {}
    token = _ACTIVE_CACHE.set(cache)
    try:
        yield
    finally:
        cache.clear()
        _ACTIVE_CACHE.reset(token)


def memoization_active() -> bool:
    """Indica si hay un ámbito de memoización activo en el contexto actual."""
    return _ACTIVE_CACHE.get() is not None


def _copy_result(result: Any) -> Any:
    """Copia los contenedores de un resultado para que nadie comparta la caché."""
    if isinstance(result, dict):
        return {key: _copy_result(value) for key, value in result.items()}
    if isinstance(result, list):
        return [_copy_result(value) for value in result]
    return result


def memoized_calculation[Method: Callable[..., Any]](method: Method) -> Method:
    """Memoiza ``method(self, entity)`` por métrica y entidad dentro del ámbito activo.

    Las excepciones no se memoizan: una llamada que falla volverá a ejecutarse.
    Cada llamada devuelve una copia del resultado, igual que un cálculo nuevo.
    """
    if getattr(method, _MEMOIZED_FLAG, False):
        return method
    method_id = id(method)

    @wraps(method)
    def wrapper(self: object, entity: object) -> Any:
        cache = _ACTIVE_CACHE.get()
        if cache is None:
            return method(self, entity)
        key = (method_id, id(self), id(entity))
        entry = cache.get(key)
        if entry is None:
            result = method(self, entity)
            cache[key] = (self, entity, _copy_result(result))
            return result
        return _copy_result(entry[2])

    setattr(wrapper, _MEMOIZED_FLAG, True)
    return wrapper  # type: ignore[return-value]


def memoize_metric_methods(namespace: Mapping[str, Any]) -> dict[str, Callable[..., Any]]:
    """Versiones memoizadas de los ``calculate_*`` que define una clase de métrica.

    Args:
        namespace: ``__dict__`` de la clase.

    Returns:
        dict: Nombre del método y su versión memoizada (solo funciones no abstractas).
    """
    return {
        name: memoized_calculation(function)
        for name in MEMOIZED_METHODS
        if isinstance(function := namespace.get(name), FunctionType)
        and not getattr(function, "__isabstractmethod__", False)
    }
