"""Behavioral tests for the text console reporter."""

import io
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.reporters import console_reporter
from pypex.reporters.console_reporter import Colors, ConsoleReporter, Icons
from pypex.services.config_service import get_config

WIDTH = 60


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    get_config().reset_for_testing()
    yield
    get_config().reset_for_testing()


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 1, 2, 3, 4, 5)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(console_reporter, "datetime", _FixedDatetime)


class _StubThresholds:
    active_profile = "strict"

    def get_thresholds(self, metric_name, profile=None):
        return {"low": 5, "medium": 10, "high": 20}


@pytest.fixture
def stub_thresholds(monkeypatch):
    monkeypatch.setattr("pypex.metrics.thresholds.get_threshold_config", lambda: _StubThresholds())


def _entity(name, entity_type="function", cc=None, line=1, children=(), **extra):
    metrics = {} if cc is None else {"cyclomatic_complexity": cc}
    metrics.update(extra)
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(name, entity_type, metrics),
        children=list(children),
        source_info={"line_start": line},
    )


def _file(
    path,
    *,
    line_count=40,
    file_size=100,
    module_metrics=None,
    entities=(),
    errors=(),
    analysis_time_ms=0.0,
):
    p = Path(path)
    mm = MetricsResult(p.stem, "module", module_metrics) if module_metrics is not None else None
    return FileAnalysisResult(
        file_path=p,
        module_name=".".join(p.with_suffix("").parts),
        file_size=file_size,
        line_count=line_count,
        module_metrics=mm,
        entities=list(entities),
        errors=list(errors),
        analysis_time_ms=analysis_time_ms,
    )


def _project(*files, project_metrics=None, analysis_time_ms=1500.0, global_errors=(), loc=None):
    ok = sum(1 for f in files if f.was_successful)
    return ProjectAnalysisResult(
        project_name="demo",
        root_path=Path("pkg"),
        analysis_timestamp="2026-01-01T00:00:00",
        project_metrics=MetricsResult("demo", "project", project_metrics)
        if project_metrics
        else None,
        files={str(f.file_path): f for f in files},
        total_files=len(files),
        successful_files=ok,
        failed_files=len(files) - ok,
        total_lines_of_code=loc if loc is not None else sum(f.line_count for f in files),
        analysis_time_ms=analysis_time_ms,
        global_errors=list(global_errors),
    )


def _good():
    return _file(
        "pkg/good.py",
        file_size=120,
        module_metrics={"cyclomatic_complexity": 4, "cognitive_complexity": 2},
        entities=[
            _entity("helper", cc=3, line=5),
            _entity(
                "Svc", "class", cc=2, line=10, children=[_entity("run", "method", cc=4, line=12)]
            ),
        ],
        analysis_time_ms=12.5,
    )


def _bad():
    return _file(
        "pkg/bad.py",
        line_count=700,
        file_size=9000,
        module_metrics={
            "cyclomatic_complexity": 80,
            "lines_of_code": 700,
            "fan_in_out": 25,
            "lcom4": 7,
        },
        entities=[
            _entity("tangled", cc=25, line=3, cognitive_complexity=30),
            _entity("knot", cc=12, line=50),
        ],
    )


def _broken():
    return _file(
        "pkg/broken.py",
        line_count=1,
        file_size=10,
        errors=[
            AnalysisError("Syntax error", ErrorSeverity.CRITICAL, "parser", "pkg/broken.py", 1)
        ],
    )


def _render(project, verbosity="normal", *, colors=False, reporter=None, **kwargs):
    buf = io.StringIO()
    rep = reporter or ConsoleReporter(output_stream=buf, use_colors=colors, width=WIDTH)
    if reporter is not None:
        rep.output = buf
    rep.generate_report(project, verbosity=verbosity, **kwargs)
    return buf.getvalue()


def _section(output: str, title: str) -> list[str]:
    lines = output.splitlines()
    start = next(i for i, line in enumerate(lines) if title in line)
    end = next((j for j in range(start + 1, len(lines)) if not lines[j].strip()), len(lines))
    return lines[start:end]


