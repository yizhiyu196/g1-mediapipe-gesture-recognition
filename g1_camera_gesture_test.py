"""读取 G1 头部相机，显示预览并在终端打印 MediaPipe 手势事件。"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from pathlib import Path
import sys
import time
from typing import Any, Iterator

import cv2

from g1_action_dispatcher import G1ActionDispatcher
from g1_camera_source import (
    DEFAULT_CONNECTION_FILE,
    DEFAULT_HOST,
    DEFAULT_NETWORK_INTERFACE,
    DEFAULT_USER,
    G1SshCameraSource,
    load_connection_settings,
)
from g1_robot_action import G1ActionError, G1RemoteActionClient
from g1_teleimager_source import G1TeleimagerCameraSource
from gesture_recognizer import RuleBasedGestureRecognizer
from gesture_state_machine import GestureEventStateMachine
from hand_features import HandFeatureExtractor
from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    HandLandmarkerRunner,
    draw_result,
    load_project_config,
)
from hand_tracker import PrimaryHandTracker
from local_camera_gesture_test import (
    TerminalReporter,
    draw_preview_overlay,
)
from realtime_hand_gestures import draw_primary_hand


MAX_CAMERA_FPS = 30.0


def parse_args() -> argparse.Namespace:
    """读取 G1 连接、模型、预览和日志参数。"""
    parser = argparse.ArgumentParser(
        description="读取 G1 头部相机并在终端打印 MediaPipe 手势事件"
    )
    parser.add_argument(
        "--connection-file",
        type=Path,
        default=DEFAULT_CONNECTION_FILE,
        help="包含 G1 SSH 账号信息的说明文件，默认读取工作区 1.txt",
    )
    parser.add_argument(
        "--host",
        default=None,
        help=f"G1 SSH 地址，默认自动读取或使用 {DEFAULT_HOST}",
    )
    parser.add_argument(
        "--user",
        default=None,
        help=f"G1 SSH 用户，默认自动读取或使用 {DEFAULT_USER}",
    )
    parser.add_argument(
        "--transport",
        choices=("teleimager", "video-client"),
        default="teleimager",
        help="取流方式；默认使用 30 FPS teleimager ZMQ",
    )
    parser.add_argument(
        "--network-interface",
        default=DEFAULT_NETWORK_INTERFACE,
        help="G1 端供 Unitree SDK 使用的网卡名称",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=MAX_CAMERA_FPS,
        help="G1 相机传输帧率上限，最大 30 FPS",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--frames",
        type=int,
        default=0,
        help="处理帧数上限；0 表示一直运行到用户停止",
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
        help="不打开 G1 相机画面，只保留终端日志",
    )
    parser.add_argument(
        "--enable-robot-actions",
        action="store_true",
        help="显式允许确认事件触发 G1 预置动作，默认关闭",
    )
    parser.add_argument(
        "--robot-in-motion-mode",
        action="store_true",
        help="确认机器人已按官方流程进入常规运控模式",
    )
    return parser.parse_args()


def _load_pipeline_config(config_path: Path) -> dict[str, Any]:
    """加载并检查实时手势识别所需的全部配置段。"""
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
    return project_config


def _validate_robot_action_options(args: argparse.Namespace) -> None:
    """要求自动动作同时具备启用和运控模式双重确认。"""
    if args.robot_in_motion_mode and not args.enable_robot_actions:
        raise ValueError(
            "未提供 --enable-robot-actions，不能单独使用运控模式确认参数。"
        )
    if args.enable_robot_actions and not args.robot_in_motion_mode:
        raise ValueError(
            "启用机器人动作时必须同时提供 --robot-in-motion-mode。"
        )


@contextmanager
def _robot_action_context(
    args: argparse.Namespace,
    settings: Any,
) -> Iterator[G1ActionDispatcher | None]:
    """完成动作服务预检，并保证退出时等待动作和释放手臂。"""
    if not args.enable_robot_actions:
        yield None
        return

    client = G1RemoteActionClient(settings, require_mode_check=False)
    status = client.status()
    if not status.get("motion_switcher_ready"):
        raise G1ActionError(
            "主运动服务未稳定进入 ai，拒绝启动视觉自动动作。"
        )
    dispatcher = G1ActionDispatcher(client)
    dispatcher.start()
    print("[动作预检] ai 主运动服务和固件动作白名单均已通过。", flush=True)
    try:
        yield dispatcher
    finally:
        dispatcher.close(send_release=True)


def _draw_robot_action_status(
    frame: Any,
    dispatcher: G1ActionDispatcher | None,
) -> None:
    """在预览底部显示动作接口是否关闭、就绪或正在运行。"""
    text = "ROBOT ACTIONS: OFF"
    color = (160, 160, 160)
    if dispatcher is not None:
        text = dispatcher.preview_text()
        color = (0, 255, 0)
        if "RUNNING" in text or "QUEUED" in text:
            color = (0, 255, 255)
        elif "ERROR" in text:
            color = (0, 0, 255)
    height, width = frame.shape[:2]
    x_start = 8
    y_start = max(0, height - 48)
    x_end = min(width, 521)
    y_end = max(y_start, height - 7)
    if x_end > x_start and y_end > y_start:
        region = frame[y_start:y_end, x_start:x_end]
        cv2.addWeighted(region, 0.42, region, 0.0, 0.0, region)
    cv2.putText(
        frame,
        text,
        (20, height - 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        color,
        2,
        cv2.LINE_AA,
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    """打开 G1 相机，持续识别，并按显式授权选择是否执行动作。"""
    if args.frames < 0:
        raise ValueError("处理帧数上限不能小于 0。")
    if args.log_interval <= 0:
        raise ValueError("终端日志间隔必须大于 0。")
    if not 0 < args.fps <= MAX_CAMERA_FPS:
        raise ValueError("G1 相机传输帧率必须位于 0～30 FPS。")
    _validate_robot_action_options(args)

    config_path = args.config.resolve()
    model_path = args.model.resolve()
    if not model_path.is_file():
        raise FileNotFoundError(f"找不到 Hand Landmarker 模型：{model_path}")
    project_config = _load_pipeline_config(config_path)
    landmarker_config = project_config["hand_landmarker"]
    realtime_config = project_config["realtime"]
    max_read_failures = int(realtime_config["max_read_failures"])

    settings = load_connection_settings(
        connection_file=args.connection_file,
        host=args.host,
        user=args.user,
    )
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
    reporter = TerminalReporter(
        log_interval=args.log_interval,
        source_name="G1 头部相机",
    )
    consecutive_read_failures = 0
    termination_reason = "未知"
    recognition_finished_at: float | None = None

    if args.transport == "teleimager":
        camera_source = G1TeleimagerCameraSource(settings=settings)
    else:
        camera_source = G1SshCameraSource(
            settings=settings,
            network_interface=args.network_interface,
            fps=args.fps,
        )
    action_dispatcher: G1ActionDispatcher | None = None
    with _robot_action_context(args, settings) as action_dispatcher, camera_source as frame_source, HandLandmarkerRunner(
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
        print("===== MediaPipe G1 头部相机手势测试 =====")
        print(f"G1 地址：{settings.host}")
        print(f"取流模式：{args.transport}")
        if args.transport == "video-client":
            print(f"远程 SDK 网卡：{args.network_interface}")
        print(f"取图链路：{metadata['backend']}")
        print(
            f"实际画面：{metadata['width']}x{metadata['height']}，"
            f"传输上限 {metadata['source_fps']:.1f} FPS"
        )
        print(f"模型：{model_path}")
        print("识别动作：比心、挥手、握手")
        if action_dispatcher is None:
            print("动作接口：关闭，识别结果不会让机器人运动")
        else:
            print("动作接口：已显式开启，确认事件将触发 G1 预置动作")
            print("动作并发：单工作线程；动作忙碌期间的新事件将被丢弃")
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
                    consecutive_read_failures += 1
                    if consecutive_read_failures >= max_read_failures:
                        raise RuntimeError(
                            "G1 相机连续读取失败，已安全停止："
                            f"{consecutive_read_failures} 次。"
                        )
                    continue

                consecutive_read_failures = 0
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
                if action_dispatcher is not None:
                    action_snapshot = action_dispatcher.snapshot()
                    if action_snapshot.state == "faulted":
                        raise G1ActionError(
                            "动作线程已经故障，视觉闭环已安全停止："
                            f"{action_snapshot.last_error}"
                        )
                    if state_result.event is not None:
                        action_dispatcher.submit(state_result.event.label)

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
                    _draw_robot_action_status(annotated, action_dispatcher)
                    cv2.imshow("MediaPipe G1 Camera Gesture Test", annotated)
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
            recognition_finished_at = time.perf_counter()
            if not args.no_preview:
                cv2.destroyAllWindows()

    summary = reporter.summary(
        termination_reason,
        finished_at=recognition_finished_at,
    )
    summary.update(
        {
            "network_frames_received": camera_source.received_frames,
            "stale_frames_dropped": camera_source.dropped_frames,
            "robot_actions_enabled": action_dispatcher is not None,
            "robot_action_summary": (
                action_dispatcher.summary()
                if action_dispatcher is not None
                else None
            ),
        }
    )
    print(f"网络接收帧：{camera_source.received_frames}")
    print(f"为降低延迟丢弃旧帧：{camera_source.dropped_frames}")
    if action_dispatcher is not None:
        action_summary = action_dispatcher.summary()
        print(
            "机器人动作："
            f"完成={action_summary['completed_actions']}，"
            f"失败={action_summary['failed_actions']}，"
            f"忙碌丢弃={action_summary['dropped_events']}，"
            f"退出复位失败={action_summary['release_failures']}"
        )
    return summary


def main() -> None:
    """运行 G1 相机手势测试并输出友好错误。"""
    try:
        run(parse_args())
    except Exception as error:
        print(f"[错误] {error}", file=sys.stderr, flush=True)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
