"""批量运行测试视频并汇总跟踪质量与单帧动作候选。"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    load_project_config,
)
from realtime_hand_gestures import run as run_realtime


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = PROJECT_DIR / "test_videos"
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "outputs" / "stage3_video_validation"
SUPPORTED_SUFFIXES = {".mp4", ".avi", ".mov", ".mkv", ".webm"}


def parse_args() -> argparse.Namespace:
    """读取视频目录、输出目录、模型和配置路径。"""
    parser = argparse.ArgumentParser(
        description="批量验收手部跟踪和单帧动作候选视频"
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--max-frames",
        type=int,
        default=1_000_000,
        help="每段视频最多处理帧数，默认值足以处理完整视频",
    )
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        help="任一视频失败时返回非零退出码",
    )
    parser.add_argument(
        "--expect-no-heart",
        action="store_true",
        help="把任一比心候选帧视为负样本验收失败",
    )
    parser.add_argument(
        "--expect-no-wave",
        action="store_true",
        help="把任一挥手候选帧视为负样本验收失败",
    )
    parser.add_argument(
        "--expect-no-handshake",
        action="store_true",
        help="把任一握手候选帧视为负样本验收失败",
    )
    return parser.parse_args()


def collect_videos(input_dir: Path) -> list[Path]:
    """收集目录内所有支持的视频文件。"""
    input_dir = input_dir.resolve()
    if not input_dir.is_dir():
        raise FileNotFoundError(f"找不到测试视频目录：{input_dir}")
    videos = sorted(
        path
        for path in input_dir.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
    )
    if not videos:
        raise RuntimeError(f"测试视频目录中没有支持的视频：{input_dir}")
    return videos


def build_runtime_args(
    args: argparse.Namespace,
    video_path: Path,
    video_output_dir: Path,
    project_config: dict[str, Any],
) -> SimpleNamespace:
    """把项目配置转换为单段视频实时循环所需参数。"""
    landmarker = project_config["hand_landmarker"]
    realtime = project_config["realtime"]
    return SimpleNamespace(
        config=args.config,
        source=str(video_path.resolve()),
        width=int(realtime["width"]),
        height=int(realtime["height"]),
        fps=float(realtime["camera_fps"]),
        model=args.model,
        output_dir=video_output_dir,
        headless=True,
        frames=args.max_frames,
        max_read_failures=int(realtime["max_read_failures"]),
        num_hands=int(landmarker["num_hands"]),
        detection_confidence=float(
            landmarker["min_hand_detection_confidence"]
        ),
        presence_confidence=float(landmarker["min_hand_presence_confidence"]),
        tracking_confidence=float(landmarker["min_tracking_confidence"]),
        feature_config=dict(project_config["hand_features"]),
        tracker_config=dict(project_config["hand_tracker"]),
        heart_config=dict(project_config["heart_rule"]),
        wave_config=dict(project_config["wave_rule"]),
        handshake_config=dict(project_config["handshake_rule"]),
        state_machine_config=dict(project_config["gesture_state_machine"]),
    )


def aggregate_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总全部成功视频的帧数、质量和跟踪事件。"""
    successful = [record for record in records if record["status"] == "passed"]
    processed = [record for record in records if record["statistics"]]
    totals = Counter()
    for record in processed:
        statistics = record["statistics"]
        for key in (
            "processed_frames",
            "frames_with_hands",
            "frames_without_hands",
            "valid_primary_frames",
            "low_quality_primary_frames",
            "primary_acquisitions",
            "primary_switches",
            "primary_lost_events",
            "history_reset_events",
            "frames_with_multiple_hands",
            "small_primary_frames",
            "edge_primary_frames",
            "heart_candidate_frames",
            "wave_candidate_frames",
            "handshake_candidate_frames",
            "heart_confirmed_events",
            "wave_confirmed_events",
            "handshake_confirmed_events",
            "total_confirmed_events",
        ):
            totals[key] += int(statistics[key])

    processed_frames = totals["processed_frames"]
    return {
        "video_count": len(records),
        "passed_videos": len(successful),
        "failed_videos": len(records) - len(successful),
        **dict(totals),
        "hand_detection_rate": (
            totals["frames_with_hands"] / processed_frames
            if processed_frames > 0
            else 0.0
        ),
        "valid_primary_rate": (
            totals["valid_primary_frames"] / processed_frames
            if processed_frames > 0
            else 0.0
        ),
    }


def run_batch(args: argparse.Namespace) -> dict[str, Any]:
    """依次处理全部视频并保存跟踪与动作候选汇总 JSON。"""
    if args.max_frames < 1:
        raise ValueError("每段视频最大处理帧数必须大于 0。")
    videos = collect_videos(args.input_dir)
    project_config = load_project_config(args.config)
    for section_name in (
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

    output_dir = args.output_dir.resolve()
    records: list[dict[str, Any]] = []
    for video_path in videos:
        print(f"\n===== {video_path.name} =====")
        video_output_dir = output_dir / video_path.stem
        runtime_args = build_runtime_args(
            args,
            video_path,
            video_output_dir,
            project_config,
        )
        try:
            result_image, summary_path, statistics = run_realtime(runtime_args)
            heart_candidates = int(statistics["heart_candidate_frames"])
            wave_candidates = int(statistics["wave_candidate_frames"])
            handshake_candidates = int(
                statistics["handshake_candidate_frames"]
            )
            candidate_issue = []
            if args.expect_no_heart and heart_candidates > 0:
                candidate_issue.append(
                    f"负样本视频出现 {heart_candidates} 个比心候选帧"
                )
            if args.expect_no_wave and wave_candidates > 0:
                candidate_issue.append(
                    f"负样本视频出现 {wave_candidates} 个挥手候选帧"
                )
            if args.expect_no_handshake and handshake_candidates > 0:
                candidate_issue.append(
                    "负样本视频出现 "
                    f"{handshake_candidates} 个握手候选帧"
                )
            records.append(
                {
                    "video": str(video_path.resolve()),
                    "status": "failed" if candidate_issue else "passed",
                    "issues": candidate_issue,
                    "result_image": str(result_image),
                    "summary": str(summary_path),
                    "statistics": statistics,
                }
            )
        except Exception as error:
            records.append(
                {
                    "video": str(video_path.resolve()),
                    "status": "failed",
                    "issues": [str(error)],
                    "result_image": None,
                    "summary": None,
                    "statistics": {},
                }
            )
            print(f"处理失败：{error}")

    payload = {
        "created_at": datetime.now().astimezone().isoformat(),
        "input_dir": str(args.input_dir.resolve()),
        "output_dir": str(output_dir),
        "config": str(args.config.resolve()),
        "aggregate": aggregate_records(records),
        "records": records,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "summary.json"
    summary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n批量汇总：{summary_path}")
    print(f"汇总指标：{payload['aggregate']}")
    return payload


def main() -> None:
    """运行视频批量验收并按需返回失败退出码。"""
    args = parse_args()
    payload = run_batch(args)
    if args.fail_on_error and payload["aggregate"]["failed_videos"] > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
