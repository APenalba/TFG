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
    assert get_logger("pypex.tests.logging").propagate is False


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
    get_config().reset_for_testing()
    logging_service._active_log_file = None
    yield
    for name in list(logging_service._loggers):
        if name not in saved_loggers:
            for handler in logging_service._loggers[name].handlers[:]:
                logging_service._loggers[name].removeHandler(handler)
                handler.close()
            del logging_service._loggers[name]
    for logger in saved_loggers.values():
        logging_service._configure_logger_handlers(logger, None)
    logging_service._active_log_file = None
    get_config().reset_for_testing()


def _new_logger(name):
    return get_logger(f"pypex.tests.logging.{name}")


@pytest.mark.usefixtures("clean_logging_state")
class TestConfigureLogging:
    def test_int_levels(self):
        logger = _new_logger("int")

        configure_logging(console_level=logging.WARNING, file_level=logging.DEBUG)

        assert logger.level == logging.WARNING  # sin archivo solo cuenta la consola
        assert get_config().get("logging.console_level") == logging.WARNING

    def test_string_levels_use_min_with_log_file(self, tmp_path):
        logger = _new_logger("str")

        configure_logging(console_level="ERROR", file_level="INFO", log_file=tmp_path / "a.log")

        assert logger.level == logging.INFO
        console, file_handler = logger.handlers
        assert console.level == logging.ERROR
        assert file_handler.level == logging.INFO

    def test_mixed_int_and_string_levels(self, tmp_path):
        logger = _new_logger("mixed")

        configure_logging(
            console_level=logging.DEBUG, file_level="INFO", log_file=tmp_path / "a.log"
        )

        assert logger.level == logging.DEBUG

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

        for logger in (existing, created_later):
            assert logger.level == logging.DEBUG
            assert [type(h) for h in logger.handlers][-1] is logging.FileHandler
            assert logger.handlers[0].level == logging.ERROR

    def test_format_is_persisted(self):
        configure_logging(log_format="%(message)s")

        assert get_config().get("logging.format") == "%(message)s"

    def test_reconfiguration_closes_file_handlers(self, tmp_path):
        logger = _new_logger("close")
        configure_logging(log_file=tmp_path / "one.log")
        old_handler = logger.handlers[-1]
        assert isinstance(old_handler, logging.FileHandler)

        configure_logging(log_file=tmp_path / "two.log")

        assert old_handler.stream is None  # cerrado
        assert old_handler not in logger.handlers
        assert [h.baseFilename for h in logger.handlers if isinstance(h, logging.FileHandler)] == [
            str(tmp_path / "two.log")
        ]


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
