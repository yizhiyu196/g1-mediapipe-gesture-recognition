"""通过 SSH 持续接收 G1 VideoClient 输出的最新 JPEG 帧。"""

from __future__ import annotations

from dataclasses import dataclass
import base64
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import threading
import time

import cv2
import numpy as np


PROJECT_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = PROJECT_DIR.parent
DEFAULT_CONNECTION_FILE = WORKSPACE_DIR / "1.txt"
DEFAULT_HOST = "192.168.123.164"
DEFAULT_USER = "unitree"
DEFAULT_NETWORK_INTERFACE = "eth0"
DEFAULT_ASKPASS_PATH = PROJECT_DIR / "g1_ssh_askpass.cmd"
FRAME_MAGIC = b"G1JPEG01"
FRAME_HEADER = struct.Struct(">8sIQ")
MAX_JPEG_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class G1ConnectionSettings:
    """保存 G1 SSH 连接参数，不负责打印或持久化密码。"""

    host: str
    user: str
    password: str


def load_connection_settings(
    connection_file: Path | None = DEFAULT_CONNECTION_FILE,
    host: str | None = None,
    user: str | None = None,
) -> G1ConnectionSettings:
    """优先读取显式参数和环境变量，再从连接说明文件补齐。"""
    file_text = ""
    if connection_file is not None:
        resolved_file = connection_file.expanduser().resolve()
        if resolved_file.is_file():
            file_text = resolved_file.read_text(encoding="utf-8")

    resolved_host = (
        host
        or os.environ.get("G1_SSH_HOST")
        or _extract_connection_value(
            file_text,
            (
                r"g1\s*的\s*PC2\s*电脑的\s*ip\s*地址是\s*[:：]?\s*"
                r"((?:\d{1,3}\.){3}\d{1,3})",
                r"G1\s*PC2\s*[:：]\s*((?:\d{1,3}\.){3}\d{1,3})",
                r"G1_SSH_HOST\s*=\s*((?:\d{1,3}\.){3}\d{1,3})",
            ),
        )
        or DEFAULT_HOST
    )
    resolved_user = (
        user
        or os.environ.get("G1_SSH_USER")
        or _extract_connection_value(
            file_text,
            (
                r"SSH\s*账号\s*[:：]\s*([^\s#]+)",
                r"\bssh\s+([^@\s]+)@(?:\d{1,3}\.){3}\d{1,3}",
            ),
        )
        or DEFAULT_USER
    )
    password = os.environ.get("G1_SSH_PASSWORD") or _extract_connection_value(
        file_text,
        (r"(?:SSH\s*)?密码\s*[:：]\s*([^\s#]+)",),
    )
    if not password:
        raise ValueError(
            "缺少 G1 SSH 密码。请设置 G1_SSH_PASSWORD，或通过 "
            "--connection-file 指定连接说明文件。"
        )

    return G1ConnectionSettings(
        host=resolved_host,
        user=resolved_user,
        password=password,
    )


def _extract_connection_value(
    text: str,
    patterns: tuple[str, ...],
) -> str | None:
    """按顺序匹配连接字段，忽略文件中的其他说明文字。"""
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


class _FrameStreamParser:
    """从可能夹杂 SDK 日志的字节流中恢复完整 JPEG 数据包。"""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> list[tuple[int, bytes]]:
        """加入一段网络数据，并返回本次恢复出的全部完整帧。"""
        if chunk:
            self._buffer.extend(chunk)
        frames: list[tuple[int, bytes]] = []

        while True:
            magic_index = self._buffer.find(FRAME_MAGIC)
            if magic_index < 0:
                keep = min(len(self._buffer), len(FRAME_MAGIC) - 1)
                if len(self._buffer) > keep:
                    del self._buffer[:-keep]
                break
            if magic_index > 0:
                del self._buffer[:magic_index]
            if len(self._buffer) < FRAME_HEADER.size:
                break

            _, jpeg_size, sequence = FRAME_HEADER.unpack_from(self._buffer)
            if jpeg_size < 4 or jpeg_size > MAX_JPEG_BYTES:
                del self._buffer[0]
                continue
            packet_size = FRAME_HEADER.size + jpeg_size
            if len(self._buffer) < packet_size:
                break

            jpeg = bytes(self._buffer[FRAME_HEADER.size:packet_size])
            del self._buffer[:packet_size]
            if jpeg.startswith(b"\xff\xd8"):
                frames.append((sequence, jpeg))

        return frames


