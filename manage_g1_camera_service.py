"""通过 G1 官方 master_service 管理独立相机模块。"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

from g1_camera_source import (
    DEFAULT_ASKPASS_PATH,
    DEFAULT_CONNECTION_FILE,
    _build_openssh_command,
    _build_openssh_environment,
    load_connection_settings,
)


DEFAULT_G1_HOST = "192.168.10.98"
SERVICE_NAME = "video_hub_pc4"
MSCLI = "/unitree/sbin/mscli"
ACTION_COMMANDS = {
    "status": "getservice",
    "start": "startservice",
    "stop": "stopservice",
    "restart": "restartservice",
}


def _parse_args() -> argparse.Namespace:
    """解析相机服务管理参数。"""
    parser = argparse.ArgumentParser(
        description="只管理 G1 的 video_hub_pc4 相机服务，不操作运控服务。"
    )
    parser.add_argument("action", choices=tuple(ACTION_COMMANDS))
    parser.add_argument("--host", default=DEFAULT_G1_HOST)
    parser.add_argument("--user")
    parser.add_argument(
        "--connection-file",
        type=Path,
        default=DEFAULT_CONNECTION_FILE,
    )
    return parser.parse_args()


def _build_remote_command(action: str) -> str:
    """构造仅允许操作官方相机模块的远程命令。"""
    mscli_action = ACTION_COMMANDS[action]
    command = f"{MSCLI} {mscli_action} {SERVICE_NAME}"
    if action == "status":
        return (
            f"{command}; "
            "ps -o pid,user,stat,lstart,args -C videohub_pc4 || true; "
            "ps -o pid,user,stat,lstart,args -C teleimager-server || true; "
            "ss -ltn | grep -E ':(55555|60000|60001)[[:space:]]' || true"
        )
    if action == "stop":
        ready_condition = '[ -z "$new_pid" ]'
    elif action == "restart":
        ready_condition = (
            '[ -n "$new_pid" ] && '
            '{ [ -z "$old_pid" ] || [ "$new_pid" != "$old_pid" ]; }'
        )
    else:
        ready_condition = '[ -n "$new_pid" ]'
    return (
        "old_pid=$(pgrep -xo videohub_pc4 || true); "
        f"{command}; result=$?; "
        "for attempt in $(seq 1 30); do "
        "new_pid=$(pgrep -xo videohub_pc4 || true); "
        f"if {ready_condition}; then break; fi; "
        "sleep 0.2; done; "
        f"if {ready_condition}; then result=0; fi; "
        + "printf 'old_pid=%s new_pid=%s\\n' \"$old_pid\" \"$new_pid\"; "
        f"{MSCLI} getservice {SERVICE_NAME} || true; "
        "ps -o pid,user,stat,lstart,args -C videohub_pc4 || true; "
        "exit $result"
    )


def main() -> int:
    """连接 G1，执行相机服务操作并输出校验结果。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = _parse_args()
    settings = load_connection_settings(
        connection_file=args.connection_file,
        host=args.host,
        user=args.user,
    )
    process = subprocess.run(
        _build_openssh_command(
            settings,
            _build_remote_command(args.action),
            8.0,
        ),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=40.0,
        check=False,
        env=_build_openssh_environment(settings, DEFAULT_ASKPASS_PATH),
        creationflags=(
            subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        ),
    )
    print(process.stdout.decode("utf-8", errors="replace").strip())
    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