class TestColorsAndStreams:
    def test_colorize_disabled_returns_plain_text(self):
        assert (
            ConsoleReporter(output_stream=io.StringIO(), use_colors=False).colorize("x", Colors.RED)
            == "x"
        )

    def test_colorize_enabled_wraps_with_ansi(self):
        assert (
            ConsoleReporter(output_stream=io.StringIO(), use_colors=True).colorize("x", Colors.RED)
            == f"{Colors.RED}x{Colors.RESET}"
        )

    def test_auto_colors_disabled_for_non_tty(self):
        assert ConsoleReporter(output_stream=io.StringIO()).use_colors is False

    @pytest.mark.parametrize(
        ("term", "wt_session", "vscode", "expected"),
        [
            ("xterm-256color", None, None, True),
            ("dumb", "1", None, True),
            ("dumb", None, "1", True),
            ("dumb", None, None, False),
        ],
    )
    def test_auto_colors_tty(self, monkeypatch, term, wt_session, vscode, expected):
        class Tty(io.StringIO):
            def isatty(self):
                return True

        for key, value in (
            ("TERM", term),
            ("WT_SESSION", wt_session),
            ("VSCODE_INJECTION", vscode),
        ):
            if value is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, value)
        assert ConsoleReporter(output_stream=Tty()).use_colors is expected

    def test_default_stream_is_stdout(self):
        assert ConsoleReporter(use_colors=False).output is sys.stdout

    def test_colored_report_contains_ansi(self):
        out = _render(_project(_good()), colors=True)
        assert Colors.RESET in out
        assert (
            f"{Colors.BOLD}{Colors.BRIGHT_GREEN}{Icons.QUALITY} Puntuación de calidad: 100.0/100 (Excelente)"
            in out
        )


class TestScoringHelpers:
    @pytest.mark.parametrize(
        ("score", "level"),
        [
            (80, "Excelente"),
            (79.9, "Bueno"),
            (60, "Bueno"),
            (40, "Aceptable"),
            (20, "Deficiente"),
            (19.9, "Crítico"),
        ],
    )
    def test_quality_level(self, score, level):
        assert ConsoleReporter(output_stream=io.StringIO())._get_quality_level(score) == level

    @pytest.mark.parametrize(
        ("score", "color"),
        [
            (80, Colors.BRIGHT_GREEN),
            (60, Colors.GREEN),
            (40, Colors.YELLOW),
            (20, Colors.RED),
            (0, Colors.BRIGHT_RED),
        ],
    )
    def test_quality_color(self, score, color):
        assert ConsoleReporter(output_stream=io.StringIO())._get_quality_color(score) == color

    @pytest.mark.parametrize(
        ("complexity", "color"),
        [
            (4, Colors.GREEN),
            (5, Colors.YELLOW),
            (9, Colors.YELLOW),
            (10, Colors.RED),
            (19, Colors.RED),
            (20, Colors.BRIGHT_RED),
        ],
    )
    def test_complexity_color(self, stub_thresholds, complexity, color):
        assert (
            ConsoleReporter(output_stream=io.StringIO())._get_complexity_color(complexity) == color
        )

    def test_complexity_color_uses_metric_and_active_thresholds(self, monkeypatch):
        class CustomThresholds:
            _active_profile = "strict"

            def get_thresholds(self, metric_name, profile=None):
                return (
                    {"low": 1, "medium": 2, "high": 3}
                    if metric_name == "fan_in_out"
                    else {"low": 10, "medium": 20, "high": 30}
                )

        monkeypatch.setattr(
            "pypex.metrics.thresholds.get_threshold_config", lambda: CustomThresholds()
        )
        reporter = ConsoleReporter(output_stream=io.StringIO())
        assert reporter._get_complexity_color(1, "fan_in_out") == Colors.YELLOW
        assert reporter._get_complexity_color(2, "fan_in_out") == Colors.RED
        assert reporter._get_complexity_color(25, "cyclomatic_complexity") == Colors.RED

    @pytest.mark.parametrize(
        ("value", "status"),
        [
            (4, "good"),
            (5, "warning"),
            (9, "warning"),
            (10, "high"),
            (19, "high"),
            (20, "critical"),
        ],
    )
    def test_metric_status(self, stub_thresholds, value, status):
        assert (
            ConsoleReporter(output_stream=io.StringIO())._get_metric_status(
                "cyclomatic_complexity", value
            )
            == status
        )

    def test_complexity_color_and_metric_status_fallback_on_error(self, monkeypatch):
        def broken():
            raise RuntimeError("no thresholds")

        monkeypatch.setattr("pypex.metrics.thresholds.get_threshold_config", broken)
        reporter = ConsoleReporter(output_stream=io.StringIO())
        assert reporter._get_complexity_color(4) == Colors.GREEN
        assert reporter._get_complexity_color(5) == Colors.YELLOW
        assert reporter._get_complexity_color(10) == Colors.RED
        assert reporter._get_complexity_color(20) == Colors.BRIGHT_RED
        assert reporter._get_metric_status("cyclomatic_complexity", 4) == "good"
        assert reporter._get_metric_status("cyclomatic_complexity", 5) == "warning"
        assert reporter._get_metric_status("cyclomatic_complexity", 10) == "high"
        assert reporter._get_metric_status("cyclomatic_complexity", 20) == "critical"
        assert reporter._get_metric_status("other_metric", 1) == "unknown"


