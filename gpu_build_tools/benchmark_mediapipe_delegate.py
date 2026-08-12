"""在不接入相机和动作模块的条件下测试 MediaPipe CPU/GPU 推理性能。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import resource
import sys
import time

import cv2
import mediapipe as mp
import numpy as np


DEFAULT_MODEL_PATH = Path(__file__).resolve().parent / "hand_landmarker.task"


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="使用现有视频或合成空白帧测试 MediaPipe 委托性能。"
    )
    parser.add_argument("--delegate", choices=("cpu", "gpu"), required=True)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--num-hands", type=int, default=1)
    parser.add_argument("--warmup-frames", type=int, default=20)
    parser.add_argument("--measure-frames", type=int, default=300)
    parser.add_argument(
        "--window-frames",
        type=int,
        default=0,
        help="分段统计帧数；0 表示只输出总结果。",
    )
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


class FrameSource:
    """按顺序读取视频，视频结束后从头继续。"""

    def __init__(self, video: Path | None, width: int, height: int) -> None:
        self.video = video
        self._capture: cv2.VideoCapture | None = None
        self._blank = np.zeros((height, width, 3), dtype=np.uint8)
        if video is not None:
            if not video.is_file():
                raise FileNotFoundError(f"找不到测试视频：{video}")
            self._capture = cv2.VideoCapture(str(video))
            if not self._capture.isOpened():
                raise RuntimeError(f"无法打开测试视频：{video}")

    def close(self) -> None:
        """释放视频文件句柄。"""
        if self._capture is not None:
            self._capture.release()

    def read_rgb(self) -> np.ndarray:
        """读取一帧并转换为连续内存中的 RGB 图像。"""
        if self._capture is None:
            frame_bgr = self._blank
        else:
            ok, frame_bgr = self._capture.read()
            if not ok:
                self._capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame_bgr = self._capture.read()
            if not ok:
                raise RuntimeError(f"测试视频中没有可读取的帧：{self.video}")
        return np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))


def create_landmarker(args: argparse.Namespace) -> tuple[object, float]:
    """创建指定委托的 Hand Landmarker，并返回初始化耗时。"""
    if not args.model.is_file():
        raise FileNotFoundError(f"找不到 Hand Landmarker 模型：{args.model}")
    delegate = {
        "cpu": mp.tasks.BaseOptions.Delegate.CPU,
        "gpu": mp.tasks.BaseOptions.Delegate.GPU,
    }[args.delegate]
    options = mp.tasks.vision.HandLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(
            model_asset_path=str(args.model),
            delegate=delegate,
        ),
        running_mode=mp.tasks.vision.RunningMode.VIDEO,
        num_hands=args.num_hands,
        min_hand_detection_confidence=0.50,
        min_hand_presence_confidence=0.50,
        min_tracking_confidence=0.60,
    )
    started = time.perf_counter()
    detector = mp.tasks.vision.HandLandmarker.create_from_options(options)
    return detector, time.perf_counter() - started


def run_benchmark(args: argparse.Namespace) -> dict[str, object]:
    """执行预热和计时，返回可序列化的测试结果。"""
    if args.num_hands < 1:
        raise ValueError("num_hands 必须大于等于 1。")
    if args.warmup_frames < 0 or args.measure_frames < 1:
        raise ValueError("预热帧数不能为负，计时帧数必须大于等于 1。")
    if args.window_frames < 0:
        raise ValueError("分段统计帧数不能为负。")

    source = FrameSource(args.video, args.width, args.height)
    detector = None
    try:
        detector, initialization_seconds = create_landmarker(args)
        timestamp_ms = 0
        for _ in range(args.warmup_frames):
            image = mp.Image(
                image_format=mp.ImageFormat.SRGB,
                data=source.read_rgb(),
            )
            detector.detect_for_video(image, timestamp_ms)
            timestamp_ms += 33

        latencies_ms: list[float] = []
        windows: list[dict[str, float | int]] = []
        window_latencies_ms: list[float] = []
        window_started = time.perf_counter()
        window_start_frame = 1
        detected_frame_count = 0
        maximum_hands = 0
        usage_before = resource.getrusage(resource.RUSAGE_SELF)
        wall_started = time.perf_counter()
        for frame_index in range(args.measure_frames):
            image = mp.Image(
                image_format=mp.ImageFormat.SRGB,
                data=source.read_rgb(),
            )
            frame_started = time.perf_counter()
            result = detector.detect_for_video(image, timestamp_ms)
            latency_ms = (time.perf_counter() - frame_started) * 1000.0
            latencies_ms.append(latency_ms)
            window_latencies_ms.append(latency_ms)
            hand_count = len(result.hand_landmarks)
            detected_frame_count += int(hand_count > 0)
            maximum_hands = max(maximum_hands, hand_count)
            timestamp_ms += 33
            frame_number = frame_index + 1
            window_complete = (
                args.window_frames > 0
                and (
                    frame_number % args.window_frames == 0
                    or frame_number == args.measure_frames
                )
            )
            if window_complete:
                window_wall_seconds = time.perf_counter() - window_started
                window_percentiles = np.percentile(
                    window_latencies_ms,
                    [50, 95, 99],
                )
                window_result: dict[str, float | int] = {
                    "start_frame": window_start_frame,
                    "end_frame": frame_number,
                    "frame_count": len(window_latencies_ms),
                    "wall_seconds": window_wall_seconds,
                    "throughput_fps": (
                        len(window_latencies_ms) / window_wall_seconds
                    ),
                    "latency_mean_ms": float(np.mean(window_latencies_ms)),
                    "latency_p50_ms": float(window_percentiles[0]),
                    "latency_p95_ms": float(window_percentiles[1]),
                    "latency_p99_ms": float(window_percentiles[2]),
                    "latency_max_ms": float(np.max(window_latencies_ms)),
                }
                windows.append(window_result)
                print(
                    json.dumps(
                        {"progress_window": window_result},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
                window_latencies_ms = []
                window_start_frame = frame_number + 1
                window_started = time.perf_counter()
        wall_seconds = time.perf_counter() - wall_started
        usage_after = resource.getrusage(resource.RUSAGE_SELF)
    finally:
        if detector is not None:
            detector.close()
        source.close()

    cpu_seconds = (
        usage_after.ru_utime
        + usage_after.ru_stime
        - usage_before.ru_utime
        - usage_before.ru_stime
    )
    percentile_values = np.percentile(latencies_ms, [50, 95, 99])
    return {
        "status": "ok",
        "delegate": args.delegate,
        "num_hands": args.num_hands,
        "model": str(args.model.resolve()),
        "video": str(args.video.resolve()) if args.video is not None else None,
        "python": sys.executable,
        "mediapipe_version": mp.__version__,
        "mediapipe_path": str(Path(mp.__file__).resolve()),
        "initialization_ms": initialization_seconds * 1000.0,
        "warmup_frames": args.warmup_frames,
        "measure_frames": args.measure_frames,
        "wall_seconds": wall_seconds,
        "throughput_fps": args.measure_frames / wall_seconds,
        "process_cpu_seconds": cpu_seconds,
        "process_cpu_percent_of_one_core": cpu_seconds / wall_seconds * 100.0,
        "latency_mean_ms": float(np.mean(latencies_ms)),
        "latency_min_ms": float(np.min(latencies_ms)),
        "latency_p50_ms": float(percentile_values[0]),
        "latency_p95_ms": float(percentile_values[1]),
        "latency_p99_ms": float(percentile_values[2]),
        "latency_max_ms": float(np.max(latencies_ms)),
        "detected_frame_count": detected_frame_count,
        "maximum_hands": maximum_hands,
        "window_frames": args.window_frames,
        "windows": windows,
    }


def main() -> int:
    """运行测试并把 JSON 同时写入终端和可选文件。"""
    args = parse_args()
    result = run_benchmark(args)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text, flush=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
