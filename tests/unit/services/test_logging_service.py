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
