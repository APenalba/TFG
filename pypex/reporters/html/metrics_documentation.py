"""Generador de documentación para métricas implementadas en PyPex."""

import html
import re
from typing import Any

from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config

# Prefijos de encabezado de docstring (``## ...?``) que se renderizan en la documentación
_WHAT_IS_PREFIXES = ("¿Qué es", "¿Qué son")
_HOW_PREFIXES = ("¿Cómo se ",)
_WHEN_PREFIXES = ("¿Cuándo se aplica",)


def _esc(value: Any) -> str:
    """Escapa un valor para interpolarlo de forma segura en HTML."""
    return html.escape(str(value), quote=True)


def _format_threshold(value: float) -> str:
    """Formatea un umbral sin decimales superfluos."""
    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:.2f}".rstrip("0").rstrip(".")


class MetricsDocumentationGenerator:
    """Genera documentación HTML para todas las métricas implementadas."""

    def __init__(self):
        self.registry = get_registry()

    def generate_metrics_documentation(self) -> str:
        """Genera la documentación completa de métricas."""
        # Organizar métricas por categorías
        metrics_by_category = self._organize_metrics_by_category()

        # Generar tabla de contenidos
        toc = self._generate_table_of_contents(metrics_by_category)

        # Generar contenido de cada categoría
        content_sections = []
        for category, metrics in metrics_by_category.items():
            content_sections.append(self._generate_category_section(category, metrics))

        return f"""
        <div class='card metrics-documentation' id='metrics-docs'>
            <h2>📚 Documentación de Métricas</h2>
            <div class='metrics-intro'>
                <p>PyPex implementa <strong>{len(self.registry.get_all_metrics_instances())} métricas</strong> organizadas en {len(metrics_by_category)} categorías principales.
                Cada métrica incluye fundamentación teórica, interpretación de valores y ejemplos prácticos.</p>
            </div>

            <div class='metrics-toc'>
                <h3>📋 Índice de Métricas</h3>
                {toc}
            </div>

            <div class='metrics-content'>
                {"".join(content_sections)}
            </div>
        </div>
        """

    def _organize_metrics_by_category(self) -> dict[str, list[Any]]:
        """Organiza las métricas por categorías."""
        categories: dict[str, list[Any]] = {
            "🧮 Complejidad": [],
            "📏 Tamaño": [],
            "🔗 Acoplamiento": [],
            "🎯 Cohesión": [],
            "🏗️ Diseño": [],
        }

        metrics = self.registry.get_all_metrics_instances()

        for metric in metrics:
            # Determinar categoría basada en el nombre de la métrica. "design" se
            # comprueba primero: design_complexity también contiene "complexity".
            if "design" in metric.name:
                categories["🏗️ Diseño"].append(metric)
            elif any(
                word in metric.name
                for word in [
                    "complexity",
                    "cyclomatic",
                    "cognitive",
                    "halstead",
                    "logical",
                    "essential",
                    "nesting",
                    "generator",
                    "exception",
                    "comprehension",
                ]
            ):
                categories["🧮 Complejidad"].append(metric)
            elif any(word in metric.name for word in ["lines_of_code", "parameter_count"]):
                categories["📏 Tamaño"].append(metric)
            elif any(
                word in metric.name for word in ["coupling", "fan_in_out", "advanced_coupling"]
            ):
                categories["🔗 Acoplamiento"].append(metric)
            elif any(word in metric.name for word in ["cohesion", "lcom"]):
                categories["🎯 Cohesión"].append(metric)

        # Filtrar categorías vacías
        return {k: v for k, v in categories.items() if v}

    def _generate_table_of_contents(self, metrics_by_category: dict[str, list[Any]]) -> str:
        """Genera tabla de contenidos."""
        toc_items = []

        for category, metrics in metrics_by_category.items():
            category_id = self._sanitize_id(category)
            toc_items.append(f"""
                <div class='toc-category'>
                    <h4><a href="#category-{category_id}">{_esc(category)} ({len(metrics)})</a></h4>
                    <ul class='toc-metrics'>
                        {"".join(f'<li><a href="#metric-{_esc(metric.name)}">{_esc(self._get_metric_display_name(metric))}</a></li>' for metric in metrics)}
                    </ul>
                </div>
            """)

        return f"<div class='metrics-toc-content'>{''.join(toc_items)}</div>"

    def _generate_category_section(self, category: str, metrics: list[Any]) -> str:
        """Genera sección de una categoría."""
        category_id = self._sanitize_id(category)
        metrics_html = []

        for metric in metrics:
            metrics_html.append(self._generate_metric_documentation(metric))

        return f"""
        <details class='metrics-category' id='category-{category_id}' open>
            <summary class='category-title'>
                <span class='category-title-content'>{_esc(category)}</span>
                <span class='category-toggle-icon'>▼</span>
            </summary>
            <div class='category-content'>
                <div class='category-description'>
                    {self._get_category_description(category)}
                </div>
                <div class='category-metrics'>
                    {"".join(metrics_html)}
                </div>
            </div>
        </details>
        """

    def _generate_metric_documentation(self, metric) -> str:
        """Genera documentación completa de una métrica."""
        # Extraer información de la métrica
        display_name = _esc(self._get_metric_display_name(metric))
        description = _esc(getattr(metric, "description", "Sin descripción disponible"))
        metric_name = _esc(metric.name)

        # Obtener docstring del método calculate_function para extraer documentación
        doc_content = self._extract_metric_documentation(metric)

        # Generar ejemplos
        examples = self._generate_metric_examples(metric)

        # Obtener umbrales
        thresholds = self._get_metric_thresholds(metric)

        return f"""
        <details class='metric-card' id='metric-{metric_name}'>
            <summary class='metric-header'>
                <span class='metric-title'>{display_name}</span>
                <span class='metric-id'>({metric_name})</span>
                <span class='metric-toggle-icon'>▼</span>
            </summary>

            <div class='metric-content'>
                <div class='metric-description'>
                    <p><strong>Descripción:</strong> {description}</p>
                </div>

                {doc_content}

                <div class='metric-thresholds'>
                    <h5>🎯 Umbrales de Interpretación</h5>
                    {thresholds}
                </div>

                <div class='metric-examples'>
                    <h5>💡 Ejemplos</h5>
                    {examples}
                </div>
            </div>
        </details>
        """

    def _extract_metric_documentation(self, metric) -> str:
        """Extrae documentación del docstring de la métrica."""
        # Intentar obtener docstring de la clase
        doc = getattr(metric.__class__, "__doc__", "")

        if not doc:
            return "<p><em>Documentación no disponible</em></p>"

        # Procesar el docstring para extraer secciones relevantes
        sections = self._parse_docstring_sections(doc)

        html_sections = []

        # Renderizar secciones importantes. Los encabezados guardan el texto
        # completo ("¿Qué es la Complejidad Ciclomática?"), así que se buscan por prefijo.
        rendered = (
            ("❓", None, _WHAT_IS_PREFIXES),
            ("🔢", "Cálculo", _HOW_PREFIXES),
            ("🎯", "Aplicabilidad", _WHEN_PREFIXES),
        )
        for icon, label, prefixes in rendered:
            key = self._find_section(sections, prefixes)
            if key is None:
                continue
            heading = _esc(label if label is not None else key)
            html_sections.append(f"""
                <div class='doc-section'>
                    <h5>{icon} {heading}</h5>
                    <div class='doc-content'>{self._format_doc_text(sections[key])}</div>
                </div>
            """)

        return (
            "".join(html_sections)
            if html_sections
            else "<p><em>Documentación estructurada no disponible</em></p>"
        )

    @staticmethod
    def _find_section(sections: dict[str, str], prefixes: tuple[str, ...]) -> str | None:
        """Devuelve la primera clave de sección que empieza por alguno de los prefijos."""
        for key in sections:
            if key.startswith(prefixes):
                return key
        return None

    def _parse_docstring_sections(self, doc: str) -> dict[str, str]:
        """Parsea un docstring en secciones."""
        sections = {}
        current_section = None
        current_content: list[str] = []

        lines = doc.split("\n")

        for line in lines:
            stripped = line.strip()

            # Detectar nuevas secciones
            if stripped.startswith("##") and stripped.endswith("?"):
                # Guardar sección anterior
                if current_section and current_content:
                    sections[current_section] = "\n".join(current_content).strip()

                # Iniciar nueva sección
                current_section = stripped.replace("##", "").strip()
                current_content = []
            elif current_section:
                # Si estamos en una sección y encontramos otra que empieza con ##
                if stripped.startswith("##") and not stripped.endswith("?"):
                    # Terminar sección actual
                    if current_content:
                        sections[current_section] = "\n".join(current_content).strip()
                    current_section = None
                    current_content = []
                else:
                    current_content.append(line)

        # Guardar última sección
        if current_section and current_content:
            sections[current_section] = "\n".join(current_content).strip()

        return sections

    def _format_doc_text(self, text: str) -> str:
        """Formatea texto de documentación a HTML."""
        if not text:
            return ""

        # Escapar el texto crudo ANTES de convertir el markdown a etiquetas HTML
        formatted = html.escape(text, quote=True)

        # Negrita con **texto**
        formatted = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", formatted)

        # Código inline con `
        formatted = re.sub(r"`([^`]+)`", r"<code>\1</code>", formatted)

        # Convertir líneas a párrafos y agrupar ítems de lista consecutivos en un único <ul>
        blocks: list[str] = []
        current_para: list[str] = []
        current_list: list[str] = []

        def flush_para() -> None:
            if current_para:
                blocks.append("<p>" + " ".join(current_para) + "</p>")
                current_para.clear()

        def flush_list() -> None:
            if current_list:
                blocks.append("<ul>" + "".join(current_list) + "</ul>")
                current_list.clear()

        for line in formatted.split("\n"):
            stripped = line.strip()
            if not stripped:
                flush_para()
                flush_list()
            elif stripped.startswith(("- ", "* ")) or stripped in ("-", "*"):
                flush_para()
                current_list.append("<li>" + stripped[1:].strip() + "</li>")
            else:
                flush_list()
                current_para.append(stripped)

        flush_para()
        flush_list()

        return "".join(blocks)

    def _generate_metric_examples(self, metric) -> str:
        """Genera ejemplos específicos para cada métrica."""
        examples: dict[str, dict[str, dict[str, Any]]] = {
            "cyclomatic_complexity": {
                "simple": {
                    "code": """def simple_function(x):
    if x > 0:
        return x * 2
    return 0""",
                    "score": 2,
                    "explanation": "Una decisión (if) = complejidad 2",
                },
                "complex": {
                    "code": """def complex_function(x, y, z):
    if x > 0 and y > 0:  # +2 (if + and)
        for i in range(z):  # +1 (for)
            if i % 2 == 0:  # +1 (if)
                try:        # +0 (try)
                    result = x / i
                except ZeroDivisionError:  # +1 (except)
                    continue
        return result
    elif x < 0:  # +1 (elif)
        return -1
    return 0""",
                    "score": 6,
                    "explanation": "Múltiples decisiones y estructuras de control",
                },
            },
            "cognitive_complexity": {
                "simple": {
                    "code": """def calculate_discount(price, is_member):
    if is_member:  # +1
        return price * 0.9
    return price""",
                    "score": 1,
                    "explanation": "Una estructura de decisión simple",
                },
                "complex": {
                    "code": """def process_data(items):
    for item in items:  # +1
        if item.is_valid:  # +2 (nested)
            if item.category == 'special':  # +3 (nested)
                for attr in item.attributes:  # +4 (nested)
                    if attr.needs_processing:  # +5 (nested)
                        process_attribute(attr)""",
                    "score": 15,
                    "explanation": "Anidamiento profundo aumenta exponencialmente la complejidad cognitiva",
                },
            },
            "lines_of_code": {
                "small": {
                    "code": '''def add(a, b):
    """Suma dos números."""
    return a + b''',
                    "score": 1,
                    "explanation": "Función pequeña: 1 SLOC",
                },
                "medium": {
                    "code": '''def validate_user(user_data):
    """Valida datos de usuario."""
    if not user_data:
        raise ValueError("Datos requeridos")

    if len(user_data.get('name', '')) < 2:
        raise ValueError("Nombre muy corto")

    if '@' not in user_data.get('email', ''):
        raise ValueError("Email inválido")

    return True''',
                    "score": 8,
                    "explanation": "Función mediana: 8 SLOC",
                },
            },
            "halstead": {
                "simple": {
                    "code": """def multiply(a, b):
    return a * b""",
                    "score": "V=15.5, D=1.5, E=23.3",
                    "explanation": "Pocos operadores y operandos = bajo volumen y dificultad",
                },
                "complex": {
                    "code": """def fibonacci(n):
    if n <= 0:
        return 0
    elif n == 1:
        return 1
    else:
        return fibonacci(n-1) + fibonacci(n-2)""",
                    "score": "V=78.2, D=4.5, E=351.9",
                    "explanation": "Más operadores/operandos y recursión = mayor volumen y dificultad",
                },
            },
        }

        metric_examples = examples.get(metric.name, {})

        if not metric_examples:
            return "<p><em>Ejemplos no disponibles para esta métrica</em></p>"

        html_examples = []
        for example_type, example_data in metric_examples.items():
            html_examples.append(f"""
                <div class='example-item'>
                    <h6>📝 Ejemplo {_esc(example_type.title())}</h6>
                    <pre><code class='python'>{_esc(example_data["code"])}</code></pre>
                    <div class='example-result'>
                        <strong>Resultado:</strong> {_esc(example_data["score"])}<br>
                        <strong>Explicación:</strong> {_esc(example_data["explanation"])}
                    </div>
                </div>
            """)

        return "".join(html_examples)

    def _get_metric_thresholds(self, metric) -> str:
        """Obtiene y formatea los umbrales activos de una métrica.

        Usa ``ThresholdConfig`` para reflejar el perfil activo y los umbrales
        personalizados; si no están disponibles recurre a los umbrales por defecto
        de la métrica. Los rangos siguen la semántica de
        ``ThresholdConfig.interpret_value``: ``< low``, ``[low, medium)``,
        ``[medium, high)`` y ``≥ high``.
        """
        try:
            try:
                thresholds = get_threshold_config().get_thresholds(metric.name)
            except Exception:
                thresholds = metric.get_default_thresholds()

            low = _esc(_format_threshold(thresholds["low"]))
            medium = _esc(_format_threshold(thresholds["medium"]))
            high = _esc(_format_threshold(thresholds["high"]))

            ranges = (
                ("excellent", f"&lt; {low}", "Excelente"),
                ("good", f"{low} - {medium}", "Bueno"),
                ("warning", f"{medium} - {high}", "Precaución"),
                ("critical", f"≥ {high}", "Crítico"),
            )
            threshold_items = [
                f"""
                <div class='threshold-item {css_class}'>
                    <span class='threshold-range'>{value_range}</span>
                    <span class='threshold-label'>{label}</span>
                </div>
            """
                for css_class, value_range, label in ranges
            ]

            return f"<div class='thresholds-grid'>{''.join(threshold_items)}</div>"

        except Exception:
            return "<p><em>Umbrales no disponibles</em></p>"

    def _get_category_description(self, category: str) -> str:
        """Obtiene descripción de una categoría."""
        descriptions = {
            "🧮 Complejidad": "Las métricas de complejidad miden qué tan difícil es entender, mantener y probar el código. Incluyen análisis de estructuras de control, anidamiento y patrones algorítmicos.",
            "📏 Tamaño": "Las métricas de tamaño evalúan la magnitud del código en términos de líneas, parámetros y elementos estructurales. Son indicadores básicos pero fundamentales de la escala del software.",
            "🔗 Acoplamiento": "Las métricas de acoplamiento miden las dependencias entre componentes. Alto acoplamiento dificulta el mantenimiento y testing, mientras que bajo acoplamiento mejora la modularidad.",
            "🎯 Cohesión": "Las métricas de cohesión evalúan qué tan bien relacionados están los elementos dentro de un módulo o clase. Alta cohesión indica responsabilidades bien definidas.",
            "🏗️ Diseño": "Las métricas de diseño analizan la calidad arquitectónica y los patrones de diseño orientado a objetos utilizados en el código.",
        }

        return f"<p>{_esc(descriptions.get(category, 'Descripción no disponible'))}</p>"

    def _get_metric_display_name(self, metric: Any) -> str:
        """Convierte el nombre técnico a un nombre legible."""
        display_names: dict[str, str] = {
            "cyclomatic_complexity": "Complejidad Ciclomática",
            "cognitive_complexity": "Complejidad Cognitiva",
            "halstead": "Métricas de Halstead",
            "logical_complexity": "Complejidad Lógica",
            "essential_complexity": "Complejidad Esencial",
            "nesting_depth": "Profundidad de Anidamiento",
            "generator_complexity": "Complejidad de Generadores",
            "exception_handling_complexity": "Complejidad de Manejo de Excepciones",
            "comprehension_complexity": "Complejidad de Comprensiones",
            "nested_comprehension_depth": "Profundidad de Comprensiones Anidadas",
            "lines_of_code": "Líneas de Código",
            "parameter_count": "Conteo de Parámetros",
            "fan_in_out": "Fan-In/Fan-Out",
            "advanced_coupling": "Acoplamiento Avanzado",
            "lcom4": "LCOM4 (Cohesión)",
            "design_complexity": "Complejidad de Diseño",
        }

        name = str(metric.name)
        return display_names.get(name, name.replace("_", " ").title())

    def _sanitize_id(self, text: str) -> str:
        """Convierte texto a ID válido para HTML."""
        # Remover emojis y caracteres especiales
        sanitized = re.sub(r"[^\w\s-]", "", text)
        # Reemplazar espacios con guiones
        sanitized = re.sub(r"\s+", "-", sanitized.strip())
        return sanitized.lower()
