"""Pruebas end-to-end del CLI usando el pipeline real de análisis."""

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import click
import pytest
import yaml
from click.testing import CliRunner

import pypex
from pypex.cli import main
from pypex.metrics import get_registry
from pypex.metrics.thresholds import get_threshold_config
from pypex.services.config_service import get_config


@pytest.fixture(autouse=True)
def reset_global_state():
    """Cada ejecución CLI empieza con configuración y perfil deterministas."""
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Paquete real con métricas de flujo, diseño, cohesión y acoplamiento."""
    root = tmp_path / "sample_project"
    (root / "pkg" / "subpkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text(
        '"""Paquete de ejemplo."""\nfrom .core import Processor\n', encoding="utf-8"
    )
    (root / "pkg" / "core.py").write_text(
        '''"""Operaciones principales."""
from .worker import normalize
from .subpkg.helpers import weighted_sum

class Processor:
    def __init__(self, values):
        self.values = values
        self.total = 0

    def run(self, limit=10):
        result = []
        for value in self.values:
            if value < 0:
                result.append(normalize(value))
            elif value == 0:
                continue
            else:
                result.append(value * 2)
        try:
            self.total = weighted_sum(result[:limit])
        except (TypeError, ValueError):
            self.total = 0
        return [item for item in result if item > 1]

    def reset(self):
        self.values.clear()
        self.total = 0

def choose(values):
    return max(values) if values else 0
''',
        encoding="utf-8",
    )
    (root / "pkg" / "worker.py").write_text(
        '''"""Funciones auxiliares."""
def normalize(value):
    if value < -10:
        return abs(value)
    return value

def classify(value):
    if value > 10:
        return "large"
    elif value > 0:
        return "small"
    else:
        return "empty"

def flatten(groups):
    return [item for group in groups for item in group]
''',
        encoding="utf-8",
    )
    (root / "pkg" / "subpkg" / "__init__.py").write_text('"""Subpaquete."""\n', encoding="utf-8")
    (root / "pkg" / "subpkg" / "helpers.py").write_text(
        '''"""Agregaciones."""
def weighted_sum(values):
    return sum(value * index for index, value in enumerate(values, start=1))

def safe_ratio(numerator, denominator):
    try:
        return numerator / denominator
    except ZeroDivisionError:
        return 0
''',
        encoding="utf-8",
    )
    (root / "ignored.py").write_text("def ignored():\n    return 99\n", encoding="utf-8")
    (root / "skipdir").mkdir()
    (root / "skipdir" / "hidden.py").write_text("SECRET = True\n", encoding="utf-8")
    return root


@pytest.fixture
def partial_project(project: Path) -> Path:
    """Paquete válido más un módulo con sintaxis rota."""
    (project / "pkg" / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    return project


@pytest.fixture
def html_special_project(tmp_path: Path) -> Path:
    root = tmp_path / "html_project"
    special_package = root / "pkg_<img>"
    special_package.mkdir(parents=True)
    (special_package / "danger.py").write_text(
        "def safe_name():\n    return '<tag>'\n", encoding="utf-8"
    )
    return root


def invoke(*args: str):
    return CliRunner().invoke(main, ["analyze", *args])


def test_console_verbosity_levels_use_real_analysis(project: Path) -> None:
    for level in ("quiet", "normal", "verbose", "debug"):
        result = invoke(str(project), "--verbosity", level)
        assert result.exit_code == 0, result.output
        assert "Calidad" in result.output or "calidad" in result.output
        assert "LOC" in result.output
        assert re.search(r"[\d.]+/100", click.unstyle(result.output))

    normal = invoke(str(project), "--verbosity", "normal")
    assert "Archivos analizados: 7" in click.unstyle(normal.output)
    assert "archivos Python" not in normal.output  # logs INFO no se intercalan
    assert "Puntos críticos" in normal.output
    assert "Velocidad:" in normal.output and "archivos/s" in normal.output


def test_console_output_creates_parent_directories(project: Path, tmp_path: Path) -> None:
    report = tmp_path / "missing" / "nested" / "report.txt"
    result = invoke(str(project), "--output", str(report), "--verbosity", "normal")
    assert result.exit_code == 0, result.output
    assert report.is_file()
    contents = report.read_text(encoding="utf-8")
    assert "LOC" in contents and "calidad" in contents
    assert "Velocidad:" in contents


def test_json_report_schema_and_calculated_metrics(project: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "new" / "folder" / "report.json"
    result = invoke(str(project), "--format", "json", "--output", str(report_path))
    assert result.exit_code == 0, result.output
    assert report_path.is_file()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["pypex_report"]["level"] == "detailed"
    for key in (
        "project",
        "quality_reports",
        "metrics_aggregation",
        "performance_analysis",
        "files",
        "hot_spots",
        "error_analysis",
        "recommendations",
    ):
        assert key in report
    assert len(report["files"]) == 7
    project_metrics = report["project"]["project_metrics"]["metrics"]
    assert project_metrics["lines_of_code"]["total_loc"] > 0
    assert project_metrics["halstead"]["module_count"] == 7
    assert "complexity" in report["metrics_aggregation"]
    core_file = next(value for path, value in report["files"].items() if path.endswith("core.py"))
    function_metrics = core_file["entities"][0]["metrics"]["metrics"]
    assert function_metrics["cyclomatic_complexity"] > 0
    assert function_metrics["cognitive_complexity"] > 0
    assert function_metrics["halstead"]["volume"] > 0


def test_html_report_is_self_contained_documented_and_escaped(
    html_special_project: Path, tmp_path: Path
) -> None:
    report_path = tmp_path / "html" / "report.html"
    result = invoke(str(html_special_project), "--format", "html", "--output", str(report_path))
    assert result.exit_code == 0, result.output
    html = report_path.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html
    assert "<style" in html and "<script" in html
    assert "<link" not in html and "<script src" not in html
    assert "Métricas del proyecto" in html
    assert 'id="methodology"' in html
    assert "design_complexity" in html and "Diseño" in html
    assert html.count('id="metric-') == 18
    assert "pkg_&lt;img&gt;" in html
    assert "pkg_<img>" not in html


def test_sarif_report_is_valid_and_points_to_sources(project: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "sarif" / "pypex.sarif"
    result = invoke(
        str(project),
        "--format",
        "sarif",
        "--output",
        str(report_path),
        "--thresholds-profile",
        "strict",
    )
    assert result.exit_code == 0, result.output
    log = json.loads(report_path.read_text(encoding="utf-8"))
    assert log["version"] == "2.1.0"
    run = log["runs"][0]
    rule_ids = {rule["id"] for rule in run["tool"]["driver"]["rules"]}
    assert len(rule_ids) >= len(get_registry().get_available_metrics())
    assert any(rule_id.endswith("inheritance_depth") for rule_id in rule_ids)
    assert run["results"]
    for sarif_result in run["results"]:
        assert sarif_result["ruleId"] in rule_ids
        location = sarif_result["locations"][0]["physicalLocation"]["artifactLocation"]
        assert location["uri"].endswith(".py")


def test_sarif_requires_output(project: Path) -> None:
    result = invoke(str(project), "--format", "sarif")
    assert result.exit_code != 0 and "requiere especificar --output" in result.output


def test_junit_report_is_valid_and_points_to_sources(project: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "junit" / "pypex-junit.xml"
    result = invoke(
        str(project),
        "--format",
        "junit",
        "--output",
        str(report_path),
        "--junit-min-level",
        "medium",
        "--thresholds-profile",
        "strict",
    )
    assert result.exit_code == 0, result.output
    text = report_path.read_text(encoding="utf-8")
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    root = ET.fromstring(text)
    assert root.tag == "testsuites" and root.get("name") == "PyPex"
    suites = root.findall("testsuite")
    assert len(suites) == len(list(project.rglob("*.py")))
    assert int(root.get("tests", "0")) == sum(int(s.get("tests", "0")) for s in suites) > 0
    assert int(root.get("failures", "0")) >= 1 and root.get("errors") == "0"
    for case in root.iter("testcase"):
        assert case.get("file", "").endswith(".py")
        assert int(case.get("line", "0")) >= 1
    failure = next(root.iter("failure"))
    assert failure.get("type") == "complexity"
    assert "nivel media o superior" in failure.get("message", "")


def test_junit_requires_output(project: Path) -> None:
    result = invoke(str(project), "--format", "junit")
    assert result.exit_code != 0 and "requiere especificar --output" in result.output


def test_markdown_report_to_stdout_in_real_process(project: Path) -> None:
    result = run_module("analyze", str(project), "-f", "markdown")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.lstrip().startswith("## ")
    assert "PyPex" in result.stdout and "| **Calidad** |" in result.stdout
    # Los mensajes de estado y los logs nunca se mezclan con el Markdown
    assert "Reporte generado" not in result.stdout + result.stderr
    assert "INFO" not in result.stdout


def test_markdown_report_to_file(project: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "md" / "summary.md"
    result = invoke(str(project), "-f", "markdown", "-o", str(report_path))
    assert result.exit_code == 0, result.output
    markdown = report_path.read_text(encoding="utf-8")
    assert markdown.lstrip().startswith("## ") and "| **Calidad** |" in markdown
    assert "| **Calidad** |" not in result.stdout
    assert "Reporte generado exitosamente" in result.output


def test_yaml_configuration_and_cli_precedence(project: Path, tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "thresholds": {"cyclomatic_complexity": {"low": 2, "medium": 4, "high": 8}},
                "ignore_patterns": ["ignored.py", "skipdir/**"],
                "metrics": ["cyclomatic_complexity", "cognitive_complexity", "lcom4"],
                "exclude_metrics": ["lcom4"],
                "thresholds_profile": "strict",
            }
        ),
        encoding="utf-8",
    )
    yaml_profile = invoke(str(project), "--config", str(config_path), "--verbosity", "quiet")
    assert yaml_profile.exit_code == 0, yaml_profile.output
    assert get_threshold_config()._active_profile == "strict"

    result = invoke(str(project), "--config", str(config_path), "--thresholds-profile", "normal")
    assert result.exit_code == 0, result.output
    assert get_threshold_config()._active_profile == "normal"
    assert get_threshold_config().get_thresholds("cyclomatic_complexity") == {
        "low": 2.0,
        "medium": 4.0,
        "high": 8.0,
    }
    assert get_config().get("ignore_patterns") == ["ignored.py", "skipdir/**"]
    assert "ignored.py" not in result.output

    json_path = tmp_path / "configured.json"
    configured_json = invoke(
        str(project),
        "--config",
        str(config_path),
        "--format",
        "json",
        "--output",
        str(json_path),
    )
    assert configured_json.exit_code == 0, configured_json.output
    files = json.loads(json_path.read_text(encoding="utf-8"))["files"]
    assert len(files) == 5
    core_file = next(value for path, value in files.items() if path.endswith("core.py"))
    entity_metrics = [entity["metrics"]["metrics"] for entity in core_file["entities"]]
    assert any("cyclomatic_complexity" in metrics for metrics in entity_metrics)
    assert any("cognitive_complexity" in metrics for metrics in entity_metrics)
    assert all(
        "lcom4" not in metrics
        for file_data in files.values()
        for entity in file_data["entities"]
        for metrics in [entity["metrics"]["metrics"]]
    )


@pytest.mark.parametrize(
    ("patterns", "expected_files"),
    [
        (("ignored.py",), 6),
        (("ignored.py", "skipdir/**"), 5),
    ],
)
def test_ignore_patterns_exclude_files_and_directories(
    project: Path, patterns: tuple[str, ...], expected_files: int
) -> None:
    arguments = [str(project)]
    for pattern in patterns:
        arguments.extend(("--ignore", pattern))
    arguments.extend(("--format", "json", "--output", str(project.parent / "filtered.json")))
    result = invoke(*arguments)
    assert result.exit_code == 0, result.output
    report = json.loads((project.parent / "filtered.json").read_text(encoding="utf-8"))
    assert len(report["files"]) == expected_files
    assert all("ignored.py" not in path for path in report["files"])
    if "skipdir/**" in patterns:
        assert all("hidden.py" not in path for path in report["files"])


def test_ignoring_all_python_files_is_an_error(project: Path) -> None:
    result = invoke(str(project), "--ignore", "**/*.py", "--ignore", "*.py")
    assert result.exit_code != 0
    assert "No se encontraron archivos Python" in result.output


@pytest.mark.parametrize(
    ("profile", "basic_present", "advanced_present"),
    [("strict", False, True), ("normal", True, True), ("permissive", True, False)],
)
def test_json_quality_reports_follow_profile(
    project: Path,
    tmp_path: Path,
    profile: str,
    basic_present: bool,
    advanced_present: bool,
) -> None:
    report_path = tmp_path / f"{profile}.json"
    result = invoke(
        str(project),
        "--format",
        "json",
        "--output",
        str(report_path),
        "--thresholds-profile",
        profile,
    )
    assert result.exit_code == 0, result.output
    quality = json.loads(report_path.read_text(encoding="utf-8"))["quality_reports"]
    assert (quality["basic_quality"] is not None) is basic_present
    assert (quality["advanced_quality"] is not None) is advanced_present


@pytest.mark.parametrize(
    ("profile", "score_note"),
    [
        ("strict", "Cada entidad pesa 1"),
        ("normal", "sin ninguna métrica"),
        ("permissive", "sin ninguna métrica"),
    ],
)
def test_html_score_follows_profile(
    project: Path,
    tmp_path: Path,
    profile: str,
    score_note: str,
) -> None:
    report_path = tmp_path / f"{profile}.html"
    result = invoke(
        str(project),
        "--format",
        "html",
        "--output",
        str(report_path),
        "--thresholds-profile",
        profile,
    )
    assert result.exit_code == 0, result.output
    html = report_path.read_text(encoding="utf-8")
    assert f'title="Perfil de umbrales">{profile}</span>' in html
    assert score_note in html


def test_console_profiles_and_strict_quiet_uses_advanced_score(project: Path) -> None:
    for profile in ("strict", "normal", "permissive"):
        result = invoke(str(project), "--thresholds-profile", profile, "--verbosity", "normal")
        assert result.exit_code == 0, result.output
        assert "calidad" in result.output
    strict_quiet = invoke(str(project), "--thresholds-profile", "strict", "--verbosity", "quiet")
    assert strict_quiet.exit_code == 0, strict_quiet.output
    assert "Calidad" in strict_quiet.output
    score = re.search(r"Calidad: ([\d.]+)/100", click.unstyle(strict_quiet.output))
    assert score is not None and float(score.group(1)) > 0


def test_thresholds_lists_all_metrics_and_real_threshold_values() -> None:
    result = CliRunner().invoke(main, ["thresholds"])
    assert result.exit_code == 0, result.output
    available = get_registry().get_available_metrics()
    assert len(available) == 18
    normalized_output = " ".join(click.unstyle(result.output).split())
    display_names = {
        "abc_metric": "Abc Metric",
        "advanced_coupling": "Advanced Coupling",
        "cognitive_complexity": "Cognitive Complexity",
        "comprehension_complexity": "Comprehension Complexity",
        "cyclomatic_complexity": "Cyclomatic Complexity",
        "design_complexity": "Design Complexity",
        "essential_complexity": "Essential Complexity",
        "exception_handling_complexity": "Exception Handling Complexity",
        "fan_in_out": "Fan In Out",
        "generator_complexity": "Generator Complexity",
        "halstead": "Halstead",
        "inheritance_depth": "Inheritance Depth",
        "lcom4": "Lcom4",
        "lines_of_code": "Lines Of Code",
        "logical_complexity": "Logical Complexity",
        "nested_comprehension_depth": "Nested Comprehension Depth",
        "nesting_depth": "Nesting Depth",
        "parameter_count": "Parameter Count",
    }
    for metric_name in available:
        for label_word in display_names[metric_name].split():
            assert label_word in normalized_output
        low_threshold = get_threshold_config().get_thresholds(metric_name)["low"]
        assert f"{low_threshold:.1f}" in normalized_output
    assert "Bajo" in result.output and "Medio" in result.output and "Alto" in result.output


def test_errors_non_python_missing_report_invalid_metric_and_partial_syntax(
    project: Path, partial_project: Path, tmp_path: Path
) -> None:
    non_python = tmp_path / "notes.txt"
    non_python.write_text("not Python", encoding="utf-8")
    result = invoke(str(non_python))
    assert result.exit_code != 0 and ".py" in result.output

    for output_format in ("json", "html", "sarif", "junit"):
        result = invoke(str(project), "--format", output_format)
        assert result.exit_code != 0 and "requiere especificar --output" in result.output

    result = invoke(str(project), "--metrics", "not_a_metric")
    assert result.exit_code != 0 and "Métricas no válidas" in result.output

    report_path = tmp_path / "partial.json"
    result = invoke(str(partial_project), "--format", "json", "--output", str(report_path))
    assert result.exit_code == 0, result.output
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert len(report["files"]) == 8
    assert report["error_analysis"]["total_errors"] >= 1


def test_real_python_module_subprocess_runs_cli(project: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "pypex", "analyze", str(project), "--verbosity", "quiet"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "Calidad" in completed.stdout
    assert "LOC" in completed.stdout


def test_version_matches_package_metadata() -> None:
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert f"{pypex.__version__}" in result.output


def test_ignore_pattern_applies_to_single_file_and_subdirectories(project: Path) -> None:
    single = next(project.rglob("ignored.py"))
    result = invoke(str(single), "--ignore", "ignored.py")
    assert result.exit_code != 0
    assert "No se encontraron archivos Python" in result.output

    output = project.parent / "basename.json"
    result = invoke(
        str(project), "--ignore", "ignored.py", "--format", "json", "--output", str(output)
    )
    assert result.exit_code == 0, result.output
    report = json.loads(output.read_text(encoding="utf-8"))
    assert all(not path.endswith("ignored.py") for path in report["files"])


def test_syntax_error_file_is_reported_as_failed(partial_project: Path, tmp_path: Path) -> None:
    output = tmp_path / "partial.json"
    result = invoke(str(partial_project), "--format", "json", "--output", str(output))
    assert result.exit_code == 0, result.output
    report = json.loads(output.read_text(encoding="utf-8"))
    statuses = {
        Path(path).name: data["file_info"]["was_successful"]
        for path, data in report["files"].items()
    }
    assert statuses["broken.py"] is False
    assert statuses["__init__.py"] is True


class TestConsoleColorDetection:
    """El reporte de consola del CLI autodetecta colores (TTY, NO_COLOR, FORCE_COLOR)."""

    # Solo secuencias de color (SGR)
    SGR = re.compile(r"\x1b\[[0-9;]*m")

    @staticmethod
    def _run(project: Path, env: dict[str, str]) -> str:
        result = CliRunner().invoke(
            main, ["analyze", str(project)], env=env, catch_exceptions=False
        )
        assert result.exit_code == 0, result.output
        return result.stdout

    def test_non_tty_output_has_no_ansi_codes(self, project):
        out = self._run(project, {"NO_COLOR": "", "FORCE_COLOR": ""})
        assert "Puntuación de calidad" in out
        assert not self.SGR.search(out)

    def test_force_color_enables_ansi_codes(self, project):
        assert self.SGR.search(self._run(project, {"NO_COLOR": "", "FORCE_COLOR": "1"}))

    def test_force_color_keeps_progress_bar_out_of_stdout(self, project):
        out = self._run(project, {"NO_COLOR": "", "FORCE_COLOR": "1"})
        # Cualquier secuencia CSI que no sea de color es control de cursor de la barra
        assert "\x1b[" not in self.SGR.sub("", out)

    def test_no_color_wins_over_force_color(self, project):
        assert not self.SGR.search(self._run(project, {"NO_COLOR": "1", "FORCE_COLOR": "1"}))

    def test_console_report_has_no_startup_info_logs(self, project):
        result = CliRunner().invoke(main, ["analyze", str(project)])
        assert "iniciado" not in result.output
        assert "Analizando ruta" not in result.output


def test_project_where_every_file_has_syntax_errors_is_not_perfect(tmp_path: Path) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "a.py").write_text("def f(:\n", encoding="utf-8")
    (broken / "b.py").write_text("class (\n", encoding="utf-8")
    report_path = tmp_path / "broken.json"

    result = invoke(str(broken), "--format", "json", "--output", str(report_path))

    assert result.exit_code == 0, result.output
    quality = json.loads(report_path.read_text(encoding="utf-8"))["quality_reports"]
    assert quality["basic_quality"]["overall_quality_score"] == 80.0
    assert quality["advanced_quality"]["overall_score"] == 80.0


def test_thresholds_command_honours_config_file_and_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ThresholdConfig cachea ConfigService; otros tests sustituyen ese singleton
    monkeypatch.setattr(get_threshold_config(), "_config_service", None)
    config_path = tmp_path / "pypex.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "thresholds_profile": "permissive",
                "thresholds": {"nesting_depth": {"low": 11, "medium": 22, "high": 33}},
            }
        ),
        encoding="utf-8",
    )

    from_file = CliRunner().invoke(main, ["thresholds", "--config", str(config_path)])
    overridden = CliRunner().invoke(
        main, ["thresholds", "--config", str(config_path), "--thresholds-profile", "strict"]
    )

    assert from_file.exit_code == 0, from_file.output
    assert overridden.exit_code == 0, overridden.output
    assert "permissive" in from_file.output
    assert "strict" in overridden.output
    assert "33.0" in " ".join(click.unstyle(from_file.output).split())


def test_invalid_inputs_fail_fast_with_clean_errors(project: Path, tmp_path: Path) -> None:
    result = invoke(str(project), "--max-file-size", "0")
    assert result.exit_code == 2

    result = invoke(str(project), "--ignore", "[z-a].py")
    assert result.exit_code == 1 and "Patrón de exclusión inválido" in result.output

    empty_list = tmp_path / "list.yaml"
    empty_list.write_text("[]\n", encoding="utf-8")
    result = invoke(str(project), "--config", str(empty_list))
    assert result.exit_code == 1 and "debe contener un diccionario" in result.output


# --- Puertas de calidad (CI/CD) y búsqueda automática de configuración ---------------


@pytest.fixture
def gated_repo(tmp_path: Path) -> Path:
    """Repositorio git con una función de complejidad muy alta y otra limpia.

    ``.git`` acota la búsqueda automática de configuración al propio repositorio.
    """
    repo = tmp_path / "gated_repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / "src" / "clean.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "src" / "complex.py").write_text(
        "def configure(a, b, c, d, e, f, g, h):\n    return a\n", encoding="utf-8"
    )
    return repo


def run_module(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Ejecuta ``python -m pypex`` como en un pipeline de CI."""
    return subprocess.run(
        [sys.executable, "-m", "pypex", *args],
        check=False,
        capture_output=True,
        text=True,
        cwd=cwd,
    )


