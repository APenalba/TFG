"""Documentación de las métricas de PyPex para la vista «Metodología» del reporte."""

import html
import inspect
import re
from typing import Any

from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters._labels import metric_display_name
from pypex.services.config_service import get_config

from .html_formatter import HTMLFormatter

# Prefijos de encabezado de docstring (``## ...?``) que se renderizan en la documentación
_WHAT_IS_PREFIXES = ("¿Qué es", "¿Qué son")
_HOW_PREFIXES = ("¿Cómo se ",)
_WHEN_PREFIXES = ("¿Cuándo se aplica",)

# Marcadores emoji de los docstrings (el texto que les sigue ya dice si la métrica aplica)
_EMOJI_RE = re.compile("[\u2600-\u27bf\U0001f300-\U0001faff\ufe0f]\\s*")
# Negrita ``**texto**`` dentro de una línea (``**kwargs`` o el operador ``**`` no lo son)
_BOLD_RE = re.compile(r"\*\*(\S(?:[^*]*\S)?)\*\*")
# Código en línea `` `texto` ``: su contenido es literal (sin negrita ni otro formato)
_CODE_RE = re.compile(r"`([^`]+)`")
# Código en línea RST entre comillas dobles (p. ej. ``@property``); va antes que el simple
_RST_CODE_RE = re.compile(r"``(.+?)``")
# Pasos numerados (``1. Calcular...``): elementos de una lista ordenada ``<ol>``
_STEP_RE = re.compile(r"^(\d+)\.\s+")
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
    # Antes que Complejidad: design_complexity contiene "complexity"
    ("Diseño", ("design", "inheritance")),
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
    ("Tamaño", ("lines_of_code", "parameter_count", "abc_metric")),
)
# Categoría de las métricas cuyo nombre no encaja en ninguna otra (p. ej. personalizadas)
FALLBACK_CATEGORY = "Otras"
CATEGORY_ORDER = (
    "Complejidad",
    "Cohesión",
    "Acoplamiento",
    "Diseño",
    "Tamaño",
    FALLBACK_CATEGORY,
)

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
    "Diseño": (
        "Analizan la estructura de decisiones que determina el número mínimo de pruebas "
        "y la profundidad de las jerarquías de herencia."
    ),
    "Tamaño": (
        "Miden la magnitud del código en líneas, parámetros y vector ABC (asignaciones, "
        "llamadas y condiciones). Son indicadores básicos pero fundamentales de su escala."
    ),
    FALLBACK_CATEGORY: (
        "Métricas registradas que no pertenecen a ninguna de las categorías anteriores, "
        "como las métricas personalizadas."
    ),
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
    """Negrita y código en línea de un bloque ya escapado.

    Los fragmentos de código se separan antes de buscar la negrita: un ``**`` dentro
    de `` `f(**kwargs)` `` es parte del código, no el inicio de una negrita. El código
    RST entre comillas dobles (p. ej. ``@property``) se separa antes que el de
    comillas simples, para no generar etiquetas ``<code>`` anidadas o vacías.
    """
    spans: list[str] = []

    def protect(match: re.Match[str]) -> str:
        spans.append(match.group(1))
        return f"\x00{len(spans) - 1}\x00"

    # El texto ya está escapado, así que no contiene NUL: los marcadores no chocan
    text = _CODE_RE.sub(protect, _RST_CODE_RE.sub(protect, text))
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)
    return re.sub("\x00(\\d+)\x00", lambda m: f"<code>{spans[int(m.group(1))]}</code>", text)


def metric_anchor(metric_name: Any) -> str:
    """ID HTML de la documentación de una métrica (seguro para cualquier nombre)."""
    return f"metric-{HTMLFormatter.safe_id(str(metric_name))}"


def _line_kind(stripped: str) -> str:
    """Tipo de línea de un docstring: blank, heading, item, step o text."""
    return next((kind for kind, pattern in _LINE_KINDS if pattern.match(stripped)), "text")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