class TestQuietMode:
    def test_quiet_single_line(self):
        project = _project(_good(), _file("pkg/b.py", line_count=10))
        out = _render(project, "quiet")
        assert [line for line in out.splitlines() if line.strip()] == [
            f"{Icons.SUCCESS} demo: 2/2 archivos, 50 LOC, Calidad: 100.0/100"
        ]

    def test_quiet_warning_icon_on_low_success(self):
        out = _render(_project(_good(), _broken()), "quiet")
        assert out.startswith(Icons.WARNING) and "1/2 archivos" in out

    def test_quiet_uses_detailed_score_in_strict_profile(self):
        project = _project(_good())
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        reporter.processor.config = {"thresholds_profile": "strict"}
        assert "Calidad: 100.0/100" in _render(project, "quiet", reporter=reporter)
        assert reporter.quick_summary(project).endswith("Calidad: 100.0/100")


class TestNormalMode:
    @pytest.fixture
    def project(self):
        return _project(_good(), _bad(), _broken())

    def test_section_order(self, project, fixed_now):
        out = _render(project)
        expected = [
            "Reporte de análisis PyPex - demo",
            "Resumen:",
            "Puntuación de calidad:",
            "Vista general del proyecto:",
            "Puntos críticos",
            "Resumen de archivos:",
            "Principales recomendaciones:",
            "Rendimiento:",
            "Generado por PyPex",
        ]
        indices = [out.index(item) for item in expected]
        assert indices == sorted(indices)
        for absent in (
            "Estadísticas del proyecto:",
            "Análisis de errores",
            "Análisis detallado de archivos:",
            "Configuración:",
        ):
            assert absent not in out

    def test_header_and_footer(self, project, fixed_now):
        lines = _render(project).splitlines()
        assert lines[0] == lines[2] == "═" * WIDTH
        assert len(lines[1]) == WIDTH
        assert "Reporte de análisis PyPex - demo" in lines[1]
        assert "Generado por PyPex © 2026 | 2026-01-02 03:04:05" in "\n".join(lines)

    def test_summary_stats(self, project):
        out = _render(project)
        assert _section(out, "📊 Resumen:")[1:] == [
            "   Archivos analizados: 3 | Correctos: 2 | Fallidos: 1 | Tasa de éxito: 66.7%",
            "   Total LOC: 741 | Tiempo de análisis: 1.50s",
        ]
        assert "Total LOC: 1,234" in _render(_project(_good(), loc=1234))

    def test_project_overview(self, project):
        section = _section(_render(project), "Vista general del proyecto:")
        assert any(
            "📏 Tamaño de archivos: 2 pequeños, 0 medianos, 1 grandes" in line for line in section
        )
        assert any("🔄 Complejidad total: CC 44, Cognitiva 30" in line for line in section)
        assert any("📊 Volumen de código: 741 líneas" in line for line in section)

    def test_hot_spots_ranked_with_location(self, project):
        # Una línea por entidad: tangled() destaca en CogC y CC y aparece una sola vez
        section = _section(_render(project), "Puntos críticos (Top 4):")
        assert section[1:5] == [
            "   1. tangled() - CogC: 30, CC: 25 📍 bad.py:3",
            "   2. knot() - CC: 12 📍 bad.py:50",
            "   3. Svc.run() - CC: 4 📍 good.py:12",
            "   4. helper() - CC: 3 📍 good.py:5",
        ]

    def test_hot_spots_normalized_by_high_threshold(self):
        # Con umbrales por defecto: CC high=50, CogC high=50, LOC high=150.
        # CC=35 (35/50=0.70) debe superar a LOC=60 (60/150=0.40) pese a tener menor valor bruto.
        project = _project(
            _file(
                "pkg/mixed.py",
                entities=[
                    _entity("moderate_loc", cc=2, line=1, lines_of_code=60),
                    _entity("complex_logic", cc=35, line=20, lines_of_code=15),
                ],
            )
        )
        section = _section(_render(project), "Puntos críticos")
        assert "1. complex_logic() - CC: 35" in section[1]
        assert "2. moderate_loc() - SLOC: 60" in section[2]

    def test_hot_spots_methods_prefixed_and_missing_line(self):
        project = _project(
            _file(
                "pkg/a.py",
                entities=[
                    _entity("Svc", "class", children=[_entity("run", "method", cc=4, line=0)])
                ],
            )
        )
        spot = next(line for line in _render(project).splitlines() if "Svc.run() - CC: 4" in line)
        assert "Svc.run() - CC: 4 📍 a.py" in spot and "a.py:" not in spot

    def test_no_hot_spots_without_entities(self):
        assert "Puntos críticos" not in _render(_project(_file("pkg/a.py")))

    def test_files_summary_categories(self, project):
        out = _render(project)
        section = _section(out, "Resumen de archivos:")
        for item in (
            "⚠️ Archivos con problemas (1):",
            "• bad.py - Complejidad ciclomática alta en 1 entidad, "
            "Complejidad cognitiva alta en 1 entidad",
            "✅ Archivos sin problemas (1):",
            "• good.py (40 LOC, 2 entidades, CC media: 3.0, CC máx.: 4)",
            "❌ Archivos fallidos (1):",
            "• broken.py (1 error)",
        ):
            assert any(item in line for line in section)

    def test_files_summary_truncation(self):
        files = [_file(f"pkg/good{i}.py") for i in range(5)]
        files += [_file(f"pkg/complex{i}.py", entities=[_entity("f", cc=30)]) for i in range(4)]
        out = _render(_project(*files))
        assert "... y 2 más sin problemas" in out
        assert "... y 1 más con problemas" in out

    def test_show_files_false_hides_summary(self, project):
        assert "Resumen de archivos:" not in _render(project, show_files=False)

    def test_top_recommendations_come_from_scoring_report_only(self, project, monkeypatch):
        # Igual que JSON y HTML: solo el reporte que da la puntuación (el básico), sin
        # mezclar las del avanzado, que repetían métricas con recuentos distintos
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        monkeypatch.setattr(
            reporter.processor,
            "generate_quality_report",
            lambda r: {
                "overall_quality_score": 50.0,
                "recommendations": ["r1", "r2", "r2", "r3", "r4"],
            },
        )
        monkeypatch.setattr(
            reporter.processor,
            "generate_detailed_quality_report",
            lambda r: {"overall_score": 50.0, "recommendations": ["r3", "r5"]},
        )
        out = _render(project, reporter=reporter)
        assert _section(out, "Principales recomendaciones:") == [
            "💡 Principales recomendaciones:",
            "   1. r1",
            "   2. r2",
            "   3. r3",
            "   ... y 1 más (use --verbosity verbose para ver el detalle)",
        ]
        assert "r5" not in out
        assert "Puntuación de calidad: 50.0/100 (Aceptable)" in out

    def test_no_recommendations_message(self, project, monkeypatch):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        monkeypatch.setattr(
            reporter.processor,
            "generate_quality_report",
            lambda r: {"overall_quality_score": 90.0, "recommendations": []},
        )
        monkeypatch.setattr(
            reporter.processor,
            "generate_detailed_quality_report",
            lambda r: {"overall_score": 90.0, "recommendations": []},
        )
        assert "¡Excelente! No hay recomendaciones." in _render(project, reporter=reporter)

    def test_quality_falls_back_to_detailed_report(self, project, monkeypatch):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        monkeypatch.setattr(reporter.processor, "generate_quality_report", lambda r: None)
        monkeypatch.setattr(
            reporter.processor,
            "generate_detailed_quality_report",
            lambda r: {"overall_score": 30.0},
        )
        assert "Puntuación de calidad: 30.0/100 (Deficiente)" in _render(project, reporter=reporter)

    def test_no_quality_section_without_reports(self, project, monkeypatch):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        monkeypatch.setattr(reporter.processor, "generate_quality_report", lambda r: None)
        monkeypatch.setattr(reporter.processor, "generate_detailed_quality_report", lambda r: None)
        assert "Puntuación de calidad" not in _render(project, reporter=reporter)

    def test_performance_basic(self, project):
        section = _section(_render(project), "Rendimiento:")
        assert any("Tiempo de análisis: 1.50s" in line for line in section)
        assert "Memoria" not in "\n".join(section)

    def test_performance_speed(self, project):
        assert "Velocidad: 2.0 archivos/s" in _render(project)

    @pytest.mark.parametrize(
        ("basic", "advanced", "expected"),
        [
            (
                {"overall_quality_score": 75, "problematic_entities": {"cc": 2}},
                {"overall_score": 60},
                "Puntuación crítica: 60.0/100",
            ),
            (
                None,
                {"overall_score": 60, "metrics_analysis": {"cc": {"high_complexity_entities": 2}}},
                "Cc: 2 en nivel alto, 0 en nivel medio",
            ),
            (
                {"overall_quality_score": 75, "problematic_entities": {"cc": 2}},
                None,
                "Cc: 2 entidades problemáticas",
            ),
        ],
    )
    def test_quality_breakdown_profiles(self, project, monkeypatch, basic, advanced, expected):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
        monkeypatch.setattr(reporter.processor, "generate_quality_report", lambda r: basic)
        monkeypatch.setattr(
            reporter.processor, "generate_detailed_quality_report", lambda r: advanced
        )
        reporter._print_quality_assessment(project, detailed=True)
        assert expected in reporter.output.getvalue()

    @pytest.mark.parametrize(
        "fan_in_out",
        [25, {"fan_out": 25}, {"max_fan_out": 25}, {"avg_coupling": 25}, {"avg_calls": 25}],
    )
    def test_fan_in_out_number_and_dict(self, fan_in_out):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
        result = _file("pkg/coupled.py", module_metrics={"fan_in_out": fan_in_out})
        # El acoplamiento del módulo se muestra, pero solo las entidades generan problemas
        assert reporter._analyze_file_issues(result) == []
        assert "Fan-in / Fan-out: 25" in reporter._get_file_metrics_summary(result)

    def test_empty_project_report_sections(self):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
        empty = _project()
        reporter._print_project_overview(empty)
        reporter._print_project_statistics(empty)

    def test_unknown_verbosity_falls_back_to_normal(self, project):
        a, b = _render(project), _render(project, verbosity="loquesea")
        headings = [
            "Reporte de análisis PyPex",
            "Resumen:",
            "Puntuación de calidad:",
            "Vista general del proyecto:",
            "Puntos críticos",
            "Resumen de archivos:",
            "Principales recomendaciones:",
            "Rendimiento:",
        ]
        assert [x for x in headings if x in a] == [x for x in headings if x in b]