def test_ci_gates_exit_codes_in_real_process(gated_repo: Path) -> None:
    src = str(gated_repo / "src")

    passing = run_module(
        "analyze", src, "--verbosity", "quiet", "--fail-on", "very_high", "-x", "parameter_count"
    )
    assert passing.returncode == 0, passing.stdout + passing.stderr

    failing = run_module(
        "analyze", src, "--verbosity", "quiet", "--fail-on", "very_high", "--min-score", "75"
    )
    assert failing.returncode == 1, failing.stdout + failing.stderr
    assert "Puertas de calidad no superadas" in failing.stderr
    assert "configure (parameter_count = 8) complex.py:1" in failing.stderr
    assert "--min-score 75: la puntuación de calidad (50.0) es inferior" in failing.stderr
    assert "Puertas de calidad" not in failing.stdout
    # El reporte se genera antes de evaluar las puertas
    assert "Calidad: 50.0/100" in failing.stdout


def test_strict_parse_exit_code_with_partial_syntax(partial_project: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "partial.json"
    args = (str(partial_project), "--format", "json", "--output", str(report_path))

    lenient = invoke(*args, "--no-config")
    assert lenient.exit_code == 0, lenient.output

    strict = invoke(*args, "--no-config", "--strict-parse")
    assert strict.exit_code == 1
    assert "--strict-parse: 1 archivo(s) no se pudieron analizar" in strict.stderr
    assert "broken.py" in strict.stderr
    assert json.loads(report_path.read_text(encoding="utf-8"))["files"]


def test_gates_from_config_file_and_cli_precedence(gated_repo: Path, tmp_path: Path) -> None:
    src = str(gated_repo / "src")
    config = tmp_path / "ci.yaml"
    config.write_text(
        yaml.safe_dump({"fail_on": "high", "min_score": 40, "strict_parse": True}),
        encoding="utf-8",
    )

    from_config = invoke(src, "--verbosity", "quiet", "-c", str(config))
    assert from_config.exit_code == 1
    assert "--fail-on high" in from_config.stderr
    assert "--min-score" not in from_config.stderr

    # Las opciones de la CLI sustituyen a las del archivo
    overridden = invoke(
        src, "--verbosity", "quiet", "-c", str(config), "-x", "parameter_count", "--min-score", "10"
    )
    assert overridden.exit_code == 0, overridden.output

    stricter = invoke(src, "--verbosity", "quiet", "-c", str(config), "--min-score", "60")
    assert stricter.exit_code == 1
    assert "--min-score 60" in stricter.stderr


def test_auto_discovers_dot_pypex_yaml_from_subdirectory(gated_repo: Path) -> None:
    (gated_repo / ".pypex.yaml").write_text(
        yaml.safe_dump({"fail_on": "high", "thresholds_profile": "permissive"}),
        encoding="utf-8",
    )

    # permissive (x1.5): 8 parámetros >= medium (7.5) -> Alta
    result = run_module("analyze", "src/complex.py", "--verbosity", "quiet", cwd=gated_repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "--fail-on high" in result.stderr
    assert "Cargando configuración" not in result.stdout + result.stderr

    disabled = run_module(
        "analyze", "src/complex.py", "--verbosity", "quiet", "--no-config", cwd=gated_repo
    )
    assert disabled.returncode == 0, disabled.stdout + disabled.stderr


def test_auto_discovers_pyproject_tool_pypex(gated_repo: Path, tmp_path: Path) -> None:
    (gated_repo / "pyproject.toml").write_text(
        """\
[project]
name = "gated"

[tool.pypex]
format = "json"
output_path = "pypex-report.json"
min_score = 90

[tool.pypex.thresholds]
parameter_count = { low = 10, medium = 20, high = 30 }
""",
        encoding="utf-8",
    )

    result = run_module("analyze", "src", cwd=gated_repo)

    # Con los umbrales personalizados ninguna entidad es problemática: score 100
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads((gated_repo / "pypex-report.json").read_text(encoding="utf-8"))
    assert len(report["files"]) == 2


def test_discovery_stops_at_git_root(gated_repo: Path, tmp_path: Path) -> None:
    (tmp_path / ".pypex.yaml").write_text("fail_on: medium\n", encoding="utf-8")

    result = invoke(str(gated_repo / "src" / "clean.py"), "--verbosity", "quiet")

    assert result.exit_code == 0, result.output


def test_thresholds_command_discovers_config(gated_repo: Path) -> None:
    (gated_repo / "pyproject.toml").write_text(
        '[tool.pypex]\nthresholds_profile = "strict"\n', encoding="utf-8"
    )

    discovered = run_module("thresholds", cwd=gated_repo / "src")
    assert discovered.returncode == 0, discovered.stdout + discovered.stderr
    assert re.search(r"Perfil activo:\W*strict", discovered.stdout)

    skipped = run_module("thresholds", "--no-config", cwd=gated_repo / "src")
    assert skipped.returncode == 0, skipped.stdout + skipped.stderr
    assert re.search(r"Perfil activo:\W*normal", skipped.stdout)


def test_example_config_documents_gate_options() -> None:
    example = Path(__file__).resolve().parents[2] / "pypex-config.example.yaml"
    text = example.read_text(encoding="utf-8")
    config = yaml.safe_load(text)

    assert config["strict_parse"] is False
    for key in ("fail_on", "min_score", "[tool.pypex]", ".pypex.yaml", "--no-config"):
        assert key in text


# --- Análisis en paralelo (--jobs) y nivel mínimo SARIF (--sarif-min-level) ----------


def _files_without_timings(report_path: Path) -> dict:
    """Sección ``files`` del reporte JSON sin los tiempos de análisis (no deterministas)."""
    files = json.loads(report_path.read_text(encoding="utf-8"))["files"]
    for entry in files.values():
        entry["file_info"].pop("analysis_time_ms", None)
    return files


def test_parallel_jobs_match_sequential_in_real_process(project: Path, tmp_path: Path) -> None:
    sequential = tmp_path / "sequential.json"
    parallel = tmp_path / "parallel.json"
    common = ("analyze", str(project), "--no-config", "-f", "json")

    first = run_module(*common, "-o", str(sequential))
    second = run_module(*common, "-o", str(parallel), "--jobs", "3")

    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr
    assert _files_without_timings(parallel) == _files_without_timings(sequential)
    seq_report = json.loads(sequential.read_text(encoding="utf-8"))
    par_report = json.loads(parallel.read_text(encoding="utf-8"))
    assert par_report["quality_reports"] == seq_report["quality_reports"]
    assert par_report["hot_spots"] == seq_report["hot_spots"]


def test_jobs_from_discovered_config_and_cli_override(gated_repo: Path, tmp_path: Path) -> None:
    (gated_repo / ".pypex.yaml").write_text("jobs: 2\nfail_on: very_high\n", encoding="utf-8")
    src = str(gated_repo / "src")

    from_config = run_module("analyze", src, "--verbosity", "quiet")
    assert from_config.returncode == 1, from_config.stdout + from_config.stderr
    assert "configure (parameter_count = 8) complex.py:1" in from_config.stderr

    overridden = run_module("analyze", src, "--verbosity", "quiet", "-j", "1")
    assert overridden.returncode == 1
    assert overridden.stderr.count("configure (parameter_count = 8)") == 1


def test_invalid_jobs_fail_fast(gated_repo: Path, tmp_path: Path) -> None:
    src = str(gated_repo / "src")

    for value in ("0", "-2", "many"):
        result = invoke(src, "--jobs", value)
        assert result.exit_code == 2, result.output
        assert "--jobs" in result.output

    for value in (0, True, "4"):
        cfg = tmp_path / "jobs.yaml"
        cfg.write_text(yaml.safe_dump({"jobs": value}), encoding="utf-8")
        result = invoke(src, "--config", str(cfg))
        assert result.exit_code == 1, result.output
        assert "'jobs' debe ser un entero positivo" in result.output


def test_sarif_min_level_in_real_process(gated_repo: Path, tmp_path: Path) -> None:
    src = gated_repo / "src"
    (src / "medium.py").write_text("def four(a, b, c, d):\n    return a\n", encoding="utf-8")
    (src / "high.py").write_text("def six(a, b, c, d, e, f):\n    return a\n", encoding="utf-8")

    def parameter_levels(*args: str) -> tuple[str, list[str]]:
        report_path = tmp_path / "pypex.sarif"
        result = run_module(
            "analyze", str(src), "-f", "sarif", "-o", str(report_path), *args, cwd=gated_repo
        )
        assert result.returncode == 0, result.stdout + result.stderr
        run = json.loads(report_path.read_text(encoding="utf-8"))["runs"][0]
        levels = sorted(
            r["level"] for r in run["results"] if r["ruleId"] == "pypex/parameter_count"
        )
        return run["properties"]["minLevel"], levels

    assert parameter_levels() == ("medium", ["error", "note", "warning"])
    assert parameter_levels("--sarif-min-level", "high") == ("high", ["error", "warning"])
    assert parameter_levels("--sarif-min-level", "very_high", "-j", "2") == (
        "very_high",
        ["error"],
    )

    (gated_repo / ".pypex.yaml").write_text("sarif_min_level: very_high\n", encoding="utf-8")
    assert parameter_levels() == ("very_high", ["error"])
    assert parameter_levels("--sarif-min-level", "medium")[0] == "medium"


def test_example_config_documents_jobs_and_sarif_min_level() -> None:
    example = Path(__file__).resolve().parents[2] / "pypex-config.example.yaml"
    text = example.read_text(encoding="utf-8")
    config = yaml.safe_load(text)

    assert config["jobs"] == 1
    for key in ("--jobs", "sarif_min_level", "--sarif-min-level"):
        assert key in text


def test_junit_min_level_in_real_process(gated_repo: Path, tmp_path: Path) -> None:
    src = gated_repo / "src"
    (src / "medium.py").write_text("def four(a, b, c, d):\n    return a\n", encoding="utf-8")
    (src / "high.py").write_text("def six(a, b, c, d, e, f):\n    return a\n", encoding="utf-8")
    (src / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    report_path = tmp_path / "pypex-junit.xml"

    def junit(*args: str) -> tuple[list[str], ET.Element]:
        result = run_module(
            "analyze",
            "src",
            "-f",
            "junit",
            "-o",
            str(report_path),
            "-m",
            "parameter_count",
            *args,
            cwd=gated_repo,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        root = ET.parse(report_path).getroot()
        failed = sorted(
            case.get("name", "")
            for case in root.iter("testcase")
            if case.find("failure") is not None
        )
        return failed, root

    failed, root = junit()
    assert failed == ["configure", "six"]
    assert root.get("errors") == "1" and next(root.iter("error")).get("type") == "parse_error"
    files = {case.get("file") for case in root.iter("testcase")}
    assert "src/complex.py" in files
    assert junit("--junit-min-level", "medium")[0] == ["configure", "four", "six"]
    assert junit("--junit-min-level", "VERY_HIGH", "-j", "2")[0] == ["configure"]

    # Archivo de configuración descubierto automáticamente y precedencia del CLI
    (gated_repo / ".pypex.yaml").write_text("junit_min_level: medium\n", encoding="utf-8")
    assert junit()[0] == ["configure", "four", "six"]
    assert junit("--junit-min-level", "very_high")[0] == ["configure"]

    # La puerta --fail-on sigue aplicándose: el reporte se escribe y sale con 1
    report_path.unlink()
    gated = run_module(
        "analyze",
        "src",
        "-f",
        "junit",
        "-o",
        str(report_path),
        "--fail-on",
        "very_high",
        cwd=gated_repo,
    )
    assert gated.returncode == 1 and report_path.exists()


def test_junit_format_and_level_from_config_file(gated_repo: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "from-config.xml"
    config_path = tmp_path / "ci.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "output_format": "junit",
                "output_path": str(report_path),
                "junit_min_level": "very_high",
                "metrics": ["parameter_count"],
            }
        ),
        encoding="utf-8",
    )

    result = invoke(str(gated_repo / "src"), "--config", str(config_path))

    assert result.exit_code == 0, result.output
    root = ET.parse(report_path).getroot()
    failed = [
        case.get("name") for case in root.iter("testcase") if case.find("failure") is not None
    ]
    assert failed == ["configure"]


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"junit_min_level": "low"}, "Nivel de junit_min_level inválido: 'low'"),
        ({"junit_min_level": 2}, "'junit_min_level' debe ser una cadena de texto"),
    ],
)
def test_invalid_junit_config_fails_cleanly(
    gated_repo: Path, tmp_path: Path, config: dict, message: str
) -> None:
    config_path = tmp_path / "bad.yaml"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")

    result = invoke(
        str(gated_repo / "src"),
        "-f",
        "junit",
        "-o",
        str(tmp_path / "r.xml"),
        "-c",
        str(config_path),
    )

    assert result.exit_code == 1
    assert message in result.output
    assert not (tmp_path / "r.xml").exists()


