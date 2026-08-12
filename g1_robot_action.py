"""通过 G1 官方手臂动作服务执行受限的预置动作。"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import socket
import subprocess
import threading
from typing import Any, Iterator, Mapping, Sequence

from g1_camera_source import (
    DEFAULT_ASKPASS_PATH,
    DEFAULT_CONNECTION_FILE,
    G1ConnectionSettings,
    _build_openssh_command,
    _build_openssh_environment,
    load_connection_settings,
)


DEFAULT_G1_HOST = "192.168.10.98"
DEFAULT_NETWORK_INTERFACE = "eth0"
DEFAULT_LOCK_PORT = 47825
RESULT_MARKER = "G1_ACTION_RESULT="


@dataclass(frozen=True)
class ActionDefinition:
    """描述一个允许执行的手势动作及其固件映射。"""

    gesture: str
    action_id: int
    firmware_name: str
    release_after_seconds: float


ACTION_DEFINITIONS: Mapping[str, ActionDefinition] = {
    "wave": ActionDefinition(
        gesture="wave",
        action_id=25,
        firmware_name="wave_under_head",
        release_after_seconds=4.0,
    ),
    "handshake": ActionDefinition(
        gesture="handshake",
        action_id=27,
        firmware_name="shake_hand",
        release_after_seconds=2.5,
    ),
    "heart": ActionDefinition(
        gesture="heart",
        action_id=20,
        firmware_name="make_heart_with_both_hands",
        release_after_seconds=2.5,
    ),
}
RELEASE_ACTION_ID = 99
RELEASE_ACTION_NAME = "release_arm"


class G1ActionError(RuntimeError):
    """表示动作查询、校验或执行没有安全完成。"""


def extract_action_entries(payload: Any) -> dict[int, str]:
    """从固件的嵌套动作列表中提取动作编号和名称。"""
    entries: dict[int, str] = {}

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            action_id = value.get("id")
            name = value.get("name")
            if isinstance(action_id, int) and isinstance(name, str):
                entries[action_id] = name
            for child in value.values():
                visit(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                visit(child)

    visit(payload)
    return entries


def validate_action_entries(payload: Any) -> dict[int, str]:
    """确认实机动作列表与项目白名单完全一致。"""
    entries = extract_action_entries(payload)
    expected = {
        definition.action_id: definition.firmware_name
        for definition in ACTION_DEFINITIONS.values()
    }
    expected[RELEASE_ACTION_ID] = RELEASE_ACTION_NAME

    mismatches = [
        f"ID {action_id}: 期望 {name}，实机为 {entries.get(action_id)!r}"
        for action_id, name in expected.items()
        if entries.get(action_id) != name
    ]
    if mismatches:
        raise G1ActionError("动作白名单校验失败：" + "；".join(mismatches))
    return entries


def _build_remote_program(
    action: ActionDefinition | None,
    release_only: bool = False,
    require_mode_ready: bool = True,
) -> str:
    """生成在 G1 PC2 上运行的查询或单动作程序。"""
    if action is not None and release_only:
        raise ValueError("普通动作和仅复位模式不能同时启用。")
    operation = "release" if release_only else ("status" if action is None else "execute")
    action_literal = "None"
    execution_source = '''\
result["ok"] = True
emit(result)
raise SystemExit(0)
'''
    if release_only:
        execution_source = '''\
release_code = action_client.ExecuteAction(RELEASE_ID)
result["release_code"] = release_code
result["ok"] = release_code == 0
if release_code != 0:
    result["error"] = "固件拒绝释放手臂"
emit(result)
raise SystemExit(0 if result["ok"] else 24)
'''
    elif action is not None:
        action_literal = repr(
            {
                "gesture": action.gesture,
                "id": action.action_id,
                "name": action.firmware_name,
                "release_after": action.release_after_seconds,
            }
        )
        execution_source = '''\
result["gesture"] = EXPECTED_ACTION["gesture"]
result["action_id"] = EXPECTED_ACTION["id"]
execute_requested = False
try:
    execute_requested = True
    execute_code = action_client.ExecuteAction(EXPECTED_ACTION["id"])
    result["execute_code"] = execute_code
    if execute_code != 0:
        result["error"] = "固件拒绝执行动作"
    else:
        time.sleep(EXPECTED_ACTION["release_after"])
        result["ok"] = True
finally:
    if execute_requested:
        try:
            release_code = action_client.ExecuteAction(RELEASE_ID)
            result["release_code"] = release_code
            if release_code != 0:
                result["error"] = "固件拒绝释放手臂"
                result["ok"] = False
        except Exception as release_error:
            result["release_error"] = type(release_error).__name__ + ": " + str(release_error)
            result["ok"] = False

emit(result)
raise SystemExit(0 if result["ok"] else 23)
'''

    return f'''\
import json
import time
from unitree_sdk2py.core.channel import ChannelFactoryInitialize
from unitree_sdk2py.comm.motion_switcher.motion_switcher_client import MotionSwitcherClient
from unitree_sdk2py.g1.arm.g1_arm_action_client import G1ArmActionClient

RESULT_MARKER = {RESULT_MARKER!r}
OPERATION = {operation!r}
EXPECTED_ACTION = {action_literal}
REQUIRE_MODE_READY = {require_mode_ready!r}
RELEASE_ID = {RELEASE_ACTION_ID!r}
RELEASE_NAME = {RELEASE_ACTION_NAME!r}


def collect_entries(value, result):
    if isinstance(value, dict):
        action_id = value.get("id")
        name = value.get("name")
        if isinstance(action_id, int) and isinstance(name, str):
            result[action_id] = name
        for child in value.values():
            collect_entries(child, result)
    elif isinstance(value, (list, tuple)):
        for child in value:
            collect_entries(child, result)


def emit(result):
    print(RESULT_MARKER + json.dumps(result, ensure_ascii=True), flush=True)


ChannelFactoryInitialize(0, {DEFAULT_NETWORK_INTERFACE!r})
result = {{"ok": False, "operation": OPERATION}}

mode_client = MotionSwitcherClient()
mode_client.SetTimeout(2.0)
mode_client.Init()
mode_samples = []
mode_ready = False
mode_attempts = 3 if EXPECTED_ACTION is None or REQUIRE_MODE_READY else 1
for mode_attempt in range(mode_attempts):
    mode_code, mode_data = mode_client.CheckMode()
    mode_samples.append({{"code": mode_code, "data": mode_data}})
    if mode_code == 0 and isinstance(mode_data, dict) and mode_data.get("name") == "ai":
        mode_ready = True
        break
    if mode_attempt < mode_attempts - 1:
        time.sleep(0.4)
result["motion_switcher_code"] = mode_code
result["motion_switcher"] = mode_data
result["motion_switcher_samples"] = mode_samples
result["motion_switcher_ready"] = mode_ready

action_client = G1ArmActionClient()
action_client.SetTimeout(10.0)
action_client.Init()
list_code, action_list = action_client.GetActionList()
result["action_list_code"] = list_code
result["action_list"] = action_list

entries = {{}}
collect_entries(action_list, entries)
result["available_actions"] = entries

if EXPECTED_ACTION is not None and REQUIRE_MODE_READY and not mode_ready:
    result["error"] = "主运动服务未稳定进入可执行预置动作的 ai 模式"
    emit(result)
    raise SystemExit(20)
if list_code != 0:
    result["error"] = "读取动作列表失败"
    emit(result)
    raise SystemExit(21)

required = {{
    {RELEASE_ACTION_ID!r}: {RELEASE_ACTION_NAME!r},
    {ACTION_DEFINITIONS['wave'].action_id!r}: {ACTION_DEFINITIONS['wave'].firmware_name!r},
    {ACTION_DEFINITIONS['handshake'].action_id!r}: {ACTION_DEFINITIONS['handshake'].firmware_name!r},
    {ACTION_DEFINITIONS['heart'].action_id!r}: {ACTION_DEFINITIONS['heart'].firmware_name!r},
}}
for action_id, name in required.items():
    if entries.get(action_id) != name:
        result["error"] = "实机动作列表与项目白名单不一致"
        result["mismatch_id"] = action_id
        result["expected_name"] = name
        result["actual_name"] = entries.get(action_id)
        emit(result)
        raise SystemExit(22)

result["whitelist_verified"] = True
{execution_source}
'''


def build_remote_command(
    action: ActionDefinition | None,
    timeout_seconds: float,
    release_only: bool = False,
    require_mode_ready: bool = True,
) -> str:
    """把远程程序编码为不依赖临时文件的 SSH 命令。"""
    encoded = base64.b64encode(
        _build_remote_program(
            action,
            release_only=release_only,
            require_mode_ready=require_mode_ready,
        ).encode("utf-8")
    ).decode("ascii")
    timeout_value = max(1, int(round(timeout_seconds)))
    return (
        f"timeout {timeout_value} python3 -c \"import base64;"
        f"exec(compile(base64.b64decode('{encoded}'),"
        "'<g1_action>','exec'))\""
    )


def parse_remote_result(stdout: str) -> dict[str, Any]:
    """从可能混有 SDK 日志的输出中解析最终结果。"""
    for line in reversed(stdout.splitlines()):
        if line.startswith(RESULT_MARKER):
            payload = line[len(RESULT_MARKER) :]
            result = json.loads(payload)
            if not isinstance(result, dict):
                break
            return result
    raise G1ActionError("G1 没有返回可解析的动作结果。")


@contextmanager
def process_action_lock(port: int = DEFAULT_LOCK_PORT) -> Iterator[None]:
    """使用本机回环端口阻止多个动作进程同时运行。"""
    lock_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock_socket.bind(("127.0.0.1", port))
        lock_socket.listen(1)
    except OSError as exc:
        lock_socket.close()
        raise G1ActionError("已有另一个 G1 动作进程正在运行。") from exc
    try:
        yield
    finally:
        lock_socket.close()


class G1RemoteActionClient:
    """通过 SSH 调用机器人本机的官方动作服务。"""

    def __init__(
        self,
        settings: G1ConnectionSettings,
        askpass_path: Path = DEFAULT_ASKPASS_PATH,
        ssh_timeout_seconds: float = 8.0,
        action_timeout_seconds: float = 50.0,
        lock_port: int = DEFAULT_LOCK_PORT,
        require_mode_check: bool = True,
    ) -> None:
        self.settings = settings
        self.askpass_path = askpass_path.resolve()
        self.ssh_timeout_seconds = ssh_timeout_seconds
        self.action_timeout_seconds = action_timeout_seconds
        self.lock_port = lock_port
        self.require_mode_check = require_mode_check
        self._thread_lock = threading.Lock()

    def _run(
        self,
        action: ActionDefinition | None,
        release_only: bool = False,
    ) -> dict[str, Any]:
        remote_command = build_remote_command(
            action,
            self.action_timeout_seconds,
            release_only=release_only,
            require_mode_ready=self.require_mode_check,
        )
        command = _build_openssh_command(
            self.settings,
            remote_command,
            self.ssh_timeout_seconds,
        )
        environment = _build_openssh_environment(self.settings, self.askpass_path)
        total_timeout = self.ssh_timeout_seconds + self.action_timeout_seconds + 8.0
        try:
            process = subprocess.run(
                command,
                env=environment,
                capture_output=True,
                text=True,
                timeout=total_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise G1ActionError("等待 G1 动作服务超时。") from exc

        try:
            result = parse_remote_result(process.stdout)
        except G1ActionError as exc:
            diagnostic = process.stderr.strip() or process.stdout.strip()
            if diagnostic:
                diagnostic = diagnostic[-500:]
            else:
                diagnostic = "没有远程输出"
            raise G1ActionError(
                f"G1 未返回完成回执（SSH 返回码 {process.returncode}）：{diagnostic}"
            ) from exc
        if process.returncode != 0 or not result.get("ok"):
            reason = result.get("error") or process.stderr.strip() or "未知错误"
            raise G1ActionError(f"G1 动作请求失败：{reason}")
        validate_action_entries(result.get("action_list"))
        return result

    def status(self) -> dict[str, Any]:
        """只读查询主运动服务和动作白名单。"""
        return self._run(None)

    def execute_action(self, gesture: str) -> dict[str, Any]:
        """在双重执行锁保护下运行一个白名单动作并自动释放。"""
        try:
            action = ACTION_DEFINITIONS[gesture]
        except KeyError as exc:
            raise G1ActionError(f"动作不在白名单中：{gesture}") from exc

        with self._thread_lock:
            with process_action_lock(self.lock_port):
                return self._run(action)

    def release_arms(self) -> dict[str, Any]:
        """独立发送一次固件手臂释放动作，用于程序退出复位。"""
        with self._thread_lock:
            with process_action_lock(self.lock_port):
                return self._run(None, release_only=True)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="只读检查或手动测试 G1 固件预置动作。"
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_G1_HOST,
        help=f"G1 SSH 地址，默认 {DEFAULT_G1_HOST}",
    )
    parser.add_argument("--user", help="G1 SSH 用户名，默认从连接说明读取")
    parser.add_argument(
        "--connection-file",
        type=Path,
        default=DEFAULT_CONNECTION_FILE,
        help="保存 SSH 连接信息的说明文件",
    )
    parser.add_argument(
        "--action",
        choices=tuple(ACTION_DEFINITIONS),
        help="要手动验证的白名单动作；不提供时只查询状态",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="明确允许发送一次动作命令",
    )
    parser.add_argument(
        "--robot-in-motion-mode",
        action="store_true",
        help="确认机器人已按官方流程进入常规运控模式",
    )
    return parser


def _print_status(result: Mapping[str, Any]) -> None:
    """打印经过筛选的状态，避免输出无关的固件数据。"""
    mode = result.get("motion_switcher") or {}
    if result.get("motion_switcher_ready"):
        print(f"主运动服务：{mode.get('name', '未知')}（已稳定）")
    else:
        print("主运动服务：本次查询不稳定，未用于发送动作")
    print("动作白名单：已通过实机校验")
    for definition in ACTION_DEFINITIONS.values():
        print(
            f"  {definition.gesture:<10} -> "
            f"ID {definition.action_id:<2} {definition.firmware_name}"
        )
    print(f"  {'release':<10} -> ID {RELEASE_ACTION_ID:<2} {RELEASE_ACTION_NAME}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.action is None:
            if args.execute or args.robot_in_motion_mode:
                raise G1ActionError("未指定 --action，不能使用执行确认参数。")
        elif not args.execute:
            raise G1ActionError("动作测试必须显式提供 --execute。")
        elif not args.robot_in_motion_mode:
            raise G1ActionError(
                "动作测试前必须确认阻尼→锁定站立→常规运控，并提供 "
                "--robot-in-motion-mode。"
            )

        settings = load_connection_settings(
            connection_file=args.connection_file,
            host=args.host,
            user=args.user,
        )
        client = G1RemoteActionClient(settings)
        if args.action is None:
            _print_status(client.status())
            return 0

        result = client.execute_action(args.action)
        print(
            f"动作完成：{args.action}，执行返回码 {result.get('execute_code')}，"
            f"释放返回码 {result.get('release_code')}"
        )
        return 0
    except G1ActionError as exc:
        print(f"错误：{exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
