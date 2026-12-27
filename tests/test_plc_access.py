"""Access to a real controller: off unless the person starting the server
turns it on, and control only with the operator's passphrase."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import plc_access
from mcptoolkit_for_codesys.ipc import IpcClient
from mcptoolkit_for_codesys.schemas import Result
from mcptoolkit_for_codesys.server import _build_parser, _plc_policy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import _codesys_helpers as h  # noqa: E402

PASSPHRASE = "correct horse battery"


class TestWhatAnOpNeeds:
    def test_ops_that_change_a_controller_need_control(self):
        for op in ("online.start", "online.stop", "online.reset", "online.write",
                   "online.force", "online.unforce_all", "online.single_cycle",
                   "online.create_boot", "online.source_download", "online.step",
                   "online.set_breakpoint", "online.clear_breakpoint"):
            assert h.plc_need(op, {}) == "control", op

    def test_ops_that_read_need_monitor(self):
        for op in ("online.read", "online.state", "online.watch", "online.snapshot",
                   "online.forced", "online.device_log", "device.scan_network"):
            assert h.plc_need(op, {}) == "monitor", op

    def test_ops_that_stay_in_the_project_need_nothing(self):
        for op in ("pou.set_text", "build.build", "project.save", "online.logout",
                   "device.set_communication", "visu.create"):
            assert h.plc_need(op, {}) is None, op

    def test_a_login_that_can_download_needs_control(self):
        assert h.plc_need("online.login", {}) == "control"
        assert h.plc_need("online.login", {"mode": "try"}) == "control"
        assert h.plc_need("online.login", {"mode": "keep"}) == "monitor"
        assert h.plc_need("online.login", {"mode": "keep", "delete_foreign_apps": True}) == "control"
        assert h.plc_need("online.login", {"mode": "keep", "setup_initial_user": True}) == "control"

    def test_every_online_op_of_the_watcher_is_classified(self):
        handlers = Path(__file__).resolve().parent.parent / "scripts" / "handlers"
        import re
        ops = set()
        for f in handlers.glob("*.py"):
            ops |= set(re.findall(r'handler\("(online\.[a-z_]+)"\)', f.read_text(encoding="utf-8")))
        assert len(ops) > 20
        unclassified = [op for op in ops
                        if h.plc_need(op, {}) is None
                        and op not in ("online.logout", "online.test")]
        assert unclassified == []


class TestTheLevelSentWithACommand:
    @pytest.mark.parametrize("args", [
        None, {}, {"_plc": "control"}, {"_plc": {"level": "root"}}, {"_plc": {}},
        {"_plc": ["control"]},
    ])
    def test_anything_missing_or_odd_is_simulation(self, args):
        assert h.plc_stamp(args) == ("simulation", [])

    def test_a_proper_stamp_is_read(self):
        assert h.plc_stamp({"_plc": {"level": "control", "allow": ["PLC_Line1 ", ""]}}) == (
            "control", ["plc_line1"])


class TestTheDecision:
    NAMES = ["PLC_Line1", "0301.A000.2DDC"]

    def test_simulation_is_never_refused(self):
        assert h.plc_refusal("online.start", "control", "simulation", True, self.NAMES, []) is None

    def test_the_default_refuses_a_real_controller(self):
        code, text = h.plc_refusal("online.read", "monitor", "simulation", False, self.NAMES, [])
        assert code == "level"
        assert "simulation only" in text and "PLC_Line1" in text and "--plc-access" in text
        assert "cannot be changed from a tool call" in text

    def test_an_unknown_target_counts_as_real(self):
        assert h.plc_refusal("online.start", "control", "simulation", None, [], [])[0] == "level"

    def test_monitor_reads_but_does_not_change(self):
        assert h.plc_refusal("online.read", "monitor", "monitor", False, self.NAMES, []) is None
        code, text = h.plc_refusal("online.write", "control", "monitor", False, self.NAMES, [])
        assert code == "level" and "not change it" in text

    def test_control_needs_the_controller_named(self):
        assert h.plc_refusal("online.start", "control", "control", False, self.NAMES, [])[0] == "allowlist"
        assert h.plc_refusal("online.start", "control", "control", False, self.NAMES,
                             ["other"])[0] == "allowlist"
        assert h.plc_refusal("online.start", "control", "control", False, self.NAMES,
                             ["plc_line1"]) is None
        assert h.plc_refusal("online.start", "control", "control", False, self.NAMES,
                             ["0301.a000.2ddc"]) is None

    def test_a_list_of_controllers_also_limits_reading(self):
        assert h.plc_refusal("online.read", "monitor", "monitor", False, self.NAMES,
                             ["other"])[0] == "allowlist"


class TestThePassphrase:
    def test_it_is_stored_as_a_salted_hash(self, tmp_path):
        path = plc_access.set_passphrase(PASSPHRASE, tmp_path / "op.json")
        stored = path.read_text(encoding="utf-8")
        assert PASSPHRASE not in stored
        assert set(json.loads(stored)) == {"salt", "iterations", "hash"}
        assert plc_access.check_passphrase(PASSPHRASE, path) is True
        assert plc_access.check_passphrase(PASSPHRASE + "x", path) is False
        assert plc_access.check_passphrase("", path) is False

    def test_a_short_one_is_refused(self, tmp_path):
        with pytest.raises(ValueError):
            plc_access.set_passphrase("short", tmp_path / "op.json")

    def test_no_file_or_a_broken_file_means_no_passphrase(self, tmp_path):
        assert plc_access.check_passphrase(PASSPHRASE, tmp_path / "none.json") is False
        (tmp_path / "bad.json").write_text("{", encoding="utf-8")
        assert plc_access.has_passphrase(tmp_path / "bad.json") is False

    def test_the_command_line_wants_a_person_at_a_keyboard(self, monkeypatch, tmp_path, capsys):
        monkeypatch.setenv("MCPTOOLKIT_OPERATOR_FILE", str(tmp_path / "op.json"))

        class Piped:
            def isatty(self):
                return False

        monkeypatch.setattr(sys, "stdin", Piped())
        assert plc_access.operator_cli(["set-passphrase"]) == 1
        assert "does not accept input from a program" in capsys.readouterr().out
        assert not (tmp_path / "op.json").exists()
        assert plc_access.operator_cli(["status"]) == 0
        assert "not set" in capsys.readouterr().out


def _denied(need="control", reason="level", controller=("PLC_Line1", "0301")):
    return Result(id="x", status="error", error_kind=plc_access.DENIED, error="refused.",
                  data={"need": need, "reason": reason, "controller": list(controller),
                        "application": "PLC_Line1/Application"})


def _policy(tmp_path, answers, level="control", allow=("plc_line1",), minutes=15.0, now=None):
    file = tmp_path / "op.json"
    plc_access.set_passphrase(PASSPHRASE, file)
    asked = []

    def ask(question):
        asked.append(question)
        return answers.pop(0) if answers else None

    policy = plc_access.PlcPolicy(level=level, allow=list(allow), unlock_minutes=minutes, ask=ask,
                                  passphrase_file=file, audit_file=tmp_path / "audit.log",
                                  clock=(lambda: now[0]) if now else (lambda: 100.0))
    return policy, asked


class TestThePolicy:
    def test_the_default_is_simulation(self):
        assert plc_access.PlcPolicy().stamp() == {"level": "simulation", "allow": []}
        assert plc_access.parse_level(None, None) == "simulation"
        assert plc_access.parse_level(None, "nonsense") == "simulation"
        assert plc_access.parse_level("monitor", "control") == "monitor"
        assert plc_access.parse_allowed(None, "A, b;a") == ["a", "b"]

    def test_the_server_options(self, tmp_path, monkeypatch):
        for name in ("MCPTOOLKIT_PLC_ACCESS", "MCPTOOLKIT_ALLOWED_PLCS", "MCPTOOLKIT_UNLOCK_MINUTES"):
            monkeypatch.delenv(name, raising=False)
        args = _build_parser().parse_args(["--workdir", str(tmp_path)])
        assert _plc_policy(args).stamp() == {"level": "simulation", "allow": []}
        args = _build_parser().parse_args(["--workdir", str(tmp_path), "--plc-access", "monitor",
                                           "--allow-plc", "PLC_Line1"])
        assert _plc_policy(args).stamp() == {"level": "monitor", "allow": ["plc_line1"]}

    def test_control_is_sent_as_monitor_until_the_operator_approved(self, tmp_path):
        policy, asked = _policy(tmp_path, [PASSPHRASE])
        assert policy.stamp()["level"] == "monitor"
        assert policy.wants_operator(_denied()) is True
        assert asyncio.run(policy.ask_operator("online.start", _denied())) is None
        assert policy.stamp()["level"] == "control"
        assert "online.start" in asked[0] and "PLC_Line1" in asked[0] and "REAL controller" in asked[0]
        log = (tmp_path / "audit.log").read_text(encoding="utf-8")
        assert '"operator": "approved"' in log and PASSPHRASE not in log

    def test_the_approval_runs_out(self, tmp_path):
        now = [100.0]
        policy, _ = _policy(tmp_path, [PASSPHRASE], minutes=1.0, now=now)
        asyncio.run(policy.ask_operator("online.start", _denied()))
        assert policy.stamp()["level"] == "control"
        now[0] += 61.0
        assert policy.stamp()["level"] == "monitor"

    def test_zero_minutes_allows_one_call(self, tmp_path):
        policy, _ = _policy(tmp_path, [PASSPHRASE], minutes=0)
        asyncio.run(policy.ask_operator("online.start", _denied()))
        assert policy.stamp()["level"] == "control"
        assert policy.stamp()["level"] == "monitor"

    def test_a_wrong_passphrase_or_a_closed_window_does_not_unlock(self, tmp_path):
        policy, _ = _policy(tmp_path, ["wrong", None])
        assert "wrong" in asyncio.run(policy.ask_operator("online.start", _denied()))
        assert "did not approve" in asyncio.run(policy.ask_operator("online.start", _denied()))
        assert policy.stamp()["level"] == "monitor"

    def test_three_wrong_passphrases_block_asking(self, tmp_path):
        policy, asked = _policy(tmp_path, ["a", "b", "c", PASSPHRASE])
        for _ in range(3):
            asyncio.run(policy.ask_operator("online.start", _denied()))
        assert "blocked" in asyncio.run(policy.ask_operator("online.start", _denied()))
        assert len(asked) == 3 and policy.stamp()["level"] == "monitor"

    def test_the_operator_is_not_asked_for_what_cannot_be_allowed(self, tmp_path):
        policy, asked = _policy(tmp_path, [PASSPHRASE], allow=())
        assert "--allow-plc" in asyncio.run(policy.ask_operator("online.start", _denied()))
        policy, asked2 = _policy(tmp_path, [PASSPHRASE], allow=("other",))
        assert "not one of the controllers" in asyncio.run(policy.ask_operator("online.start", _denied()))
        policy3 = plc_access.PlcPolicy(level="control", allow=["plc_line1"],
                                       passphrase_file=tmp_path / "missing.json",
                                       ask=lambda q: asked.append(q) or PASSPHRASE)
        assert "set-passphrase" in asyncio.run(policy3.ask_operator("online.start", _denied()))
        assert asked == [] and asked2 == []

    def test_the_operator_is_asked_only_at_the_control_level(self, tmp_path):
        monitor, _ = _policy(tmp_path, [], level="monitor")
        assert monitor.wants_operator(_denied()) is False
        control, _ = _policy(tmp_path, [])
        assert control.wants_operator(_denied(reason="allowlist")) is False
        assert control.wants_operator(_denied(need="monitor")) is False
        assert control.wants_operator(Result(id="x", status="ok")) is False


class TestTheIpcClient:
    def _client(self, tmp_path, results):
        client = IpcClient(workdir=tmp_path)
        sent = []

        async def once(op, args, timeout_s):
            sent.append(args)
            return results.pop(0)

        client._call_once = once
        return client, sent

    def test_without_a_policy_no_level_is_sent_and_a_callers_own_is_dropped(self, tmp_path):
        client, sent = self._client(tmp_path, [Result(id="x", status="ok")])
        asyncio.run(client.call("online.start", {"_plc": {"level": "control"}, "confirm": True}))
        assert sent == [{"confirm": True}]

    def test_the_policy_overrides_what_a_caller_sends(self, tmp_path):
        client, sent = self._client(tmp_path, [Result(id="x", status="ok")])
        client.plc_policy = plc_access.PlcPolicy(level="monitor")
        asyncio.run(client.call("online.read", {"_plc": {"level": "control", "allow": ["x"]}}))
        assert sent[0]["_plc"] == {"level": "monitor", "allow": []}

    def test_an_approved_call_is_sent_again_at_the_control_level(self, tmp_path):
        client, sent = self._client(tmp_path, [_denied(), Result(id="y", status="ok")])
        client.plc_policy, _ = _policy(tmp_path, [PASSPHRASE])
        out = asyncio.run(client.call("online.start", {"confirm": True}))
        assert out.status == "ok"
        assert [a["_plc"]["level"] for a in sent] == ["monitor", "control"]

    def test_a_declined_call_is_not_sent_again(self, tmp_path):
        client, sent = self._client(tmp_path, [_denied()])
        client.plc_policy, _ = _policy(tmp_path, [None])
        out = asyncio.run(client.call("online.start", {"confirm": True}))
        assert out.error_kind == plc_access.DENIED and "did not approve" in out.error
        assert len(sent) == 1
