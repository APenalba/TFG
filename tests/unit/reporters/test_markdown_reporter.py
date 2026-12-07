"""Tests para el MarkdownReporter (GitHub-Flavored Markdown)."""

import math
import re
from pathlib import Path
from typing import Any

import pytest

import pypex
from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.reporters import MarkdownReporter, ReporterRegistry, get_reporter
from pypex.reporters.markdown_reporter import escape_markdown, markdown_code, quality_badge


def _entity(
    name: str,
    entity_type: str,
    metrics: dict[str, Any],
    line: int = 3,
    children: list[EntityAnalysisResult] | None = None,
) -> EntityAnalysisResult:
    return EntityAnalysisResult(
        name=name,
        entity_type=entity_type,
        metrics=MetricsResult(name, entity_type, metrics),
        children=children or [],
        source_info={"line_start": line},
    )


def _file(path: str | Path, *entities: EntityAnalysisResult, **kwargs: Any) -> FileAnalysisResult:
    return FileAnalysisResult(
        file_path=Path(path),
        module_name=Path(path).stem,
        file_size=10,
        line_count=kwargs.pop("line_count", 50),
        entities=list(entities),
        **kwargs,
    )


def _project(*files: FileAnalysisResult, **kwargs: Any) -> ProjectAnalysisResult:
    failed = sum(1 for f in files if not f.was_successful)
    defaults: dict[str, Any] = {
        "project_name": "pkg",
        "root_path": Path("pkg"),
        "analysis_timestamp": "2026-01-01T00:00:00",
        "files": {str(f.file_path): f for f in files},
        "total_files": len(files),
        "successful_files": len(files) - failed,
        "failed_files": failed,
        "total_lines_of_code": sum(f.line_count for f in files),
        "analysis_time_ms": 1234.0,
    }
    defaults.update(kwargs)
    return ProjectAnalysisResult(**defaults)


@pytest.fixture
def project() -> ProjectAnalysisResult:
    run = _entity(
        "run",
        "method",
        {"cyclomatic_complexity": 30, "cognitive_complexity": 40, "lines_of_code": 60},
        line=12,
    )
    service = _entity("Service", "class", {"lines_of_code": 80}, line=1, children=[run])
    helper = _entity("helper", "function", {"cyclomatic_complexity": 3}, line=90)
    broken = _file(
        "pkg/broken.py",
        errors=[AnalysisError("invalid syntax | line 7", ErrorSeverity.ERROR, "parser")],
        line_count=5,
    )
    return _project(
        _file("pkg/service.py", service, helper, line_count=100),
        _file("pkg/clean.py", _entity("tiny", "function", {"cyclomatic_complexity": 1})),
        broken,
    )


def _markdown(project: ProjectAnalysisResult, **kwargs: Any) -> str:
    return MarkdownReporter(**kwargs).build_markdown(project)


def _section(markdown: str, title: str) -> str:
    start = markdown.index(title)
    end = markdown.find("\n\n#", start + 1)
    return markdown[start : end if end != -1 else None]