class TestVerboseMode:
    @pytest.fixture
    def project(self):
        warning = AnalysisError("notice", ErrorSeverity.WARNING, "analyzer", "pkg/a.py", 2)
        warning_without_path = AnalysisError(
            "another notice", ErrorSeverity.WARNING, "analyzer", "", 0
        )
        metrics = {
            "cyclomatic_complexity": {"total": 120.0, "avg": 5.0},
            "lines_of_code": {"sum": 741},
            "fan_in_out": {"x": 1},
            "lcom4": 2.0,
        }
        return _project(
            _good(),
            _bad(),
            _broken(),
            project_metrics=metrics,
            global_errors=[warning, warning_without_path],
        )

    def test_section_order_verbose(self, project):
        out = _render(project, verbosity="verbose")
        headings = [
            "Estadísticas del proyecto:",
            "Resumen de métricas:",
            "Puntos críticos",
            "Análisis de errores",
            "Análisis detallado de archivos:",
            "Recomendaciones:",
            "Rendimiento:",
        ]
        assert [out.index(h) for h in headings] == sorted(out.index(h) for h in headings)
        assert "Vista general del proyecto:" not in out and "Configuración:" not in out

    def test_project_statistics(self, project, stub_thresholds):
        section = _section(_render(project, verbosity="verbose"), "Estadísticas del proyecto:")
        for text in (
            "Pequeños (<100 LOC): 2",
            "Medianos (100-500 LOC): 0",
            "Grandes (>500 LOC): 1",
            "Baja: 2",
            "Media: 1",
            "Alta: 1",
            "Complejidad ciclomática: 44",
            "Líneas de código: 741",
        ):
            assert any(text in line for line in section)

    def test_metrics_overview_value_shapes(self, project):
        assert _section(_render(project, verbosity="verbose"), "Resumen de métricas:") == [
            "📈 Resumen de métricas:",
            "   🔄 Complejidad ciclomática: 120.0",
            "   📏 Líneas de código: 741.0",
            "   🔗 Fan-in / Fan-out: Compuesto",
            "   🎯 Cohesión (LCOM4): 2.0",
        ]

    def test_metrics_overview_real_dict_metrics_and_high_critical_colors(self, stub_thresholds):
        metrics = {
            "cyclomatic_complexity": 15.0,  # [medium=10, high=20) -> high -> RED
            "cognitive_complexity": 25.0,  # >= high=20 -> critical -> BRIGHT_RED
            "lines_of_code": {"total_loc": 500.0, "total_sloc": 320.0},
            "parameter_count": {"avg_parameters": 3.5},
            "fan_in_out": {"avg_coupling": 7.5, "max_fan_out": 18.0},
        }
        out = _render(_project(_good(), project_metrics=metrics), verbosity="verbose", colors=True)
        assert f"{Colors.RED}15.0{Colors.RESET}" in out
        assert f"{Colors.BRIGHT_RED}25.0{Colors.RESET}" in out
        assert "320.0" in out
        assert "3.5" in out
        assert "7.5" in out

    def test_no_metrics_overview_without_project_metrics(self):
        assert "Resumen de métricas:" not in _render(_project(_good()), verbosity="verbose")

    def test_error_analysis_counts_by_severity(self, project):
        out = _render(project, verbosity="verbose")
        section = _section(out, "Análisis de errores")
        assert "⚠️ Análisis de errores (3 en total):" in section
        assert "Críticos: 1" in "\n".join(section)
        assert "Advertencias: 2" in "\n".join(section)
        assert not any(line.strip().startswith("•") for line in section)

    def test_error_analysis_includes_critical(self):
        section = _section(_render(_project(_broken()), verbosity="verbose"), "Análisis de errores")
        assert "Críticos: 1" in "\n".join(section)

    def test_detailed_file_analysis(self, project):
        out = _render(project, verbosity="verbose", show_entities=True)
        for text in (
            "✅ good.py",
            "Ruta: pkg/good.py",
            "Tamaño: 120 bytes | Líneas: 40",
            "Métricas: CC: 4, CogC: 2",
            "⚠️ bad.py",
            "Tamaño: 9,000 bytes | Líneas: 700",
            "Problemas: Complejidad ciclomática alta en 1 entidad, "
            "Complejidad cognitiva alta en 1 entidad",
            "Métricas: CC: 80",
            "❌ broken.py",
            "Errores:",
            "❌ Syntax error",
        ):
            assert text in out
        detailed = _section(out, "Análisis detallado de archivos:")
        assert "Tiempo de análisis:" not in "\n".join(detailed)

    def test_entities_listed_only_with_flag(self):
        file = _file(
            "pkg/a.py",
            entities=[
                _entity("fn", cc=1),
                _entity("Svc", "class", cc=2),
                _entity("other", cc=3),
                _entity("none"),
            ],
        )
        project = _project(file)
        out = _render(project, verbosity="verbose", show_entities=True)
        assert "Entidades (4):" in out and "🏗️ Svc (CC: 2)" in out
        assert "none (CC:" not in out and "... y 1 más" in out
        assert "Entidades (" not in _render(project, verbosity="verbose", show_entities=False)

    def test_full_recommendations_top5(self, project, monkeypatch):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        monkeypatch.setattr(
            reporter.processor,
            "generate_quality_report",
            lambda r: {
                "overall_quality_score": 70.0,
                "recommendations": [f"r{i}" for i in range(1, 8)],
            },
        )
        monkeypatch.setattr(
            reporter.processor,
            "generate_detailed_quality_report",
            lambda r: {"overall_score": 70.0, "recommendations": [f"r{i}" for i in range(1, 8)]},
        )
        out = _render(project, verbosity="verbose", reporter=reporter)
        for i in range(1, 6):
            assert f"   {i}. r{i}" in out
        assert "   ... y 2 más" in out
        monkeypatch.setattr(
            reporter.processor,
            "generate_quality_report",
            lambda r: {"overall_quality_score": 90.0, "recommendations": []},
        )
        monkeypatch.setattr(
            reporter.processor,
            "generate_detailed_quality_report",
            lambda r: {"overall_score": 90.0, "recommendations": []},
        )
        assert "¡Excelente! No hay recomendaciones." in _render(
            project, verbosity="verbose", reporter=reporter
        )