def _build_remote_camera_command(network_interface: str, fps: float) -> str:
    """生成只读取 G1 相机并输出带帧头 JPEG 的远程命令。"""
    remote_code = f'''\
import struct
import sys
import time
from unitree_sdk2py.core.channel import ChannelFactoryInitialize
from unitree_sdk2py.go2.video.video_client import VideoClient

MAGIC = {FRAME_MAGIC!r}
INTERVAL = {1.0 / fps!r}
ChannelFactoryInitialize(0, {network_interface!r})
client = VideoClient()
client.SetTimeout(5.0)
client.Init()
sequence = 0
next_frame_at = time.monotonic()

try:
    while True:
        code, data = client.GetImageSample()
        if code != 0:
            print("G1 camera return code:", code, file=sys.stderr, flush=True)
            raise SystemExit(2)
        payload = bytes(data)
        header = MAGIC + struct.pack(">IQ", len(payload), sequence)
        sys.stdout.buffer.write(header)
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
        sequence += 1
        next_frame_at += INTERVAL
        delay = next_frame_at - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elif delay < -INTERVAL:
            next_frame_at = time.monotonic()
except (BrokenPipeError, ConnectionResetError):
    pass
'''
    encoded = base64.b64encode(remote_code.encode("utf-8")).decode("ascii")
    return (
        "python3 -u -c \"import base64;"
        f"exec(compile(base64.b64decode('{encoded}'),"
        "'<g1_camera_bridge>','exec'))\""
    )


def _build_openssh_environment(
    settings: G1ConnectionSettings,
    askpass_path: Path,
) -> dict[str, str]:
    """构造 OpenSSH 密码辅助环境，不把密码写入命令行。"""
    environment = os.environ.copy()
    environment["G1_SSH_PASSWORD"] = settings.password
    environment["SSH_ASKPASS"] = str(askpass_path)
    environment["SSH_ASKPASS_REQUIRE"] = "force"
    environment.setdefault("DISPLAY", "g1-camera")
    return environment


def _build_openssh_command(
    settings: G1ConnectionSettings,
    remote_command: str,
    connect_timeout: float,
) -> list[str]:
    """构造连接 G1 的系统 OpenSSH 参数列表。"""
    ssh_executable = shutil.which("ssh")
    if ssh_executable is None:
        raise RuntimeError("系统中找不到 OpenSSH 的 ssh 命令。")
    known_hosts_file = "NUL" if os.name == "nt" else os.devnull
    return [
        ssh_executable,
        "-T",
        "-o",
        f"ConnectTimeout={max(1, int(round(connect_timeout)))}",
        "-o",
        "ConnectionAttempts=3",
        "-o",
        "ServerAliveInterval=3",
        "-o",
        "ServerAliveCountMax=2",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"UserKnownHostsFile={known_hosts_file}",
        "-o",
        "LogLevel=ERROR",
        f"{settings.user}@{settings.host}",
        remote_command,
    ]


