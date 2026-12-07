"""Tests para el servicio de logging."""

import logging
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

from pypex.services import logging_service
from pypex.services.config_service import get_config
from pypex.services.logging_service import (
    ProgressBarManager,
    configure_logging,
    get_logger,
)


def test_pypex_loggers_do_not_propagate_to_root():
    """Los hijos propagan solo hasta el padre "pypex", que no propaga a la raíz."""
    child = get_logger("pypex.tests.logging")
    parent = logging.getLogger("pypex")

    assert child.propagate is True
    assert child.handlers == []
    assert parent.propagate is False

    captured: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record):
            captured.append(record)

    root = logging.getLogger()
    handler = _Capture(level=logging.NOTSET)
    root.addHandler(handler)
    try:
        child.warning("no debe llegar a la raíz")
    finally:
        root.removeHandler(handler)

    assert captured == []


def test_cli_log_messages_are_not_duplicated():
    # En un proceso aparte: dentro de pytest el logger raíz ya tiene handlers
    # y logging.basicConfig() no añade el suyo, así que no se reproduciría.
    result = subprocess.run(
        [sys.executable, "-m", "pypex", "--verbose", "thresholds", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stderr.count("iniciado") == 1


@pytest.fixture
def clean_logging_state():
    """Aísla el estado global de logging y la configuración de cada test."""
    saved_loggers = dict(logging_service._loggers)
    saved_explicit = dict(logging_service._explicit_log_files)
    get_config().reset_for_testing()
    logging_service._active_log_file = None
    yield
    for name in list(logging_service._loggers):
        if name not in saved_loggers:
            logging_service._close_handlers(logging_service._loggers[name])
            del logging_service._loggers[name]
    logging_service._explicit_log_files.clear()
    logging_service._explicit_log_files.update(saved_explicit)
    logging_service._active_log_file = None
    get_config().reset_for_testing()
    logging_service._configure_parent_logger()
    for name, logger in saved_loggers.items():
        logging_service._configure_logger_handlers(logger, saved_explicit.get(name))


def _new_logger(name):
    return get_logger(f"pypex.tests.logging.{name}")


@pytest.mark.usefixtures("clean_logging_state")
class TestConfigureLogging:
    def test_int_levels(self):
        logger = _new_logger("int")

        configure_logging(console_level=logging.WARNING, file_level=logging.DEBUG)

        parent = logging.getLogger("pypex")
        assert parent.level == logging.WARNING  # sin archivo solo cuenta la consola
        assert logger.level == logging.NOTSET
        assert logger.getEffectiveLevel() == logging.WARNING
        assert get_config().get("logging.console_level") == logging.WARNING

    def test_string_levels_use_min_with_log_file(self, tmp_path):
        logger = _new_logger("str")

        configure_logging(console_level="ERROR", file_level="INFO", log_file=tmp_path / "a.log")

        parent = logging.getLogger("pypex")
        assert parent.level == logging.INFO
        assert logger.getEffectiveLevel() == logging.INFO
        console, file_handler = parent.handlers
        assert console.level == logging.ERROR
        assert file_handler.level == logging.INFO

    def test_mixed_int_and_string_levels(self, tmp_path):
        logger = _new_logger("mixed")

        configure_logging(
            console_level=logging.DEBUG, file_level="INFO", log_file=tmp_path / "a.log"
        )

        assert logger.getEffectiveLevel() == logging.DEBUG

    def test_levels_from_config_strings_are_normalized(self):
        get_config().set("logging.console_level", "warning")
        get_config().set("logging.file_level", "nonsense")

        config = logging_service._get_logging_config()

        assert config["console_level"] == logging.WARNING
        assert config["file_level"] == logging.DEBUG

    def test_normalize_log_level(self):
        normalize = logging_service._normalize_log_level
        assert normalize(10) == 10
        assert normalize("error") == logging.ERROR
        assert normalize("unknown") == logging.INFO
        assert normalize(True) == logging.INFO  # type: ignore[arg-type]
        assert normalize(None, logging.DEBUG) == logging.DEBUG  # type: ignore[arg-type]

    def test_propagates_to_existing_and_new_loggers(self, tmp_path):
        existing = _new_logger("existing")
        log_file = tmp_path / "app.log"

        configure_logging(console_level="ERROR", file_level="DEBUG", log_file=log_file)
        created_later = _new_logger("later")

        parent = logging.getLogger("pypex")
        assert [type(h) for h in parent.handlers][-1] is logging.FileHandler
        assert parent.handlers[0].level == logging.ERROR
        for logger in (existing, created_later):
            assert logger.handlers == []
            assert logger.propagate is True
            assert logger.level == logging.NOTSET
            assert logger.getEffectiveLevel() == logging.DEBUG

    def test_single_file_handler_on_parent_for_many_children(self, tmp_path):
        log_file = tmp_path / "app.log"
        configure_logging(log_file=log_file)
        children = [_new_logger(f"child{i}") for i in range(5)]

        parent = logging.getLogger("pypex")
        file_handlers = [h for h in parent.handlers if isinstance(h, logging.FileHandler)]
        assert len(file_handlers) == 1
        assert all(
            not any(isinstance(h, logging.FileHandler) for h in c.handlers) for c in children
        )

        for child in children:
            child.info("hola desde %s", child.name)
        file_handlers[0].flush()
        content = log_file.read_text(encoding="utf-8")
        assert all(content.count(f"hola desde {c.name}") == 1 for c in children)

    def test_log_file_parent_directories_are_created(self, tmp_path):
        log_file = tmp_path / "nested" / "dir" / "app.log"

        configure_logging(log_file=log_file)
        _new_logger("nested").warning("mensaje")
        for handler in logging.getLogger("pypex").handlers:
            handler.flush()

        assert log_file.exists()
        assert "mensaje" in log_file.read_text(encoding="utf-8")

    def test_explicit_log_file_logger_is_independent(self, tmp_path):
        configure_logging(log_file=tmp_path / "global.log")
        own = get_logger("pypex.tests.logging.own", log_file=tmp_path / "sub" / "own.log")
        own.warning("solo mío")
        for handler in own.handlers:
            handler.flush()

        assert own.propagate is False
        file_handlers = [h for h in own.handlers if isinstance(h, logging.FileHandler)]
        assert [h.baseFilename for h in file_handlers] == [str(tmp_path / "sub" / "own.log")]
        assert "solo mío" in (tmp_path / "sub" / "own.log").read_text(encoding="utf-8")
        assert "solo mío" not in (tmp_path / "global.log").read_text(encoding="utf-8")

        # Una reconfiguración global no pisa el archivo explícito
        configure_logging(log_file=tmp_path / "global2.log")
        file_handlers = [h for h in own.handlers if isinstance(h, logging.FileHandler)]
        assert [h.baseFilename for h in file_handlers] == [str(tmp_path / "sub" / "own.log")]

    def test_non_pypex_logger_is_configured_directly(self):
        logger = get_logger("thirdparty.tests.logging.direct")

        assert logger.propagate is False
        assert logger.handlers

    def test_format_is_persisted(self):
        configure_logging(log_format="%(message)s")

        assert get_config().get("logging.format") == "%(message)s"

    def test_reconfiguration_closes_file_handlers(self, tmp_path):
        _new_logger("close")
        parent = logging.getLogger("pypex")
        configure_logging(log_file=tmp_path / "one.log")
        old_handler = parent.handlers[-1]
        assert isinstance(old_handler, logging.FileHandler)

        configure_logging(log_file=tmp_path / "two.log")

        assert old_handler.stream is None  # cerrado
        assert old_handler not in parent.handlers
        assert [h.baseFilename for h in parent.handlers if isinstance(h, logging.FileHandler)] == [
            str(tmp_path / "two.log")
        ]

    def test_reconfiguration_without_file_closes_previous_file_handler(self, tmp_path):
        parent = logging.getLogger("pypex")
        configure_logging(log_file=tmp_path / "one.log")
        old_handler = parent.handlers[-1]

        configure_logging(log_file=None)

        assert old_handler.stream is None
        assert not any(isinstance(h, logging.FileHandler) for h in parent.handlers)


@pytest.mark.usefixtures("clean_logging_state")
class TestConfigureLoggingPreservesState:
    @staticmethod
    def _file_handlers():
        parent = logging.getLogger("pypex")
        return [h for h in parent.handlers if isinstance(h, logging.FileHandler)]

    def test_omitting_log_file_keeps_active_file(self, tmp_path):
        log_file = tmp_path / "keep.log"
        configure_logging(log_file=log_file)

        configure_logging(console_level=logging.WARNING)

        assert [h.baseFilename for h in self._file_handlers()] == [str(log_file)]
        assert logging_service._active_log_file == log_file
        _new_logger("keep").warning("sigue escribiendo")
        for handler in self._file_handlers():
            handler.flush()
        assert "sigue escribiendo" in log_file.read_text(encoding="utf-8")

    def test_explicit_none_still_clears_active_file(self, tmp_path):
        configure_logging(log_file=tmp_path / "gone.log")

        configure_logging(log_file=None)

        assert self._file_handlers() == []
        assert logging_service._active_log_file is None

    def test_does_not_modify_root_logger(self, tmp_path):
        root = logging.getLogger()
        handlers_before = list(root.handlers)
        level_before = root.level

        configure_logging(console_level=logging.DEBUG, log_file=tmp_path / "r.log")

        assert root.handlers == handlers_before
        assert root.level == level_before


@pytest.mark.parametrize(
    "manager",
    [
        ProgressBarManager(prefer_rich=True, prefer_tqdm=False),
        ProgressBarManager(prefer_rich=False, prefer_tqdm=True),
        ProgressBarManager(prefer_rich=False, prefer_tqdm=False),
    ],
    ids=["rich", "tqdm", "simple"],
)
class TestProgressBarExceptions:
    def test_exception_in_body_propagates(self, manager):
        with pytest.raises(KeyError, match="boom"):
            with manager.create_progress_bar(3, "t"):
                raise KeyError("boom")

    def test_normal_usage(self, manager):
        with manager.create_progress_bar(2, "t") as bar:
            bar.update(2)


@pytest.mark.parametrize(
    ("prefer_rich", "prefer_tqdm"),
    [(True, False), (False, True), (False, False)],
    ids=["rich", "tqdm", "simple"],
)
def test_progress_bar_writes_only_to_stderr(prefer_rich, prefer_tqdm, capsys, monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")  # Rich solo anima la barra en una terminal
    monkeypatch.setenv("TERM", "xterm-256color")
    manager = ProgressBarManager(prefer_rich=prefer_rich, prefer_tqdm=prefer_tqdm)

    with manager.create_progress_bar(2, "Analizando") as bar:
        print("reporte")
        bar.update(2)

    captured = capsys.readouterr()
    assert captured.out == "reporte\n"
    assert "Analizando" in captured.err


def test_progress_bar_rich_init_failure_falls_back():
    manager = ProgressBarManager(prefer_rich=True, prefer_tqdm=False)
    with patch.object(logging_service, "Progress", side_effect=RuntimeError("no rich")):
        with pytest.raises(ValueError, match="body"):
            with manager.create_progress_bar(1, "t"):
                raise ValueError("body")


def test_progress_bar_rich_add_task_failure_stops_progress():
    manager = ProgressBarManager(prefer_rich=True, prefer_tqdm=False)
    fake = MagicMock()
    fake.add_task.side_effect = RuntimeError("fail")
    with patch.object(logging_service, "Progress", return_value=fake):
        with manager.create_progress_bar(1, "t") as bar:
            bar.update(1)

    fake.start.assert_called_once()
    fake.stop.assert_called_once()


class _FakeTqdm:
    """Doble de ``tqdm`` que registra las llamadas (tqdm no es dependencia del proyecto)."""

    instances: list["_FakeTqdm"] = []

    def __init__(self, total, desc):
        self.total = total
        self.desc = desc
        self.n = 0
        self.closed = 0
        _FakeTqdm.instances.append(self)

    def set_description(self, desc):
        self.desc = desc

    def update(self, advance):
        self.n += advance

    def close(self):
        self.closed += 1


class TestTqdmProgressBar:
    @pytest.fixture(autouse=True)
    def fake_tqdm(self, monkeypatch):
        _FakeTqdm.instances = []
        monkeypatch.setattr(logging_service, "_TQDM_AVAILABLE", True)
        monkeypatch.setattr(logging_service, "tqdm", _FakeTqdm, raising=False)

    def test_manager_uses_tqdm_when_rich_is_not_preferred(self):
        manager = ProgressBarManager(prefer_rich=False, prefer_tqdm=True)

        with manager.create_progress_bar(3, "Analizando") as bar:
            assert isinstance(bar, logging_service.TqdmProgressBar)
            bar.update(1, description="mod.py")
            bar.update(2)

        (instance,) = _FakeTqdm.instances
        assert (instance.total, instance.n, instance.desc) == (3, 3, "mod.py")
        assert instance.closed == 1

    def test_tqdm_init_failure_falls_back_to_simple_bar(self, capsys):
        manager = ProgressBarManager(prefer_rich=False, prefer_tqdm=True)

        with patch.object(logging_service, "tqdm", side_effect=RuntimeError("no tty")):
            with manager.create_progress_bar(1, "Simple") as bar:
                assert isinstance(bar, logging_service.SimpleProgressBar)
                bar.update(1)

        assert "Simple: 1/1 (100.0%)" in capsys.readouterr().err

    def test_close_closes_the_tqdm_instance(self):
        instance = _FakeTqdm(total=1, desc="x")

        logging_service.TqdmProgressBar(instance).close()

        assert instance.closed == 1


class TestSimpleProgressBar:
    def test_update_changes_description_and_close_completes(self, capsys):
        bar = logging_service.SimpleProgressBar(4, "Inicio")

        bar.update(1, description="Archivo")
        bar.close()

        err = capsys.readouterr().err
        assert bar.current == 4
        assert "Inicio: 0/4 (0.0%)" in err
        assert "Archivo: 4/4 (100.0%)" in err
        assert err.endswith("\n")

    def test_close_after_completion_prints_nothing_more(self, capsys):
        bar = logging_service.SimpleProgressBar(1, "t")
        bar.update(1)
        capsys.readouterr()

        bar.close()

        assert capsys.readouterr().err == ""

    def test_disabled_bar_is_a_no_op(self, capsys):
        with ProgressBarManager().create_progress_bar(5, "t", disable=True) as bar:
            bar.update(5, description="x")
            bar.close()

        assert capsys.readouterr().err == ""


class TestFallbackPresentationService:
    @pytest.fixture
    def service(self):
        return logging_service.FallbackPresentationService()

    def test_messages_use_status_icons(self, service, capsys):
        service.print_success("ok")
        service.print_info("info")
        service.print_warning("cuidado")
        service.print_error("fallo")
        service.print("a", "b", sep="-")

        captured = capsys.readouterr()
        assert captured.out.splitlines() == [
            "✅ ok",
            "ℹ️ info",
            "⚠️ cuidado",
            "a-b",
        ]
        assert captured.err.splitlines() == ["❌ fallo"]

    def test_table_prints_title_headers_and_rows(self, service, capsys):
        table = service.create_table("Métricas", columns=[{"header": "Nombre"}, {"header": "CC"}])
        table["rows"] = [["f", 3], ["g", 12]]

        service.print_table(table)

        assert capsys.readouterr().out.splitlines() == [
            "",
            "Métricas",
            "========",
            "Nombre | CC",
            "-----------",
            "f | 3",
            "g | 12",
        ]

    def test_empty_untitled_table_prints_nothing(self, service, capsys):
        service.print_table(service.create_table())

        assert capsys.readouterr().out == ""

    def test_panel_with_and_without_title(self, service, capsys):
        service.print_panel(service.create_panel("contenido", title="Resumen"))
        service.print_panel(service.create_panel("solo"))

        assert capsys.readouterr().out.splitlines() == [
            "",
            "Resumen",
            "=======",
            "contenido",
            "solo",
        ]


class TestRichPresentationService:
    def test_messages_tables_and_panels_render_to_console(self):
        from io import StringIO

        from rich.console import Console

        output = StringIO()
        errors = StringIO()
        service = logging_service.RichPresentationService(
            Console(file=output, width=80, color_system=None),
            error_console=Console(file=errors, width=80, color_system=None),
        )

        service.print_success("ok")
        service.print_info("info")
        service.print_warning("cuidado")
        service.print_error("fallo")
        table = service.create_table("Tabla")
        table.add_column("Nombre")
        table.add_row("fila")
        service.print_table(table)
        service.print_panel(service.create_panel("contenido", title="Panel"))
        service.print("libre")

        text = output.getvalue()
        for expected in ("✅ ok", "ℹ️ info", "⚠️ cuidado", "Tabla", "fila", "Panel"):
            assert expected in text
        assert "contenido" in text and "libre" in text
        assert "fallo" not in text
        assert errors.getvalue().strip() == "❌ fallo"

    def test_errors_go_to_stderr_by_default(self, capsys):
        from rich.console import Console

        service = logging_service.RichPresentationService(
            Console(file=sys.stdout, color_system=None)
        )
        service.print_info("info")
        service.print_error("fallo")

        captured = capsys.readouterr()
        assert "info" in captured.out and "fallo" not in captured.out
        assert "❌ fallo" in captured.err

    def test_default_consoles_target_stdout_and_stderr(self):
        service = logging_service.RichPresentationService()

        assert service.console.stderr is False
        assert service.error_console.stderr is True


class TestPresentationServiceSelection:
    @pytest.fixture(autouse=True)
    def isolated_service(self, monkeypatch):
        monkeypatch.setattr(logging_service, "_presentation_service", None)

    def test_without_rich_uses_fallback(self):
        service = logging_service.configure_presentation_service(prefer_rich=False)

        assert isinstance(service, logging_service.FallbackPresentationService)
        assert logging_service.get_presentation_service() is service

    def test_get_creates_rich_service_lazily(self):
        service = logging_service.get_presentation_service()

        assert isinstance(service, logging_service.RichPresentationService)
        assert logging_service.get_presentation_service() is service


def test_configure_progress_bars_replaces_global_manager(monkeypatch):
    monkeypatch.setattr(logging_service, "_progress_manager", logging_service._progress_manager)

    logging_service.configure_progress_bars(prefer_rich=False, prefer_tqdm=False)

    manager = logging_service.get_progress_manager()
    assert (manager.prefer_rich, manager.prefer_tqdm) == (False, False)


def test_logging_config_falls_back_to_defaults_without_config_service(monkeypatch):
    monkeypatch.setitem(sys.modules, "pypex.services.config_service", None)

    config = logging_service._get_logging_config()

    assert config["console_level"] == logging.INFO
    assert config["file_level"] == logging.DEBUG
    assert "%(message)s" in config["format"]


def test_get_logger_returns_cached_instance():
    assert get_logger("pypex.tests.logging.cached") is get_logger("pypex.tests.logging.cached")


@pytest.mark.usefixtures("clean_logging_state")
def test_without_rich_console_handler_uses_full_format(monkeypatch):
    monkeypatch.setattr(logging_service, "_RICH_AVAILABLE", False)
    logger = logging.getLogger("external.tests.plain_handler")

    try:
        logging_service._configure_direct_logger(logger)

        (handler,) = logger.handlers
        assert type(handler) is logging.StreamHandler
        assert handler.stream is sys.stderr
        assert handler.formatter is not None
        assert "%(levelname)s" in handler.formatter._fmt
    finally:
        logging_service._close_handlers(logger)