class TestHeader:
    def test_title_with_project_name(self, project):
        assert _markdown(project).startswith("## 📊 PyPex · pkg\n")

    def test_summary_table(self, project):
        md = _markdown(project)

        assert re.search(r"\| \*\*Calidad\*\* \| \S+ \d+\.\d/100 · \w+ \|", md)
        assert "| **Archivos** | 3 analizados · 2 correctos · ❌ 1 con errores |" in md
        assert "| **Código** | 155 líneas |" in md
        assert "| **Tiempo de análisis** | 1.23 s |" in md

    def test_sloc_from_project_metrics(self, project):
        project.project_metrics = MetricsResult(
            "pkg", "project", {"lines_of_code": {"total_sloc": 1234, "total": 2000}}
        )

        assert "| **Código** | 155 líneas · 1,234 SLOC |" in _markdown(project)

    def test_badge_included_by_default_and_optional(self, project):
        assert "![Calidad PyPex" in _markdown(project)
        assert "img.shields.io" not in _markdown(project, include_badge=False)

    @pytest.mark.parametrize(
        ("score", "color"),
        [(95, "brightgreen"), (70, "green"), (50, "yellow"), (30, "orange"), (5, "red")],
    )
    def test_badge_color_follows_quality_level(self, score, color):
        badge = quality_badge(score)

        assert badge.endswith(f"-{color})")
        assert f"{score}.0%2F100" in badge

    def test_badge_for_non_finite_score(self):
        assert quality_badge(math.nan).endswith("N%2FD%2F100-lightgrey)")

    def test_non_finite_analysis_time(self, project):
        project.analysis_time_ms = math.inf

        assert "| **Tiempo de análisis** | N/D |" in _markdown(project)

    def test_empty_project_note(self):
        md = _markdown(_project())

        assert "> [!NOTE]" in md
        assert "| **Archivos** | 0 analizados · 0 correctos |" in md

    def test_project_name_is_escaped(self, project):
        project.project_name = "my|*project*"

        assert md_first_line(_markdown(project)) == r"## 📊 PyPex · my\|\*project\*"


def md_first_line(markdown: str) -> str:
    return markdown.splitlines()[0]


class TestHotSpots:
    def test_table_header_and_alignment(self, project):
        section = _section(_markdown(project), "### 🔥 Puntos críticos")
        lines = section.splitlines()

        assert lines[2] == "| # | Entidad | Ubicación | CC | CogC | SLOC | Anid. |"
        assert lines[3] == "|--:|:--|:--|--:|--:|--:|--:|"

    def test_rows_show_entity_location_and_metrics(self, project):
        section = _section(_markdown(project), "### 🔥 Puntos críticos")
        rows = [line for line in section.splitlines() if line.startswith("| 1 ")]

        assert len(rows) == 1
        row = rows[0]
        assert "`Service.run` <sub>método</sub>" in row
        assert "`pkg/service.py:12`" in row
        cells = [cell.strip() for cell in row.strip("|").split(" | ")]
        assert cells[3:] == ["30", "**40**", "60", "—"]

    def test_hot_spot_limit(self, project):
        md = _markdown(project, hot_spot_limit=1)
        section = _section(md, "### 🔥 Puntos críticos")

        assert "| 1 |" in section
        assert "| 2 |" not in section

    def test_hot_spots_can_be_disabled(self, project):
        assert "Puntos críticos" not in _markdown(project, hot_spot_limit=0)

    def test_no_hot_spots_message(self):
        md = _markdown(_project(_file("pkg/a.py")))

        assert "No hay funciones ni métodos destacables." in md

    def test_absolute_paths_relative_to_base(self, tmp_path):
        source = tmp_path / "repo" / "pkg" / "mod.py"
        entity = _entity("f", "function", {"cyclomatic_complexity": 30}, line=4)
        project = _project(_file(source, entity), root_path=tmp_path / "repo" / "pkg")

        md = _markdown(project, base_path=tmp_path / "repo")

        assert "`pkg/mod.py:4`" in md

    def test_absolute_paths_outside_base_relative_to_root(self, tmp_path):
        source = tmp_path / "repo" / "pkg" / "mod.py"
        entity = _entity("f", "function", {"cyclomatic_complexity": 30}, line=4)
        project = _project(_file(source, entity), root_path=tmp_path / "repo")

        md = _markdown(project, base_path=tmp_path / "other")

        assert "`pkg/mod.py:4`" in md

    def test_non_finite_metrics_are_not_hot_spots(self):
        entity = _entity("f", "function", {"cyclomatic_complexity": math.nan}, line=4)

        md = _markdown(_project(_file("pkg/a.py", entity)))

        assert "nan" not in md.lower().replace("nanosegundos", "")
        assert "No hay funciones ni métodos destacables." in md


