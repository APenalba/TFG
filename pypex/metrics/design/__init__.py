"""Módulo de métricas de diseño para PyPex.

Este módulo contiene métricas relacionadas con aspectos de diseño y arquitectura del código:
- Complejidad de diseño
- Profundidad del árbol de herencia (DIT)
- Índice de mantenibilidad (MI), opcional: no se registra por defecto
- Métricas de acoplamiento arquitectónico
- Análisis de dependencias inter-módulos

Autor: Alejandro Penalba Tarrida
Licencia: MIT
"""

from .design_complexity import DesignComplexityMetric
from .inheritance_depth import InheritanceDepthMetric
from .maintainability_index import MaintainabilityIndexMetric

__all__ = [
    "DesignComplexityMetric",
    "InheritanceDepthMetric",
    "MaintainabilityIndexMetric",
]
