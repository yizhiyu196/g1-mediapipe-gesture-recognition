"""批量验收比心和握手连续视频中的单次确认与再次触发事件。"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Any

from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    load_project_config,
)
from realtime_hand_gestures import run as run_realtime
from validate_hand_videos import build_runtime_args


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = PROJECT_DIR / "test_videos"
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "outputs" / "stage6_gesture_event_validation"
VIDEO_PATTERN = re.compile(
    r"^(heart|handshake)_(hold|repeat)_(left|right)$",
    re.IGNORECASE,
)


def parse_args() -> argparse.Namespace:
    """读取视频目录、输出目录、模型、配置和失败策略。"""
    parser = argparse.ArgumentParser(
        description="批量验收比心和握手的保持、防重复与再次触发事件"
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
        help="任一视频事件验收失败时返回非零退出码",
    )
    return parser.parse_args()


def collect_event_videos(input_dir: Path) -> list[tuple[Path, re.Match[str]]]:
    """收集并解析符合阶段 6 命名约定的八段视频。"""
    input_dir = input_dir.resolve()
    if not input_dir.is_dir():
        raise FileNotFoundError(f"找不到视频目录：{input_dir}")

    records: list[tuple[Path, re.Match[str]]] = []
    for path in sorted(input_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in {".mp4", ".mov", ".avi"}:
            continue
        matched = VIDEO_PATTERN.fullmatch(path.stem)
        if matched is not None:
            records.append((path, matched))

    expected_names = {
        f"{label}_{pattern}_{side}"
        for label in ("heart", "handshake")
        for pattern in ("hold", "repeat")
        for side in ("left", "right")
    }
    actual_names = {path.stem.lower() for path, _ in records}
    missing = sorted(expected_names - actual_names)
    if missing:
        raise FileNotFoundError(
            "缺少阶段 6 视频：" + ", ".join(f"{name}.mp4" for name in missing)
        )
    return records


def event_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总视频通过率、期望事件数和实际事件数。"""
    passed = sum(record["status"] == "passed" for record in records)
    expected_events = sum(record["expected_event_count"] for record in records)
    actual_events = sum(record["total_confirmed_events"] for record in records)
    return {
        "total_videos": len(records),
        "passed_videos": passed,
        "failed_videos": len(records) - passed,
        "video_pass_rate": passed / len(records) if records else 0.0,
        "expected_events": expected_events,
        "actual_events": actual_events,
        "event_count_exact": expected_events == actual_events,
    }


def run_batch(args: argparse.Namespace) -> dict[str, Any]:
    """处理全部阶段 6 视频并保存候选帧、确认事件与失败原因。"""
    if args.max_frames < 1:
        raise ValueError("每段视频最大处理帧数必须大于 0。")
    project_config = load_project_config(args.config)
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

    videos = collect_event_videos(args.input_dir)
    output_dir = args.output_dir.resolve()
    records: list[dict[str, Any]] = []
    for video_path, matched in videos:
        expected_label = matched.group(1).lower()
        pattern = matched.group(2).lower()
        side = matched.group(3).lower()
        expected_event_count = 1 if pattern == "hold" else 2
        print(
            f"\n===== {video_path.name}，"
            f"期望={expected_label}×{expected_event_count} ====="
        )
        runtime_args = build_runtime_args(
            args,
            video_path,
            output_dir / video_path.stem,
            project_config,
        )
        try:
            result_image, summary_path, statistics = run_realtime(runtime_args)
            confirmed_events = list(statistics["confirmed_events"])
            event_labels = [event["label"] for event in confirmed_events]
            total_events = int(statistics["total_confirmed_events"])
            expected_events = int(
                statistics[f"{expected_label}_confirmed_events"]
            )
            unexpected_events = total_events - expected_events
            heart_frames = int(statistics["heart_candidate_frames"])
            wave_frames = int(statistics["wave_candidate_frames"])
            handshake_frames = int(statistics["handshake_candidate_frames"])
            expected_candidate_frames = int(
                statistics[f"{expected_label}_candidate_frames"]
            )
            issues: list[str] = []
            if expected_candidate_frames == 0:
                issues.append(f"没有出现 {expected_label} 候选帧")
            if expected_events != expected_event_count:
                issues.append(
                    f"期望 {expected_event_count} 个 {expected_label} 事件，"
                    f"实际 {expected_events} 个"
                )
            if unexpected_events > 0:
                issues.append(
                    f"出现 {unexpected_events} 个其他动作确认事件："
                    f"{event_labels}"
                )
            record = {
                "video": str(video_path.resolve()),
                "expected_label": expected_label,
                "pattern": pattern,
                "side": side,
                "expected_event_count": expected_event_count,
                "status": "failed" if issues else "passed",
                "issues": issues,
                "processed_frames": int(statistics["processed_frames"]),
                "valid_primary_frames": int(statistics["valid_primary_frames"]),
                "low_quality_primary_frames": int(
                    statistics["low_quality_primary_frames"]
                ),
                "heart_candidate_frames": heart_frames,
                "wave_candidate_frames": wave_frames,
                "handshake_candidate_frames": handshake_frames,
                "heart_confirmed_events": int(
                    statistics["heart_confirmed_events"]
                ),
                "wave_confirmed_events": int(
                    statistics["wave_confirmed_events"]
                ),
                "handshake_confirmed_events": int(
                    statistics["handshake_confirmed_events"]
                ),
                "total_confirmed_events": total_events,
                "confirmed_events": confirmed_events,
                "result_image": str(result_image),
                "summary": str(summary_path),
            }
        except Exception as error:
            record = {
                "video": str(video_path.resolve()),
                "expected_label": expected_label,
                "pattern": pattern,
                "side": side,
                "expected_event_count": expected_event_count,
                "status": "failed",
                "issues": [str(error)],
                "processed_frames": 0,
                "valid_primary_frames": 0,
                "low_quality_primary_frames": 0,
                "heart_candidate_frames": 0,
                "wave_candidate_frames": 0,
                "handshake_candidate_frames": 0,
                "heart_confirmed_events": 0,
                "wave_confirmed_events": 0,
                "handshake_confirmed_events": 0,
                "total_confirmed_events": 0,
                "confirmed_events": [],
                "result_image": None,
                "summary": None,
            }
            print(f"处理失败：{error}")

        records.append(record)
        issues_text = "；".join(record["issues"]) or "无"
        print(
            f"[{record['status']}] 候选帧="
            f"heart:{record['heart_candidate_frames']}，"
            f"wave:{record['wave_candidate_frames']}，"
            f"handshake:{record['handshake_candidate_frames']}；"
            f"确认事件={record['total_confirmed_events']}；"
            f"问题={issues_text}"
        )

    status_counts = Counter(record["status"] for record in records)
    payload = {
        "created_at": datetime.now().astimezone().isoformat(),
        "input_dir": str(args.input_dir.resolve()),
        "output_dir": str(output_dir),
        "config": str(args.config.resolve()),
        "gesture_state_machine_parameters": project_config[
            "gesture_state_machine"
        ],
        "status_counts": dict(status_counts),
        "metrics": event_metrics(records),
        "records": records,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "summary.json"
    summary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n事件级指标：{payload['metrics']}")
    print(f"验收汇总：{summary_path}")
    return payload


def main() -> None:
    """运行阶段 6 视频验收并按需返回失败退出码。"""
    args = parse_args()
    payload = run_batch(args)
    if args.fail_on_error and payload["status_counts"].get("failed", 0) > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
