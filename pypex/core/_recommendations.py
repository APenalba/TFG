"""Nombres de las métricas para el usuario y recomendaciones de mejora."""

from typing import Any

# Nombres en español de las métricas para los textos que ve el usuario
METRIC_LABELS = {
    "abc_metric": "Métrica ABC",
    "advanced_coupling": "Acoplamiento avanzado",
    "cognitive_complexity": "Complejidad cognitiva",
    "comprehension_complexity": "Complejidad de comprehensions",
    "cyclomatic_complexity": "Complejidad ciclomática",
    "design_complexity": "Complejidad de diseño",
    "essential_complexity": "Complejidad esencial",
    "exception_handling_complexity": "Complejidad de manejo de excepciones",
    "fan_in_out": "Fan-in / Fan-out",
    "generator_complexity": "Complejidad de generadores",
    "halstead": "Halstead",
    "inheritance_depth": "Profundidad de herencia (DIT)",
    "lcom4": "Cohesión (LCOM4)",
    "lines_of_code": "Líneas de código",
    "logical_complexity": "Complejidad lógica",
    "nested_comprehension_depth": "Anidamiento de comprehensions",
    "nesting_depth": "Profundidad de anidamiento",
    "parameter_count": "Número de parámetros",
}

# Recomendación específica de cada métrica; el resto usa ``_generic_recommendation``
_METRIC_RECOMMENDATIONS = {
    "cyclomatic_complexity": {
        "icon": "🔄",
        "priority": "Alta",
        "action": "Refactorizar",
        "description": "función(es) con alta complejidad ciclomática. Considere aplicar patrones como Strategy o Command.",
    },
    "cognitive_complexity": {
        "icon": "🧠",
        "priority": "Alta",
        "action": "Simplificar",
        "description": "función(es) con alta complejidad cognitiva. Extraiga métodos auxiliares y reduzca el anidamiento.",
    },
    "fan_in_out": {
        "icon": "🔗",
        "priority": "Media",
        "action": "Reducir acoplamiento en",
        "description": "entidad(es) con alto acoplamiento. Considere Dependency Injection o patrones de desacoplamiento.",
    },
    "lcom4": {
        "icon": "🎯",
        "priority": "Media",
        "action": "Mejorar cohesión en",
        "description": "clase(s) con baja cohesión. Considere dividir la clase en clases más específicas.",
    },
    "nesting_depth": {
        "icon": "📊",
        "priority": "Media",
        "action": "Reducir anidamiento en",
        "description": "función(es) con anidamiento excesivo. Use cláusulas de guarda y extracción de métodos.",
    },
}

# A partir de cuántas entidades problemáticas (o incidencias, si solo hay conteos) se
# añade la recomendación general
_GENERAL_RECOMMENDATION_MIN_ISSUES = 10


def metric_name_in_sentence(metric_name: str) -> str:
    """Nombre en español de la métrica para usarlo a mitad de una frase."""
    label = METRIC_LABELS.get(metric_name, metric_name.replace("_", " "))
    if label.startswith(("Halstead", "Fan-")):  # Nombres propios: conservan la mayúscula
        return label
    return label[0].lower() + label[1:]


def _generic_recommendation(metric_name: str) -> dict[str, str]:
    """Recomendación para una métrica sin recomendación específica."""
    return {
        "icon": "⚠️",
        "priority": "Media",
        "action": "Revisar",
        "description": (
            f"entidad(es) con valores altos en {metric_name_in_sentence(metric_name)}."
        ),
    }


def _issue_count(entities: Any) -> int:
    """Número de entidades problemáticas a partir de su lista o de su conteo.

    Los conteos no positivos y los tipos no soportados cuentan como 0.
    """
    if isinstance(entities, list):
        return len(entities)
    if isinstance(entities, int):
        return entities if entities > 0 else 0
    return 0


def _recommendation(metric_name: str, count: int) -> str:
    """Texto de la recomendación para ``count`` entidades con ``metric_name`` alta."""
    config = _METRIC_RECOMMENDATIONS.get(metric_name) or _generic_recommendation(metric_name)
    return (
        f"{config['icon']} Prioridad {config['priority']}: "
        f"{config['action']} {count} {config['description']}"
    )


def _general_issue_summary(
    problematic: dict[str, list[Any]] | dict[str, int], counts: dict[str, int]
) -> str | None:
    """Tamaño del problema para la recomendación general y cómo describirlo.

    Una entidad puede superar el umbral en varias métricas, así que sumar los conteos
    por métrica la contaría varias veces. Con listas de entidades se cuentan las
    entidades distintas (por identidad); con solo conteos no se puede saber cuántas
    son distintas y se habla de incidencias (pares entidad-métrica), no de entidades.

    Returns:
        La descripción (p. ej. ``"12 entidades problemáticas distintas"``), o None si
        no supera el mínimo para recomendar.
    """
    entity_lists = [entities for entities in problematic.values() if isinstance(entities, list)]
    if entity_lists and len(entity_lists) == len(problematic):
        total = len({id(entity) for entities in entity_lists for entity in entities})
        description = f"{total} entidades problemáticas distintas"
    else:
        total = sum(counts.values())
        affected = sum(1 for count in counts.values() if count)
        description = f"{total} incidencias en {affected} métricas"
    if total <= _GENERAL_RECOMMENDATION_MIN_ISSUES:
        return None
    return description


def generate_recommendations(
    problematic: dict[str, list[Any]] | dict[str, int],
) -> list[str]:
    """Genera recomendaciones dinámicas basadas en métricas problemáticas.

    Args:
        problematic: Diccionario con métricas y sus entidades problemáticas o conteos.
    """
    counts = {metric_name: _issue_count(entities) for metric_name, entities in problematic.items()}
    recommendations = [
        _recommendation(metric_name, count) for metric_name, count in counts.items() if count
    ]

    summary = _general_issue_summary(problematic, counts)
    if summary is not None:
        recommendations.append(
            f"📋 Recomendación General: Con {summary}, "
            f"considere implementar un proceso de revisión de código más estricto "
            f"y establecer límites de complejidad en su pipeline de CI/CD."
        )

    return recommendations
