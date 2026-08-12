"""批量验收挥手候选、单次确认事件、困难负样本和动作优先级。"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from typing import Any

from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    load_project_config,
)
from realtime_hand_gestures import run as run_realtime
from validate_hand_videos import build_runtime_args, collect_videos


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = PROJECT_DIR / "test_videos"
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "outputs" / "wave_rule_validation"


def parse_args() -> argparse.Namespace:
    """读取视频目录、输出目录、模型、配置和失败策略。"""
    parser = argparse.ArgumentParser(
        description="批量验收挥手轨迹规则和单次确认事件"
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
        help="任一视频分类失败时返回非零退出码",
    )
    return parser.parse_args()


def expected_gesture(video_path: Path) -> str:
    """按文件名前缀把 wave_* 作为正样本，其余视频作为负样本。"""
    return "wave" if video_path.stem.lower().startswith("wave_") else "none"


def is_wave_validation_video(video_path: Path) -> bool:
    """只选择阶段 4～5 的挥手正样本和既定困难负样本。"""
    stem = video_path.stem.lower()
    return stem.startswith(("wave_", "diff_")) or stem.isdecimal()


def classification_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    """计算以视频为单位的挥手召回率、负样本特异度和准确率。"""
    true_positive = sum(
        record["expected"] == "wave" and record["predicted"] == "wave"
        for record in records
    )
    false_negative = sum(
        record["expected"] == "wave" and record["predicted"] != "wave"
        for record in records
    )
    true_negative = sum(
        record["expected"] == "none" and record["predicted"] == "none"
        for record in records
    )
    false_positive = sum(
        record["expected"] == "none" and record["predicted"] != "none"
        for record in records
    )
    total = len(records)
    return {
        "total_videos": total,
        "true_positive": true_positive,
        "false_negative": false_negative,
        "true_negative": true_negative,
        "false_positive": false_positive,
        "accuracy": (
            (true_positive + true_negative) / total if total else 0.0
        ),
        "wave_recall": (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else 0.0
        ),
        "none_specificity": (
            true_negative / (true_negative + false_positive)
            if true_negative + false_positive
            else 0.0
        ),
    }


def run_batch(args: argparse.Namespace) -> dict[str, Any]:
    """处理全部视频并保存候选帧、确认事件和分类结果。"""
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

    videos = [
        video_path
        for video_path in collect_videos(args.input_dir)
        if is_wave_validation_video(video_path)
    ]
    if not videos:
        raise FileNotFoundError(
            f"未在 {args.input_dir.resolve()} 找到挥手验收视频。"
        )
    output_dir = args.output_dir.resolve()
    records: list[dict[str, Any]] = []
    for video_path in videos:
        expected = expected_gesture(video_path)
        print(f"\n===== {video_path.name}，期望={expected} =====")
        runtime_args = build_runtime_args(
            args,
            video_path,
            output_dir / video_path.stem,
            project_config,
        )
        try:
            result_image, summary_path, statistics = run_realtime(runtime_args)
            wave_frames = int(statistics["wave_candidate_frames"])
            heart_frames = int(statistics["heart_candidate_frames"])
            handshake_frames = int(statistics["handshake_candidate_frames"])
            heart_events = int(statistics["heart_confirmed_events"])
            wave_events = int(statistics["wave_confirmed_events"])
            handshake_events = int(statistics["handshake_confirmed_events"])
            total_events = int(statistics["total_confirmed_events"])
            if wave_events > 0:
                predicted = "wave"
            elif total_events > 0:
                predicted = "other_event"
            else:
                predicted = "none"
            issues: list[str] = []
            if predicted != expected:
                issues.append(
                    f"期望 {expected}，实际 {predicted}，"
                    f"挥手候选帧={wave_frames}，挥手事件={wave_events}"
                )
            if expected == "wave" and wave_events != 1:
                issues.append(f"挥手正样本应产生 1 个事件，实际 {wave_events} 个")
            if expected == "none" and total_events != 0:
                issues.append(f"负样本不应产生事件，实际 {total_events} 个")
            if heart_frames > 0:
                issues.append(f"出现 {heart_frames} 个意外比心候选帧")
            if handshake_frames > 0:
                issues.append(f"出现 {handshake_frames} 个意外握手候选帧")
            if heart_events > 0:
                issues.append(f"出现 {heart_events} 个意外比心事件")
            if handshake_events > 0:
                issues.append(f"出现 {handshake_events} 个意外握手事件")
            record = {
                "video": str(video_path.resolve()),
                "expected": expected,
                "predicted": predicted,
                "status": "failed" if issues else "passed",
                "issues": issues,
                "wave_candidate_frames": wave_frames,
                "first_wave_candidate_frame": int(
                    statistics["first_wave_candidate_frame"]
                ),
                "max_wave_candidate_score": float(
                    statistics["max_wave_candidate_score"]
                ),
                "heart_candidate_frames": heart_frames,
                "handshake_candidate_frames": handshake_frames,
                "heart_confirmed_events": heart_events,
                "wave_confirmed_events": wave_events,
                "handshake_confirmed_events": handshake_events,
                "total_confirmed_events": total_events,
                "processed_frames": int(statistics["processed_frames"]),
                "result_image": str(result_image),
                "summary": str(summary_path),
            }
        except Exception as error:
            record = {
                "video": str(video_path.resolve()),
                "expected": expected,
                "predicted": "error",
                "status": "failed",
                "issues": [str(error)],
                "wave_candidate_frames": 0,
                "first_wave_candidate_frame": -1,
                "max_wave_candidate_score": 0.0,
                "heart_candidate_frames": 0,
                "handshake_candidate_frames": 0,
                "heart_confirmed_events": 0,
                "wave_confirmed_events": 0,
                "handshake_confirmed_events": 0,
                "total_confirmed_events": 0,
                "processed_frames": 0,
                "result_image": None,
                "summary": None,
            }
            print(f"处理失败：{error}")
        records.append(record)
        print(
            f"[{record['status']}] wave帧={record['wave_candidate_frames']}，"
            f"首次帧={record['first_wave_candidate_frame']}，"
            f"最高分={record['max_wave_candidate_score']:.2f}，"
            f"确认事件={record['total_confirmed_events']}"
        )

    status_counts = Counter(record["status"] for record in records)
    payload = {
        "created_at": datetime.now().astimezone().isoformat(),
        "input_dir": str(args.input_dir.resolve()),
        "output_dir": str(output_dir),
        "config": str(args.config.resolve()),
        "wave_rule_parameters": project_config["wave_rule"],
        "gesture_state_machine_parameters": project_config[
            "gesture_state_machine"
        ],
        "status_counts": dict(status_counts),
        "metrics": classification_metrics(records),
        "records": records,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "summary.json"
    summary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n分类指标：{payload['metrics']}")
    print(f"验收汇总：{summary_path}")
    return payload


def main() -> None:
    """运行挥手视频验收并按需返回失败退出码。"""
    args = parse_args()
    payload = run_batch(args)
    if args.fail_on_error and payload["status_counts"].get("failed", 0) > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
