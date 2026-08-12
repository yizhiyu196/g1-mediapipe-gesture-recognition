"""批量验收已按文件名前缀标注的真实手型图片。"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
from typing import Any

from hand_landmarker import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_MODEL_PATH,
    HandFrameResult,
    HandLandmarkerRunner,
    load_image,
    load_project_config,
    save_outputs,
)


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = PROJECT_DIR / "test_images"
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "outputs" / "single_frame_validation"
SUPPORTED_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
LABEL_PREFIXES = {
    "heart": "heart",
    "wave": "wave",
    "shakehand": "handshake",
    "handshake": "handshake",
}


def parse_args() -> argparse.Namespace:
    """读取图片目录、输出目录和检测阈值。"""
    config_parser = argparse.ArgumentParser(add_help=False)
    config_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    known_args, _ = config_parser.parse_known_args()
    project_config = load_project_config(known_args.config)
    landmarker_config = project_config["hand_landmarker"]
    quality_config = project_config["single_frame_quality"]

    parser = argparse.ArgumentParser(
        description="批量验证 heart、wave 和 handshake 标注图片的手部关键点",
        parents=[config_parser],
    )
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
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
    parser.add_argument(
        "--min-hand-span",
        type=float,
        default=float(quality_config["min_hand_span"]),
    )
    parser.add_argument(
        "--min-edge-margin",
        type=float,
        default=float(quality_config["min_edge_margin"]),
    )
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        help="存在未检测图片时返回非零退出码",
    )
    return parser.parse_args()


def infer_expected_label(image_path: Path) -> str | None:
    """从文件名前缀读取期望动作标签。"""
    prefix = image_path.stem.split("_", maxsplit=1)[0].lower()
    return LABEL_PREFIXES.get(prefix)


def collect_images(input_dir: Path) -> list[tuple[Path, str]]:
    """收集支持格式且带已知标签前缀的图片。"""
    input_dir = input_dir.resolve()
    if not input_dir.is_dir():
        raise FileNotFoundError(f"找不到图片目录：{input_dir}")

    images: list[tuple[Path, str]] = []
    for image_path in sorted(input_dir.iterdir()):
        if not image_path.is_file() or image_path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        expected_label = infer_expected_label(image_path)
        if expected_label is not None:
            images.append((image_path, expected_label))

    if not images:
        raise RuntimeError(
            "没有找到 heart_*、wave_*、shakehand_* 或 handshake_* 图片。"
        )
    return images


def assess_result(
    result: HandFrameResult,
    min_hand_span: float,
    min_edge_margin: float,
) -> tuple[str, list[str], dict[str, Any]]:
    """检查手数、关键点完整性、画面边缘和手部尺寸。"""
    issues: list[str] = []
    if not result.hands:
        return "failed", ["未检测到手"], {}
    if len(result.hands) != 1:
        issues.append(f"检测到 {len(result.hands)} 只手，期望单手样本")

    primary_hand = result.hands[0]
    image_point_count = len(primary_hand.image_landmarks)
    world_point_count = len(primary_hand.world_landmarks)
    if image_point_count != 21 or world_point_count != 21:
        issues.append(
            f"关键点不完整：图像 {image_point_count} 点，世界 {world_point_count} 点"
        )

    xs = [point.x for point in primary_hand.image_landmarks]
    ys = [point.y for point in primary_hand.image_landmarks]
    bbox_width = max(xs) - min(xs)
    bbox_height = max(ys) - min(ys)
    hand_span = max(bbox_width, bbox_height)
    edge_margin = min(min(xs), min(ys), 1.0 - max(xs), 1.0 - max(ys))
    if edge_margin < min_edge_margin:
        issues.append("关键点接近或超出画面边缘")
    if hand_span < min_hand_span:
        issues.append(f"手部在画面中偏小：跨度={hand_span:.3f}")

    metrics = {
        "handedness": primary_hand.handedness,
        "handedness_score": primary_hand.handedness_score,
        "image_landmark_count": image_point_count,
        "world_landmark_count": world_point_count,
        "bbox_width": bbox_width,
        "bbox_height": bbox_height,
        "hand_span": hand_span,
        "edge_margin": edge_margin,
    }
    status = "passed" if not issues else "warning"
    return status, issues, metrics


def build_label_summary(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按期望标签汇总检测率和质量状态。"""
    grouped: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[record["expected_label"]].append(record)

    summary: dict[str, dict[str, Any]] = {}
    for label, label_records in sorted(grouped.items()):
        status_counts = Counter(record["status"] for record in label_records)
        detected_records = [
            record for record in label_records if record["hand_count"] > 0
        ]
        mean_score = (
            sum(
                record["metrics"].get("handedness_score", 0.0)
                for record in detected_records
            )
            / len(detected_records)
            if detected_records
            else 0.0
        )
        summary[label] = {
            "total": len(label_records),
            "detected": len(detected_records),
            "detection_rate": len(detected_records) / len(label_records),
            "status_counts": dict(status_counts),
            "mean_handedness_score": mean_score,
        }
    return summary


