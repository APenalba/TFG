"""Smoke tests de los scripts de ``examples/``.

Los ejemplos usan la API pública de PyPex como librería: si una refactorización la
rompe, estos tests fallan en CI en lugar de descubrirse al ejecutar el ejemplo a mano.
Cada script se ejecuta en un subproceso (como lo haría un usuario) y sus funciones se
prueban también importándolo como módulo.
"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from pypex.metrics.thresholds import get_threshold_config
from pypex.services.config_service import get_config

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "examples"
EXAMPLE_SCRIPTS = ("console_report.py", "json_report.py", "html_report.py")


@pytest.fixture(autouse=True)
def reset_global_state():
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


@pytest.fixture
def sample_project(tmp_path: Path) -> Path:
    """Paquete pequeño con funciones, una clase y un ``core/analyzer.py``."""
    root = tmp_path / "sample"
    (root / "core").mkdir(parents=True)
    (root / "__init__.py").write_text('"""Paquete de ejemplo."""\n', encoding="utf-8")
    (root / "core" / "__init__.py").write_text("", encoding="utf-8")
    (root / "core" / "analyzer.py").write_text(
        '''"""Analizador de ejemplo."""


def classify(value, limit=10):
    if value is None:
        return "none"
    if value < 0:
        return "negative"
    for step in range(limit):
        if value == step:
            return "small"
        if value > step * 10:
            continue
    return "large"


class Counter:
    def __init__(self):
        self.count = 0

    def add(self, amount):
        if amount > 0:
            self.count += amount
        return self.count
''',
        encoding="utf-8",
    )
    return root


def _run_example(
    script: str, *args: str | Path, cwd: Path, stdin: str = ""
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    return subprocess.run(
        [sys.executable, str(EXAMPLES_DIR / script), *map(str, args)],
        cwd=cwd,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=180,
        check=False,
    )


def _load_example(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"pypex_example_{name}", EXAMPLES_DIR / name)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("script", EXAMPLE_SCRIPTS)
def test_example_scripts_exist_and_compile(script):
    path = EXAMPLES_DIR / script
    compile(path.read_text(encoding="utf-8"), str(path), "exec")


@pytest.mark.parametrize("script", EXAMPLE_SCRIPTS)
def test_examples_only_use_public_reporter_api(script):
    """Los ejemplos no deben depender de atributos privados (``reporter._algo``)."""
    source = (EXAMPLES_DIR / script).read_text(encoding="utf-8")

    assert "._" not in source.replace("__file__", "").replace("__name__", "")


class TestConsoleReportExample:
    @pytest.mark.parametrize("verbosity", ["quiet", "normal", "verbose", "debug"])
    def test_script_with_each_verbosity(self, tmp_path, sample_project, verbosity):
        result = _run_example("console_report.py", sample_project, verbosity, cwd=tmp_path)

        assert result.returncode == 0, result.stderr
        assert f"Analizando proyecto: {sample_project}" in result.stdout
        assert "\x1b[" not in result.stdout  # sin terminal no se fuerzan colores

    def test_invalid_verbosity_fails_cleanly(self, tmp_path, sample_project):
        result = _run_example("console_report.py", sample_project, "loud", cwd=tmp_path)

        assert result.returncode == 2
        assert "Nivel de verbosidad 'loud' no válido" in result.stderr
        assert "Traceback" not in result.stderr

    def test_demo_without_arguments(self, tmp_path):
        result = _run_example("console_report.py", cwd=tmp_path)

        assert result.returncode == 0, result.stderr
        assert "Demo del ConsoleReporter" in result.stdout
        assert "Resumen rápido: pypex:" in result.stdout
        assert "\x1b[" not in result.stdout

    def test_functions_as_module(self, sample_project, capsys):
        module = _load_example("console_report.py")

        results = module.show_console_report(sample_project, "quiet", use_colors=False)
        module.demo_messages(use_colors=False)

        assert results.successful_files == 3
        assert "Este es un mensaje de éxito" in capsys.readouterr().out
        with pytest.raises(ValueError, match="no válido"):
            module.show_console_report(sample_project, "loud")


class TestJSONReportExample:
    def test_script_writes_all_reports(self, tmp_path, sample_project):
        output_dir = tmp_path / "out"

        result = _run_example("json_report.py", sample_project, output_dir, cwd=tmp_path)

        assert result.returncode == 0, result.stderr
        module = _load_example("json_report.py")
        for name in module.REPORT_FILES:
            data = json.loads((output_dir / name).read_text(encoding="utf-8"))
            assert data
        assert "Reporte personalizado generado:" in result.stdout
        assert "None" not in result.stdout
        assert "Archivo analizado:" in result.stdout
        assert list(tmp_path.glob("*.json")) == []  # nada fuera del directorio de salida

    def test_script_defaults_to_current_directory(self, tmp_path, sample_project):
        result = _run_example("json_report.py", sample_project, cwd=tmp_path)

        assert result.returncode == 0, result.stderr
        assert (tmp_path / "pypex_summary.json").is_file()

    def test_metrics_report_is_strict_json(self, tmp_path, sample_project):
        _run_example("json_report.py", sample_project, tmp_path, cwd=tmp_path)

        def reject(token: str) -> None:
            raise AssertionError(f"Constante no estándar: {token}")

        text = (tmp_path / "pypex_metrics.json").read_text(encoding="utf-8")
        json.loads(text, parse_constant=reject)

    def test_custom_report_without_output_path_uses_default(
        self, tmp_path, sample_project, monkeypatch
    ):
        module = _load_example("json_report.py")
        results = module.create_analyzer().analyze_project(sample_project)
        monkeypatch.chdir(tmp_path)

        path = module.generate_custom_json_report(results, {"detail_level": "summary"})

        assert path == Path("custom_report.json")
        assert (tmp_path / "custom_report.json").is_file()

    def test_single_file_summary(self, sample_project):
        module = _load_example("json_report.py")

        summary = module.analyze_single_file_to_json(sample_project / "core" / "analyzer.py")

        assert summary is not None
        assert "hot_spots" in summary

    def test_single_excluded_file_returns_none(self, tmp_path, capsys):
        excluded = tmp_path / "huge.py"  # supera el tamaño máximo por defecto (1 MB)
        excluded.write_text("x = 1\n" * 200_000, encoding="utf-8")
        module = _load_example("json_report.py")

        assert module.analyze_single_file_to_json(excluded) is None
        assert "No se analizó" in capsys.readouterr().out

    def test_empty_project(self, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()

        result = _run_example("json_report.py", empty, tmp_path / "out", cwd=tmp_path)

        assert "IndexError" not in result.stderr
        assert "Traceback" not in result.stderr


class TestHTMLReportExample:
    def test_script_writes_html_report(self, tmp_path, sample_project):
        output = tmp_path / "reports" / "index.html"

        result = _run_example("html_report.py", sample_project, output, cwd=tmp_path)

        assert result.returncode == 0, result.stderr
        html = output.read_text(encoding="utf-8")
        assert html.lstrip().lower().startswith("<!doctype html>")
        assert "classify" in html
        assert "Reporte HTML generado:" in result.stdout

    def test_script_default_output_in_current_directory(self, tmp_path, sample_project):
        result = _run_example("html_report.py", sample_project, cwd=tmp_path)

        assert result.returncode == 0, result.stderr
        assert (tmp_path / "pypex_report.html").is_file()

    def test_functions_as_module(self, tmp_path, sample_project):
        module = _load_example("html_report.py")
        results = module.analyze_project(sample_project)

        html = module.build_html_in_memory(results)
        path = module.generate_html_report(results, tmp_path / "r.html")

        assert path == (tmp_path / "r.html").resolve()
        assert path.read_text(encoding="utf-8").startswith(html[:100])
