"""Tests del PackageOrganizer: jerarquía de packages, rutas relativas y estadísticas."""

from pathlib import Path

import pytest

from pypex.core.results import AnalysisError, ErrorSeverity, FileAnalysisResult
from pypex.reporters.html.package_organizer import PackageNode, PackageOrganizer


def _result(path: Path, *errors: ErrorSeverity) -> FileAnalysisResult:
    return FileAnalysisResult(
        file_path=path,
        module_name=path.stem,
        file_size=0,
        line_count=0,
        errors=[
            AnalysisError(message="fallo", severity=severity, component="test")
            for severity in errors
        ],
    )


def _files(root: Path, *rel_paths: str) -> dict[str, FileAnalysisResult]:
    return {str(root / rel): _result(root / rel) for rel in rel_paths}


@pytest.fixture
def organizer(tmp_path) -> PackageOrganizer:
    return PackageOrganizer(tmp_path)


class TestInit:
    def test_uses_project_root_name_and_resolved_path(self, tmp_path):
        organizer = PackageOrganizer(str(tmp_path / "proj" / ".." / "proj"))

        assert organizer.base_dir == "proj"
        assert organizer.project_path == (tmp_path / "proj").resolve()

    def test_without_root_uses_current_directory(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        organizer = PackageOrganizer()

        assert organizer.base_dir == "."
        assert organizer.project_path == tmp_path.resolve()

    def test_package_node_without_children_gets_empty_dict(self):
        node = PackageNode(name="pkg", full_path="pkg", files=[], children=None)  # type: ignore[arg-type]

        assert node.children == {}


class TestRelativePath:
    def test_file_inside_project_is_relative_with_forward_slashes(self, organizer, tmp_path):
        assert organizer._get_relative_path(str(tmp_path / "pkg" / "mod.py")) == "pkg/mod.py"

    def test_file_outside_project_is_ignored(self, organizer, tmp_path):
        assert organizer._get_relative_path(str(tmp_path.parent / "other.py")) is None

    def test_unresolvable_path_is_ignored(self, organizer):
        assert organizer._get_relative_path("bad\x00path.py") is None


class TestHierarchy:
    def test_builds_nested_directories_and_keeps_root_files(self, organizer, tmp_path):
        files = _files(tmp_path, "main.py", "pkg/a.py", "pkg/b.py", "pkg/sub/c.py")

        root = organizer.organize_files_hierarchically(files)

        assert root.is_root and root.node_type == "root"
        assert root.name == tmp_path.name
        assert [rel for rel, _ in root.files] == ["main.py"]
        pkg = root.children["pkg"]
        assert (pkg.full_path, pkg.node_type) == ("pkg", "directory")
        assert [rel for rel, _ in pkg.files] == ["pkg/a.py", "pkg/b.py"]
        sub = pkg.children["sub"]
        assert sub.full_path == "pkg/sub"
        assert [rel for rel, _ in sub.files] == ["pkg/sub/c.py"]
        assert sub.children == {}

    def test_files_outside_project_are_skipped(self, organizer, tmp_path):
        files = {
            **_files(tmp_path, "inside.py"),
            str(tmp_path.parent / "outside.py"): _result(tmp_path.parent / "outside.py"),
        }

        root = organizer.organize_files_hierarchically(files)

        assert [rel for rel, _ in root.files] == ["inside.py"]
        assert root.children == {}

    def test_insert_with_empty_path_is_a_no_op(self, organizer, tmp_path):
        root = organizer.organize_files_hierarchically({})

        organizer._insert_file_in_hierarchy(root, "", _result(tmp_path / "x.py"))

        assert root.files == []
        assert root.children == {}

    def test_directory_nodes_get_closed_folder_icon(self, organizer, tmp_path):
        root = organizer.organize_files_hierarchically(_files(tmp_path, "tests/test_x.py"))

        assert "<title>folder_type_pytest</title>" in root.children["tests"].icon
        assert "<title>folder_type_pytest</title>" in organizer._get_directory_icon("tests")


class TestFileIcon:
    def test_failed_file_uses_error_icon(self, organizer, tmp_path):
        failed = _result(tmp_path / "broken.py", ErrorSeverity.ERROR)

        assert organizer._get_file_icon(failed) == "🔴"

    def test_warning_does_not_mark_file_as_failed(self, organizer, tmp_path):
        warned = _result(tmp_path / "mod.py", ErrorSeverity.WARNING)

        assert organizer._get_file_icon(warned) != "🔴"

    def test_successful_files_use_icon_by_file_name(self, organizer, tmp_path):
        test_icon = organizer._get_file_icon(_result(tmp_path / "test_mod.py"))
        module_icon = organizer._get_file_icon(_result(tmp_path / "mod.py"))

        assert "<title>file_type_pytest</title>" in test_icon
        assert "<title>file_type_python</title>" in module_icon


class TestFlatPackageDict:
    def test_groups_files_by_parent_directory(self, organizer, tmp_path):
        files = _files(tmp_path, "main.py", "pkg/a.py", "pkg/sub/b.py", "pkg/sub/c.py")
        files[str(tmp_path.parent / "outside.py")] = _result(tmp_path.parent / "outside.py")

        packages = organizer.generate_flat_package_dict(files)

        assert {pkg: [rel for rel, _ in entries] for pkg, entries in packages.items()} == {
            ".": ["main.py"],
            "pkg": ["pkg/a.py"],
            "pkg/sub": ["pkg/sub/b.py", "pkg/sub/c.py"],
        }


class TestStatistics:
    def test_counts_packages_files_and_depth(self, organizer, tmp_path):
        files = _files(tmp_path, "main.py", "pkg/a.py", "pkg/sub/b.py", "other/c.py")
        root = organizer.organize_files_hierarchically(files)

        stats = organizer.get_package_statistics(root)

        assert stats["total_packages"] == 3
        assert stats["total_files"] == 4
        assert stats["max_depth"] == 2
        assert dict(stats["packages_by_depth"]) == {1: 2, 2: 1}

    def test_empty_tree_has_no_packages(self, organizer):
        stats = organizer.get_package_statistics(organizer.organize_files_hierarchically({}))

        assert (stats["total_packages"], stats["total_files"], stats["max_depth"]) == (0, 0, 0)
