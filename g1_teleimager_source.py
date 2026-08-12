"""通过 G1 官方 teleimager ZMQ 服务接收低延迟 JPEG 帧。"""

from __future__ import annotations

import base64
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any
import uuid

import cv2
import numpy as np
import zmq

from g1_camera_source import (
    DEFAULT_ASKPASS_PATH,
    G1ConnectionSettings,
    _build_openssh_command,
    _build_openssh_environment,
)


DEFAULT_REQUEST_PORT = 60000
DEFAULT_CAMERA_NAME = "head_camera"
VIDEO_HUB_SERVICE = "video_hub_pc4"
MSCLI_PATH = "/unitree/sbin/mscli"
TELEIMAGER_CONFIG = "/home/unitree/teleimager/cam_config_server.yaml"


def _build_teleimager_server_command(session_token: str = "test") -> str:
    """生成独占相机、关闭 WebRTC 并在退出时恢复现场的远程命令。"""
    pid_file = f"/tmp/g1_mediapipe_teleimager_{session_token}.pid"
    backup_file = f"/tmp/g1_mediapipe_teleimager_{session_token}.yaml"
    remote_script = f"""\
set -e
if [ -f "$HOME/miniconda3/etc/profile.d/conda.sh" ]; then
    source "$HOME/miniconda3/etc/profile.d/conda.sh"
elif [ -f "$HOME/anaconda3/etc/profile.d/conda.sh" ]; then
    source "$HOME/anaconda3/etc/profile.d/conda.sh"
else
    echo "找不到 conda 初始化脚本" >&2
    exit 3
fi
conda activate teleimager
cd /home/unitree/teleimager
PID_FILE={pid_file!r}
CONFIG_FILE={TELEIMAGER_CONFIG!r}
BACKUP_FILE={backup_file!r}
SERVER_PID=""
RESTORE_VIDEO_HUB=0
cleanup() {{
    if [ -n "$SERVER_PID" ]; then
        kill -TERM -- "-$SERVER_PID" 2>/dev/null || true
        sleep 1
        kill -KILL -- "-$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
    if [ -f "$BACKUP_FILE" ]; then
        cp "$BACKUP_FILE" "$CONFIG_FILE"
    fi
    if [ "$RESTORE_VIDEO_HUB" = "1" ]; then
        {MSCLI_PATH} startservice {VIDEO_HUB_SERVICE} >/dev/null 2>&1 || true
    fi
    rm -f "$PID_FILE" "$BACKUP_FILE"
}}
trap cleanup EXIT HUP INT TERM
if pgrep -xo videohub_pc4 >/dev/null 2>&1; then
    RESTORE_VIDEO_HUB=1
    {MSCLI_PATH} stopservice {VIDEO_HUB_SERVICE} >/dev/null 2>&1 || true
    for attempt in $(seq 1 30); do
        if ! pgrep -xo videohub_pc4 >/dev/null 2>&1; then
            break
        fi
        sleep 0.2
    done
    if pgrep -xo videohub_pc4 >/dev/null 2>&1; then
        echo "停止 video_hub_pc4 超时" >&2
        exit 4
    fi
fi
cp "$CONFIG_FILE" "$BACKUP_FILE"
sed -i 's/^  enable_webrtc: true$/  enable_webrtc: false/' "$CONFIG_FILE"
setsid teleimager-server --rs &
SERVER_PID=$!
printf '%s\n' "$SERVER_PID" > "$PID_FILE"
wait "$SERVER_PID"
"""
    encoded = base64.b64encode(remote_script.encode("utf-8")).decode("ascii")
    return f"echo '{encoded}' | base64 -d | bash"