def run_batch(args: argparse.Namespace) -> dict[str, Any]:
    """一次加载模型并处理全部已标注图片。"""
    images = collect_images(args.input_dir)
    output_dir = args.output_dir.resolve()
    records: list[dict[str, Any]] = []

    with HandLandmarkerRunner(
        model_path=args.model,
        num_hands=args.num_hands,
        min_hand_detection_confidence=args.detection_confidence,
        min_hand_presence_confidence=args.presence_confidence,
        min_tracking_confidence=args.tracking_confidence,
    ) as runner:
        for image_path, expected_label in images:
            label_output_dir = output_dir / expected_label
            output_image_path = label_output_dir / f"{image_path.stem}_landmarks.jpg"
            output_json_path = label_output_dir / f"{image_path.stem}_landmarks.json"
            try:
                image = load_image(image_path)
                result = runner.detect_bgr(image)
                save_outputs(
                    image_path=image_path,
                    model_path=runner.model_path,
                    output_image_path=output_image_path,
                    output_json_path=output_json_path,
                    image_bgr=image,
                    result=result,
                    parameters=runner.parameters,
                )
                status, issues, metrics = assess_result(
                    result,
                    min_hand_span=args.min_hand_span,
                    min_edge_margin=args.min_edge_margin,
                )
                record = {
                    "image": str(image_path.resolve()),
                    "expected_label": expected_label,
                    "status": status,
                    "issues": issues,
                    "hand_count": len(result.hands),
                    "metrics": metrics,
                    "output_image": str(output_image_path.resolve()),
                    "output_json": str(output_json_path.resolve()),
                }
            except Exception as error:
                record = {
                    "image": str(image_path.resolve()),
                    "expected_label": expected_label,
                    "status": "failed",
                    "issues": [f"处理异常：{error}"],
                    "hand_count": 0,
                    "metrics": {},
                    "output_image": None,
                    "output_json": None,
                }
            records.append(record)
            issue_text = "；".join(record["issues"]) if record["issues"] else "无"
            print(
                f"[{record['status']}] {image_path.name}："
                f"手数={record['hand_count']}，问题={issue_text}"
            )

    status_counts = Counter(record["status"] for record in records)
    summary = {
        "created_at": datetime.now().astimezone().isoformat(),
        "input_dir": str(args.input_dir.resolve()),
        "output_dir": str(output_dir),
        "config": str(args.config.resolve()),
        "model": str(args.model.resolve()),
        "parameters": {
            "num_hands": args.num_hands,
            "min_hand_detection_confidence": args.detection_confidence,
            "min_hand_presence_confidence": args.presence_confidence,
            "min_tracking_confidence": args.tracking_confidence,
        },
        "quality_parameters": {
            "min_hand_span": args.min_hand_span,
            "min_edge_margin": args.min_edge_margin,
        },
        "total": len(records),
        "status_counts": dict(status_counts),
        "labels": build_label_summary(records),
        "records": records,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n总计：{len(records)}，状态统计：{dict(status_counts)}")
    print(f"汇总文件：{summary_path}")
    return summary


def main() -> None:
    """运行批量验收并按需设置退出码。"""
    args = parse_args()
    summary = run_batch(args)
    if args.fail_on_error and summary["status_counts"].get("failed", 0) > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