class _DocBlocks:
    """Convierte las líneas (ya escapadas) de un docstring en bloques HTML.

    Párrafos, listas ``-``/``*``, encabezados ``#`` y pasos numerados ``1.``; una
    viñeta más sangrada que el paso anterior se anida dentro de ese paso.
    """

    def __init__(self) -> None:
        self.blocks: list[str] = []
        self.paragraph: list[str] = []
        self.items: list[str] = []
        self.steps: list[tuple[str, list[str]]] = []
        self.start = 1
        self.step_indent = 0

    def add(self, line: str) -> None:
        stripped = line.strip()
        kind = _line_kind(stripped)
        if kind == "item" and self.steps and _indent(line) > self.step_indent:
            self.steps[-1][1].append(_inline(stripped[1:].strip()))
            return
        self._close_open_blocks(kind)
        if kind == "heading":
            self.blocks.append(
                f'<p class="doc-subhead">{_inline(stripped.lstrip("#").strip())}</p>'
            )
        elif kind == "step":
            self._add_step(line, stripped)
        elif kind == "item":
            self.items.append(_inline(stripped[1:].strip()))
        elif kind == "text":
            self.paragraph.append(stripped)

    def _add_step(self, line: str, stripped: str) -> None:
        match = _STEP_RE.match(stripped)
        assert match is not None  # _line_kind ya lo ha comprobado
        if not self.steps:
            self.start = int(match.group(1))
            self.step_indent = _indent(line)
        self.steps.append((_inline(stripped[match.end() :]), []))

    def _close_open_blocks(self, kind: str) -> None:
        """Cierra el párrafo, la lista o los pasos abiertos que ``kind`` no continúa."""
        if self.paragraph and kind != "text":
            self.blocks.append("<p>" + _inline(" ".join(self.paragraph)) + "</p>")
            self.paragraph = []
        if self.items and kind != "item":
            self.blocks.append(
                "<ul>" + "".join(f"<li>{item}</li>" for item in self.items) + "</ul>"
            )
            self.items = []
        if self.steps and kind != "step":
            self.blocks.append(self._steps_html())
            self.steps = []

    def _steps_html(self) -> str:
        start = f' start="{self.start}"' if self.start != 1 else ""
        items = "".join(
            f"<li>{text}"
            + ("<ul>" + "".join(f"<li>{item}</li>" for item in nested) + "</ul>" if nested else "")
            + "</li>"
            for text, nested in self.steps
        )
        return f'<ol class="doc-steps"{start}>{items}</ol>'

    def html(self) -> str:
        """Bloques HTML, cerrando lo que siga abierto."""
        self._close_open_blocks("blank")
        return "".join(self.blocks)


def _category_of(metric_name: str) -> str:
    """Categoría de una métrica; ``FALLBACK_CATEGORY`` si ninguna encaja."""
    for category, keywords in CATEGORIES:
        if any(keyword in metric_name for keyword in keywords):
            return category
    return FALLBACK_CATEGORY


def _category_id(category: str) -> str:
    """ID HTML de una categoría (sin tildes ni espacios)."""
    plain = category.lower().translate(str.maketrans("áéíóúñ", "aeioun"))
    return "category-" + re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


