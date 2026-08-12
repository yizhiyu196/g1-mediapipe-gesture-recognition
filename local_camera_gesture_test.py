"""使用本地摄像头运行 MediaPipe 手势识别并把结果打印到终端。"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import sys
import time
from typing import Any

import cv2
import numpy as np

from camera_source import FrameSource
from gesture_recognizer import GestureResult, RuleBasedGestureRecognizer
from gesture_state_machine import GestureEventStateMachine, GestureStateResult
from hand_features import HandFeatureExtractor
from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    HandLandmarkerRunner,
    draw_result,
    load_project_config,
)
from hand_tracker import PrimaryHandTracker, TrackingResult
from realtime_hand_gestures import draw_primary_hand


GESTURE_NAMES = {
    "heart": "比心",
    "wave": "挥手",
    "handshake": "握手",
    "none": "无",
}
FORCED_CAMERA_FPS = 30.0


def parse_args() -> argparse.Namespace:
    """读取摄像头、视频、配置和终端日志参数。"""
    parser = argparse.ArgumentParser(
        description="使用本地摄像头测试 MediaPipe 手势识别并打印终端日志"
    )
    parser.add_argument("--camera", type=int, default=0, help="摄像头编号")
    parser.add_argument(
        "--video",
        type=Path,
        default=None,
        help="可选本地视频；提供后不打开摄像头",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--width",
        type=int,
        default=None,
        help="请求的摄像头宽度；默认读取 config.yaml",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=None,
        help="请求的摄像头高度；默认读取 config.yaml",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=0,
        help="处理帧数上限；0 表示一直运行到 Ctrl+C",
    )
    parser.add_argument(
        "--log-interval",
        type=float,
        default=1.0,
        help="周期状态日志间隔秒数",
    )
    parser.add_argument(
        "--no-preview",
        action="store_true",
        help="不打开摄像头画面，只保留终端日志",
    )
    return parser.parse_args()


def shortened(text: str, limit: int = 140) -> str:
    """压缩过长规则原因，避免单条终端日志占用多行。"""
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 1] + "…"


def gesture_scores_text(gesture: GestureResult) -> str:
    """把各规则候选分数转换为紧凑终端文本。"""
    scores = dict(gesture.candidate_scores)
    return ", ".join(
        f"{GESTURE_NAMES[label]}={scores.get(label, 0.0):.2f}"
        for label in ("heart", "wave", "handshake")
    )


def state_details(state_result: GestureStateResult) -> str:
    """返回候选进度、冷却或释放进度说明。"""
    if state_result.state == "CANDIDATE":
        label = GESTURE_NAMES.get(
            state_result.candidate_label or "none",
            state_result.candidate_label or "无",
        )
        return (
            f"{label}，进度={state_result.candidate_progress:.0%}，"
            f"命中={state_result.candidate_matches}/"
            f"{state_result.candidate_samples}"
        )
    if state_result.state == "COOLDOWN":
        return f"剩余={state_result.cooldown_remaining_ms / 1000.0:.1f}s"
    if state_result.state == "WAIT_RELEASE":
        return f"释放进度={state_result.release_progress:.0%}"
    return "等待动作"


def draw_preview_overlay(
    frame: np.ndarray,
    gesture: GestureResult,
    state_result: GestureStateResult,
    recent_event_label: str | None,
    inference_ms: float,
) -> None:
    """在预览画面绘制候选、事件状态和最近确认事件。"""
    scores = dict(gesture.candidate_scores)
    if state_result.state == "CANDIDATE":
        state_text = (
            f"CANDIDATE {state_result.candidate_label or '-'} "
            f"{state_result.candidate_progress:.0%}"
        )
    elif state_result.state == "COOLDOWN":
        state_text = (
            f"COOLDOWN {state_result.cooldown_remaining_ms / 1000.0:.1f}s"
        )
    elif state_result.state == "WAIT_RELEASE":
        state_text = f"WAIT_RELEASE {state_result.release_progress:.0%}"
    else:
        state_text = "IDLE"
    lines = (
        f"Gesture: {gesture.label}",
        (
            f"Scores: H {scores.get('heart', 0.0):.2f}  "
            f"W {scores.get('wave', 0.0):.2f}  "
            f"S {scores.get('handshake', 0.0):.2f}"
        ),
        f"State: {state_text}",
        f"Event: {recent_event_label or '-'}",
        f"Inference: {inference_ms:.1f} ms",
        "Q: quit   R: reset",
    )
    x_start, y_start = 8, 8
    x_end = min(frame.shape[1], 521)
    y_end = min(frame.shape[0], 195)
    if x_end > x_start and y_end > y_start:
        region = frame[y_start:y_end, x_start:x_end]
        cv2.addWeighted(region, 0.42, region, 0.0, 0.0, region)
    for index, line in enumerate(lines):
        color = (0, 255, 255) if line.startswith("Event:") else (255, 255, 255)
        cv2.putText(
            frame,
            line,
            (20, 35 + index * 29),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.68,
            color,
            2,
            cv2.LINE_AA,
        )


@dataclass
class TerminalReporter:
    """按变化和固定间隔输出候选、状态、事件和速度。"""

    log_interval: float
    source_name: str = "本地摄像头"
    started_at: float = field(default_factory=time.perf_counter)
    last_periodic_at: float = 0.0
    previous_candidate: str | None = None
    previous_state: str | None = None
    processed_frames: int = 0
    frames_with_hands: int = 0
    inference_total_ms: float = 0.0
    event_counts: Counter[str] = field(default_factory=Counter)
    recent_event_label: str | None = None
    recent_event_at: float = 0.0

    def report(
        self,
        hand_count: int,
        inference_ms: float,
        tracking: TrackingResult,
        gesture: GestureResult,
        state_result: GestureStateResult,
    ) -> None:
        """处理一帧结果，并在需要时立即打印日志。"""
        now = time.perf_counter()
        self.processed_frames += 1
        self.frames_with_hands += int(hand_count > 0)
        self.inference_total_ms += inference_ms

        if tracking.event in {"acquired", "switched", "lost"}:
            track_text = {
                "acquired": "获得主手",
                "switched": "切换主手",
                "lost": "主手丢失",
            }.get(tracking.event, tracking.event)
            print(
                f"[跟踪] {track_text}，track_id={tracking.track_id or '-'}",
                flush=True,
            )

        if gesture.label != self.previous_candidate:
            previous = GESTURE_NAMES.get(
                self.previous_candidate or "none",
                self.previous_candidate or "无",
            )
            current = GESTURE_NAMES.get(gesture.label, gesture.label)
            print(
                f"[候选变化] {previous} -> {current}；"
                f"{gesture_scores_text(gesture)}；"
                f"原因={shortened(gesture.reason)}",
                flush=True,
            )
            self.previous_candidate = gesture.label

        if state_result.state != self.previous_state:
            previous_state = self.previous_state or "未初始化"
            print(
                f"[状态变化] {previous_state} -> {state_result.state}；"
                f"{state_details(state_result)}",
                flush=True,
            )
            self.previous_state = state_result.state

        if state_result.event is not None:
            event = state_result.event
            self.event_counts[event.label] += 1
            self.recent_event_label = event.label
            self.recent_event_at = now
            print(
                f"[确认事件] {GESTURE_NAMES.get(event.label, event.label)}；"
                f"置信度={event.confidence:.2f}；"
                f"候选分数={event.candidate_score:.2f}；"
                f"{event.reason}",
                flush=True,
            )

        if now - self.last_periodic_at >= self.log_interval:
            self._print_periodic_status(
                now,
                hand_count,
                inference_ms,
                tracking,
                gesture,
                state_result,
            )
            self.last_periodic_at = now

    def preview_event_label(self) -> str | None:
        """让最近确认事件在预览画面保留两秒。"""
        if (
            self.recent_event_label is not None
            and time.perf_counter() - self.recent_event_at <= 2.0
        ):
            return self.recent_event_label
        return None

    def mark_manual_reset(self) -> None:
        """人工复位后让下一帧重新打印候选和状态。"""
        self.previous_candidate = None
        self.previous_state = None
        self.recent_event_label = None

    def _print_periodic_status(
        self,
        now: float,
        hand_count: int,
        inference_ms: float,
        tracking: TrackingResult,
        gesture: GestureResult,
        state_result: GestureStateResult,
    ) -> None:
        """每隔固定时间打印一行当前运行状态。"""
        elapsed = max(now - self.started_at, 1e-9)
        processing_fps = self.processed_frames / elapsed
        primary = tracking.primary_features
        if primary is None:
            primary_text = "无"
        elif primary.quality.valid:
            primary_text = "有效"
        else:
            primary_text = "低质量:" + ",".join(primary.quality.issues)
        print(
            f"[实时] 帧={self.processed_frames}，手={hand_count}，"
            f"主手={primary_text}，候选={GESTURE_NAMES[gesture.label]}，"
            f"状态={state_result.state}({state_details(state_result)})，"
            f"处理={processing_fps:.1f}FPS，推理={inference_ms:.1f}ms",
            flush=True,
        )

    def summary(
        self,
        termination_reason: str,
        finished_at: float | None = None,
    ) -> dict[str, Any]:
        """打印并返回本次终端测试汇总。"""
        end_time = finished_at if finished_at is not None else time.perf_counter()
        elapsed = max(end_time - self.started_at, 1e-9)
        average_inference_ms = (
            self.inference_total_ms / self.processed_frames
            if self.processed_frames
            else 0.0
        )
        summary = {
            "termination_reason": termination_reason,
            "processed_frames": self.processed_frames,
            "frames_with_hands": self.frames_with_hands,
            "elapsed_seconds": elapsed,
            "processing_fps": self.processed_frames / elapsed,
            "average_inference_ms": average_inference_ms,
            "event_counts": dict(self.event_counts),
        }
        print(f"\n===== {self.source_name}手势测试结束 =====")
        print(f"停止原因：{termination_reason}")
        print(f"处理帧数：{self.processed_frames}")
        print(f"检测到手的帧数：{self.frames_with_hands}")
        print(f"平均处理速度：{summary['processing_fps']:.1f} FPS")
        print(f"平均模型推理：{average_inference_ms:.1f} ms")
        print(
            "确认事件："
            + ", ".join(
                f"{GESTURE_NAMES[label]}={self.event_counts.get(label, 0)}"
                for label in ("heart", "wave", "handshake")
            )
        )
        return summary


def run(args: argparse.Namespace) -> dict[str, Any]:
    """打开本地输入并持续执行手势识别终端测试。"""
    if args.camera < 0:
        raise ValueError("摄像头编号不能小于 0。")
    if args.frames < 0:
        raise ValueError("处理帧数上限不能小于 0。")
    if args.log_interval <= 0:
        raise ValueError("终端日志间隔必须大于 0。")

    config_path = args.config.resolve()
    model_path = args.model.resolve()
    project_config = load_project_config(config_path)
    for section_name in (
        "hand_landmarker",
        "realtime",
        "hand_features",
        "hand_tracker",
        "heart_rule",
        "wave_rule",
        "handshake_rule",
        "gesture_state_machine",
    ):
        if not isinstance(project_config.get(section_name), dict):
            raise ValueError(f"项目配置缺少映射段：{section_name}")
    if not model_path.is_file():
        raise FileNotFoundError(f"找不到 Hand Landmarker 模型：{model_path}")

    realtime_config = project_config["realtime"]
    landmarker_config = project_config["hand_landmarker"]
    width = args.width or int(realtime_config["width"])
    height = args.height or int(realtime_config["height"])
    requested_fps = FORCED_CAMERA_FPS
    source = args.video.resolve() if args.video is not None else args.camera
    max_read_failures = int(realtime_config["max_read_failures"])

    extractor = HandFeatureExtractor(**project_config["hand_features"])
    tracker = PrimaryHandTracker(**project_config["hand_tracker"])
    recognizer = RuleBasedGestureRecognizer(
        heart_config=project_config["heart_rule"],
        wave_config=project_config["wave_rule"],
        handshake_config=project_config["handshake_rule"],
    )
    state_machine = GestureEventStateMachine(
        **project_config["gesture_state_machine"]
    )
    reporter = TerminalReporter(log_interval=args.log_interval)
    consecutive_read_failures = 0
    termination_reason = "未知"
    camera_frame_interval = 1.0 / FORCED_CAMERA_FPS
    last_camera_process_at: float | None = None

    with FrameSource(
        source=source,
        width=width,
        height=height,
        fps=requested_fps,
    ) as frame_source, HandLandmarkerRunner(
        model_path=model_path,
        num_hands=int(landmarker_config["num_hands"]),
        min_hand_detection_confidence=float(
            landmarker_config["min_hand_detection_confidence"]
        ),
        min_hand_presence_confidence=float(
            landmarker_config["min_hand_presence_confidence"]
        ),
        min_tracking_confidence=float(
            landmarker_config["min_tracking_confidence"]
        ),
        running_mode="VIDEO",
    ) as runner:
        metadata = frame_source.metadata()
        print("===== MediaPipe 本地摄像头手势测试 =====")
        print(f"输入源：{metadata['label']}")
        print(f"OpenCV 后端：{metadata['backend']}")
        print(
            f"实际画面：{metadata['width']}x{metadata['height']}，"
            f"{metadata['source_fps']:.1f} FPS"
        )
        if frame_source.is_camera:
            print(
                f"摄像头处理上限：{FORCED_CAMERA_FPS:.0f} FPS，"
                "超出帧直接丢弃"
            )
        print(f"模型：{model_path}")
        print("识别动作：比心、挥手、握手")
        if args.no_preview:
            print("停止方式：按 Ctrl+C\n")
        else:
            print("停止方式：在画面窗口按 Q，或在终端按 Ctrl+C")
            print("复位方式：在画面窗口按 R\n")
        reporter.started_at = time.perf_counter()

        try:
            while True:
                ok, frame, timestamp_ms = frame_source.read()
                if not ok or frame is None or timestamp_ms is None:
                    if not frame_source.is_camera:
                        termination_reason = "视频结束"
                        break
                    consecutive_read_failures += 1
                    if consecutive_read_failures >= max_read_failures:
                        raise RuntimeError(
                            "摄像头连续读取失败，已安全停止："
                            f"{consecutive_read_failures} 次。"
                        )
                    continue

                consecutive_read_failures = 0
                if frame_source.is_camera:
                    captured_at = time.perf_counter()
                    if (
                        last_camera_process_at is not None
                        and captured_at - last_camera_process_at
                        < camera_frame_interval
                    ):
                        continue
                    last_camera_process_at = captured_at
                inference_started = time.perf_counter()
                result = runner.detect_bgr(frame, timestamp_ms=timestamp_ms)
                inference_ms = (
                    time.perf_counter() - inference_started
                ) * 1000.0
                features = extractor.extract_frame(result)
                tracking = tracker.update(features)
                gesture = recognizer.recognize(
                    tracking.primary_features,
                    timestamp_ms=timestamp_ms,
                    reset_required=tracking.reset_required,
                )
                primary = tracking.primary_features
                state_result = state_machine.update(
                    gesture,
                    timestamp_ms,
                    primary_present=primary is not None,
                    quality_valid=(
                        primary.quality.valid if primary is not None else False
                    ),
                    reset_required=tracking.reset_required,
                )
                reporter.report(
                    len(result.hands),
                    inference_ms,
                    tracking,
                    gesture,
                    state_result,
                )

                if not args.no_preview:
                    annotated = draw_result(frame, result)
                    draw_primary_hand(annotated, tracking)
                    draw_preview_overlay(
                        annotated,
                        gesture,
                        state_result,
                        reporter.preview_event_label(),
                        inference_ms,
                    )
                    cv2.imshow("MediaPipe Local Camera Gesture Test", annotated)
                    key = cv2.waitKey(1) & 0xFF
                    if key == ord("q"):
                        termination_reason = "用户在预览窗口按下 Q"
                        break
                    if key == ord("r"):
                        tracker.reset()
                        recognizer.reset()
                        state_machine.reset()
                        reporter.mark_manual_reset()
                        print(
                            "[人工复位] 主手跟踪、动作历史和事件状态机已清空。",
                            flush=True,
                        )

                if args.frames > 0 and reporter.processed_frames >= args.frames:
                    termination_reason = "达到帧数上限"
                    break
        except KeyboardInterrupt:
            termination_reason = "用户按下 Ctrl+C"
        finally:
            if not args.no_preview:
                cv2.destroyAllWindows()

    return reporter.summary(termination_reason)


def main() -> None:
    """运行本地摄像头终端测试并输出友好错误。"""
    try:
        run(parse_args())
    except Exception as error:
        print(f"[错误] {error}", file=sys.stderr, flush=True)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