class G1TeleimagerCameraSource:
    """按需启动 G1 teleimager，并通过 ZMQ 始终读取最新帧。"""

    def __init__(
        self,
        settings: G1ConnectionSettings,
        request_port: int = DEFAULT_REQUEST_PORT,
        camera_name: str = DEFAULT_CAMERA_NAME,
        connect_timeout: float = 8.0,
        startup_timeout: float = 30.0,
        frame_timeout: float = 5.0,
        askpass_path: Path = DEFAULT_ASKPASS_PATH,
    ) -> None:
        if not 1 <= request_port <= 65535:
            raise ValueError("teleimager 配置端口必须位于 1～65535。")
        if not camera_name.strip():
            raise ValueError("teleimager 相机名称不能为空。")
        if connect_timeout <= 0 or startup_timeout <= 0 or frame_timeout <= 0:
            raise ValueError("连接、启动和取帧超时必须大于 0。")

        self.settings = settings
        self.request_port = int(request_port)
        self.camera_name = camera_name.strip()
        self.connect_timeout = float(connect_timeout)
        self.startup_timeout = float(startup_timeout)
        self.frame_timeout = float(frame_timeout)
        self.askpass_path = askpass_path.expanduser().resolve()
        self._context: zmq.Context | None = None
        self._subscriber: zmq.Socket | None = None
        self._server_process: subprocess.Popen[bytes] | None = None
        self._server_reader_thread: threading.Thread | None = None
        self._server_log_tail = bytearray()
        self._session_token = uuid.uuid4().hex
        self._remote_pid_file = (
            f"/tmp/g1_mediapipe_teleimager_{self._session_token}.pid"
        )
        self._pending_jpeg: bytes | None = None
        self._opened_at = 0.0
        self._last_timestamp_ms = -1
        self._width = 0
        self._height = 0
        self._source_fps = 0.0
        self._image_port = 0
        self.received_frames = 0
        self.dropped_frames = 0
        self.started_remote_server = False

    def open(self) -> G1TeleimagerCameraSource:
        """连接现有服务，缺失时只启动 teleimager，再等待首帧。"""
        if self._context is not None:
            return self
        if not self.askpass_path.is_file():
            raise FileNotFoundError(
                f"找不到 SSH 密码辅助程序：{self.askpass_path}"
            )

        self._context = zmq.Context()
        self._opened_at = time.perf_counter()
        self._last_timestamp_ms = -1
        self.received_frames = 0
        self.dropped_frames = 0
        try:
            config = self._request_config(timeout_ms=800)
            if config is None:
                self._start_remote_server()
                config = self._wait_for_config()
            self._configure_subscriber(config)
            self._wait_for_first_frame()
        except Exception:
            self.close()
            raise
        return self

    def _start_remote_server(self) -> None:
        """通过持续 SSH 会话单独启动相机服务，不运行机器人服务脚本。"""
        environment = _build_openssh_environment(
            self.settings,
            self.askpass_path,
        )
        command = _build_openssh_command(
            self.settings,
            _build_teleimager_server_command(self._session_token),
            self.connect_timeout,
        )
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
            raise RuntimeError("无法读取 teleimager 服务日志。")
        self._server_process = process
        self.started_remote_server = True
        self._server_log_tail.clear()
        self._server_reader_thread = threading.Thread(
            target=self._drain_server_logs,
            name="g1-teleimager-log-reader",
            daemon=True,
        )
        self._server_reader_thread.start()

    def _drain_server_logs(self) -> None:
        """持续排空远程服务日志，避免 SSH 管道写满后阻塞。"""
        process = self._server_process
        if process is None or process.stdout is None:
            return
        try:
            while True:
                chunk = os.read(process.stdout.fileno(), 4096)
                if not chunk:
                    break
                self._server_log_tail.extend(chunk)
                if len(self._server_log_tail) > 16384:
                    del self._server_log_tail[:-16384]
        except OSError:
            pass

    def _request_config(self, timeout_ms: int) -> dict[str, Any] | None:
        """向 teleimager 配置端口请求相机端口和帧率。"""
        if self._context is None:
            raise RuntimeError("ZMQ 上下文尚未初始化。")
        requester = self._context.socket(zmq.REQ)
        requester.setsockopt(zmq.LINGER, 0)
        requester.setsockopt(zmq.SNDTIMEO, timeout_ms)
        requester.setsockopt(zmq.RCVTIMEO, timeout_ms)
        try:
            requester.connect(
                f"tcp://{self.settings.host}:{self.request_port}"
            )
            requester.send(b"GET_DATA")
            response = requester.recv_json()
            return response if isinstance(response, dict) else None
        except zmq.Again:
            return None
        finally:
            requester.close(linger=0)

    def _wait_for_config(self) -> dict[str, Any]:
        """等待远程相机服务完成 RealSense 初始化并开放配置端口。"""
        deadline = time.monotonic() + self.startup_timeout
        while time.monotonic() < deadline:
            process = self._server_process
            if process is not None and process.poll() is not None:
                detail = self._server_log_text()
                raise RuntimeError(
                    "G1 teleimager 启动后提前退出，"
                    f"退出码 {process.returncode}。"
                    + (f"末尾日志：{detail}" if detail else "")
                )
            config = self._request_config(timeout_ms=800)
            if config is not None:
                return config
            time.sleep(0.2)
        detail = self._server_log_text()
        raise TimeoutError(
            f"等待 G1 teleimager 启动超过 {self.startup_timeout:.1f} 秒。"
            + (f"末尾日志：{detail}" if detail else "")
        )

    def _configure_subscriber(self, config: dict[str, Any]) -> None:
        """根据服务器配置创建只保留最新消息的 ZMQ 订阅。"""
        camera_config = config.get(self.camera_name)
        if not isinstance(camera_config, dict):
            raise ValueError(
                f"teleimager 配置中缺少相机：{self.camera_name}"
            )
        if not camera_config.get("enable_zmq"):
            raise ValueError(f"{self.camera_name} 没有启用 ZMQ 图像流。")
        image_port = camera_config.get("zmq_port")
        if not isinstance(image_port, int) or not 1 <= image_port <= 65535:
            raise ValueError("teleimager 返回了无效的 ZMQ 图像端口。")

        image_shape = camera_config.get("image_shape", [0, 0])
        if isinstance(image_shape, list) and len(image_shape) >= 2:
            self._height = int(image_shape[0])
            self._width = int(image_shape[1])
        self._source_fps = float(camera_config.get("fps", 0.0))
        self._image_port = image_port

        if self._context is None:
            raise RuntimeError("ZMQ 上下文尚未初始化。")
        subscriber = self._context.socket(zmq.SUB)
        subscriber.setsockopt(zmq.CONFLATE, 1)
        subscriber.setsockopt(zmq.RCVHWM, 1)
        subscriber.setsockopt(zmq.LINGER, 0)
        subscriber.setsockopt(zmq.SUBSCRIBE, b"")
        subscriber.connect(f"tcp://{self.settings.host}:{image_port}")
        self._subscriber = subscriber

    def _wait_for_first_frame(self) -> None:
        """等待并解码首帧，验证服务确实在发布有效 JPEG。"""
        jpeg = self._receive_jpeg(self.frame_timeout)
        if jpeg is None:
            raise TimeoutError(
                f"连接 teleimager 后 {self.frame_timeout:.1f} 秒内没有图像。"
            )
        frame = self._decode_jpeg(jpeg)
        self._height, self._width = frame.shape[:2]
        self._pending_jpeg = jpeg

    def _receive_jpeg(self, timeout_seconds: float) -> bytes | None:
        """等待一条 JPEG 消息，并在可用时排空到最新消息。"""
        subscriber = self._subscriber
        if subscriber is None:
            raise RuntimeError("teleimager 图像订阅尚未初始化。")
        if not subscriber.poll(timeout=int(timeout_seconds * 1000)):
            return None
        jpeg = subscriber.recv()
        received_now = 1
        while subscriber.poll(timeout=0):
            try:
                jpeg = subscriber.recv(flags=zmq.NOBLOCK)
                received_now += 1
            except zmq.Again:
                break
        self.received_frames += received_now
        self.dropped_frames += max(0, received_now - 1)
        return bytes(jpeg)

    def read(self) -> tuple[bool, np.ndarray | None, int | None]:
        """返回最新 BGR 帧和严格递增的本地单调时间戳。"""
        if self._context is None:
            raise RuntimeError("G1 teleimager 相机源尚未打开。")
        if self._pending_jpeg is not None:
            jpeg = self._pending_jpeg
            self._pending_jpeg = None
        else:
            jpeg = self._receive_jpeg(self.frame_timeout)
        if jpeg is None:
            return False, None, None

        frame = self._decode_jpeg(jpeg)
        candidate_timestamp = int(
            (time.perf_counter() - self._opened_at) * 1000.0
        )
        timestamp_ms = max(candidate_timestamp, self._last_timestamp_ms + 1)
        self._last_timestamp_ms = timestamp_ms
        return True, frame, timestamp_ms

    @staticmethod
    def _decode_jpeg(jpeg: bytes) -> np.ndarray:
        """把 teleimager 原始 JPEG 消息解码成 OpenCV BGR 图像。"""
        image_data = np.frombuffer(jpeg, dtype=np.uint8)
        frame = cv2.imdecode(image_data, cv2.IMREAD_COLOR)
        if frame is None:
            raise RuntimeError("OpenCV 无法解码 teleimager JPEG 帧。")
        return frame

    def metadata(self) -> dict[str, int | float | str | bool]:
        """返回 teleimager 相机名称、分辨率、帧率和端口。"""
        if self._context is None or self._subscriber is None:
            raise RuntimeError("G1 teleimager 相机源尚未打开。")
        return {
            "label": f"g1-teleimager:{self.settings.host}",
            "is_camera": True,
            "backend": f"Unitree teleimager ZMQ:{self._image_port}",
            "width": self._width,
            "height": self._height,
            "source_fps": self._source_fps,
        }

    def _server_log_text(self) -> str:
        """返回适合错误提示的远程服务末尾日志。"""
        return bytes(self._server_log_tail[-3000:]).decode(
            "utf-8",
            errors="replace",
        ).strip()

    def close(self) -> None:
        """关闭 ZMQ，并停止本次测试自行启动的远程相机服务。"""
        if self._subscriber is not None:
            self._subscriber.close(linger=0)
            self._subscriber = None
        if self._context is not None:
            self._context.term()
            self._context = None

        if self.started_remote_server:
            self._stop_remote_server()
        process = self._server_process
        self._server_process = None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=3.0)
            except Exception:
                process.kill()
                process.wait(timeout=2.0)
        if (
            self._server_reader_thread is not None
            and self._server_reader_thread is not threading.current_thread()
        ):
            self._server_reader_thread.join(timeout=2.0)
        self._server_reader_thread = None

    def _stop_remote_server(self) -> None:
        """按本次会话 PID 文件停止进程组，避免影响其他相机服务。"""
        cleanup_script = f"""\
PID_FILE={self._remote_pid_file!r}
if [ -f "$PID_FILE" ]; then
    SERVER_PID=$(cat "$PID_FILE" 2>/dev/null || true)
    if [ -n "$SERVER_PID" ]; then
        COMMAND=$(ps -p "$SERVER_PID" -o args= 2>/dev/null || true)
        case "$COMMAND" in
            *teleimager-server*--rs*)
                kill -TERM -- "-$SERVER_PID" 2>/dev/null || true
                ;;
        esac
    fi
    rm -f "$PID_FILE"
fi
"""
        encoded = base64.b64encode(cleanup_script.encode("utf-8")).decode(
            "ascii"
        )
        remote_command = f"echo '{encoded}' | base64 -d | bash"
        try:
            subprocess.run(
                _build_openssh_command(
                    self.settings,
                    remote_command,
                    self.connect_timeout,
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=max(10.0, self.connect_timeout * 4.0),
                check=False,
                env=_build_openssh_environment(
                    self.settings,
                    self.askpass_path,
                ),
                creationflags=(
                    subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                ),
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

    def __enter__(self) -> G1TeleimagerCameraSource:
        """打开 teleimager 相机源并返回自身。"""
        return self.open()

    def __exit__(self, *_: object) -> None:
        """离开上下文时释放本地订阅和远程相机服务。"""
        self.close()
