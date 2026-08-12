"""验证 G1 相机连接配置和 JPEG 字节流解析。"""

from __future__ import annotations

import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import base64
import re

from g1_camera_source import (
    FRAME_HEADER,
    FRAME_MAGIC,
    G1ConnectionSettings,
    G1SshCameraSource,
    MAX_JPEG_BYTES,
    _FrameStreamParser,
    _build_remote_camera_command,
    load_connection_settings,
)
from g1_teleimager_source import (
    G1TeleimagerCameraSource,
    _build_teleimager_server_command,
)
from manage_g1_camera_service import _build_remote_command


def make_packet(sequence: int, payload: bytes) -> bytes:
    """生成与远程桥接脚本相同格式的测试数据包。"""
    return FRAME_HEADER.pack(FRAME_MAGIC, len(payload), sequence) + payload


class ConnectionSettingsTests(unittest.TestCase):
    """验证连接说明文件和环境变量优先级。"""

    def test_loads_connection_file_without_exposing_extra_addresses(self) -> None:
        """应读取 PC2 有线地址，而不是同一文件中的 Wi-Fi 地址。"""
        content = (
            "g1的PC2电脑的ip地址是 192.168.123.164\n"
            "SSH账号：unitree\n"
            "SSH密码：secret-value\n"
            "Wi-Fi：192.168.10.98\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "连接.txt"
            path.write_text(content, encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                settings = load_connection_settings(path)

        self.assertEqual(settings.host, "192.168.123.164")
        self.assertEqual(settings.user, "unitree")
        self.assertEqual(settings.password, "secret-value")

    def test_environment_password_has_priority(self) -> None:
        """显式环境变量应覆盖连接说明文件中的密码。"""
        content = "SSH密码：file-password\n"
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "连接.txt"
            path.write_text(content, encoding="utf-8")
            with patch.dict(
                os.environ,
                {"G1_SSH_PASSWORD": "environment-password"},
                clear=True,
            ):
                settings = load_connection_settings(path)
        self.assertEqual(settings.password, "environment-password")

    def test_loads_compact_connection_file_format(self) -> None:
        """应兼容当前 1.txt 使用的紧凑连接说明格式。"""
        content = (
            "电脑有线网卡：192.168.123.99\n"
            "G1 PC2： 192.168.123.164\n"
            "ssh unitree@192.168.123.164\n"
            "密码：secret-value\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "1.txt"
            path.write_text(content, encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                settings = load_connection_settings(path)

        self.assertEqual(settings.host, "192.168.123.164")
        self.assertEqual(settings.user, "unitree")
        self.assertEqual(settings.password, "secret-value")

    def test_missing_password_fails_cleanly(self) -> None:
        """没有密码来源时应给出明确错误。"""
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "缺少 G1 SSH 密码"):
                load_connection_settings(connection_file=None)


class FrameStreamParserTests(unittest.TestCase):
    """验证网络拆包、日志噪声和旧帧恢复逻辑。"""

    def test_recovers_packet_split_across_chunks(self) -> None:
        """SSH 任意拆分数据包时仍应恢复一张完整 JPEG。"""
        parser = _FrameStreamParser()
        payload = b"\xff\xd8test-jpeg\xff\xd9"
        packet = make_packet(7, payload)

        self.assertEqual(parser.feed(b"SDK log\n" + packet[:5]), [])
        self.assertEqual(parser.feed(packet[5:19]), [])
        self.assertEqual(parser.feed(packet[19:]), [(7, payload)])

    def test_recovers_multiple_packets_and_skips_noise(self) -> None:
        """同一数据块含多帧和 SDK 文本时应只返回有效 JPEG。"""
        parser = _FrameStreamParser()
        first = b"\xff\xd8first\xff\xd9"
        second = b"\xff\xd8second\xff\xd9"
        chunk = (
            b"initial log\n"
            + make_packet(1, first)
            + b"another log\n"
            + make_packet(2, second)
        )
        self.assertEqual(parser.feed(chunk), [(1, first), (2, second)])

    def test_skips_invalid_size_and_finds_next_packet(self) -> None:
        """异常帧长不能阻塞后续正常帧。"""
        parser = _FrameStreamParser()
        invalid = FRAME_HEADER.pack(FRAME_MAGIC, MAX_JPEG_BYTES + 1, 3)
        payload = b"\xff\xd8valid\xff\xd9"
        self.assertEqual(parser.feed(invalid + make_packet(4, payload)), [(4, payload)])


class RemoteCommandTests(unittest.TestCase):
    """验证远程命令只包含相机读取链路。"""

    def test_command_uses_video_client_without_action_client(self) -> None:
        """桥接命令不得导入或调用机器人动作接口。"""
        command = _build_remote_camera_command("eth0", 30.0)
        self.assertIn("base64", command)
        self.assertNotIn("G1ArmActionClient", command)
        self.assertNotIn("ExecuteAction", command)

    def test_source_rejects_fps_above_camera_limit(self) -> None:
        """相机源应强制阻止超过 30 FPS 的配置。"""
        settings = G1ConnectionSettings("host", "user", "password")
        with self.assertRaisesRegex(ValueError, "0～30"):
            G1SshCameraSource(settings, fps=31.0)

    def test_teleimager_command_exclusively_manages_camera_server(self) -> None:
        """teleimager 只能切换相机模块，并应在退出时恢复现场。"""
        command = _build_teleimager_server_command()
        match = re.search(r"echo '([^']+)'", command)
        self.assertIsNotNone(match)
        encoded = match.group(1) if match is not None else ""
        script = base64.b64decode(encoded).decode("utf-8")
        self.assertIn("setsid teleimager-server --rs", script)
        self.assertIn("mscli stopservice video_hub_pc4", script)
        self.assertIn("mscli startservice video_hub_pc4", script)
        self.assertIn("enable_webrtc: false", script)
        self.assertIn('cp "$BACKUP_FILE" "$CONFIG_FILE"', script)
        self.assertNotIn("run.sh", script)
        self.assertNotIn("brainco", script.lower())
        self.assertNotIn("lerobot", script.lower())

    def test_teleimager_source_rejects_invalid_request_port(self) -> None:
        """teleimager 配置端口必须位于有效 TCP 端口范围。"""
        settings = G1ConnectionSettings("host", "user", "password")
        with self.assertRaisesRegex(ValueError, "1～65535"):
            G1TeleimagerCameraSource(settings, request_port=0)

    def test_camera_service_manager_only_targets_video_hub(self) -> None:
        """相机管理脚本不得重启机器人主服务或运控服务。"""
        command = _build_remote_command("restart")
        self.assertIn("restartservice video_hub_pc4", command)
        self.assertNotIn("unitree-robot", command)
        self.assertNotIn("systemctl", command)


if __name__ == "__main__":
    unittest.main()