class TestDebugMode:
    @pytest.fixture
    def project(self):
        metrics = {
            "cyclomatic_complexity": {"total": 120.0, "avg": 5.0},
            "lines_of_code": {"sum": 741},
            "fan_in_out": {"x": 1},
            "lcom4": 2.0,
        }
        return _project(_good(), _bad(), _broken(), project_metrics=metrics)

    def test_project_metrics_detailed_with_flag(self, project):
        out = _render(project, verbosity="debug", show_metrics=True)
        section = _section(out, "Métricas del proyecto (detalle):")
        assert "   cyclomatic_complexity:" in section
        assert "     • total: 120.00" in section
        assert "   lcom4: 2.00" in section
        assert "Métricas del proyecto (detalle):" not in _render(
            project, verbosity="debug", show_metrics=False
        )

    def test_project_metrics_detailed_handles_non_numeric_values(self):
        metrics = {
            "custom_label": "ok",
            "items": ["a", "b"],
            "missing": None,
            "flag": True,
            "compound": {"note": "text", "enabled": False, "ratio": 1.5, "empty": None},
        }
        out = _render(
            _project(_good(), project_metrics=metrics), verbosity="debug", show_metrics=True
        )
        section = _section(out, "Métricas del proyecto (detalle):")
        assert "   custom_label: ok" in section
        assert "   items: ['a', 'b']" in section
        assert "   missing: None" in section
        assert "   flag: True" in section
        assert "     • note: text" in section
        assert "     • enabled: False" in section
        assert "     • ratio: 1.50" in section
        assert "     • empty: None" in section

    def test_error_analysis_detailed(self):
        errors = [
            AnalysisError(f"warn{i}", ErrorSeverity.WARNING, "analyzer", f"pkg/x{i}.py", i)
            for i in range(5)
        ]
        errors.append(AnalysisError("no path", ErrorSeverity.WARNING, "analyzer", "", 0))
        section = _section(
            _render(_project(_good(), global_errors=errors), verbosity="debug"),
            "Análisis de errores",
        )
        assert any("• no path" in line for line in section)
        for i in range(2):
            assert any(f"• warn{i} en x{i}.py" in line for line in section)
        assert any("... y 3 más" in line for line in section)

    def test_file_analysis_time_shown(self):
        assert "Tiempo de análisis: 12.5ms" in _render(_project(_good()), verbosity="debug")

    def test_performance_detailed(self):
        section = _section(
            _render(_project(_good(), _bad(), _broken()), verbosity="debug"), "Rendimiento:"
        )
        assert not any("Memoria" in line for line in section)
        assert any("Tiempo medio por archivo: 500.0ms" in line for line in section)
        assert any("Procesamiento:" in line for line in section)
        assert any("Archivo más grande: 700 líneas" in line for line in section)
        assert any("Tamaño medio de archivo:" in line for line in section)
        empty = _section(_render(_project(), verbosity="debug"), "Rendimiento:")
        assert any("Tiempo medio por archivo: 0.0ms" in line for line in empty)

    def test_configuration_info(self, fixed_now, stub_thresholds):
        out = _render(_project(_good()), verbosity="debug")
        assert "Raíz del proyecto: pkg" in out
        assert "Fecha del análisis: 2026-01-01T00:00:00" in out
        assert "Perfil de umbrales: strict" in out
        assert out.index("Configuración:") < out.index("Generado por PyPex")