# Cada ejemplo se verifica contra el cálculo real en los tests. Claves opcionales:
# ``entity`` ("class" para métricas de clase) y ``component``/``components`` para
# leer el resultado de una métrica compuesta.
METRIC_EXAMPLES: dict[str, dict[str, dict[str, Any]]] = {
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
    "logical_complexity": {
        "simple": {
            "code": """def is_positive(x):
    return x > 0""",
            "score": 1,
            "explanation": "Sin operadores lógicos: solo la base 1",
        },
        "complex": {
            "code": """def can_access(user, resource):
    if user.is_admin or (user.active and resource.public):
        return True
    return False""",
            "score": 3,
            "explanation": "Base 1 + un or + un and = 3",
        },
    },
    "essential_complexity": {
        "simple": {
            "code": """def add(a, b):
    return a + b""",
            "score": 1,
            "explanation": "Flujo completamente estructurado: sin saltos excepcionales",
        },
        "complex": {
            "code": """def first_negative(values):
    for value in values:
        if value < 0:
            break
        if value == 0:
            continue
    return value""",
            "score": 3,
            "explanation": "Base 1 + break + continue (saltos que rompen el bucle) = 3",
        },
    },
    "nesting_depth": {
        "simple": {
            "code": """def add(a, b):
    return a + b""",
            "score": 0,
            "explanation": "Sin estructuras de control anidadas",
        },
        "complex": {
            "code": """def process(rows):
    for row in rows:
        if row:
            for cell in row:
                if cell:
                    print(cell)""",
            "score": 4,
            "explanation": "for > if > for > if: cuatro niveles de anidamiento",
        },
    },
    "generator_complexity": {
        "simple": {
            "code": """def evens(numbers):
    for n in numbers:
        if n % 2 == 0:
            yield n""",
            "score": 1,
            "explanation": "Un único yield",
        },
        "complex": {
            "code": """def read_chunks(source):
    for chunk in source:
        if chunk:
            yield chunk
    yield from source.tail()
    return None""",
            "score": 2,
            "explanation": "Un yield + un yield from = 2",
        },
    },
    "exception_handling_complexity": {
        "simple": {
            "code": """def parse(text):
    try:
        return int(text)
    except ValueError:
        return 0""",
            "score": 2,
            "explanation": "Un bloque try + un manejador except = 2",
        },
        "complex": {
            "code": """def load(path):
    try:
        return open(path).read()
    except FileNotFoundError:
        return ""
    except PermissionError:
        raise
    finally:
        print("done")""",
            "score": 3,
            "explanation": "Un try + dos except = 3 (finally no suma)",
        },
    },
    "comprehension_complexity": {
        "simple": {
            "code": """def squares(numbers):
    return [n * n for n in numbers]""",
            "score": 0,
            "explanation": "Un único for sin condiciones no añade complejidad",
        },
        "complex": {
            "code": """def pairs(rows):
    return [(x, y) for row in rows for x in row if x for y in row if y > x]""",
            "score": 4,
            "explanation": "Dos for adicionales + dos if de filtro = 4",
        },
    },
    "nested_comprehension_depth": {
        "simple": {
            "code": """def squares(numbers):
    return [n * n for n in numbers]""",
            "score": 1,
            "explanation": "Una comprensión sin anidar: profundidad 1",
        },
        "complex": {
            "code": """def flatten(matrix):
    return [[cell * 2 for cell in row] for row in matrix]""",
            "score": 2,
            "explanation": "Una comprensión dentro de otra: profundidad 2",
        },
    },
    "abc_metric": {
        "simple": {
            "components": (
                ("assignments", "A"),
                ("branches", "B"),
                ("conditions", "C"),
                ("magnitude", "|ABC|"),
            ),
            "code": """def area(width, height):
    result = width * height
    return round(result, 2)""",
            "score": "A=1, B=1, C=0, |ABC|=1.41",
            "explanation": "Una asignación y una llamada: √(1 + 1 + 0) = 1.41",
        },
        "complex": {
            "components": (
                ("assignments", "A"),
                ("branches", "B"),
                ("conditions", "C"),
                ("magnitude", "|ABC|"),
            ),
            "code": """def total_price(items):
    total = 0
    for item in items:
        if item.price > 10:
            total += item.price
    return round(total, 2)""",
            "score": "A=2, B=1, C=3, |ABC|=3.74",
            "explanation": "= y += (A=2), round (B=1), for + if + > (C=3): √(4 + 1 + 9) = 3.74",
        },
    },
    "parameter_count": {
        "simple": {
            "code": """def create_user(name, email, *, admin=False, **extra):
    return dict(name=name, email=email, admin=admin, extra=extra)""",
            "score": 4,
            "explanation": "name, email, admin y **extra: 4 parámetros",
        },
        "complex": {
            "code": """def connect(host, port, user, password, timeout, retries, ssl):
    pass""",
            "score": 7,
            "explanation": "Siete parámetros: candidato a agruparlos en un objeto",
        },
    },
    "fan_in_out": {
        "simple": {
            "code": """def total(values):
    return sum(values)""",
            "score": 1,
            "explanation": "Una única llamada saliente (sum)",
        },
        "complex": {
            "code": """def report(data):
    cleaned = clean(data)
    stats = summarize(cleaned)
    save(stats)
    return format_output(stats)""",
            "score": 4,
            "explanation": "Cuatro funciones distintas llamadas: fan-out 4",
        },
    },
    "design_complexity": {
        "simple": {
            "code": """def greet(name):
    return "Hola " + name""",
            "score": 1,
            "explanation": "Sin decisiones que gobiernen llamadas: solo la base 1",
        },
        "complex": {
            "code": """def notify(user, message):
    if user.email:
        send_email(user.email, message)
    if user.phone:
        send_sms(user.phone, message)
    log(message)""",
            "score": 3,
            "explanation": "Base 1 + dos if que deciden qué se llama = 3",
        },
    },
    "inheritance_depth": {
        "flat": {
            "entity": "class",
            "component": "dit",
            "code": """class Point:
    def __init__(self, x, y):
        self.x = x
        self.y = y""",
            "score": 0,
            "explanation": "Sin bases (solo hereda de object): jerarquía plana, DIT 0",
        },
        "inherited": {
            "entity": "class",
            "component": "dit",
            "code": """class ConfigError(ValueError):
    pass""",
            "score": 3,
            "explanation": "ValueError → Exception → BaseException: tres niveles hasta object",
        },
    },
    "lcom4": {
        "cohesive": {
            "entity": "class",
            "component": "lcom4",
            "code": """class Counter:
    def __init__(self):
        self.value = 0

    def increment(self):
        self.value += 1

    def reset(self):
        self.value = 0""",
            "score": 1,
            "explanation": "Todos los métodos comparten el atributo value: un solo componente",
        },
        "split": {
            "entity": "class",
            "component": "lcom4",
            "code": """class Report:
    def load(self):
        self.rows = read_rows()

    def count(self):
        return len(self.rows)

    def set_title(self, title):
        self.title = title

    def show_title(self):
        print(self.title)""",
            "score": 2,
            "explanation": "Dos grupos de métodos sin atributos en común: la clase podría dividirse",
        },
    },
    "advanced_coupling": {
        "simple": {
            "entity": "class",
            "components": (("cbo", "CBO"), ("rfc", "RFC")),
            "code": """class Point:
    def __init__(self, x, y):
        self.x = x
        self.y = y""",
            "score": "CBO=0, RFC=1",
            "explanation": "No usa otras clases; responde solo con su propio método",
        },
        "complex": {
            "entity": "class",
            "components": (("cbo", "CBO"), ("rfc", "RFC")),
            "code": """class OrderService(BaseService):
    def place(self, data):
        order = Order(data)
        repo = OrderRepository()
        repo.save(order)
        Mailer().send(order.email)""",
            "score": "CBO=2, RFC=5",
            "explanation": "Depende de otras clases del proyecto (la base no cuenta en CBO) "
            "y su respuesta incluye los métodos que llama",
        },
    },
}