def test_invalid_junit_min_level_cli_is_usage_error(gated_repo: Path, tmp_path: Path) -> None:
    result = run_module(
        "analyze",
        str(gated_repo / "src"),
        "-f",
        "junit",
        "-o",
        str(tmp_path / "r.xml"),
        "--junit-min-level",
        "low",
    )

    assert result.returncode == 2
    assert "--junit-min-level" in result.stderr


def test_example_config_documents_junit_min_level() -> None:
    example = Path(__file__).resolve().parents[2] / "pypex-config.example.yaml"
    text = example.read_text(encoding="utf-8")

    for key in ("junit", "junit_min_level", "--junit-min-level"):
        assert key in text


# --- Caché incremental de análisis (--cache-dir / --no-cache / cache_dir) ------------


def _cache_entries(cache_dir: Path) -> list[Path]:
    return sorted((cache_dir / "entries").rglob("*.json"))


def _deterministic_report(report_path: Path) -> dict:
    """Secciones del reporte JSON que no dependen de tiempos ni fechas."""
    report = json.loads(report_path.read_text(encoding="utf-8"))
    return {
        "files": _files_without_timings(report_path),
        "quality_reports": report["quality_reports"],
        "hot_spots": report["hot_spots"],
    }


def test_warm_cache_matches_uncached_in_real_process(project: Path, tmp_path: Path) -> None:
    cache = tmp_path / "pypex-cache"
    common = ("analyze", str(project), "--no-config", "-f", "json")

    def report(name: str, *args: str) -> dict:
        out = tmp_path / f"{name}.json"
        result = run_module(*common, "-o", str(out), *args)
        assert result.returncode == 0, result.stdout + result.stderr
        return _deterministic_report(out)

    uncached = report("uncached")
    cold = report("cold", "--cache-dir", str(cache))
    entries = _cache_entries(cache)
    warm = report("warm", "--cache-dir", str(cache))
    warm_parallel = report("warm_parallel", "--cache-dir", str(cache), "-j", "2")

    assert entries, "la caché debe guardar entradas tras el primer análisis"
    assert cold == uncached
    assert warm == uncached
    assert warm_parallel == uncached
    # El análisis en caliente no añade entradas: todo se sirve desde la caché
    assert _cache_entries(cache) == entries


