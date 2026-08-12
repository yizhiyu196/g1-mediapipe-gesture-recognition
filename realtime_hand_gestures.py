"""使用 MediaPipe VIDEO 模式实时显示或无窗口验收手部关键点。"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import math
from pathlib import Path
import time
from typing import Any

import cv2
import numpy as np

from camera_source import FrameSource
from gesture_recognizer import GestureResult, RuleBasedGestureRecognizer
from gesture_state_machine import (
    GestureEventStateMachine,
    GestureStateResult,
)
from hand_features import HandFeatureExtractor, HandFeatures
from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    HandFrameResult,
    HandLandmarkerRunner,
    draw_result,
    load_project_config,
)
from hand_tracker import PrimaryHandTracker, TrackingResult


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "outputs" / "realtime"


@dataclass
class RuntimeStats:
    """累计实时处理速度、推理耗时和手部连续丢失情况。"""

    started_at: float
    processed_frames: int = 0
    frames_with_hands: int = 0
    frames_without_hands: int = 0
    current_missing_frames: int = 0
    max_consecutive_missing_frames: int = 0
    inference_total_ms: float = 0.0
    smoothed_fps: float = 0.0
    previous_frame_at: float | None = None
    finished_at: float | None = None
    valid_primary_frames: int = 0
    low_quality_primary_frames: int = 0
    primary_acquisitions: int = 0
    primary_switches: int = 0
    primary_lost_events: int = 0
    history_reset_events: int = 0
    frames_with_multiple_hands: int = 0
    small_primary_frames: int = 0
    edge_primary_frames: int = 0
    primary_scale_min: float = float("inf")
    primary_scale_max: float = 0.0
    heart_candidate_frames: int = 0
    wave_candidate_frames: int = 0
    handshake_candidate_frames: int = 0
    first_wave_candidate_frame: int = -1
    max_wave_candidate_score: float = 0.0
    max_wave_candidate_frame: int = -1
    max_wave_failed_checks: tuple[str, ...] = ()
    max_wave_evidence: tuple[dict[str, Any], ...] = ()
    idle_state_frames: int = 0
    candidate_state_frames: int = 0
    cooldown_state_frames: int = 0
    wait_release_state_frames: int = 0
    heart_confirmed_events: int = 0
    wave_confirmed_events: int = 0
    handshake_confirmed_events: int = 0
    first_confirmed_event_frame: int = -1
    confirmed_events: list[dict[str, Any]] = field(default_factory=list)
    candidate_runs: list[dict[str, Any]] = field(default_factory=list)
    active_candidate_run: dict[str, Any] | None = None
    rule_diagnostics: dict[str, dict[str, Any]] = field(default_factory=dict)

    def update(
        self,
        hand_count: int,
        inference_ms: float,
        tracking: TrackingResult,
        gesture: GestureResult,
        timestamp_ms: int,
        state_result: GestureStateResult,
        heart_result: GestureResult | None = None,
        wave_result: GestureResult | None = None,
        handshake_result: GestureResult | None = None,
    ) -> None:
        """使用一帧结果更新累计指标。"""
        now = time.perf_counter()
        if self.previous_frame_at is not None:
            frame_interval = now - self.previous_frame_at
            current_fps = 1.0 / frame_interval if frame_interval > 0 else 0.0
            self.smoothed_fps = (
                current_fps
                if self.smoothed_fps == 0.0
                else 0.9 * self.smoothed_fps + 0.1 * current_fps
            )
        self.previous_frame_at = now

        self.processed_frames += 1
        self.inference_total_ms += inference_ms
        if hand_count > 0:
            self.frames_with_hands += 1
            self.current_missing_frames = 0
        else:
            self.frames_without_hands += 1
            self.current_missing_frames += 1
            self.max_consecutive_missing_frames = max(
                self.max_consecutive_missing_frames,
                self.current_missing_frames,
            )
        if hand_count > 1:
            self.frames_with_multiple_hands += 1

        if tracking.primary_features is not None:
            primary = tracking.primary_features
            self.primary_scale_min = min(self.primary_scale_min, primary.scale)
            self.primary_scale_max = max(self.primary_scale_max, primary.scale)
            if primary.quality.valid:
                self.valid_primary_frames += 1
            else:
                self.low_quality_primary_frames += 1
            if "hand_too_small" in primary.quality.issues:
                self.small_primary_frames += 1
            if "near_frame_edge" in primary.quality.issues:
                self.edge_primary_frames += 1
        if tracking.event == "acquired":
            self.primary_acquisitions += 1
        elif tracking.event == "switched":
            self.primary_switches += 1
        elif tracking.event == "lost":
            self.primary_lost_events += 1
        if tracking.reset_required:
            self.history_reset_events += 1
        wave_score = (
            wave_result.candidate_score
            if wave_result is not None
            else dict(gesture.candidate_scores).get("wave", 0.0)
        )
        if wave_score > self.max_wave_candidate_score:
            self.max_wave_candidate_score = wave_score
            self.max_wave_candidate_frame = self.processed_frames - 1
            if wave_result is not None:
                self.max_wave_failed_checks = wave_result.failed_checks
                self.max_wave_evidence = tuple(
                    {
                        "name": item.name,
                        "passed": item.passed,
                        "value": item.value,
                        "requirement": item.requirement,
                    }
                    for item in wave_result.evidence
                )
        if gesture.label == "heart":
            self.heart_candidate_frames += 1
        elif gesture.label == "wave":
            self.wave_candidate_frames += 1
            if self.first_wave_candidate_frame < 0:
                self.first_wave_candidate_frame = self.processed_frames - 1
        elif gesture.label == "handshake":
            self.handshake_candidate_frames += 1
        self._update_candidate_runs(
            gesture.label,
            self.processed_frames - 1,
            timestamp_ms,
        )
        self._update_rule_diagnostics(
            "heart",
            heart_result,
            self.processed_frames - 1,
        )
        self._update_rule_diagnostics(
            "wave",
            wave_result,
            self.processed_frames - 1,
        )
        self._update_rule_diagnostics(
            "handshake",
            handshake_result,
            self.processed_frames - 1,
        )

        if state_result.state == "IDLE":
            self.idle_state_frames += 1
        elif state_result.state == "CANDIDATE":
            self.candidate_state_frames += 1
        elif state_result.state == "COOLDOWN":
            self.cooldown_state_frames += 1
        elif state_result.state == "WAIT_RELEASE":
            self.wait_release_state_frames += 1
        else:
            raise ValueError(f"未知手势事件状态：{state_result.state}")

        if state_result.event is not None:
            event = state_result.event
            if self.first_confirmed_event_frame < 0:
                self.first_confirmed_event_frame = self.processed_frames - 1
            if event.label == "heart":
                self.heart_confirmed_events += 1
            elif event.label == "wave":
                self.wave_confirmed_events += 1
            elif event.label == "handshake":
                self.handshake_confirmed_events += 1
            self.confirmed_events.append(
                {
                    "frame": self.processed_frames - 1,
                    **asdict(event),
                }
            )

    def to_dict(self) -> dict[str, Any]:
        """生成可写入 JSON 的统计结果。"""
        ended_at = self.finished_at or time.perf_counter()
        elapsed = max(ended_at - self.started_at, 0.0)
        candidate_runs = list(self.candidate_runs)
        if self.active_candidate_run is not None:
            candidate_runs.append(dict(self.active_candidate_run))
        return {
            "processed_frames": self.processed_frames,
            "frames_with_hands": self.frames_with_hands,
            "frames_without_hands": self.frames_without_hands,
            "hand_detection_rate": (
                self.frames_with_hands / self.processed_frames
                if self.processed_frames > 0
                else 0.0
            ),
            "max_consecutive_missing_frames": self.max_consecutive_missing_frames,
            "valid_primary_frames": self.valid_primary_frames,
            "low_quality_primary_frames": self.low_quality_primary_frames,
            "primary_acquisitions": self.primary_acquisitions,
            "primary_switches": self.primary_switches,
            "primary_lost_events": self.primary_lost_events,
            "history_reset_events": self.history_reset_events,
            "frames_with_multiple_hands": self.frames_with_multiple_hands,
            "small_primary_frames": self.small_primary_frames,
            "edge_primary_frames": self.edge_primary_frames,
            "primary_scale_min": (
                self.primary_scale_min
                if math.isfinite(self.primary_scale_min)
                else 0.0
            ),
            "primary_scale_max": self.primary_scale_max,
            "heart_candidate_frames": self.heart_candidate_frames,
            "wave_candidate_frames": self.wave_candidate_frames,
            "handshake_candidate_frames": self.handshake_candidate_frames,
            "first_wave_candidate_frame": self.first_wave_candidate_frame,
            "max_wave_candidate_score": self.max_wave_candidate_score,
            "max_wave_candidate_frame": self.max_wave_candidate_frame,
            "max_wave_failed_checks": list(self.max_wave_failed_checks),
            "max_wave_evidence": list(self.max_wave_evidence),
            "idle_state_frames": self.idle_state_frames,
            "candidate_state_frames": self.candidate_state_frames,
            "cooldown_state_frames": self.cooldown_state_frames,
            "wait_release_state_frames": self.wait_release_state_frames,
            "heart_confirmed_events": self.heart_confirmed_events,
            "wave_confirmed_events": self.wave_confirmed_events,
            "handshake_confirmed_events": self.handshake_confirmed_events,
            "total_confirmed_events": len(self.confirmed_events),
            "first_confirmed_event_frame": self.first_confirmed_event_frame,
            "confirmed_events": list(self.confirmed_events),
            "candidate_runs": candidate_runs,
            "rule_diagnostics": self.rule_diagnostics,
            "elapsed_seconds": elapsed,
            "end_to_end_fps": (
                self.processed_frames / elapsed if elapsed > 0 else 0.0
            ),
            "average_inference_ms": (
                self.inference_total_ms / self.processed_frames
                if self.processed_frames > 0
                else 0.0
            ),
        }

    def _update_candidate_runs(
        self,
        label: str,
        frame_index: int,
        timestamp_ms: int,
    ) -> None:
        """把连续同标签候选压缩为便于诊断的时间区间。"""
        candidate_label = label if label in {"heart", "wave", "handshake"} else None
        active_label = (
            self.active_candidate_run["label"]
            if self.active_candidate_run is not None
            else None
        )
        if self.active_candidate_run is not None and candidate_label != active_label:
            self.candidate_runs.append(dict(self.active_candidate_run))
            self.active_candidate_run = None
        if candidate_label is None:
            return
        if self.active_candidate_run is None:
            self.active_candidate_run = {
                "label": candidate_label,
                "start_frame": frame_index,
                "end_frame": frame_index,
                "start_timestamp_ms": timestamp_ms,
                "end_timestamp_ms": timestamp_ms,
                "frames": 1,
            }
            return
        self.active_candidate_run["end_frame"] = frame_index
        self.active_candidate_run["end_timestamp_ms"] = timestamp_ms
        self.active_candidate_run["frames"] += 1

    def _update_rule_diagnostics(
        self,
        label: str,
        result: GestureResult | None,
        frame_index: int,
    ) -> None:
        """累计各规则失败项，并保存最接近通过的失败帧证据。"""
        if result is None:
            return
        diagnostics = self.rule_diagnostics.setdefault(
            label,
            {
                "evaluated_frames": 0,
                "passed_frames": 0,
                "passed_examples": [],
                "failed_check_counts": {},
                "failed_check_examples": {},
                "max_failed_score": 0.0,
                "max_failed_frame": -1,
                "max_failed_checks": [],
                "max_failed_evidence": [],
            },
        )
        diagnostics["evaluated_frames"] += 1
        if result.label == label:
            diagnostics["passed_frames"] += 1
            passed_examples = diagnostics["passed_examples"]
            if len(passed_examples) < 12:
                passed_examples.append(
                    {
                        "frame": frame_index,
                        "evidence": {
                            evidence.name: evidence.value
                            for evidence in result.evidence
                        },
                    }
                )
            return
        failed_counts = diagnostics["failed_check_counts"]
        failed_examples = diagnostics["failed_check_examples"]
        for item in result.evidence:
            if item.passed:
                continue
            failed_counts[item.name] = failed_counts.get(item.name, 0) + 1
            examples = failed_examples.setdefault(item.name, [])
            if len(examples) < 12:
                examples.append(
                    {
                        "frame": frame_index,
                        "value": item.value,
                        "evidence": {
                            evidence.name: evidence.value
                            for evidence in result.evidence
                        },
                    }
                )
        if result.candidate_score <= diagnostics["max_failed_score"]:
            return
        diagnostics["max_failed_score"] = result.candidate_score
        diagnostics["max_failed_frame"] = frame_index
        diagnostics["max_failed_checks"] = list(result.failed_checks)
        diagnostics["max_failed_evidence"] = [
            {
                "name": item.name,
                "passed": item.passed,
                "value": item.value,
                "requirement": item.requirement,
            }
            for item in result.evidence
        ]

    def finish(self) -> None:
        """冻结统计结束时间，避免保存文件耗时混入逐帧速度。"""
        if self.finished_at is None:
            self.finished_at = time.perf_counter()


def project_relative_path(value: str | Path) -> Path:
    """把配置中的相对路径固定到 MediaPipe 项目目录。"""
    path = Path(value)
    return path.resolve() if path.is_absolute() else (PROJECT_DIR / path).resolve()


def parse_args() -> argparse.Namespace:
    """读取实时输入、模型、显示方式和验收参数。"""
    config_parser = argparse.ArgumentParser(add_help=False)
    config_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    known_args, _ = config_parser.parse_known_args()
    project_config = load_project_config(known_args.config)
    landmarker_config = project_config["hand_landmarker"]
    realtime_config = project_config.get("realtime")
    feature_config = project_config.get("hand_features")
    tracker_config = project_config.get("hand_tracker")
    heart_config = project_config.get("heart_rule")
    wave_config = project_config.get("wave_rule")
    handshake_config = project_config.get("handshake_rule")
    state_machine_config = project_config.get("gesture_state_machine")
    if not isinstance(realtime_config, dict):
        raise ValueError("项目配置缺少映射段：realtime")
    if not isinstance(feature_config, dict):
        raise ValueError("项目配置缺少映射段：hand_features")
    if not isinstance(tracker_config, dict):
        raise ValueError("项目配置缺少映射段：hand_tracker")
    if not isinstance(heart_config, dict):
        raise ValueError("项目配置缺少映射段：heart_rule")
    if not isinstance(wave_config, dict):
        raise ValueError("项目配置缺少映射段：wave_rule")
    if not isinstance(handshake_config, dict):
        raise ValueError("项目配置缺少映射段：handshake_rule")
    if not isinstance(state_machine_config, dict):
        raise ValueError("项目配置缺少映射段：gesture_state_machine")

    parser = argparse.ArgumentParser(
        description="电脑摄像头或视频文件的实时 MediaPipe 手部检测",
        parents=[config_parser],
    )
    parser.add_argument(
        "--source",
        default=realtime_config["source"],
        help="摄像头编号或本地视频路径",
    )
    parser.add_argument("--width", type=int, default=int(realtime_config["width"]))
    parser.add_argument(
        "--height", type=int, default=int(realtime_config["height"])
    )
    parser.add_argument(
        "--fps", type=float, default=float(realtime_config["camera_fps"])
    )
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=project_relative_path(realtime_config["output_dir"]),
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="不显示窗口，处理指定帧数后保存结果",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=int(realtime_config["headless_frames"]),
        help="无窗口模式下最多处理的有效帧数",
    )
    parser.add_argument(
        "--max-read-failures",
        type=int,
        default=int(realtime_config["max_read_failures"]),
        help="摄像头连续读取失败多少次后停止",
    )
    parser.add_argument(
        "--num-hands", type=int, default=int(landmarker_config["num_hands"])
    )
    parser.add_argument(
        "--detection-confidence",
        type=float,
        default=float(landmarker_config["min_hand_detection_confidence"]),
    )
    parser.add_argument(
        "--presence-confidence",
        type=float,
        default=float(landmarker_config["min_hand_presence_confidence"]),
    )
    parser.add_argument(
        "--tracking-confidence",
        type=float,
        default=float(landmarker_config["min_tracking_confidence"]),
    )
    parser.set_defaults(
        feature_config=dict(feature_config),
        tracker_config=dict(tracker_config),
        heart_config=dict(heart_config),
        wave_config=dict(wave_config),
        handshake_config=dict(handshake_config),
        state_machine_config=dict(state_machine_config),
    )
    return parser.parse_args()


def add_status_overlay(
    frame: np.ndarray,
    result: HandFrameResult,
    features: tuple[HandFeatures, ...],
    tracking: TrackingResult,
    gesture: GestureResult,
    state_result: GestureStateResult,
    stats: RuntimeStats,
    inference_ms: float,
    source_label: str,
    show_controls: bool,
) -> None:
    """绘制速度、主手、质量和四指伸屈状态。"""
    handedness = ", ".join(
        f"{hand.handedness}:{hand.handedness_score:.2f}" for hand in result.hands
    )
    scales = ", ".join(
        f"{feature.scale:.3f}" for feature in features
    )
    primary = tracking.primary_features
    if primary is None:
        primary_text = f"T{tracking.track_id or '-'} {tracking.event}"
        quality_text = "-"
        finger_text = "-"
    else:
        primary_text = (
            f"T{tracking.track_id} H{primary.hand_index} {tracking.event}"
        )
        quality_text = (
            "OK"
            if primary.quality.valid
            else ",".join(primary.quality.issues)
        )
        finger_text = " ".join(
            f"{finger.name[0].upper()}:"
            f"{'E' if finger.extended else ('C' if finger.curled else '-')}"
            for finger in primary.fingers
        )
    source_name = (
        source_label
        if source_label.startswith("camera:")
        else Path(source_label).name
    )
    score_text = " ".join(
        f"{label}:{score:.2f}"
        for label, score in gesture.candidate_scores
    )
    if state_result.state == "CANDIDATE":
        state_detail = (
            f" {state_result.candidate_label} "
            f"{state_result.candidate_progress:.0%}"
        )
    elif state_result.state == "COOLDOWN":
        state_detail = f" {state_result.cooldown_remaining_ms / 1000.0:.1f}s"
    elif state_result.state == "WAIT_RELEASE":
        state_detail = f" {state_result.release_progress:.0%}"
    else:
        state_detail = ""
    event_text = (
        state_result.event.label if state_result.event is not None else "-"
    )
    lines = [
        f"FPS: {stats.smoothed_fps:.1f}",
        f"Inference: {inference_ms:.1f} ms",
        f"Hands: {len(result.hands)}",
        f"Handedness: {handedness or '-'}",
        f"Scale: {scales or '-'}",
        f"Primary: {primary_text}",
        f"Quality: {quality_text}",
        f"Fingers: {finger_text}",
        f"Gesture: {gesture.label}  Scores: {score_text or '-'}",
        f"State: {state_result.state}{state_detail}  Event: {event_text}",
        f"Source: {source_name}",
    ]
    if show_controls:
        lines.append("Q: quit   S: save   R: reset")

    overlay_height = 18 + len(lines) * 29
    overlay = frame.copy()
    cv2.rectangle(overlay, (8, 8), (590, overlay_height), (0, 0, 0), -1)
    cv2.addWeighted(overlay, 0.55, frame, 0.45, 0.0, frame)
    for index, line in enumerate(lines):
        cv2.putText(
            frame,
            line,
            (20, 35 + index * 29),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (0, 255, 255) if show_controls and index == len(lines) - 1 else (0, 255, 0),
            2,
            cv2.LINE_AA,
        )


def draw_primary_hand(
    frame: np.ndarray,
    tracking: TrackingResult,
) -> None:
    """用包围框和掌心圆标出当前主手及其质量状态。"""
    feature = tracking.primary_features
    if feature is None:
        return
    height, width = frame.shape[:2]
    x_min, y_min, x_max, y_max = feature.bbox
    first = (
        int(max(0.0, min(1.0, x_min)) * (width - 1)),
        int(max(0.0, min(1.0, y_min)) * (height - 1)),
    )
    second = (
        int(max(0.0, min(1.0, x_max)) * (width - 1)),
        int(max(0.0, min(1.0, y_max)) * (height - 1)),
    )
    center = (
        int(max(0.0, min(1.0, feature.palm_center[0])) * (width - 1)),
        int(max(0.0, min(1.0, feature.palm_center[1])) * (height - 1)),
    )
    color = (0, 220, 0) if feature.quality.valid else (0, 140, 255)
    cv2.rectangle(frame, first, second, color, 3, cv2.LINE_AA)
    cv2.circle(frame, center, 8, color, -1, cv2.LINE_AA)


def save_frame(frame: np.ndarray, output_dir: Path, filename: str) -> Path:
    """保存实时骨架截图并返回绝对路径。"""
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / filename
    if not cv2.imwrite(str(output_path), frame):
        raise RuntimeError(f"实时结果图保存失败：{output_path}")
    return output_path


def write_summary(
    args: argparse.Namespace,
    source_metadata: dict[str, Any],
    stats: RuntimeStats,
    runner: HandLandmarkerRunner,
    feature_extractor: HandFeatureExtractor,
    tracker: PrimaryHandTracker,
    recognizer: RuleBasedGestureRecognizer,
    state_machine: GestureEventStateMachine,
    last_tracking: TrackingResult,
    last_gesture: GestureResult,
    last_state_result: GestureStateResult,
    termination_reason: str,
    result_image: Path,
) -> Path:
    """保存本次实时或无窗口运行的参数与统计指标。"""
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "realtime_summary.json"
    payload = {
        "created_at": datetime.now().astimezone().isoformat(),
        "source": source_metadata,
        "model": str(runner.model_path),
        "parameters": runner.parameters,
        "feature_parameters": feature_extractor.parameters,
        "tracker_parameters": tracker.parameters,
        "gesture_rule_parameters": recognizer.parameters,
        "gesture_state_machine_parameters": state_machine.parameters,
        "requested": {
            "width": args.width,
            "height": args.height,
            "camera_fps": args.fps,
            "headless": args.headless,
            "headless_frames": args.frames,
        },
        "termination_reason": termination_reason,
        "result_image": str(result_image.resolve()),
        "statistics": stats.to_dict(),
        "last_tracking": asdict(last_tracking),
        "last_gesture": asdict(last_gesture),
        "last_state_result": asdict(last_state_result),
    }
    summary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary_path


def run(args: argparse.Namespace) -> tuple[Path, Path, dict[str, Any]]:
    """运行实时检测循环并返回结果图、汇总文件和统计指标。"""
    if args.frames < 1:
        raise ValueError("无窗口处理帧数必须大于 0。")
    if args.max_read_failures < 1:
        raise ValueError("摄像头最大连续读取失败次数必须大于 0。")

    stats = RuntimeStats(started_at=time.perf_counter())
    last_annotated: np.ndarray | None = None
    consecutive_read_failures = 0
    termination_reason = "unknown"
    output_dir = args.output_dir.resolve()
    source_metadata: dict[str, Any]
    feature_extractor = HandFeatureExtractor(**args.feature_config)
    tracker = PrimaryHandTracker(**args.tracker_config)
    recognizer = RuleBasedGestureRecognizer(
        heart_config=args.heart_config,
        wave_config=args.wave_config,
        handshake_config=args.handshake_config,
    )
    state_machine = GestureEventStateMachine(**args.state_machine_config)
    last_tracking: TrackingResult | None = None
    last_gesture: GestureResult | None = None
    last_state_result: GestureStateResult | None = None

    with FrameSource(
        source=args.source,
        width=args.width,
        height=args.height,
        fps=args.fps,
    ) as frame_source, HandLandmarkerRunner(
        model_path=args.model,
        num_hands=args.num_hands,
        min_hand_detection_confidence=args.detection_confidence,
        min_hand_presence_confidence=args.presence_confidence,
        min_tracking_confidence=args.tracking_confidence,
        running_mode="VIDEO",
    ) as runner:
        source_metadata = frame_source.metadata()
        print(f"输入源：{source_metadata['label']}")
        print(f"OpenCV 后端：{source_metadata['backend']}")
        print(
            "实际输入："
            f"{source_metadata['width']}x{source_metadata['height']}，"
            f"{source_metadata['source_fps']:.1f} FPS"
        )
        # 初始化模型和摄像头不计入端到端逐帧处理速度。
        stats.started_at = time.perf_counter()

        while True:
            ok, frame, timestamp_ms = frame_source.read()
            if not ok or frame is None or timestamp_ms is None:
                if not frame_source.is_camera:
                    termination_reason = "end_of_file"
                    break
                consecutive_read_failures += 1
                if consecutive_read_failures >= args.max_read_failures:
                    raise RuntimeError(
                        "摄像头连续读取失败，已安全停止："
                        f"{consecutive_read_failures} 次。"
                    )
                continue

            consecutive_read_failures = 0
            inference_started = time.perf_counter()
            result = runner.detect_bgr(frame, timestamp_ms=timestamp_ms)
            inference_ms = (time.perf_counter() - inference_started) * 1000.0
            features = feature_extractor.extract_frame(result)
            tracking = tracker.update(features)
            last_tracking = tracking
            gesture = recognizer.recognize(
                tracking.primary_features,
                timestamp_ms=timestamp_ms,
                reset_required=tracking.reset_required,
            )
            last_gesture = gesture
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
            last_state_result = state_result
            stats.update(
                len(result.hands),
                inference_ms,
                tracking,
                gesture,
                timestamp_ms,
                state_result,
                recognizer.last_heart_result,
                recognizer.last_wave_result,
                recognizer.last_handshake_result,
            )

            annotated = draw_result(frame, result)
            draw_primary_hand(annotated, tracking)
            add_status_overlay(
                annotated,
                result,
                features,
                tracking,
                gesture,
                state_result,
                stats,
                inference_ms,
                frame_source.label,
                show_controls=not args.headless,
            )
            last_annotated = annotated

            if args.headless:
                if stats.processed_frames >= args.frames:
                    termination_reason = "frame_limit"
                    break
                continue

            cv2.imshow("Realtime MediaPipe Hands", annotated)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                termination_reason = "user_quit"
                break
            if key == ord("s"):
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                screenshot_path = save_frame(
                    annotated,
                    output_dir / "screenshots",
                    f"hand_landmarks_{timestamp}.jpg",
                )
                print(f"实时截图已保存：{screenshot_path}")
            if key == ord("r"):
                tracker.reset()
                recognizer.reset()
                state_machine.reset()
                print("主手跟踪、动作历史和事件状态机已手动复位。")

        if (
            last_annotated is None
            or last_tracking is None
            or last_gesture is None
            or last_state_result is None
        ):
            raise RuntimeError("输入源没有提供可用于手部检测的有效画面。")

        stats.finish()
        result_image = save_frame(
            last_annotated,
            output_dir,
            "realtime_hand_test.jpg",
        )
        summary_path = write_summary(
            args,
            source_metadata,
            stats,
            runner,
            feature_extractor,
            tracker,
            recognizer,
            state_machine,
            last_tracking,
            last_gesture,
            last_state_result,
            termination_reason,
            result_image,
        )

    statistics = stats.to_dict()
    print(f"成功处理帧数：{statistics['processed_frames']}")
    print(f"检测到手的帧数：{statistics['frames_with_hands']}")
    print(f"端到端处理帧率：{statistics['end_to_end_fps']:.1f} FPS")
    print(f"平均模型推理耗时：{statistics['average_inference_ms']:.1f} ms")
    print(
        "最长连续未检出："
        f"{statistics['max_consecutive_missing_frames']} 帧"
    )
    print(f"有效主手帧数：{statistics['valid_primary_frames']}")
    print(f"低质量主手帧数：{statistics['low_quality_primary_frames']}")
    print(f"主手切换次数：{statistics['primary_switches']}")
    print(f"历史清空事件：{statistics['history_reset_events']}")
    print(f"比心候选帧数：{statistics['heart_candidate_frames']}")
    print(f"挥手候选帧数：{statistics['wave_candidate_frames']}")
    print(f"握手候选帧数：{statistics['handshake_candidate_frames']}")
    print(f"确认事件总数：{statistics['total_confirmed_events']}")
    print(
        "确认事件明细："
        f"heart={statistics['heart_confirmed_events']}，"
        f"wave={statistics['wave_confirmed_events']}，"
        f"handshake={statistics['handshake_confirmed_events']}"
    )
    print(f"最终事件状态：{last_state_result.state}")
    print(f"验收结果图：{result_image}")
    print(f"验收汇总：{summary_path}")
    return result_image, summary_path, statistics


def main() -> None:
    """解析参数并启动 MediaPipe 实时手部检测。"""
    args = parse_args()
    try:
        run(args)
    finally:
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
