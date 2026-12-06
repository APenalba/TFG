"""Tests del SVGIconManager: carga desde ``pypex.assets``, cache y fallbacks."""

from importlib.resources import files
from unittest.mock import patch

import pytest

from pypex.reporters.html import svg_icons
from pypex.reporters.html.svg_icons import SVGIconManager

ASSETS = files("pypex.assets")


def _asset_names() -> set[str]:
    return {
        resource.name[: -len(".svg")]
        for resource in ASSETS.iterdir()
        if resource.name.endswith(".svg")
    }


@pytest.fixture
def manager() -> SVGIconManager:
    return SVGIconManager()


class TestLoading:
    """Los iconos se cargan desde el paquete ``pypex.assets``."""

    def test_loads_every_svg_asset(self, manager):
        assert _asset_names()
        assert set(manager.get_available_icons()) == _asset_names()

    def test_cache_keeps_resource_drawing_after_cleaning(self, manager):
        raw = (ASSETS / "file_type_python.svg").read_text(encoding="utf-8")
        cached = manager._svg_cache["file_type_python"]
        assert "<?xml" not in cached
        assert "<!DOCTYPE" not in cached
        assert cached.startswith("<svg")
        # La limpieza solo quita cabeceras y añade atributos: el dibujo se conserva
        assert cached.count("<path") == raw.count("<path")

    def test_clean_svg_adds_default_attributes(self, manager):
        cleaned = manager._clean_svg('<?xml version="1.0"?><svg viewBox="0 0 1 1"></svg>')
        assert cleaned.startswith('<svg class="file-icon" height="16" width="16"')
        assert "<?xml" not in cleaned

    def test_clean_svg_keeps_existing_attributes(self, manager):
        cleaned = manager._clean_svg('<svg width="24" height="24" class="x"></svg>')
        assert cleaned == '<svg width="24" height="24" class="x"></svg>'

    def test_has_icon_reflects_cache(self, manager):
        assert manager.has_icon("file_type_python")
        assert not manager.has_icon("no_existe")


class TestCaching:
    """Las lecturas se hacen una vez; las peticiones sirven desde el cache."""

    def test_assets_are_read_only_once_per_manager(self):
        with patch.object(svg_icons, "files", wraps=svg_icons.files) as spy:
            manager = SVGIconManager()
            manager.get_svg_icon("file_type_python")
            manager.get_svg_icon("file_type_python")
            manager.get_python_file_icon("a.py")
        spy.assert_called_once_with("pypex.assets")

    def test_get_svg_icon_returns_fresh_unique_ids_each_call(self, manager):
        first = manager.get_svg_icon("folder_type_services")
        second = manager.get_svg_icon("folder_type_services")
        assert first is not None and second is not None
        assert first.startswith("<svg") and second.startswith("<svg")
        # Mismo dibujo, pero los IDs llevan un sufijo distinto en cada llamada
        assert first != second
        assert first.count("<path") == second.count("<path")

    def test_unknown_icon_is_not_cached_as_content(self, manager):
        assert manager.get_svg_icon("no_existe") is None
        assert "no_existe" not in manager._svg_cache


class TestMissingIconFallback:
    """Sin icono SVG se devuelven emojis de respaldo, nunca errores."""

    def test_get_svg_icon_returns_none_for_missing(self, manager):
        assert manager.get_svg_icon("no_existe") is None

    def test_python_file_falls_back_to_emoji_without_cache(self, manager):
        manager._svg_cache.clear()
        assert manager.get_python_file_icon("modulo.py") == "🐍"
        assert manager.get_python_file_icon("test_modulo.py") == "🧪"

    def test_python_folder_falls_back_to_emoji_without_cache(self, manager):
        manager._svg_cache.clear()
        assert manager.get_python_folder_icon("tests") == "🧪"
        assert manager.get_python_folder_icon("tests", is_open=True) == "📂"
        assert manager.get_python_folder_icon("pypex") == "📁"
        assert manager.get_python_folder_icon("pypex", is_open=True) == "📂"
        assert manager.get_python_folder_icon("docs") == "📁"

    def test_unknown_file_type_uses_generic_icon(self, manager):
        assert manager.get_python_file_icon("readme.md") == "📄"

    def test_unknown_folder_uses_generic_icon(self, manager):
        assert manager.get_python_folder_icon("zzz_sin_nombre") == "📁"

    def test_missing_assets_package_yields_empty_cache(self):
        with patch.object(svg_icons, "files", side_effect=ModuleNotFoundError("pypex.assets")):
            manager = SVGIconManager()
        assert manager.get_available_icons() == []
        assert manager.get_python_file_icon("a.py") == "🐍"

    def test_unreadable_resource_is_skipped(self):
        class BrokenResource:
            name = "broken.svg"

            def read_text(self, encoding):
                raise OSError("unreadable")

        class FakeAssets:
            def iterdir(self):
                return [BrokenResource()]

        with patch.object(svg_icons, "files", return_value=FakeAssets()):
            manager = SVGIconManager()
        assert manager.get_available_icons() == []

    def test_non_svg_resources_are_ignored(self):
        class TextResource:
            name = "notes.txt"

            def read_text(self, encoding):  # pragma: no cover - no debe leerse
                raise AssertionError("no debería leerse")

        class FakeAssets:
            def iterdir(self):
                return [TextResource()]

        with patch.object(svg_icons, "files", return_value=FakeAssets()):
            manager = SVGIconManager()
        assert manager.get_available_icons() == []