def test_cache_invalidates_changed_files_in_real_process(project: Path, tmp_path: Path) -> None:
    cache = tmp_path / "pypex-cache"
    common = ("analyze", str(project), "--no-config", "-f", "json")
    out = tmp_path / "report.json"

    first = run_module(*common, "-o", str(out), "--cache-dir", str(cache))
    assert first.returncode == 0, first.stdout + first.stderr

    worker = project / "pkg" / "worker.py"
    worker.write_text(
        worker.read_text(encoding="utf-8")
        + "\n\ndef branchy(a, b, c):\n    if a:\n        return b\n    elif b:\n"
        "        return c\n    return a or b or c\n",
        encoding="utf-8",
    )

    warm = run_module(*common, "-o", str(out), "--cache-dir", str(cache))
    assert warm.returncode == 0, warm.stdout + warm.stderr
    warm_report = _deterministic_report(out)

    uncached = run_module(*common, "-o", str(out), "--no-cache")
    assert uncached.returncode == 0, uncached.stdout + uncached.stderr
    assert warm_report == _deterministic_report(out)
    worker_entities = next(
        entry["entities"]
        for path, entry in warm_report["files"].items()
        if path.endswith("worker.py")
    )
    assert "branchy" in json.dumps(worker_entities)


def test_cache_dir_from_discovered_config_in_real_process(gated_repo: Path) -> None:
    (gated_repo / ".pypex.yaml").write_text("cache_dir: .pypex_cache\n", encoding="utf-8")
    src = gated_repo / "src"
    cache = gated_repo / ".pypex_cache"

    # Desde otro directorio de trabajo: la ruta es relativa al archivo de configuración
    disabled = run_module("analyze", str(src), "--verbosity", "quiet", "--no-cache", cwd=src)
    assert disabled.returncode == 0, disabled.stdout + disabled.stderr
    assert not cache.exists()

    cold = run_module("analyze", str(src), "--verbosity", "quiet", cwd=src)
    assert cold.returncode == 0, cold.stdout + cold.stderr
    assert _cache_entries(cache)
    assert not (src / ".pypex_cache").exists()

    warm = run_module("analyze", str(src), "--verbosity", "quiet", cwd=src)
    assert warm.returncode == 0, warm.stdout + warm.stderr
    assert warm.stdout == cold.stdout == disabled.stdout