class TestGenerateReportFlags:
    def test_flags_accept_position_or_name(self, fixed_now):
        project = _project(_good(), project_metrics={"lcom4": 2.0})

        def render(*args, **kwargs):
            reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
            reporter.generate_report(project, "debug", *args, **kwargs)
            return reporter.output.getvalue()

        by_position = render(True, True, True)
        assert by_position == render(show_files=True, show_entities=True, show_metrics=True)
        assert "Entidades (2):" in by_position and "(detalle):" in by_position
        assert "Análisis detallado de archivos:" not in render(False)

    def test_unknown_flag_is_rejected(self):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
        with pytest.raises(TypeError):
            reporter.generate_report(_project(), show_everything=True)


class TestErrorsAndUtilities:
    def test_generate_report_prints_error_and_reraises(self, monkeypatch):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        monkeypatch.setattr(
            reporter.processor,
            "generate_quality_report",
            lambda r: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        with pytest.raises(RuntimeError):
            reporter.generate_report(_project(_good()), verbosity="quiet")
        assert (
            f"{Icons.ERROR} No se pudo generar el reporte de consola: boom"
            in reporter.output.getvalue()
        )

    @pytest.mark.parametrize(
        ("module_metrics", "entities_cc", "expected"),
        [
            # Las métricas del módulo no generan problemas: solo las entidades
            ({"lines_of_code": 501}, [], []),
            ({"cyclomatic_complexity": 51}, [], []),
            ({"fan_in_out": 21}, [], []),
            ({"lcom4": 6}, [], []),
            # Frontera ``>=`` con el umbral medium de CC (20 en el perfil normal)
            (None, [19], []),
            (None, [20], ["Complejidad ciclomática alta en 1 entidad"]),
            (None, [20, 49], ["Complejidad ciclomática alta en 2 entidades"]),
            (None, [0], []),
        ],
    )
    def test_analyze_file_issues(self, module_metrics, entities_cc, expected):
        entities = [_entity(f"f{i}", cc=cc) for i, cc in enumerate(entities_cc)]
        result = _file("pkg/a.py", module_metrics=module_metrics, entities=entities)
        assert (
            ConsoleReporter(output_stream=io.StringIO(), use_colors=False)._analyze_file_issues(
                result
            )
            == expected
        )

    def test_file_complexity_summary(self):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
        assert reporter._get_file_complexity_summary(_good()).endswith(
            ", CC media: 3.0, CC máx.: 4"
        )
        assert reporter._get_file_complexity_summary(_file("pkg/empty.py")) == ""
        no_cc = _file("pkg/no_cc.py", entities=[_entity("f")])
        assert reporter._get_file_complexity_summary(no_cc) == ""

    def test_file_metrics_summary_empty(self):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
        assert reporter._get_file_metrics_summary(_file("pkg/a.py")) == ""
        assert (
            reporter._get_file_metrics_summary(
                _file("pkg/a.py", module_metrics={"lines_of_code": 3})
            )
            == ""
        )

    def test_message_helpers(self):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
        for method, icon in (
            (reporter.print_success, Icons.SUCCESS),
            (reporter.print_warning, Icons.WARNING),
            (reporter.print_error, Icons.ERROR),
            (reporter.print_info, Icons.INFO),
        ):
            reporter.output = io.StringIO()
            method("m")
            assert reporter.output.getvalue() == f"{icon} m\n"

    def test_separator_and_section_header(self):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=WIDTH)
        reporter.print_section_header("T", "★")
        assert reporter.output.getvalue().splitlines() == ["★ T", "─" * WIDTH]
        reporter.output = io.StringIO()
        reporter.print_separator("=")
        assert reporter.output.getvalue() == "=" * WIDTH + "\n"

    def test_quick_summary(self):
        project = _project(_good(), _file("pkg/b.py", line_count=10))
        assert (
            ConsoleReporter(output_stream=io.StringIO(), use_colors=False).quick_summary(project)
            == "demo: 2/2 archivos, 50 LOC, Calidad: 100.0/100"
        )


