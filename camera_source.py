"""统一打开电脑摄像头或本地视频并生成严格递增的帧时间戳。"""

from __future__ import annotations

from pathlib import Path
import platform
import time

import cv2
import numpy as np


SourceValue = int | str | Path


def parse_source(source: SourceValue) -> int | Path:
    """把纯数字解析为摄像头编号，其余内容解析为本地视频路径。"""
    if isinstance(source, int):
        if source < 0:
            raise ValueError("摄像头编号不能小于 0。")
        return source
    if isinstance(source, Path):
        return source.expanduser().resolve()

    source_text = str(source).strip()
    if source_text.isdecimal():
        return int(source_text)
    if not source_text:
        raise ValueError("视频源不能为空。")
    return Path(source_text).expanduser().resolve()


class FrameSource:
    """封装摄像头和视频文件的打开、读取、时间戳与资源释放。"""

    def __init__(
        self,
        source: SourceValue,
        width: int = 1280,
        height: int = 720,
        fps: float = 30.0,
    ) -> None:
        if width < 1 or height < 1:
            raise ValueError("请求的画面宽度和高度必须大于 0。")
        if fps <= 0:
            raise ValueError("请求的摄像头帧率必须大于 0。")

        self.source = parse_source(source)
        self.requested_width = width
        self.requested_height = height
        self.requested_fps = fps
        self.capture: cv2.VideoCapture | None = None
        self.backend_name = ""
        self._opened_at = 0.0
        self._frame_index = 0
        self._last_timestamp_ms = -1

    @property
    def is_camera(self) -> bool:
        """返回当前输入是否为摄像头。"""
        return isinstance(self.source, int)

    @property
    def label(self) -> str:
        """返回适合日志和汇总文件的输入名称。"""
        if self.is_camera:
            return f"camera:{self.source}"
        return str(self.source)

    def open(self) -> FrameSource:
        """打开输入源，并为电脑摄像头请求配置的分辨率和帧率。"""
        if self.capture is not None:
            return self

        if self.is_camera:
            self.capture, self.backend_name = self._open_camera(int(self.source))
            self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.requested_width)
            self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.requested_height)
            self.capture.set(cv2.CAP_PROP_FPS, self.requested_fps)
        else:
            video_path = Path(self.source)
            if not video_path.is_file():
                raise FileNotFoundError(f"找不到视频文件：{video_path}")
            self.capture = cv2.VideoCapture(str(video_path), cv2.CAP_ANY)
            if not self.capture.isOpened():
                self.capture.release()
                self.capture = None
                raise RuntimeError(f"OpenCV 无法打开视频文件：{video_path}")
            self.backend_name = self._read_backend_name(self.capture, "自动选择")

        self._opened_at = time.perf_counter()
        self._frame_index = 0
        self._last_timestamp_ms = -1
        return self

    @staticmethod
    def _open_camera(camera_index: int) -> tuple[cv2.VideoCapture, str]:
        """按当前系统依次尝试可用的 OpenCV 摄像头后端。"""
        if platform.system() == "Windows":
            backends = (
                (cv2.CAP_DSHOW, "DirectShow"),
                (cv2.CAP_MSMF, "Media Foundation"),
                (cv2.CAP_ANY, "自动选择"),
            )
        else:
            backends = ((cv2.CAP_ANY, "自动选择"),)

        for backend, fallback_name in backends:
            capture = cv2.VideoCapture(camera_index, backend)
            if capture.isOpened():
                backend_name = FrameSource._read_backend_name(
                    capture,
                    fallback_name,
                )
                return capture, backend_name
            capture.release()

        raise RuntimeError(
            f"无法打开摄像头 {camera_index}，请检查权限、占用状态或编号。"
        )

    @staticmethod
    def _read_backend_name(
        capture: cv2.VideoCapture,
        fallback_name: str,
    ) -> str:
        """读取 OpenCV 后端名称，旧后端不支持时使用备用名称。"""
        try:
            return capture.getBackendName()
        except cv2.error:
            return fallback_name

    def read(self) -> tuple[bool, np.ndarray | None, int | None]:
        """读取一帧，并返回供 MediaPipe VIDEO 模式使用的时间戳。"""
        if self.capture is None:
            raise RuntimeError("视频源尚未打开。")

        ok, frame = self.capture.read()
        if not ok or frame is None:
            return False, None, None

        self._frame_index += 1
        candidate_timestamp = self._candidate_timestamp_ms()
        timestamp_ms = max(candidate_timestamp, self._last_timestamp_ms + 1)
        self._last_timestamp_ms = timestamp_ms
        return True, frame, timestamp_ms

    def _candidate_timestamp_ms(self) -> int:
        """优先使用视频媒体时间，摄像头则使用单调时钟。"""
        if self.capture is None:
            raise RuntimeError("视频源尚未打开。")
        if self.is_camera:
            return int((time.perf_counter() - self._opened_at) * 1000.0)

        position_ms = self.capture.get(cv2.CAP_PROP_POS_MSEC)
        if position_ms > 0:
            return int(round(position_ms))

        source_fps = self.capture.get(cv2.CAP_PROP_FPS)
        if source_fps > 0:
            return int(round((self._frame_index - 1) * 1000.0 / source_fps))
        return self._frame_index - 1

    def metadata(self) -> dict[str, int | float | str | bool]:
        """返回输入源和 OpenCV 实际读取参数。"""
        if self.capture is None:
            raise RuntimeError("视频源尚未打开。")
        return {
            "label": self.label,
            "is_camera": self.is_camera,
            "backend": self.backend_name,
            "width": int(self.capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(self.capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "source_fps": float(self.capture.get(cv2.CAP_PROP_FPS)),
        }

    def release(self) -> None:
        """安全释放 OpenCV 输入资源。"""
        if self.capture is not None:
            self.capture.release()
            self.capture = None

    def __enter__(self) -> FrameSource:
        """打开输入源并返回自身。"""
        return self.open()

    def __exit__(self, *_: object) -> None:
        """离开上下文时释放输入源。"""
        self.release()