def test_cli_cache_dir_overrides_config_in_real_process(gated_repo: Path, tmp_path: Path) -> None:
    (gated_repo / ".pypex.yaml").write_text("cache_dir: from-config\n", encoding="utf-8")
    cli_cache = tmp_path / "cli-cache"

    result = run_module(
        "analyze", str(gated_repo / "src"), "--verbosity", "quiet", "--cache-dir", str(cli_cache)
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert _cache_entries(cli_cache)
    assert not (gated_repo / "from-config").exists()


def test_invalid_cache_dir_fails_fast(gated_repo: Path, tmp_path: Path) -> None:
    src = str(gated_repo / "src")

    for value in (3, True, ["x"], ""):
        cfg = tmp_path / "cache.yaml"
        cfg.write_text(yaml.safe_dump({"cache_dir": value}), encoding="utf-8")
        result = run_module("analyze", src, "--config", str(cfg))
        assert result.returncode == 1, result.stdout + result.stderr
        assert "'cache_dir' debe ser una ruta de directorio" in result.stderr

    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("x", encoding="utf-8")
    result = run_module("analyze", src, "--cache-dir", str(not_a_dir))
    assert result.returncode == 2, result.stdout + result.stderr
    assert "--cache-dir" in result.stderr


def test_example_config_and_gitignore_document_cache_dir() -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / "pypex-config.example.yaml").read_text(encoding="utf-8")

    # Documentada pero comentada: sin caché por defecto
    assert "cache_dir" not in (yaml.safe_load(text) or {})
    for key in ("# cache_dir:", "--cache-dir", "--no-cache"):
        assert key in text
    assert ".pypex_cache/" in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
