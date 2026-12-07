"""Nombres de las métricas para el usuario y recomendaciones de mejora."""

from typing import Any

# Nombres en español de las métricas para los textos que ve el usuario
METRIC_LABELS = {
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

# A partir de cuántas entidades problemáticas se añade la recomendación general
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

    total_issues = sum(counts.values())
    if total_issues > _GENERAL_RECOMMENDATION_MIN_ISSUES:
        recommendations.append(
            f"📋 Recomendación General: Con {total_issues} entidades problemáticas, "
            f"considere implementar un proceso de revisión de código más estricto "
            f"y establecer límites de complejidad en su pipeline de CI/CD."
        )

    return recommendations