class TestWidth:
    def test_default_width_is_80(self):
        assert ConsoleReporter(output_stream=io.StringIO(), use_colors=False).width == 80

    def test_explicit_width_is_kept_without_clamping(self):
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=200)
        assert reporter.width == 200

    @pytest.mark.parametrize(
        ("columns", "expected"),
        [("100", 100), ("20", 60), ("60", 60), ("140", 140), ("500", 140)],
    )
    def test_none_detects_terminal_width_clamped(self, monkeypatch, columns, expected):
        monkeypatch.setenv("COLUMNS", columns)
        reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False, width=None)
        assert reporter.width == expected

    def test_none_without_terminal_falls_back_to_80(self, monkeypatch):
        monkeypatch.delenv("COLUMNS", raising=False)
        monkeypatch.setattr(
            console_reporter.shutil,
            "get_terminal_size",
            lambda fallback: os.terminal_size(fallback),
        )
        assert console_reporter.detect_terminal_width() == 80

    def test_detected_width_drives_separators(self, monkeypatch):
        monkeypatch.setenv("COLUMNS", "100")
        buf = io.StringIO()
        reporter = ConsoleReporter(output_stream=buf, use_colors=False, width=None)
        reporter.print_separator()
        assert buf.getvalue() == "─" * 100 + "\n"


