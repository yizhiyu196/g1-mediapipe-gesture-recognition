"""用已标注图片批量验收单手比心规则的正负样本表现。"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
from typing import Any

import cv2

from gesture_recognizer import GestureResult, HeartGestureRecognizer
from hand_features import HandFeatureExtractor
from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    HandLandmarkerRunner,
    draw_result,
    load_image,
    load_project_config,
)
from hand_tracker import PrimaryHandTracker
from validate_hand_images import collect_images


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = PROJECT_DIR / "test_images"
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "outputs" / "heart_rule_validation"


def parse_args() -> argparse.Namespace:
    """读取图片、输出、模型和项目配置路径。"""
    parser = argparse.ArgumentParser(description="批量验收单手比心规则")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        help="存在误判或漏判时返回非零退出码",
    )
    return parser.parse_args()


def expected_gesture(label: str) -> str:
    """把图片文件名前缀标签转换为本阶段期望输出。"""
    return "heart" if label == "heart" else "none"


def add_gesture_overlay(
    image,
    gesture: GestureResult,
    expected: str,
) -> None:
    """在图片顶部绘制期望标签、预测标签和比心分数。"""
    passed = gesture.label == expected
    color = (0, 220, 0) if passed else (0, 0, 255)
    cv2.rectangle(image, (0, 0), (image.shape[1], 54), (0, 0, 0), -1)
    text = (
        f"Expected: {expected}  Predicted: {gesture.label}  "
        f"Heart score: {gesture.candidate_score:.2f}"
    )
    cv2.putText(
        image,
        text,
        (12, 36),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.72,
        color,
        2,
        cv2.LINE_AA,
    )


def classification_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    """计算 heart 对 none 的二分类混淆矩阵和主要比例。"""
    true_positive = sum(
        record["expected"] == "heart" and record["predicted"] == "heart"
        for record in records
    )
    false_negative = sum(
        record["expected"] == "heart" and record["predicted"] != "heart"
        for record in records
    )
    true_negative = sum(
        record["expected"] == "none" and record["predicted"] == "none"
        for record in records
    )
    false_positive = sum(
        record["expected"] == "none" and record["predicted"] == "heart"
        for record in records
    )
    total = len(records)
    return {
        "total": total,
        "true_positive": true_positive,
        "false_negative": false_negative,
        "true_negative": true_negative,
        "false_positive": false_positive,
        "accuracy": (true_positive + true_negative) / total if total else 0.0,
        "heart_recall": (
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
    """处理全部标注图片并保存规则证据和分类汇总。"""
    project_config = load_project_config(args.config)
    for section_name in (
        "hand_landmarker",
        "hand_features",
        "hand_tracker",
        "heart_rule",
    ):
        if not isinstance(project_config.get(section_name), dict):
            raise ValueError(f"项目配置缺少映射段：{section_name}")

    images = collect_images(args.input_dir)
    landmarker_config = project_config["hand_landmarker"]
    extractor = HandFeatureExtractor(**project_config["hand_features"])
    recognizer = HeartGestureRecognizer(**project_config["heart_rule"])
    output_dir = args.output_dir.resolve()
    records: list[dict[str, Any]] = []

    with HandLandmarkerRunner(
        model_path=args.model,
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
    ) as runner:
        for image_path, source_label in images:
            expected = expected_gesture(source_label)
            tracker = PrimaryHandTracker(**project_config["hand_tracker"])
            image = load_image(image_path)
            result = runner.detect_bgr(image)
            features = extractor.extract_frame(result)
            tracking = tracker.update(features)
            gesture = recognizer.recognize(tracking.primary_features)
            passed = gesture.label == expected

            label_output_dir = output_dir / source_label
            output_image = label_output_dir / f"{image_path.stem}_heart_rule.jpg"
            label_output_dir.mkdir(parents=True, exist_ok=True)
            annotated = draw_result(image, result)
            add_gesture_overlay(annotated, gesture, expected)
            if not cv2.imwrite(str(output_image), annotated):
                raise RuntimeError(f"比心规则结果图保存失败：{output_image}")

            record = {
                "image": str(image_path.resolve()),
                "source_label": source_label,
                "expected": expected,
                "predicted": gesture.label,
                "status": "passed" if passed else "failed",
                "candidate_score": gesture.candidate_score,
                "failed_checks": list(gesture.failed_checks),
                "gesture": asdict(gesture),
                "output_image": str(output_image.resolve()),
            }
            records.append(record)
            failed_text = ",".join(gesture.failed_checks) or "无"
            print(
                f"[{record['status']}] {image_path.name}："
                f"期望={expected}，预测={gesture.label}，"
                f"比心分数={gesture.candidate_score:.2f}，失败项={failed_text}"
            )

    status_counts = Counter(record["status"] for record in records)
    payload = {
        "created_at": datetime.now().astimezone().isoformat(),
        "input_dir": str(args.input_dir.resolve()),
        "output_dir": str(output_dir),
        "config": str(args.config.resolve()),
        "heart_rule_parameters": recognizer.parameters,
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
    """运行图片规则验收并按需返回失败退出码。"""
    args = parse_args()
    payload = run_batch(args)
    if args.fail_on_error and payload["status_counts"].get("failed", 0) > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
