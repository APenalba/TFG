"""Módulo para calcular métricas de Halstead de Software."""

import math
from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any

from astroid import nodes as astroid_nodes

from pypex.metrics._ast_utils import (
    _NESTED_DEF_NODES,
    is_elif_branch,
    iter_function_body,
    iter_module_functions,
)
from pypex.metrics.base import BaseMetric, aggregate_with_keys
from pypex.parser.code_entities import (
    Class,
    CodeEntity,
    Function,
    Module,
    Project,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Tipos de entidad que informan el volumen de una sola función (los métodos también).
_FUNCTION_ENTITY_TYPES = frozenset({"function", "method"})

# Sentencias y expresiones cuyo único operador es su palabra clave
_KEYWORD_OPERATORS: tuple[tuple[type[astroid_nodes.NodeNG], str], ...] = (
    (astroid_nodes.IfExp, "if-else"),
    (astroid_nodes.Return, "return"),
    (astroid_nodes.Yield, "yield"),
    (astroid_nodes.YieldFrom, "yield from"),
    (astroid_nodes.Raise, "raise"),
    (astroid_nodes.Break, "break"),
    (astroid_nodes.Continue, "continue"),
    (astroid_nodes.ExceptHandler, "except"),
    (astroid_nodes.AsyncWith, "async with"),
    (astroid_nodes.With, "with"),
    (astroid_nodes.Match, "match"),
    (astroid_nodes.MatchCase, "case"),
    (astroid_nodes.Assert, "assert"),
    (astroid_nodes.Await, "await"),
    (astroid_nodes.Delete, "del"),
    (astroid_nodes.Call, "()"),
    (astroid_nodes.Subscript, "[]"),
    (astroid_nodes.Assign, "="),
    (astroid_nodes.NamedExpr, ":="),
)


def _is_elif(node: astroid_nodes.If) -> bool:
    """Indica si un ``If`` es la rama ``elif`` de su padre."""
    parent = node.parent
    return (
        isinstance(parent, astroid_nodes.If) and is_elif_branch(parent) and parent.orelse[0] is node
    )


def _count_name(node: Any, operators: Counter[str], operands: Counter[str]) -> None:
    operands[node.name] += 1


def _count_const(
    node: astroid_nodes.Const, operators: Counter[str], operands: Counter[str]
) -> None:
    # El tipo evita colisiones entre 1, 1.0, "1", True y el nombre de variable x
    operands[f"const:{type(node.value).__name__}:{node.value!r}"] += 1


def _count_attribute(node: Any, operators: Counter[str], operands: Counter[str]) -> None:
    operators["."] += 1
    operands[node.attrname] += 1


def _count_op(node: Any, operators: Counter[str], operands: Counter[str]) -> None:
    operators[node.op] += 1


def _count_ann_assign(
    node: astroid_nodes.AnnAssign, operators: Counter[str], operands: Counter[str]
) -> None:
    operators[":"] += 1
    if node.value is not None:
        operators["="] += 1


def _count_compare(
    node: astroid_nodes.Compare, operators: Counter[str], operands: Counter[str]
) -> None:
    for op, _ in node.ops:
        operators[op] += 1


def _count_bool_op(
    node: astroid_nodes.BoolOp, operators: Counter[str], operands: Counter[str]
) -> None:
    operators[node.op] += max(1, len(node.values) - 1)


def _count_else(node: Any, operators: Counter[str]) -> None:
    """Cuenta el ``else`` de bucles y ``try`` cuando tienen rama ``orelse``."""
    if node.orelse:
        operators["else"] += 1


def _count_if(node: astroid_nodes.If, operators: Counter[str], operands: Counter[str]) -> None:
    operators["elif" if _is_elif(node) else "if"] += 1
    if not is_elif_branch(node):
        _count_else(node, operators)


def _loop_keyword(node: astroid_nodes.For | astroid_nodes.While) -> str:
    if isinstance(node, astroid_nodes.AsyncFor):
        return "async for"
    return "for" if isinstance(node, astroid_nodes.For) else "while"


def _count_loop(
    node: astroid_nodes.For | astroid_nodes.While, operators: Counter[str], operands: Counter[str]
) -> None:
    operators[_loop_keyword(node)] += 1
    _count_else(node, operators)


def _count_try(node: Any, operators: Counter[str], operands: Counter[str]) -> None:
    operators["try"] += 1
    _count_else(node, operators)
    if node.finalbody:
        operators["finally"] += 1


def _count_comprehension(
    node: astroid_nodes.Comprehension, operators: Counter[str], operands: Counter[str]
) -> None:
    operators["for"] += 1
    if node.ifs:
        operators["if"] += len(node.ifs)


_NodeCounter = Callable[[Any, Counter[str], Counter[str]], None]

# Nodos con un conteo propio, en orden de comprobación (``isinstance`` respeta subclases
# como ``AsyncFor`` de ``For``). Los nodos que no aparecen no aportan símbolos.
_NODE_COUNTERS: tuple[tuple[tuple[type[astroid_nodes.NodeNG], ...], _NodeCounter], ...] = (
    ((astroid_nodes.Name, astroid_nodes.AssignName, astroid_nodes.DelName), _count_name),
    ((astroid_nodes.Const,), _count_const),
    ((astroid_nodes.Attribute, astroid_nodes.AssignAttr, astroid_nodes.DelAttr), _count_attribute),
    ((astroid_nodes.BinOp, astroid_nodes.UnaryOp, astroid_nodes.AugAssign), _count_op),
    ((astroid_nodes.AnnAssign,), _count_ann_assign),
    ((astroid_nodes.Compare,), _count_compare),
    ((astroid_nodes.BoolOp,), _count_bool_op),
    ((astroid_nodes.If,), _count_if),
    ((astroid_nodes.For, astroid_nodes.While), _count_loop),
    ((astroid_nodes.Try, astroid_nodes.TryStar), _count_try),
    ((astroid_nodes.Comprehension,), _count_comprehension),
)


def _count_node(
    node: astroid_nodes.NodeNG, operators: Counter[str], operands: Counter[str]
) -> None:
    """Suma los operadores y operandos propios de un nodo, sin sus hijos."""
    keyword = _keyword_operator(node)
    if keyword is not None:
        operators[keyword] += 1
        return
    counter = _node_counter(node)
    if counter is not None:
        counter(node, operators, operands)


def _keyword_operator(node: astroid_nodes.NodeNG) -> str | None:
    """Palabra clave de ``node`` cuando es su único operador (None si no lo es)."""
    return next(
        (keyword for node_type, keyword in _KEYWORD_OPERATORS if isinstance(node, node_type)),
        None,
    )


def _node_counter(node: astroid_nodes.NodeNG) -> _NodeCounter | None:
    """Conteo propio del tipo de ``node``: el primero de la tabla que le corresponde."""
    return next(
        (counter for node_types, counter in _NODE_COUNTERS if isinstance(node, node_types)),
        None,
    )


# La dificultad de Halstead no tiene umbrales configurables (los de la métrica son
# de volumen): 20 es el corte habitual a partir del cual el código es difícil de leer.
_HIGH_DIFFICULTY = 20.0

# Resultado de una función sin operadores ni operandos
_EMPTY_HALSTEAD: dict[str, float] = dict.fromkeys(
    ("eta1", "eta2", "N1", "N2", "vocabulary", "length")
    + ("volume", "difficulty", "effort", "time", "bugs"),
    0.0,
)

# Estadísticas de volumen y dificultad de una clase, módulo o proyecto sin funciones
_EMPTY_SUMMARY: dict[str, float] = dict.fromkeys(
    ("avg_volume", "max_volume", "min_volume", "avg_difficulty", "max_difficulty"), 0.0
)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _std(values: list[float]) -> float:
    """Desviación estándar poblacional de ``values`` (no vacío)."""
    mean = _mean(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    std: float = variance**0.5
    return std


def _volume_difficulty_summary(volumes: list[float], difficulties: list[float]) -> dict[str, float]:
    """Media, máximo y mínimo del volumen y media y máximo de la dificultad (no vacíos)."""
    return {
        "avg_volume": _mean(volumes),
        "max_volume": max(volumes),
        "min_volume": min(volumes),
        "avg_difficulty": _mean(difficulties),
        "max_difficulty": max(difficulties),
    }


def _count_high_difficulty(difficulties: list[float]) -> int:
    """Número de entidades con dificultad alta (``>= _HIGH_DIFFICULTY``)."""
    return sum(1 for difficulty in difficulties if difficulty >= _HIGH_DIFFICULTY)


def _module_volume_distribution(per_module: list[tuple[list[float], list[float]]]) -> float:
    """Desviación estándar del volumen medio de los módulos con funciones (0 si hay < 2)."""
    module_averages = [_mean(volumes) for volumes, _ in per_module if volumes]
    return _std(module_averages) if len(module_averages) > 1 else 0.0


def _precomputed_counts(function: Function) -> tuple[dict[str, int], dict[str, int]] | None:
    """Conteos ``operators_count`` y ``operands_count`` de la entidad, si tiene ambos."""
    operators = getattr(function, "operators_count", None)
    operands = getattr(function, "operands_count", None)
    return None if operators is None or operands is None else (operators, operands)


class HalsteadMetric(BaseMetric):
    """Calcula las métricas de Halstead para evaluar complejidad de software.

    ## ¿Qué son las métricas de Halstead?

    Las métricas de Halstead, desarrolladas por Maurice Howard Halstead en 1977,
    son un conjunto de métricas de software que miden la complejidad de programas
    basándose en el conteo de operadores y operandos únicos y totales.

    ### Fundamentos teóricos:
    - **Operadores**: Símbolos que representan acciones (ej: +, -, =, if, while, def)
    - **Operandos**: Símbolos que representan datos (ej: variables, constantes, nombres de funciones)
    - **Vocabulario**: Conjunto de operadores y operandos únicos
    - **Longitud**: Total de operadores y operandos utilizados

    ## Métricas calculadas:

    ### 1. Program Length (N):
    **N = N1 + N2**
    - N1: Total de operadores utilizados
    - N2: Total de operandos utilizados
    - Representa el tamaño total del programa

    ### 2. Vocabulary (η):
    **η = η1 + η2**
    - η1: Número de operadores únicos
    - η2: Número de operandos únicos
    - Indica la riqueza del vocabulario del programa

    ### 3. Program Volume (V):
    **V = N × log₂(η)**
    - Mide el "volumen" de información en el programa
    - Unidades: bits de información
    - Relacionado con el esfuerzo mental requerido para entender el código

    ### 4. Difficulty (D):
    **D = (η1 / 2) × (N2 / η2)**
    - η1/2: Dificultad inherente (número de operadores únicos / 2)
    - N2/η2: Frecuencia promedio de uso de operandos
    - Mide qué tan difícil es escribir o entender el programa

    ### 5. Effort (E):
    **E = D × V**
    - Esfuerzo mental requerido para desarrollar el programa
    - Unidades: discriminaciones mentales elementales
    - Útil para estimación de tiempo de desarrollo

    ### 6. Time to Program (T):
    **T = E / 18**
    - Tiempo estimado para programar en segundos
    - Basado en que un programador hace ~18 discriminaciones por segundo
    - Factor 18 es empírico de estudios de Halstead

    ### 7. Bugs Delivered (B):
    **B = V / 3000**
    - Número estimado de errores en el programa entregado
    - Basado en observaciones empíricas de que hay ~1 error por cada 3000 bits
    - Factor 3000 es empírico de estudios de Halstead

    ## ¿Cómo se identifican operadores y operandos?

    ### Operadores típicos en Python:
    - **Aritméticos**: +, -, *, /, //, %, **
    - **Comparación**: ==, !=, <, >, <=, >=, is, in
    - **Lógicos**: and, or, not
    - **Asignación**: =, +=, -=, *=, etc.
    - **Control de flujo**: if, elif, else, for, while, break, continue
    - **Funciones**: def, return, yield, lambda
    - **Clases**: class, self
    - **Excepciones**: try, except, finally, raise
    - **Importaciones**: import, from, as
    - **Acceso**: ., [], ()

    ### Operandos típicos en Python:
    - **Variables**: nombres de variables locales y globales
    - **Literales**: números, strings, None, True, False
    - **Nombres de funciones**: cuando se llaman
    - **Nombres de clases**: cuando se instancian
    - **Nombres de módulos**: en importaciones
    - **Atributos**: después del operador punto

    ## Interpretación de valores:

    ### Program Length (N):
    - **< 100**: Programa muy pequeño
    - **100-500**: Programa pequeño a moderado
    - **500-2000**: Programa moderado a grande
    - **> 2000**: Programa muy grande

    ### Vocabulary (η):
    - **< 20**: Vocabulario muy limitado
    - **20-50**: Vocabulario moderado
    - **50-100**: Vocabulario rico
    - **> 100**: Vocabulario muy rico

    ### Program Volume (V):
    - **< 500**: Volumen bajo, código simple
    - **500-2000**: Volumen moderado
    - **2000-8000**: Volumen alto
    - **> 8000**: Volumen muy alto, considerar modularización

    ### Difficulty (D):
    - **< 10**: Dificultad baja, código fácil de entender
    - **10-20**: Dificultad moderada
    - **20-40**: Dificultad alta
    - **> 40**: Dificultad muy alta, refactoring recomendado

    ### Effort (E):
    - **< 5000**: Esfuerzo bajo
    - **5000-20000**: Esfuerzo moderado
    - **20000-80000**: Esfuerzo alto
    - **> 80000**: Esfuerzo muy alto

    ### Time to Program (T):
    - Se interpreta directamente en segundos
    - Dividir por 3600 para obtener horas
    - Útil para estimaciones de desarrollo

    ### Bugs Delivered (B):
    - Se interpreta directamente como número de errores esperados
    - Útil para planificación de testing y QA
    - Valores altos indican necesidad de revisión exhaustiva

    ## ¿Cuándo se aplica?

    **✅ FUNCIONES**: Aplicación principal y más útil
    - Análisis detallado de complejidad a nivel granular
    - Identificación de funciones problemáticas
    - Estimación de esfuerzo de desarrollo
    - Predicción de errores potenciales

    **✅ CLASES**: Aplicación valiosa
    - Análisis de complejidad de definición de clase
    - Evaluación de diseño de clase
    - Métricas agregadas de métodos
    - Útil para decisiones de refactoring

    **✅ MÓDULOS**: Aplicación importante
    - Análisis de complejidad a nivel de archivo
    - Evaluación de tamaño y organización del módulo
    - Identificación de módulos sobrecargados
    - Planificación de división de módulos

    **✅ PROYECTOS**: Aplicación agregada muy valiosa
    - Métricas de complejidad general del proyecto
    - Comparación entre proyectos
    - Tracking de evolución de complejidad
    - Estimaciones de esfuerzo total
    - Predicción de errores totales

    ## Beneficios de usar estas métricas:
    - **Estimación objetiva**: Predicción de tiempo y esfuerzo de desarrollo
    - **Detección de complejidad**: Identificación de código problemático
    - **Predicción de errores**: Estimación de bugs potenciales
    - **Comparación**: Evaluación objetiva entre diferentes implementaciones
    - **Evolución**: Tracking de cambios de complejidad a lo largo del tiempo
    - **Planificación**: Ayuda en decisiones de arquitectura y refactoring

    ## Limitaciones:
    - **Factor empírico**: Los factores 18 y 3000 son empíricos y pueden no aplicar universalmente
    - **Lenguaje específico**: Métricas desarrolladas originalmente para lenguajes procedurales
    - **Contexto**: No considera complejidad conceptual o del dominio
    - **Calidad**: No mide directamente la calidad del código

    ## Referencias:
    - Halstead, M. H. (1977). "Elements of Software Science"
    - IEEE Standard 982.1-2005 for Software Engineering Metrics
    - ISO/IEC 25023:2016 Systems and software engineering
    - McCabe, T. J. (1976). "A Complexity Measure" (para comparación con métricas relacionadas)
    """

    NAME = "halstead"
    DESCRIPTION = "Calcula métricas de Halstead basadas en operadores y operandos: longitud, vocabulario, volumen, dificultad, esfuerzo, tiempo y errores estimados."
    # Basado en volumen de Halstead y vocabulario.
    DEFAULT_THRESHOLDS = {
        "low": 500.0,
        "medium": 2000.0,
        "high": 8000.0,
    }

    def _calculate_halstead_metrics(
        self, operators_count: dict[str, int], operands_count: dict[str, int]
    ) -> dict[str, float]:
        """Calcula todas las métricas de Halstead a partir de conteos de operadores y operandos.

        Args:
            operators_count: Diccionario con conteo de operadores.
            operands_count: Diccionario con conteo de operandos.

        Returns:
            Dict[str, float]: Diccionario con todas las métricas de Halstead.
        """
        # Métricas básicas
        eta1 = len(operators_count)  # η1: operadores únicos
        eta2 = len(operands_count)  # η2: operandos únicos
        N1 = sum(operators_count.values())  # N1: total operadores
        N2 = sum(operands_count.values())  # N2: total operandos

        # Prevenir división por cero
        if eta1 == 0 and eta2 == 0:
            return dict(_EMPTY_HALSTEAD)

        # Métricas derivadas
        vocabulary = eta1 + eta2  # η: vocabulario total
        length = N1 + N2  # N: longitud total

        # Volume (V = N * log2(η))
        volume = 0.0
        if vocabulary > 0:
            volume = length * math.log2(vocabulary)

        # Difficulty (D = (η1/2) * (N2/η2))
        difficulty = 0.0
        if eta1 > 0 and eta2 > 0:
            difficulty = (eta1 / 2.0) * (N2 / eta2)

        # Effort (E = D * V)
        effort = difficulty * volume

        # Time to Program (T = E / 18)
        time = effort / 18.0

        # Bugs Delivered (B = V / 3000)
        bugs = volume / 3000.0

        return {
            "eta1": float(eta1),
            "eta2": float(eta2),
            "N1": float(N1),
            "N2": float(N2),
            "vocabulary": vocabulary,
            "length": length,
            "volume": volume,
            "difficulty": difficulty,
            "effort": effort,
            "time": time,
            "bugs": bugs,
        }

    def _extract_operators_and_operands_from_ast(
        self, func_node
    ) -> tuple[dict[str, int], dict[str, int]]:
        """Extrae operadores y operandos de un nodo AST de Astroid.

        Cada nodo cuenta solo sus propios símbolos; los hijos (incluida la expresión de
        un ``Call`` o un ``Attribute``) se cuentan al visitarlos, así que nada se cuenta
        dos veces. Las funciones y clases anidadas no se recorren.

        Args:
            func_node: Nodo de función (o lambda) de Astroid.

        Returns:
            tuple[Dict[str, int], Dict[str, int]]: Conteos de operadores y operandos.
        """
        operators: Counter[str] = Counter()
        operands: Counter[str] = Counter()

        def visit(node):
            if isinstance(node, _NESTED_DEF_NODES):
                return
            _count_node(node, operators, operands)
            for child in node.get_children():
                visit(child)

        for stmt in iter_function_body(func_node):
            visit(stmt)

        return dict(operators), dict(operands)

    def calculate_function(self, function: Function) -> dict[str, float] | None:
        """Calcula métricas de Halstead para una función.

        Analiza directamente el nodo AST para identificar operadores y operandos.
        Si no hay nodo AST disponible, utiliza operators_count y operands_count
        como fallback (útil para testing y compatibilidad).

        Args:
            function: Función a analizar.

        Returns:
            Optional[Dict[str, float]]: Métricas de Halstead de la función.
        """
        logger.debug(f"Calculando métricas de Halstead para función: {function.name}")

        counts = self._operator_operand_counts(function)
        if counts is not None:
            return self._calculate_halstead_metrics(*counts)

        # Fallback final: función sin AST ni conteos disponibles
        logger.debug(f"No hay nodo AST ni conteos disponibles para {function.name}")
        return dict(_EMPTY_HALSTEAD)

    def _operator_operand_counts(
        self, function: Function
    ) -> tuple[dict[str, int], dict[str, int]] | None:
        """Conteos de operadores y operandos de una función, o None si no hay ninguno.

        Prioridad 1: el nodo AST, si produce resultados. Prioridad 2: los conteos
        ``operators_count`` y ``operands_count`` de la entidad (testing y compatibilidad).
        """
        if function.astroid_node is not None:
            counts = self._extract_operators_and_operands_from_ast(function.astroid_node)
            if any(counts):
                return counts
        return _precomputed_counts(function)

    def _volumes_and_difficulties(
        self, functions: Iterable[Function]
    ) -> tuple[list[float], list[float]]:
        """Volumen y dificultad, en orden, de cada función con resultado de Halstead."""
        results = [result for result in map(self.calculate_function, functions) if result]
        volumes = [result.get("volume", 0.0) for result in results]
        return volumes, [result.get("difficulty", 0.0) for result in results]

    def _per_module_measures(self, project: Project) -> list[tuple[list[float], list[float]]]:
        """Volúmenes y dificultades de las funciones y métodos de cada módulo del proyecto."""
        return [
            self._volumes_and_difficulties(iter_module_functions(module))
            for module in project.modules
        ]

    def calculate_class(self, cls: Class) -> dict[str, float] | None:
        """Calcula estadísticas de métricas de Halstead para una clase.

        En lugar de agregar conteos (que no serían comparables con umbrales),
        calcula estadísticas útiles e interpretables de los métodos de la clase.

        Args:
            cls: Clase a analizar.

        Returns:
            Optional[Dict[str, float]]: Estadísticas de Halstead de la clase.
        """
        logger.debug(f"Calculando estadísticas de Halstead para clase: {cls.name}")

        volumes, difficulties = self._volumes_and_difficulties(cls.methods)
        method_count = float(len(cls.methods))
        if not volumes:
            return {
                **_EMPTY_SUMMARY,
                "method_count": method_count,
                "high_volume_methods": 0.0,
                "high_difficulty_methods": 0.0,
            }

        # Estadísticas interpretables
        return {
            **_volume_difficulty_summary(volumes, difficulties),
            "method_count": method_count,
            "high_volume_methods": self.count_high_values(volumes),
            "high_difficulty_methods": _count_high_difficulty(difficulties),
        }

    def calculate_module(self, module: Module) -> dict[str, float] | None:
        """Calcula estadísticas de métricas de Halstead para un módulo.

        En lugar de agregar conteos, proporciona estadísticas útiles e interpretables
        sobre la distribución de complejidad Halstead en el módulo.

        Args:
            module: Módulo a analizar.

        Returns:
            Optional[Dict[str, float]]: Estadísticas de Halstead del módulo.
        """
        logger.debug(f"Calculando estadísticas de Halstead para módulo: {module.name}")

        volumes, difficulties = self._volumes_and_difficulties(iter_module_functions(module))
        if not volumes:
            return {
                **_EMPTY_SUMMARY,
                "entity_count": 0.0,
                "high_volume_entities": 0.0,
                "high_difficulty_entities": 0.0,
                "volume_distribution": 0.0,  # Desviación estándar del volumen
            }

        return {
            **_volume_difficulty_summary(volumes, difficulties),
            "entity_count": float(len(volumes)),
            "high_volume_entities": self.count_high_values(volumes),
            "high_difficulty_entities": _count_high_difficulty(difficulties),
            # Desviación estándar del volumen para medir la distribución
            "volume_distribution": _std(volumes),
        }

    def calculate_project(self, project: Project) -> dict[str, float] | None:
        """Calcula estadísticas de métricas de Halstead para un proyecto.

        Proporciona métricas agregadas e interpretables para evaluar
        la complejidad general de Halstead del proyecto.

        Args:
            project: Proyecto a analizar.

        Returns:
            Optional[Dict[str, float]]: Estadísticas de Halstead del proyecto.
        """
        logger.debug(f"Calculando estadísticas de Halstead para proyecto: {project.name}")

        per_module = self._per_module_measures(project)
        volumes = [volume for module_volumes, _ in per_module for volume in module_volumes]
        difficulties = [
            value for _, module_difficulties in per_module for value in module_difficulties
        ]
        module_count = float(len(project.modules))
        if not volumes:
            return {
                **_EMPTY_SUMMARY,
                "total_entities": 0.0,
                "module_count": module_count,
                "high_volume_entities": 0.0,
                "high_difficulty_entities": 0.0,
                "project_volume_distribution": 0.0,
                "module_volume_distribution": 0.0,
            }

        return {
            **_volume_difficulty_summary(volumes, difficulties),
            "total_entities": float(len(volumes)),
            "module_count": module_count,
            "high_volume_entities": self.count_high_values(volumes),
            "high_difficulty_entities": _count_high_difficulty(difficulties),
            # Distribución del volumen entre entidades y entre medias de módulo
            "project_volume_distribution": _std(volumes),
            "module_volume_distribution": _module_volume_distribution(per_module),
        }

    def calculate(self, entity: CodeEntity) -> dict[str, float] | None:
        """Calcula las métricas de Halstead para una entidad específica.

        Args:
            entity: Entidad de código a analizar.

        Returns:
            Union[Dict[str, float], None]: Métricas de Halstead para la entidad.
        """
        if isinstance(entity, Function):
            return self.calculate_function(entity)
        elif isinstance(entity, Class):
            return self.calculate_class(entity)
        elif isinstance(entity, Module):
            return self.calculate_module(entity)
        elif isinstance(entity, Project):
            return self.calculate_project(entity)
        else:
            logger.warning(f"Tipo de entidad no soportado: {type(entity)}")
            return None

    @staticmethod
    def aggregate_result(
        result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        # Una función o método informa su volumen; clases, módulos y proyectos, el volumen
        # medio. Sin la clave esperada no se suman los 11 componentes (volumen, esfuerzo,
        # tiempo...): se usa el otro volumen disponible.
        keys = (
            ("volume", "avg_volume")
            if entity_type in _FUNCTION_ENTITY_TYPES
            else ("avg_volume", "volume")
        )
        return aggregate_with_keys(result, keys)
