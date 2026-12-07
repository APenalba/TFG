"""Documentación de las métricas de PyPex para la vista «Metodología» del reporte."""

import html
import re
from typing import Any

from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.services.config_service import get_config

# Prefijos de encabezado de docstring (``## ...?``) que se renderizan en la documentación
_WHAT_IS_PREFIXES = ("¿Qué es", "¿Qué son")
_HOW_PREFIXES = ("¿Cómo se ",)
_WHEN_PREFIXES = ("¿Cuándo se aplica",)

# Marcadores emoji de los docstrings (el texto que les sigue ya dice si la métrica aplica)
_EMOJI_RE = re.compile("[\u2600-\u27bf\U0001f300-\U0001faff\ufe0f]\\s*")
# Negrita ``**texto**`` dentro de una línea (``**kwargs`` o el operador ``**`` no lo son)
_BOLD_RE = re.compile(r"\*\*(\S(?:[^*]*\S)?)\*\*")
# Pasos numerados (``1. Calcular...``): un párrafo por paso
_STEP_RE = re.compile(r"^\d+\.\s")
# Patrón con el que empieza cada tipo de línea; el resto es texto
_LINE_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("blank", re.compile(r"\Z")),
    ("heading", re.compile("#")),
    ("item", re.compile(r"[-*](?: |\Z)")),
    ("step", _STEP_RE),
)
# Etiquetas en mayúsculas de los docstrings (``**FUNCIONES**``) -> «Funciones»
_CAPS_LABEL_RE = re.compile(r"\*\*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ]*(?: y [A-ZÁÉÍÓÚÑ ]+)?)\*\*")

# Secciones del docstring que se documentan: (prefijos, título; None usa el del docstring)
_DOC_SECTIONS: tuple[tuple[tuple[str, ...], str | None], ...] = (
    (_WHAT_IS_PREFIXES, None),
    (_HOW_PREFIXES, "Cálculo"),
    (_WHEN_PREFIXES, "Cuándo se aplica"),
)

# Categorías en orden de lectura, con las palabras que las identifican en el nombre
CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Diseño", ("design",)),  # antes que Complejidad: design_complexity contiene "complexity"
    (
        "Complejidad",
        (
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
        ),
    ),
    ("Cohesión", ("cohesion", "lcom")),
    ("Acoplamiento", ("coupling", "fan_in_out")),
    ("Tamaño", ("lines_of_code", "parameter_count")),
)
CATEGORY_ORDER = ("Complejidad", "Cohesión", "Acoplamiento", "Diseño", "Tamaño")

CATEGORY_DESCRIPTIONS = {
    "Complejidad": (
        "Miden lo difícil que es entender, probar y mantener el código: estructuras de "
        "control, anidamiento, expresiones lógicas y volumen de operadores y operandos."
    ),
    "Cohesión": (
        "Evalúan si los elementos de una clase trabajan juntos. Una cohesión alta indica "
        "una responsabilidad bien definida."
    ),
    "Acoplamiento": (
        "Miden las dependencias entre componentes. Un acoplamiento alto dificulta el "
        "mantenimiento y las pruebas; uno bajo mejora la modularidad."
    ),
    "Diseño": "Analizan la estructura de decisiones que determina el número mínimo de pruebas.",
    "Tamaño": (
        "Miden la magnitud del código en líneas y parámetros. Son indicadores básicos pero "
        "fundamentales de su escala."
    ),
}

DISPLAY_NAMES = {
    "cyclomatic_complexity": "Complejidad ciclomática",
    "cognitive_complexity": "Complejidad cognitiva",
    "halstead": "Métricas de Halstead",
    "logical_complexity": "Complejidad lógica",
    "essential_complexity": "Complejidad esencial",
    "nesting_depth": "Profundidad de anidamiento",
    "generator_complexity": "Complejidad de generadores",
    "exception_handling_complexity": "Complejidad de manejo de excepciones",
    "comprehension_complexity": "Complejidad de comprensiones",
    "nested_comprehension_depth": "Profundidad de comprensiones anidadas",
    "lines_of_code": "Líneas de código",
    "parameter_count": "Número de parámetros",
    "fan_in_out": "Fan-in / Fan-out",
    "advanced_coupling": "Acoplamiento avanzado",
    "lcom4": "LCOM4",
    "design_complexity": "Complejidad de diseño",
}

