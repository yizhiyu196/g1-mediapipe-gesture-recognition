"""验证 G1 预置动作模块的白名单和安全保护。"""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
import socket
import unittest

from g1_robot_action import (
    ACTION_DEFINITIONS,
    G1ActionError,
    RELEASE_ACTION_ID,
    RESULT_MARKER,
    _build_remote_program,
    extract_action_entries,
    main,
    parse_remote_result,
    process_action_lock,
    validate_action_entries,
)


def make_action_payload() -> list[list[list[dict[str, object]]]]:
    """构造与实机相同层级的最小动作列表。"""
    entries = [
        {"id": RELEASE_ACTION_ID, "name": "release_arm"},
        *[
            {"id": definition.action_id, "name": definition.firmware_name}
            for definition in ACTION_DEFINITIONS.values()
        ],
    ]
    return [[entries]]


class ActionListTests(unittest.TestCase):
    def test_extracts_nested_action_entries(self) -> None:
        entries = extract_action_entries(make_action_payload())
        self.assertEqual(entries[25], "wave_under_head")
        self.assertEqual(entries[99], "release_arm")

    def test_accepts_exact_firmware_whitelist(self) -> None:
        entries = validate_action_entries(make_action_payload())
        self.assertEqual(len(entries), 4)

    def test_rejects_changed_firmware_mapping(self) -> None:
        payload = make_action_payload()
        payload[0][0][1]["name"] = "unexpected_wave"
        with self.assertRaisesRegex(G1ActionError, "动作白名单校验失败"):
            validate_action_entries(payload)


class RemoteProgramTests(unittest.TestCase):
    def test_status_program_never_executes_action(self) -> None:
        source = _build_remote_program(None)
        self.assertIn("GetActionList", source)
        self.assertNotIn("ExecuteAction", source)

    def test_action_program_contains_only_selected_and_release_ids(self) -> None:
        source = _build_remote_program(ACTION_DEFINITIONS["wave"])
        self.assertIn("'gesture': 'wave'", source)
        self.assertIn("REQUIRE_MODE_READY = True", source)
        self.assertIn("for mode_attempt in range(mode_attempts)", source)
        self.assertIn(
            "if EXPECTED_ACTION is not None and REQUIRE_MODE_READY and not mode_ready",
            source,
        )
        self.assertIn("ExecuteAction(EXPECTED_ACTION[\"id\"])", source)
        self.assertIn("ExecuteAction(RELEASE_ID)", source)

    def test_session_action_uses_startup_mode_preflight(self) -> None:
        source = _build_remote_program(
            ACTION_DEFINITIONS["heart"],
            require_mode_ready=False,
        )
        self.assertIn("REQUIRE_MODE_READY = False", source)
        self.assertIn(
            "mode_attempts = 3 if EXPECTED_ACTION is None or REQUIRE_MODE_READY else 1",
            source,
        )

    def test_release_program_executes_only_release_action(self) -> None:
        source = _build_remote_program(None, release_only=True)
        self.assertIn("OPERATION = 'release'", source)
        self.assertIn("action_client.ExecuteAction(RELEASE_ID)", source)
        self.assertNotIn("EXPECTED_ACTION[\"id\"]", source)

    def test_parses_result_after_sdk_log_lines(self) -> None:
        payload = {"ok": True, "action_list": make_action_payload()}
        stdout = "SDK log\n" + RESULT_MARKER + json.dumps(payload) + "\n"
        self.assertEqual(parse_remote_result(stdout), payload)

    def test_rejects_output_without_result_marker(self) -> None:
        with self.assertRaisesRegex(G1ActionError, "没有返回可解析"):
            parse_remote_result("SDK log only")


class ExecutionLockTests(unittest.TestCase):
    def test_rejects_second_process_lock(self) -> None:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()

        with process_action_lock(port):
            with self.assertRaisesRegex(G1ActionError, "另一个 G1 动作进程"):
                with process_action_lock(port):
                    self.fail("第二个执行锁不应成功")


class CommandLineSafetyTests(unittest.TestCase):
    def run_main_silently(self, argv: list[str]) -> int:
        """执行预期失败的参数检查，同时抑制测试日志噪声。"""
        with redirect_stdout(StringIO()):
            return main(argv)

    def test_action_requires_execute_flag(self) -> None:
        self.assertEqual(self.run_main_silently(["--action", "wave"]), 2)

    def test_action_requires_motion_mode_confirmation(self) -> None:
        self.assertEqual(
            self.run_main_silently(["--action", "wave", "--execute"]),
            2,
        )

    def test_status_rejects_execution_confirmation(self) -> None:
        self.assertEqual(self.run_main_silently(["--execute"]), 2)


if __name__ == "__main__":
    unittest.main()