class TestDetails:
    def test_problem_files_are_collapsible(self, project):
        md = _markdown(project)

        assert "<details>\n<summary>📁 Archivos con problemas (2)</summary>\n\n" in md
        assert md.count("<details>") == md.count("</details>")

    def test_failed_files_listed_first_with_escaped_error(self, project):
        md = _markdown(project)
        table = md[md.index("| Archivo | Estado | Problemas |") :]
        rows = [line for line in table.splitlines() if line.startswith("| `")]

        assert rows[0].startswith("| `pkg/broken.py` | ❌ Error | invalid syntax \\| line 7 |")
        assert rows[1].startswith("| `pkg/service.py` | ⚠️ Con problemas |")
        assert "pkg/clean.py" not in table

    def test_every_table_row_has_the_same_number_of_cells(self, project):
        project.files["pkg/service.py"].entities[1].name = "a|b"
        md = _markdown(project)

        for block in md.split("\n\n"):
            rows = [line for line in block.splitlines() if line.startswith("|")]
            if not rows:
                continue
            counts = {len(re.split(r"(?<!\\)\|", row)) for row in rows}
            assert len(counts) == 1, block

    def test_no_problem_section_for_clean_project(self):
        project = _project(
            _file("pkg/a.py", _entity("f", "function", {"cyclomatic_complexity": 1}))
        )

        assert "Archivos con problemas" not in _markdown(project)

    def test_recommendations_section(self, project):
        md = _markdown(project)

        assert "<summary>💡 Recomendaciones (" in md
        bullets = [line for line in md.splitlines() if line.startswith("- ")]
        assert bullets
        assert all("\n" not in bullet for bullet in bullets)

    def test_footer_mentions_version_and_profile(self, project):
        md = _markdown(project)

        assert md.endswith("</sub>\n")
        assert f"PyPex {pypex.__version__} ·" in md
        assert "perfil de umbrales normal" in md


class TestEscaping:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("a|b", r"a\|b"),
            ("__init__", r"\_\_init\_\_"),
            ("*bold*", r"\*bold\*"),
            ("[x](y)", r"\[x\](y)"),
            ("<script>", r"\<script\>"),
            ("a & b", "a &amp; b"),
            ("`code`", r"\`code\`"),
            ("# título", "# título"),
            ("1.2.0", "1.2.0"),
            ("línea 1\nlínea 2", "línea 1 línea 2"),
            ("back\\slash", r"back\\slash"),
            ("Fan-in (x).", "Fan-in (x)."),
        ],
    )
    def test_escape_markdown(self, text, expected):
        assert escape_markdown(text) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("# título", r"\# título"),
            ("- item", r"\- item"),
            ("+ item", r"\+ item"),
            ("1. paso", r"1\. paso"),
            ("2) paso", r"2\) paso"),
            ("12 pasos", "12 pasos"),
            ("a - b", "a - b"),
        ],
    )
    def test_escape_markdown_block_markers(self, text, expected):
        assert escape_markdown(text, block=True) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("a.py", "`a.py`"),
            ("a|b.py", r"`a\|b.py`"),
            ("x`y", "``x`y``"),
            ("`x", "`` `x ``"),
        ],
    )
    def test_markdown_code(self, text, expected):
        assert markdown_code(text) == expected

    def test_markdown_code_outside_tables_keeps_pipes(self):
        assert markdown_code("a|b", in_table=False) == "`a|b`"


class TestOutput:
    def test_generate_report_writes_file(self, tmp_path, project):
        output = tmp_path / "nested" / "summary.md"

        MarkdownReporter(output).generate_report(project)

        content = output.read_text(encoding="utf-8")
        assert content.startswith("## 📊 PyPex · pkg")
        assert content.endswith("\n") and not content.endswith("\n\n")

    def test_registered_in_reporter_registry(self, tmp_path):
        assert ReporterRegistry.get_reporter("markdown") is MarkdownReporter
        reporter = get_reporter("markdown", output_path=tmp_path / "r.md", hot_spot_limit=3)

        assert isinstance(reporter, MarkdownReporter)
        assert reporter.hot_spot_limit == 3