class G1SshCameraSource:
    """通过系统 OpenSSH 接收 G1 相机帧，前台只取最新帧。"""

    def __init__(
        self,
        settings: G1ConnectionSettings,
        network_interface: str = DEFAULT_NETWORK_INTERFACE,
        fps: float = 30.0,
        connect_timeout: float = 8.0,
        frame_timeout: float = 6.0,
        askpass_path: Path = DEFAULT_ASKPASS_PATH,
    ) -> None:
        if not network_interface.strip():
            raise ValueError("G1 网卡名称不能为空。")
        if not 0 < fps <= 30:
            raise ValueError("G1 相机传输帧率必须位于 0～30 FPS。")
        if connect_timeout <= 0 or frame_timeout <= 0:
            raise ValueError("连接和取帧超时必须大于 0。")

        self.settings = settings
        self.network_interface = network_interface.strip()
        self.requested_fps = float(fps)
        self.connect_timeout = float(connect_timeout)
        self.frame_timeout = float(frame_timeout)
        self.askpass_path = askpass_path.expanduser().resolve()
        self._process: subprocess.Popen[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._condition = threading.Condition()
        self._stop_event = threading.Event()
        self._latest_jpeg: bytes | None = None
        self._latest_sequence = -1
        self._last_delivered_sequence = -1
        self._last_timestamp_ms = -1
        self._reader_error: BaseException | None = None
        self._width = 0
        self._height = 0
        self._opened_at = 0.0
        self.received_frames = 0
        self.dropped_frames = 0

    def open(self) -> G1SshCameraSource:
        """建立 SSH 会话、启动远程只读取流进程并等待首帧。"""
        if self._process is not None:
            return self

        if not self.askpass_path.is_file():
            raise FileNotFoundError(
                f"找不到 SSH 密码辅助程序：{self.askpass_path}"
            )

        environment = _build_openssh_environment(
            self.settings,
            self.askpass_path,
        )
        command = _build_openssh_command(
            self.settings,
            _build_remote_camera_command(
                self.network_interface,
                self.requested_fps,
            ),
            self.connect_timeout,
        )
        try:
            self._latest_jpeg = None
            self._latest_sequence = -1
            self._last_delivered_sequence = -1
            self._last_timestamp_ms = -1
            self._reader_error = None
            self.received_frames = 0
            self.dropped_frames = 0
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                env=environment,
                creationflags=(
                    subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                ),
            )
            if process.stdout is None:
                process.terminate()
                raise RuntimeError("无法读取 OpenSSH 标准输出。")
            self._process = process
            self._opened_at = time.perf_counter()
            self._stop_event.clear()
            self._reader_thread = threading.Thread(
                target=self._reader_loop,
                name="g1-camera-reader",
                daemon=True,
            )
            self._reader_thread.start()
            self._wait_for_first_frame()
        except Exception:
            self.close()
            raise
        return self

    def _wait_for_first_frame(self) -> None:
        """等待首帧并提前验证 JPEG 能否由 OpenCV 解码。"""
        deadline = time.monotonic() + self.frame_timeout
        with self._condition:
            while self._latest_jpeg is None and self._reader_error is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(remaining)
            if self._reader_error is not None:
                raise RuntimeError(
                    f"G1 相机流启动失败：{self._reader_error}"
                ) from self._reader_error
            jpeg = self._latest_jpeg
        if jpeg is None:
            raise TimeoutError(
                f"连接 G1 后 {self.frame_timeout:.1f} 秒内没有收到相机帧。"
            )
        frame = self._decode_jpeg(jpeg)
        self._height, self._width = frame.shape[:2]

    def _reader_loop(self) -> None:
        """持续解析 SSH 输出，并用新帧覆盖尚未处理的旧帧。"""
        parser = _FrameStreamParser()
        try:
            process = self._process
            if process is None or process.stdout is None:
                raise RuntimeError("SSH 相机会话未初始化。")
            while not self._stop_event.is_set():
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    exit_code = process.poll()
                    if exit_code is None:
                        exit_code = "未知"
                    raise RuntimeError(
                        f"G1 远程相机进程已结束，退出码 {exit_code}。"
                    )
                for sequence, jpeg in parser.feed(chunk):
                    with self._condition:
                        if self._latest_sequence > self._last_delivered_sequence:
                            self.dropped_frames += 1
                        self._latest_jpeg = jpeg
                        self._latest_sequence = int(sequence)
                        self.received_frames += 1
                        self._condition.notify_all()
        except BaseException as error:
            if not self._stop_event.is_set():
                with self._condition:
                    self._reader_error = error
                    self._condition.notify_all()

    def read(self) -> tuple[bool, np.ndarray | None, int | None]:
        """等待一张新图并返回严格递增的本地单调时间戳。"""
        if self._process is None:
            raise RuntimeError("G1 相机源尚未打开。")
        deadline = time.monotonic() + self.frame_timeout
        with self._condition:
            while (
                self._latest_sequence <= self._last_delivered_sequence
                and self._reader_error is None
            ):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False, None, None
                self._condition.wait(remaining)
            if (
                self._reader_error is not None
                and self._latest_sequence <= self._last_delivered_sequence
            ):
                raise RuntimeError(
                    f"G1 相机流读取失败：{self._reader_error}"
                ) from self._reader_error
            jpeg = self._latest_jpeg
            sequence = self._latest_sequence
            self._last_delivered_sequence = sequence

        if jpeg is None:
            return False, None, None
        frame = self._decode_jpeg(jpeg)
        candidate_timestamp = int(
            (time.perf_counter() - self._opened_at) * 1000.0
        )
        timestamp_ms = max(candidate_timestamp, self._last_timestamp_ms + 1)
        self._last_timestamp_ms = timestamp_ms
        return True, frame, int(timestamp_ms)

    @staticmethod
    def _decode_jpeg(jpeg: bytes) -> np.ndarray:
        """将一帧 JPEG 解码为 OpenCV BGR 图像。"""
        image_data = np.frombuffer(jpeg, dtype=np.uint8)
        frame = cv2.imdecode(image_data, cv2.IMREAD_COLOR)
        if frame is None:
            raise RuntimeError("OpenCV 无法解码 G1 返回的 JPEG 帧。")
        return frame

    def metadata(self) -> dict[str, int | float | str | bool]:
        """返回当前远程相机输入的基本信息。"""
        if self._process is None or self._latest_jpeg is None:
            raise RuntimeError("G1 相机源尚未打开。")
        return {
            "label": f"g1-camera:{self.settings.host}",
            "is_camera": True,
            "backend": "Unitree VideoClient over OpenSSH",
            "width": self._width,
            "height": self._height,
            "source_fps": self.requested_fps,
        }

    def close(self) -> None:
        """关闭远程进程和 SSH 会话，并停止后台读取线程。"""
        self._stop_event.set()
        process = self._process
        self._process = None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=2.0)
            except Exception:
                process.kill()
                process.wait(timeout=2.0)
        with self._condition:
            self._condition.notify_all()
        if (
            self._reader_thread is not None
            and self._reader_thread is not threading.current_thread()
        ):
            self._reader_thread.join(timeout=2.0)
        self._reader_thread = None

    def __enter__(self) -> G1SshCameraSource:
        """打开 G1 相机源并返回自身。"""
        return self.open()

    def __exit__(self, *_: object) -> None:
        """离开上下文时关闭 G1 相机源。"""
        self.close()
