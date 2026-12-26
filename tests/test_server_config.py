"""Tests for the server's CLI/env configuration layer.

The precedence chain is documented as: command-line flag > environment
variable > built-in default. These tests pin that chain so a refactor
can't silently change how a deployment is configured.
"""
from __future__ import annotations

import argparse
import json

import pytest

from mcptoolkit_for_codesys.server import (
    DEFAULT_HEADLESS_STARTUP_TIMEOUT_S,
    DEFAULT_STARTUP_TIMEOUT_S,
    _build_parser,
    _env_startup_timeout,
    _resolve_startup_timeout,
    _resolve_timeout_scale,
    _timeout_envelope,
)


class TestStartupTimeout:
    def test_default_is_90_seconds(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("MCPTOOLKIT_STARTUP_TIMEOUT", raising=False)
        assert _resolve_startup_timeout(None, headless=False) == DEFAULT_STARTUP_TIMEOUT_S

    def test_headless_default_is_longer(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("MCPTOOLKIT_STARTUP_TIMEOUT", raising=False)
        timeout = _resolve_startup_timeout(None, headless=True)
        assert timeout == DEFAULT_HEADLESS_STARTUP_TIMEOUT_S
        assert timeout > DEFAULT_STARTUP_TIMEOUT_S

    def test_headless_default_covers_the_measured_cold_start(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # A cold headless start on SP22 was measured at ~110 s.
        monkeypatch.delenv("MCPTOOLKIT_STARTUP_TIMEOUT", raising=False)
        assert _resolve_startup_timeout(None, headless=True) >= 110

    def test_env_var_overrides_default(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("MCPTOOLKIT_STARTUP_TIMEOUT", "300")
        assert _env_startup_timeout() == 300.0
        assert _resolve_startup_timeout(None, headless=False) == 300.0
        assert _resolve_startup_timeout(None, headless=True) == 300.0

    def test_flag_overrides_env_var(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("MCPTOOLKIT_STARTUP_TIMEOUT", "300")
        args = _build_parser().parse_args(["--startup-timeout", "240"])
        assert _resolve_startup_timeout(args.startup_timeout, headless=False) == 240.0

    def test_invalid_env_var_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("MCPTOOLKIT_STARTUP_TIMEOUT", "not-a-number")
        assert _env_startup_timeout() is None
        assert _resolve_startup_timeout(None, headless=False) == DEFAULT_STARTUP_TIMEOUT_S

    def test_non_positive_env_var_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("MCPTOOLKIT_STARTUP_TIMEOUT", "0")
        assert _env_startup_timeout() is None

    def test_non_positive_flag_is_rejected(self):
        with pytest.raises(SystemExit):
            _build_parser().parse_args(["--startup-timeout", "0"])
        with pytest.raises(SystemExit):
            _build_parser().parse_args(["--startup-timeout", "-5"])

    def test_non_numeric_flag_is_rejected(self):
        with pytest.raises(SystemExit):
            _build_parser().parse_args(["--startup-timeout", "soon"])


class TestHeadlessFlag:
    def test_headless_defaults_off(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("MCPTOOLKIT_HEADLESS", raising=False)
        assert _build_parser().parse_args([]).headless is False

    def test_headless_flag(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("MCPTOOLKIT_HEADLESS", raising=False)
        assert _build_parser().parse_args(["--headless"]).headless is True


class TestParser:
    def test_parser_is_argparse(self):
        assert isinstance(_build_parser(), argparse.ArgumentParser)


class TestTimeoutScale:
    """One multiplier over every per-op timeout (issue #4).

    The per-op defaults were tuned on a developer workstation. CODESYS in a
    VM, or driving a Keba runtime, is routinely 2-3x slower, and
    `project.open` giving up at its 120 s default is the first wall such a
    user hits. Re-tuning 82 call sites is not the fix; one factor is.
    """

    def test_default_is_unscaled(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("MCPTOOLKIT_TIMEOUT_SCALE", raising=False)
        assert _resolve_timeout_scale(None) == 1.0

    def test_env_var_overrides_default(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("MCPTOOLKIT_TIMEOUT_SCALE", "2.5")
        assert _resolve_timeout_scale(None) == 2.5

    def test_flag_overrides_env_var(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("MCPTOOLKIT_TIMEOUT_SCALE", "2.5")
        assert _resolve_timeout_scale(4.0) == 4.0

    def test_invalid_env_var_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("MCPTOOLKIT_TIMEOUT_SCALE", "soon")
        assert _resolve_timeout_scale(None) == 1.0

    def test_non_positive_env_var_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("MCPTOOLKIT_TIMEOUT_SCALE", "0")
        assert _resolve_timeout_scale(None) == 1.0

    def test_non_positive_flag_is_rejected(self):
        with pytest.raises(SystemExit):
            _build_parser().parse_args(["--timeout-scale", "0"])

    def test_non_numeric_flag_is_rejected(self):
        with pytest.raises(SystemExit):
            _build_parser().parse_args(["--timeout-scale", "later"])

    def test_flag_is_parsed_as_a_float(self):
        args = _build_parser().parse_args(["--timeout-scale", "2.5"])
        assert args.timeout_scale == 2.5


class TestTimeoutEnvelope:
    """What a tool call is told when the watcher never answered it."""

    def test_an_ordinary_timeout_stays_an_ipc_timeout(self):
        diag = {"watcher_pid": 1, "liveness": "healthy", "dialogs": []}
        envelope = json.loads(_timeout_envelope("No result for op after 15.0s", diag))
        assert envelope["status"] == "error"
        assert envelope["error_kind"] == "IpcTimeout"
        assert envelope["error"] == "No result for op after 15.0s"
        assert envelope["hang_diagnosis"] == diag

    def test_a_watcher_that_never_started_is_reported_as_that(self):
        """Not as a slow operation.

        With the UI and no Script Engine, CODESYS stays open, so the calls
        after the first are let through and time out. The op timeout message
        suggests --timeout-scale, which cannot help: nothing was listening.
        """
        diag = {
            "watcher_pid": 1,
            "liveness": "healthy",
            "startup_problem": "watcher did not signal ready within 90s. The "
                               "CODESYS Script Engine is not installed.",
        }
        envelope = json.loads(_timeout_envelope(
            "No result for op after 15.0s. Scale every timeout with "
            "--timeout-scale.", diag,
        ))
        assert envelope["status"] == "error"
        assert envelope["error"] == diag["startup_problem"]
        assert "--timeout-scale" not in envelope["error"]
        assert "startup problem" in envelope["advice"]
        assert envelope["hang_diagnosis"] == diag