class MetricsDocumentationGenerator:
    """Genera la documentación HTML de todas las métricas registradas."""

    def __init__(self):
        self.registry = get_registry()

    # --- Estructura ----------------------------------------------------------------------

    def _organize_metrics_by_category(self) -> dict[str, list[Any]]:
        """Métricas registradas agrupadas por categoría, en orden de lectura."""
        categories: dict[str, list[Any]] = {name: [] for name in CATEGORY_ORDER}
        for metric in self.registry.get_all_metrics_instances():
            categories[_category_of(str(metric.name))].append(metric)
        return {name: metrics for name, metrics in categories.items() if metrics}

    def get_navigation(self) -> list[tuple[str, str, list[tuple[str, str]]]]:
        """Índice para la barra lateral: (categoría, id, [(id de métrica, nombre)])."""
        return [
            (
                category,
                _category_id(category),
                [
                    (metric_anchor(metric.name), self._get_metric_display_name(metric))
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
            f'<section class="doc-metric" id="{metric_anchor(metric.name)}">'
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

        # Sin la sangría común, una viñeta anidada en un paso conserva su sangría relativa
        sections = self._parse_docstring_sections(inspect.cleandoc(doc))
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

        blocks = _DocBlocks()
        for line in formatted.split("\n"):
            blocks.add(line)
        return blocks.html()

    # --- Ejemplos y umbrales -------------------------------------------------------------

    # Ejemplos verificados por métrica (definidos a nivel de módulo)
    _METRIC_EXAMPLES = METRIC_EXAMPLES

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
        """Nombre legible de una métrica (el mismo en consola, JSON y HTML)."""
        return metric_display_name(metric.name)
