"""加载 MediaPipe Hand Landmarker 并完成单帧关键点验收。"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import platform
from typing import Any

import cv2
import mediapipe as mp
import numpy as np
import yaml


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PROJECT_DIR / "config.yaml"
DEFAULT_MODEL_PATH = PROJECT_DIR / "models" / "hand_landmarker.task"
DEFAULT_IMAGE_PATH = PROJECT_DIR / "test_images" / "official_woman_hands.jpg"
DEFAULT_OUTPUT_IMAGE_PATH = PROJECT_DIR / "outputs" / "single_frame_landmarks.jpg"
DEFAULT_OUTPUT_JSON_PATH = PROJECT_DIR / "outputs" / "single_frame_landmarks.json"

LANDMARK_NAMES = (
    "WRIST",
    "THUMB_CMC",
    "THUMB_MCP",
    "THUMB_IP",
    "THUMB_TIP",
    "INDEX_FINGER_MCP",
    "INDEX_FINGER_PIP",
    "INDEX_FINGER_DIP",
    "INDEX_FINGER_TIP",
    "MIDDLE_FINGER_MCP",
    "MIDDLE_FINGER_PIP",
    "MIDDLE_FINGER_DIP",
    "MIDDLE_FINGER_TIP",
    "RING_FINGER_MCP",
    "RING_FINGER_PIP",
    "RING_FINGER_DIP",
    "RING_FINGER_TIP",
    "PINKY_MCP",
    "PINKY_PIP",
    "PINKY_DIP",
    "PINKY_TIP",
)

HAND_CONNECTIONS = (
    (0, 1),
    (1, 2),
    (2, 3),
    (3, 4),
    (0, 5),
    (5, 6),
    (6, 7),
    (7, 8),
    (5, 9),
    (9, 10),
    (10, 11),
    (11, 12),
    (9, 13),
    (13, 14),
    (14, 15),
    (15, 16),
    (13, 17),
    (0, 17),
    (17, 18),
    (18, 19),
    (19, 20),
)

HAND_COLORS = (
    (60, 220, 60),
    (60, 180, 255),
)


@dataclass(frozen=True)
class LandmarkPoint:
    """保存一个带编号和名称的三维关键点。"""

    index: int
    name: str
    x: float
    y: float
    z: float


@dataclass(frozen=True)
class DetectedHand:
    """保存单只手的侧别和两套 21 点坐标。"""

    handedness: str
    handedness_score: float
    image_landmarks: tuple[LandmarkPoint, ...]
    world_landmarks: tuple[LandmarkPoint, ...]


@dataclass(frozen=True)
class HandFrameResult:
    """保存一帧图像的标准化手部检测结果。"""

    width: int
    height: int
    hands: tuple[DetectedHand, ...]


class HandLandmarkerRunner:
    """封装 MediaPipe 单帧模式并输出稳定的数据结构。"""

    def __init__(
        self,
        model_path: Path,
        num_hands: int = 2,
        min_hand_detection_confidence: float = 0.50,
        min_hand_presence_confidence: float = 0.50,
        min_tracking_confidence: float = 0.60,
        running_mode: str = "IMAGE",
    ) -> None:
        model_path = model_path.resolve()
        if not model_path.is_file():
            raise FileNotFoundError(f"找不到 Hand Landmarker 模型：{model_path}")
        if num_hands < 1:
            raise ValueError("num_hands 必须大于等于 1。")

        normalized_mode = running_mode.upper()
        running_modes = {
            "IMAGE": mp.tasks.vision.RunningMode.IMAGE,
            "VIDEO": mp.tasks.vision.RunningMode.VIDEO,
        }
        if normalized_mode not in running_modes:
            raise ValueError("running_mode 目前只支持 IMAGE 或 VIDEO。")

        self.model_path = model_path
        self.running_mode = normalized_mode
        self._last_timestamp_ms = -1
        self.parameters = {
            "num_hands": num_hands,
            "min_hand_detection_confidence": min_hand_detection_confidence,
            "min_hand_presence_confidence": min_hand_presence_confidence,
            "min_tracking_confidence": min_tracking_confidence,
            "running_mode": normalized_mode,
        }
        options = mp.tasks.vision.HandLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)),
            running_mode=running_modes[normalized_mode],
            num_hands=num_hands,
            min_hand_detection_confidence=min_hand_detection_confidence,
            min_hand_presence_confidence=min_hand_presence_confidence,
            min_tracking_confidence=min_tracking_confidence,
        )
        self._landmarker = (
            mp.tasks.vision.HandLandmarker.create_from_options(options)
        )

    def close(self) -> None:
        """释放 MediaPipe 原生资源。"""
        self._landmarker.close()

    def __enter__(self) -> HandLandmarkerRunner:
        """进入上下文并返回当前检测器。"""
        return self

    def __exit__(self, *_: object) -> None:
        """离开上下文时安全释放检测器。"""
        self.close()

    def detect_bgr(
        self,
        image_bgr: np.ndarray,
        timestamp_ms: int | None = None,
    ) -> HandFrameResult:
        """检测一帧 OpenCV BGR 图像并返回标准化结果。"""
        if image_bgr.ndim != 3 or image_bgr.shape[2] != 3:
            raise ValueError("输入图像必须是三通道 BGR 图像。")

        height, width = image_bgr.shape[:2]
        image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(
            image_format=mp.ImageFormat.SRGB,
            data=np.ascontiguousarray(image_rgb),
        )
        if self.running_mode == "VIDEO":
            if timestamp_ms is None:
                raise ValueError("VIDEO 模式必须提供 timestamp_ms。")
            if timestamp_ms <= self._last_timestamp_ms:
                raise ValueError(
                    "VIDEO 模式时间戳必须严格递增："
                    f"当前 {timestamp_ms}，上一帧 {self._last_timestamp_ms}。"
                )
            raw_result = self._landmarker.detect_for_video(mp_image, timestamp_ms)
            self._last_timestamp_ms = timestamp_ms
        else:
            raw_result = self._landmarker.detect(mp_image)
        hands = tuple(
            self._convert_hand(raw_result, index)
            for index in range(len(raw_result.hand_landmarks))
        )
        return HandFrameResult(width=width, height=height, hands=hands)

    @staticmethod
    def _convert_hand(raw_result: Any, hand_index: int) -> DetectedHand:
        """把一只手的原生结果转换为可序列化结构。"""
        image_landmarks = raw_result.hand_landmarks[hand_index]
        world_landmarks = raw_result.hand_world_landmarks[hand_index]
        if len(image_landmarks) != 21 or len(world_landmarks) != 21:
            raise RuntimeError(
                "MediaPipe 返回了不完整的手部关键点："
                f"图像坐标 {len(image_landmarks)} 点，"
                f"世界坐标 {len(world_landmarks)} 点。"
            )

        category = raw_result.handedness[hand_index][0]
        return DetectedHand(
            handedness=category.category_name or "Unknown",
            handedness_score=float(category.score or 0.0),
            image_landmarks=tuple(
                LandmarkPoint(
                    index=index,
                    name=LANDMARK_NAMES[index],
                    x=float(point.x),
                    y=float(point.y),
                    z=float(point.z),
                )
                for index, point in enumerate(image_landmarks)
            ),
            world_landmarks=tuple(
                LandmarkPoint(
                    index=index,
                    name=LANDMARK_NAMES[index],
                    x=float(point.x),
                    y=float(point.y),
                    z=float(point.z),
                )
                for index, point in enumerate(world_landmarks)
            ),
        )


def load_project_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """读取并检查项目 YAML 配置。"""
    config_path = config_path.resolve()
    if not config_path.is_file():
        raise FileNotFoundError(f"找不到项目配置：{config_path}")

    payload = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"项目配置必须是 YAML 映射：{config_path}")
    for section_name in ("hand_landmarker", "single_frame_quality"):
        if not isinstance(payload.get(section_name), dict):
            raise ValueError(f"项目配置缺少映射段：{section_name}")
    return payload


def parse_args() -> argparse.Namespace:
    """读取单帧测试所需路径和检测阈值。"""
    config_parser = argparse.ArgumentParser(add_help=False)
    config_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    known_args, _ = config_parser.parse_known_args()
    config = load_project_config(known_args.config)["hand_landmarker"]

    parser = argparse.ArgumentParser(
        description="使用 MediaPipe Hand Landmarker 验收单帧 21 点输出",
        parents=[config_parser],
    )
    parser.add_argument("--image", type=Path, default=DEFAULT_IMAGE_PATH)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--output-image",
        type=Path,
        default=DEFAULT_OUTPUT_IMAGE_PATH,
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=DEFAULT_OUTPUT_JSON_PATH,
    )
    parser.add_argument("--num-hands", type=int, default=int(config["num_hands"]))
    parser.add_argument(
        "--detection-confidence",
        type=float,
        default=float(config["min_hand_detection_confidence"]),
    )
    parser.add_argument(
        "--presence-confidence",
        type=float,
        default=float(config["min_hand_presence_confidence"]),
    )
    parser.add_argument(
        "--tracking-confidence",
        type=float,
        default=float(config["min_tracking_confidence"]),
    )
    return parser.parse_args()


def load_image(image_path: Path) -> np.ndarray:
    """读取测试图像并在失败时给出明确错误。"""
    image_path = image_path.resolve()
    if not image_path.is_file():
        raise FileNotFoundError(f"找不到测试图像：{image_path}")
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError(f"OpenCV 无法解码测试图像：{image_path}")
    return image


def draw_result(image_bgr: np.ndarray, result: HandFrameResult) -> np.ndarray:
    """在图像上绘制手部连线、编号和左右手标签。"""
    annotated = image_bgr.copy()
    for hand_index, hand in enumerate(result.hands):
        color = HAND_COLORS[hand_index % len(HAND_COLORS)]
        pixel_points = [
            (
                int(np.clip(point.x, 0.0, 1.0) * (result.width - 1)),
                int(np.clip(point.y, 0.0, 1.0) * (result.height - 1)),
            )
            for point in hand.image_landmarks
        ]

        for start, end in HAND_CONNECTIONS:
            cv2.line(
                annotated,
                pixel_points[start],
                pixel_points[end],
                color,
                3,
                cv2.LINE_AA,
            )

        for point, pixel_point in zip(hand.image_landmarks, pixel_points):
            cv2.circle(annotated, pixel_point, 5, (255, 255, 255), -1)
            cv2.circle(annotated, pixel_point, 5, color, 2)
            cv2.putText(
                annotated,
                str(point.index),
                (pixel_point[0] + 5, pixel_point[1] - 5),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.38,
                color,
                1,
                cv2.LINE_AA,
            )

        label_x = max(min(point[0] for point in pixel_points), 5)
        label_y = max(min(point[1] for point in pixel_points) - 12, 25)
        label = f"{hand.handedness} {hand.handedness_score:.3f}"
        cv2.putText(
            annotated,
            label,
            (label_x, label_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            color,
            2,
            cv2.LINE_AA,
        )

    return annotated


def file_sha256(path: Path) -> str:
    """计算模型文件摘要，便于后续确认资产没有变化。"""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def save_outputs(
    image_path: Path,
    model_path: Path,
    output_image_path: Path,
    output_json_path: Path,
    image_bgr: np.ndarray,
    result: HandFrameResult,
    parameters: dict[str, int | float | str],
) -> None:
    """保存骨架图和包含两套坐标的 JSON 验收文件。"""
    output_image_path = output_image_path.resolve()
    output_json_path = output_json_path.resolve()
    output_image_path.parent.mkdir(parents=True, exist_ok=True)
    output_json_path.parent.mkdir(parents=True, exist_ok=True)

    annotated = draw_result(image_bgr, result)
    if not cv2.imwrite(str(output_image_path), annotated):
        raise RuntimeError(f"结果图保存失败：{output_image_path}")

    payload = {
        "created_at": datetime.now().astimezone().isoformat(),
        "source_image": str(image_path.resolve()),
        "output_image": str(output_image_path),
        "model": {
            "path": str(model_path.resolve()),
            "sha256": file_sha256(model_path.resolve()),
        },
        "versions": {
            "python": platform.python_version(),
            "mediapipe": mp.__version__,
            "opencv": cv2.__version__,
            "numpy": np.__version__,
        },
        "parameters": parameters,
        "image": {
            "width": result.width,
            "height": result.height,
        },
        "hand_count": len(result.hands),
        "hands": [asdict(hand) for hand in result.hands],
    }
    output_json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def print_result(result: HandFrameResult) -> None:
    """打印左右手结果、图像坐标和世界坐标。"""
    print(f"检测到手数：{len(result.hands)}")
    for hand_index, hand in enumerate(result.hands):
        print(
            f"\n手 {hand_index}：{hand.handedness}，"
            f"置信度={hand.handedness_score:.6f}"
        )
        for image_point, world_point in zip(
            hand.image_landmarks,
            hand.world_landmarks,
        ):
            print(
                f"  {image_point.index:02d} {image_point.name:<18} "
                f"image=({image_point.x:+.6f}, {image_point.y:+.6f}, "
                f"{image_point.z:+.6f}) "
                f"world=({world_point.x:+.6f}, {world_point.y:+.6f}, "
                f"{world_point.z:+.6f})"
            )


def main() -> None:
    """运行单帧检测并生成第一阶段验收产物。"""
    args = parse_args()
    image = load_image(args.image)
    with HandLandmarkerRunner(
        model_path=args.model,
        num_hands=args.num_hands,
        min_hand_detection_confidence=args.detection_confidence,
        min_hand_presence_confidence=args.presence_confidence,
        min_tracking_confidence=args.tracking_confidence,
    ) as runner:
        result = runner.detect_bgr(image)
        save_outputs(
            image_path=args.image,
            model_path=runner.model_path,
            output_image_path=args.output_image,
            output_json_path=args.output_json,
            image_bgr=image,
            result=result,
            parameters=runner.parameters,
        )

    print_result(result)
    print(f"\n骨架图：{args.output_image.resolve()}")
    print(f"JSON：{args.output_json.resolve()}")
    if not result.hands:
        raise RuntimeError("当前图像未检测到手，请更换清晰的手部测试图。")


if __name__ == "__main__":
    main()