_LEVEL_ROWS = (
    ("low", "Baja"),
    ("medium", "Media"),
    ("high", "Alta"),
    ("very-high", "Muy alta"),
)


def _esc(value: Any) -> str:
    """Escapa un valor para interpolarlo de forma segura en HTML."""
    return html.escape(str(value), quote=True)


def _format_threshold(value: float) -> str:
    """Formatea un umbral sin decimales superfluos."""
    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:.2f}".rstrip("0").rstrip(".")


def _inline(text: str) -> str:
    """Negrita y código en línea de un bloque ya escapado."""
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", text)


def _line_kind(stripped: str) -> str:
    """Tipo de línea de un docstring: blank, heading, item, step o text."""
    return next((kind for kind, pattern in _LINE_KINDS if pattern.match(stripped)), "text")


def _category_of(metric_name: str) -> str | None:
    for category, keywords in CATEGORIES:
        if any(keyword in metric_name for keyword in keywords):
            return category
    return None


def _category_id(category: str) -> str:
    """ID HTML de una categoría (sin tildes ni espacios)."""
    plain = category.lower().translate(str.maketrans("áéíóúñ", "aeioun"))
    return "category-" + re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


class MetricsDocumentationGenerator:
    """Genera la documentación HTML de todas las métricas registradas."""

    def __init__(self):
        self.registry = get_registry()

    # --- Estructura ----------------------------------------------------------------------

    def _organize_metrics_by_category(self) -> dict[str, list[Any]]:
        """Métricas registradas agrupadas por categoría, en orden de lectura."""
        categories: dict[str, list[Any]] = {name: [] for name in CATEGORY_ORDER}
        for metric in self.registry.get_all_metrics_instances():
            category = _category_of(str(metric.name))
            if category is not None:
                categories[category].append(metric)
        return {name: metrics for name, metrics in categories.items() if metrics}

    def get_navigation(self) -> list[tuple[str, str, list[tuple[str, str]]]]:
        """Índice para la barra lateral: (categoría, id, [(id de métrica, nombre)])."""
        return [
            (
                category,
                _category_id(category),
                [
                    (f"metric-{metric.name}", self._get_metric_display_name(metric))
                    for metric in metrics
                ],
            )
            for category, metrics in self._organize_metrics_by_category().items()
        ]

    def generate_metrics_documentation(self, profile: str | None = None) -> str:
        """Documentación completa: introducción, niveles y una sección por categoría.

        Args:
            profile: Perfil de umbrales que se menciona; por defecto, el configurado.
        """
        by_category = self._organize_metrics_by_category()
        total = sum(len(metrics) for metrics in by_category.values())
        profile = _esc(profile or get_config().get("thresholds_profile", "normal"))
        sections = "".join(
            self._generate_category_section(category, metrics)
            for category, metrics in by_category.items()
        )
        return f"""<article class="doc" id="methodology" aria-labelledby="methodology-title">
<header class="section-head"><h1 id="methodology-title">Metodología</h1>
<p class="lede">PyPex calcula <strong>{total} métricas</strong> en {len(by_category)} categorías.
Los umbrales de esta página son los del perfil <code>{profile}</code> con el que se generó el reporte.</p>
</header>
<div class="prose">
<h2 id="levels">Cómo leer los niveles</h2>
<p>Cada valor se clasifica con tres umbrales de la métrica (<code>low</code>, <code>medium</code>
y <code>high</code>) en cuatro niveles: <em>Baja</em>, <em>Media</em>, <em>Alta</em> y
<em>Muy alta</em>. Los niveles <em>Alta</em> y <em>Muy alta</em> son alertas y restan en la
puntuación de calidad. Las funciones y los métodos se evalúan con todas las métricas; las clases,
solo con las de clase (LCOM4, acoplamiento avanzado y tamaño).</p>
</div>
{sections}
</article>"""

    def _generate_category_section(self, category: str, metrics: list[Any]) -> str:
        """Sección de una categoría con la documentación de sus métricas."""
        category_id = _category_id(category)
        body = "".join(self._generate_metric_documentation(metric) for metric in metrics)
        description = _esc(CATEGORY_DESCRIPTIONS.get(category, ""))
        return (
            f'<section class="doc-category" id="{category_id}" aria-labelledby="{category_id}-title">'
            f'<h2 id="{category_id}-title">{_esc(category)}</h2>'
            f'<p class="doc-intro">{description}</p>{body}</section>'
        )

    def _generate_metric_documentation(self, metric: Any) -> str:
        """Documentación de una métrica: descripción, fundamentos, umbrales y ejemplos."""
        name = _esc(metric.name)
        description = _esc(getattr(metric, "description", "Sin descripción disponible"))
        return (
            f'<section class="doc-metric" id="metric-{name}">'
            f"<h3>{_esc(self._get_metric_display_name(metric))} <code>{name}</code></h3>"
            f'<p class="doc-summary">{description}</p>'
            f"{self._extract_metric_documentation(metric)}"
            f"<h4>Umbrales</h4>{self._get_metric_thresholds(metric)}"
            f"{self._generate_metric_examples(metric)}</section>"
        )

    # --- Docstrings --------------------------------------------------------------------

    def _extract_metric_documentation(self, metric: Any) -> str:
        """Secciones «qué es», «cálculo» y «cuándo se aplica» del docstring de la métrica."""
        doc = getattr(metric.__class__, "__doc__", "")
        if not doc:
            return '<p class="muted">Documentación no disponible.</p>'

        sections = self._parse_docstring_sections(doc)
        parts = []
        for prefixes, label in _DOC_SECTIONS:
            key = self._find_section(sections, prefixes)
            if key is not None:
                heading = _esc(label if label is not None else key)
                parts.append(f"<h4>{heading}</h4>{self._format_doc_text(sections[key])}")
        return "".join(parts) or '<p class="muted">Documentación estructurada no disponible.</p>'

    @staticmethod
    def _find_section(sections: dict[str, str], prefixes: tuple[str, ...]) -> str | None:
        """Devuelve la primera clave de sección que empieza por alguno de los prefijos."""
        return next((key for key in sections if key.startswith(prefixes)), None)

    @staticmethod
    def _parse_docstring_sections(doc: str) -> dict[str, str]:
        """Secciones ``## Pregunta?`` del docstring.

        Otro encabezado ``##`` cierra la sección abierta; los subapartados ``###``
        forman parte de ella.
        """
        sections: dict[str, list[str]] = {}
        current: str | None = None
        for line in doc.split("\n"):
            stripped = line.strip()
            if stripped.startswith("##") and not stripped.startswith("###"):
                current = stripped.replace("##", "").strip() if stripped.endswith("?") else None
                if current is not None:
                    sections[current] = []
            elif current is not None:
                sections[current].append(line)
        joined = {key: "\n".join(lines).strip() for key, lines in sections.items()}
        return {key: text for key, text in joined.items() if text}

    def _format_doc_text(self, text: str) -> str:
        """Convierte el texto de un docstring (párrafos, listas, ``**``, `` ` ``) a HTML."""
        if not text:
            return ""
        text = _EMOJI_RE.sub("", text)
        text = _CAPS_LABEL_RE.sub(lambda match: f"**{match.group(1).capitalize()}**", text)
        # Escapar el texto crudo ANTES de convertir el markdown a etiquetas HTML
        formatted = html.escape(text, quote=True)

        blocks: list[str] = []
        paragraph: list[str] = []
        items: list[str] = []
        for line in [*formatted.split("\n"), ""]:
            stripped = line.strip()
            kind = _line_kind(stripped)
            if paragraph and kind != "text":
                blocks.append("<p>" + _inline(" ".join(paragraph)) + "</p>")
                paragraph = []
            if items and kind != "item":
                blocks.append("<ul>" + "".join(items) + "</ul>")
                items = []
            if kind == "heading":
                blocks.append(f'<p class="doc-subhead">{_inline(stripped.lstrip("#").strip())}</p>')
            elif kind == "step":
                blocks.append(f"<p>{_inline(stripped)}</p>")
            elif kind == "item":
                items.append("<li>" + _inline(stripped[1:].strip()) + "</li>")
            elif kind == "text":
                paragraph.append(stripped)
        return "".join(blocks)

    # --- Ejemplos y umbrales -------------------------------------------------------------

    _METRIC_EXAMPLES: dict[str, dict[str, dict[str, Any]]] = {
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
                "score": 7,
                "explanation": "Base 1 + múltiples decisiones (if + and + for + if + except + elif = 7)",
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
                "score": 2,
                "explanation": "Función pequeña: 2 SLOC (def + return; el docstring no cuenta)",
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
                "score": "V=8.0, D=1.0, E=8.0",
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
                "score": "V=95.2, D=10.8, E=1028.0",
                "explanation": "Más operadores/operandos y recursión = mayor volumen y dificultad",
            },
        },
    }

    def _generate_metric_examples(self, metric: Any) -> str:
        """Ejemplos verificados de la métrica, si los hay."""
        examples = self._METRIC_EXAMPLES.get(metric.name, {})
        if not examples:
            return ""
        figures = "".join(
            f'<figure class="example"><pre><code class="language-python">{_esc(data["code"])}</code></pre>'
            f'<figcaption><strong>Resultado:</strong> <span class="mono">{_esc(data["score"])}</span>. '
            f"{_esc(data['explanation'])}</figcaption></figure>"
            for data in examples.values()
        )
        return f"<h4>Ejemplos</h4>{figures}"

    def _get_metric_thresholds(self, metric: Any) -> str:
        """Tabla de rangos por nivel con los umbrales activos de la métrica.

        Usa ``ThresholdConfig`` para reflejar el perfil activo y los umbrales
        personalizados; si no están disponibles recurre a los umbrales por defecto de
        la métrica. Los rangos siguen la semántica de
        ``ThresholdConfig.interpret_value``: ``< low``, ``[low, medium)``,
        ``[medium, high)`` y ``≥ high``.
        """
        try:
            try:
                thresholds = get_threshold_config().get_thresholds(metric.name)
            except Exception:
                thresholds = metric.get_default_thresholds()
            low, medium, high = (
                _esc(_format_threshold(thresholds[key])) for key in ("low", "medium", "high")
            )
        except Exception:
            return '<p class="muted">Umbrales no disponibles.</p>'

        ranges = (
            f"&lt; {low}",
            f"{low} – &lt; {medium}",
            f"{medium} – &lt; {high}",
            f"≥ {high}",
        )
        rows = "".join(
            f'<tr><td><span class="pill lvl-{level}">{label}</span></td>'
            f'<td class="num"><span class="threshold-range">{value_range}</span></td></tr>'
            for (level, label), value_range in zip(_LEVEL_ROWS, ranges, strict=True)
        )
        return (
            '<div class="table-wrap table-narrow"><table class="data-table thresholds">'
            '<thead><tr><th scope="col">Nivel</th><th scope="col" class="num">Valor</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></div>"
        )

    def _get_metric_display_name(self, metric: Any) -> str:
        """Nombre legible de una métrica."""
        name = str(metric.name)
        return DISPLAY_NAMES.get(name, name.replace("_", " ").capitalize())