class TestColorEnvironment:
    def test_no_color_wins_over_force_color(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        monkeypatch.setenv("FORCE_COLOR", "1")
        assert ConsoleReporter(output_stream=io.StringIO())._should_use_colors() is False

    def test_force_color_enables_colors(self, monkeypatch):
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.setenv("FORCE_COLOR", "1")
        assert ConsoleReporter(output_stream=io.StringIO())._should_use_colors() is True


def test_generate_report_computes_quality_once(monkeypatch):
    project = _project(_good(), _bad(), _broken())
    reporter = ConsoleReporter(output_stream=io.StringIO(), use_colors=False)
    calls = {"basic": 0, "advanced": 0}
    basic, advanced = (
        reporter.processor.generate_quality_report,
        reporter.processor.generate_detailed_quality_report,
    )

    def count_basic(r):
        calls["basic"] += 1
        return basic(r)

    def count_adv(r):
        calls["advanced"] += 1
        return advanced(r)

    monkeypatch.setattr(reporter.processor, "generate_quality_report", count_basic)
    monkeypatch.setattr(reporter.processor, "generate_detailed_quality_report", count_adv)
    for verbosity in ("quiet", "normal", "verbose", "debug"):
        calls.update(basic=0, advanced=0)
        reporter.generate_report(project, verbosity=verbosity)
        assert calls == {"basic": 1, "advanced": 1}, verbosity
