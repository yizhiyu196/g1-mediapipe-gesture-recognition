"""计算手部归一化几何特征、手指状态和单帧质量。"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from hand_landmarker import DetectedHand, HandFrameResult, LandmarkPoint


PALM_INDICES = (0, 5, 9, 13, 17)
FINGER_SPECS = (
    ("index", 5, 6, 7, 8),
    ("middle", 9, 10, 11, 12),
    ("ring", 13, 14, 15, 16),
    ("pinky", 17, 18, 19, 20),
)


@dataclass(frozen=True)
class FingerFeatures:
    """保存一根非拇指手指的角度、距离和伸屈状态。"""

    name: str
    pip_angle: float
    dip_angle: float
    tip_to_wrist: float
    pip_to_wrist: float
    image_straightness: float
    extended: bool
    curled: bool


@dataclass(frozen=True)
class HandQuality:
    """保存单只手是否适合参与后续动作判断及失败原因。"""

    valid: bool
    issues: tuple[str, ...]


@dataclass(frozen=True)
class HandFeatures:
    """保存一只手经过尺度归一化后的完整基础特征。"""

    hand_index: int
    handedness: str
    handedness_score: float
    palm_width: float
    palm_length: float
    scale: float
    world_scale: float
    palm_center: tuple[float, float, float]
    world_palm_center: tuple[float, float, float]
    bbox: tuple[float, float, float, float]
    bbox_area: float
    edge_margin: float
    fingers: tuple[FingerFeatures, ...]
    thumb_mcp_angle: float
    thumb_ip_angle: float
    thumb_to_index_tip_distance: float
    thumb_to_index_distance: float
    thumb_to_palm_distance: float
    thumb_index_z_gap: float
    adjacent_fingertip_distances: tuple[float, float, float]
    fingertip_span: float
    aspect_corrected_palm_ratio: float
    aspect_corrected_adjacent_fingertip_distances: tuple[float, float, float]
    aspect_corrected_fingertip_span: float
    world_adjacent_fingertip_distances: tuple[float, float, float]
    world_fingertip_span: float
    quality: HandQuality


def point_coordinates(point: LandmarkPoint) -> tuple[float, float, float]:
    """把关键点转换为通用三维坐标元组。"""
    return point.x, point.y, point.z


def euclidean_distance(
    first: Sequence[float],
    second: Sequence[float],
) -> float:
    """计算相同维数坐标之间的欧氏距离。"""
    if len(first) != len(second):
        raise ValueError("距离计算的两个坐标维数必须一致。")
    return math.sqrt(
        sum((float(a) - float(b)) ** 2 for a, b in zip(first, second))
    )


def joint_angle(
    first: Sequence[float],
    vertex: Sequence[float],
    third: Sequence[float],
) -> float:
    """计算以 vertex 为顶点的夹角，返回 0～180 度。"""
    if len(first) != len(vertex) or len(vertex) != len(third):
        raise ValueError("夹角计算的三个坐标维数必须一致。")
    vector_a = [float(a) - float(b) for a, b in zip(first, vertex)]
    vector_b = [float(a) - float(b) for a, b in zip(third, vertex)]
    norm_a = math.sqrt(sum(value * value for value in vector_a))
    norm_b = math.sqrt(sum(value * value for value in vector_b))
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    cosine = sum(a * b for a, b in zip(vector_a, vector_b)) / (
        norm_a * norm_b
    )
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def point_to_segment_distance(
    point: Sequence[float],
    segment_start: Sequence[float],
    segment_end: Sequence[float],
) -> float:
    """计算一个点到有限线段的最短距离。"""
    if not (
        len(point) == len(segment_start) == len(segment_end)
    ):
        raise ValueError("点到线段距离的坐标维数必须一致。")
    direction = [
        float(end) - float(start)
        for start, end in zip(segment_start, segment_end)
    ]
    length_squared = sum(value * value for value in direction)
    if length_squared <= 1e-12:
        return euclidean_distance(point, segment_start)

    projection = sum(
        (float(value) - float(start)) * direction_value
        for value, start, direction_value in zip(
            point,
            segment_start,
            direction,
        )
    ) / length_squared
    projection = max(0.0, min(1.0, projection))
    closest = [
        float(start) + projection * direction_value
        for start, direction_value in zip(segment_start, direction)
    ]
    return euclidean_distance(point, closest)


def average_points(
    points: Sequence[Sequence[float]],
) -> tuple[float, float, float]:
    """计算一组三维坐标的平均位置。"""
    if not points:
        raise ValueError("平均坐标至少需要一个点。")
    if any(len(point) != 3 for point in points):
        raise ValueError("平均坐标只接受三维点。")
    count = len(points)
    return tuple(
        sum(float(point[axis]) for point in points) / count
        for axis in range(3)
    )


def polyline_straightness(points: Sequence[Sequence[float]]) -> float:
    """用首尾弦长与折线总长之比表示一条关键点链的笔直程度。"""
    if len(points) < 2:
        raise ValueError("直线度计算至少需要两个点。")
    dimensions = len(points[0])
    if dimensions < 2 or any(len(point) != dimensions for point in points):
        raise ValueError("直线度计算要求所有点具有相同且不少于二维的坐标。")
    path_length = sum(
        euclidean_distance(first, second)
        for first, second in zip(points, points[1:])
    )
    if path_length <= 1e-12:
        return 0.0
    return euclidean_distance(points[0], points[-1]) / path_length


class HandFeatureExtractor:
    """按统一阈值从 MediaPipe 21 点结果提取手部基础特征。"""

    def __init__(
        self,
        min_hand_scale: float = 0.04,
        min_edge_margin: float = 0.01,
        extended_pip_angle: float = 150.0,
        extended_dip_angle: float = 145.0,
        curled_pip_angle: float = 135.0,
        curled_tip_margin: float = 0.10,
    ) -> None:
        if min_hand_scale <= 0:
            raise ValueError("最小手部尺度必须大于 0。")
        if min_edge_margin < 0:
            raise ValueError("最小画面边缘余量不能小于 0。")
        self.parameters = {
            "min_hand_scale": min_hand_scale,
            "min_edge_margin": min_edge_margin,
            "extended_pip_angle": extended_pip_angle,
            "extended_dip_angle": extended_dip_angle,
            "curled_pip_angle": curled_pip_angle,
            "curled_tip_margin": curled_tip_margin,
        }

    def extract_frame(self, result: HandFrameResult) -> tuple[HandFeatures, ...]:
        """为一帧中的每只手计算特征。"""
        return tuple(
            self.extract_hand(
                hand,
                hand_index,
                image_width=result.width,
                image_height=result.height,
            )
            for hand_index, hand in enumerate(result.hands)
        )

    def extract_hand(
        self,
        hand: DetectedHand,
        hand_index: int,
        image_width: int = 1,
        image_height: int = 1,
    ) -> HandFeatures:
        """计算单只手的尺度、掌心、角度、距离和质量。"""
        if len(hand.image_landmarks) != 21 or len(hand.world_landmarks) != 21:
            raise ValueError("手部特征提取要求两套坐标都包含 21 个关键点。")
        if image_width < 1 or image_height < 1:
            raise ValueError("图像宽高必须大于 0。")

        image_points = [point_coordinates(point) for point in hand.image_landmarks]
        world_points = [point_coordinates(point) for point in hand.world_landmarks]
        aspect_corrected_points = [
            (point[0] * image_width, point[1] * image_height)
            for point in image_points
        ]

        palm_width = euclidean_distance(
            image_points[5][:2],
            image_points[17][:2],
        )
        palm_length = euclidean_distance(
            image_points[0][:2],
            image_points[9][:2],
        )
        scale = max(palm_width, palm_length)
        world_scale = max(
            euclidean_distance(world_points[5], world_points[17]),
            euclidean_distance(world_points[0], world_points[9]),
        )
        safe_world_scale = max(world_scale, 1e-9)

        palm_center = average_points([image_points[index] for index in PALM_INDICES])
        world_palm_center = average_points(
            [world_points[index] for index in PALM_INDICES]
        )

        xs = [point[0] for point in image_points]
        ys = [point[1] for point in image_points]
        bbox = (min(xs), min(ys), max(xs), max(ys))
        bbox_area = max(bbox[2] - bbox[0], 0.0) * max(bbox[3] - bbox[1], 0.0)
        edge_margin = min(bbox[0], bbox[1], 1.0 - bbox[2], 1.0 - bbox[3])

        fingers = tuple(
            self._finger_features(
                name,
                mcp_index,
                pip_index,
                dip_index,
                tip_index,
                image_points,
                world_points,
                safe_world_scale,
            )
            for name, mcp_index, pip_index, dip_index, tip_index in FINGER_SPECS
        )

        fingertip_indices = (8, 12, 16, 20)
        safe_image_scale = max(scale, 1e-9)
        adjacent_fingertip_distances = tuple(
            euclidean_distance(
                image_points[first][:2],
                image_points[second][:2],
            )
            / safe_image_scale
            for first, second in zip(
                fingertip_indices,
                fingertip_indices[1:],
            )
        )
        fingertip_span = euclidean_distance(
            image_points[fingertip_indices[0]][:2],
            image_points[fingertip_indices[-1]][:2],
        ) / safe_image_scale
        aspect_corrected_palm_width = euclidean_distance(
            aspect_corrected_points[5],
            aspect_corrected_points[17],
        )
        aspect_corrected_palm_length = euclidean_distance(
            aspect_corrected_points[0],
            aspect_corrected_points[9],
        )
        aspect_corrected_scale = max(
            aspect_corrected_palm_width,
            aspect_corrected_palm_length,
            1e-9,
        )
        aspect_corrected_palm_ratio = aspect_corrected_palm_width / max(
            aspect_corrected_palm_length,
            1e-9,
        )
        aspect_corrected_adjacent_fingertip_distances = tuple(
            euclidean_distance(
                aspect_corrected_points[first],
                aspect_corrected_points[second],
            )
            / aspect_corrected_scale
            for first, second in zip(
                fingertip_indices,
                fingertip_indices[1:],
            )
        )
        aspect_corrected_fingertip_span = euclidean_distance(
            aspect_corrected_points[fingertip_indices[0]],
            aspect_corrected_points[fingertip_indices[-1]],
        ) / aspect_corrected_scale
        world_adjacent_fingertip_distances = tuple(
            euclidean_distance(
                world_points[first],
                world_points[second],
            )
            / safe_world_scale
            for first, second in zip(
                fingertip_indices,
                fingertip_indices[1:],
            )
        )
        world_fingertip_span = euclidean_distance(
            world_points[fingertip_indices[0]],
            world_points[fingertip_indices[-1]],
        ) / safe_world_scale

        thumb_tip = world_points[4]
        thumb_to_index_tip = euclidean_distance(
            thumb_tip,
            world_points[8],
        ) / safe_world_scale
        index_distance = min(
            point_to_segment_distance(
                thumb_tip,
                world_points[5],
                world_points[6],
            ),
            point_to_segment_distance(
                thumb_tip,
                world_points[6],
                world_points[7],
            ),
        ) / safe_world_scale
        thumb_to_palm = euclidean_distance(
            thumb_tip,
            world_palm_center,
        ) / safe_world_scale
        thumb_index_z_gap = abs(thumb_tip[2] - world_points[7][2]) / safe_world_scale

        issues: list[str] = []
        if scale < float(self.parameters["min_hand_scale"]):
            issues.append("hand_too_small")
        if edge_margin < float(self.parameters["min_edge_margin"]):
            issues.append("near_frame_edge")
        if world_scale <= 1e-9:
            issues.append("degenerate_world_geometry")

        return HandFeatures(
            hand_index=hand_index,
            handedness=hand.handedness,
            handedness_score=hand.handedness_score,
            palm_width=palm_width,
            palm_length=palm_length,
            scale=scale,
            world_scale=world_scale,
            palm_center=palm_center,
            world_palm_center=world_palm_center,
            bbox=bbox,
            bbox_area=bbox_area,
            edge_margin=edge_margin,
            fingers=fingers,
            thumb_mcp_angle=joint_angle(
                world_points[1],
                world_points[2],
                world_points[3],
            ),
            thumb_ip_angle=joint_angle(
                world_points[2],
                world_points[3],
                world_points[4],
            ),
            thumb_to_index_tip_distance=thumb_to_index_tip,
            thumb_to_index_distance=index_distance,
            thumb_to_palm_distance=thumb_to_palm,
            thumb_index_z_gap=thumb_index_z_gap,
            adjacent_fingertip_distances=adjacent_fingertip_distances,
            fingertip_span=fingertip_span,
            aspect_corrected_palm_ratio=aspect_corrected_palm_ratio,
            aspect_corrected_adjacent_fingertip_distances=(
                aspect_corrected_adjacent_fingertip_distances
            ),
            aspect_corrected_fingertip_span=(
                aspect_corrected_fingertip_span
            ),
            world_adjacent_fingertip_distances=(
                world_adjacent_fingertip_distances
            ),
            world_fingertip_span=world_fingertip_span,
            quality=HandQuality(valid=not issues, issues=tuple(issues)),
        )

    def _finger_features(
        self,
        name: str,
        mcp_index: int,
        pip_index: int,
        dip_index: int,
        tip_index: int,
        image_points: Sequence[Sequence[float]],
        world_points: Sequence[Sequence[float]],
        world_scale: float,
    ) -> FingerFeatures:
        """计算一根非拇指手指的关节角和伸屈状态。"""
        pip_angle = joint_angle(
            world_points[mcp_index],
            world_points[pip_index],
            world_points[dip_index],
        )
        dip_angle = joint_angle(
            world_points[pip_index],
            world_points[dip_index],
            world_points[tip_index],
        )
        tip_to_wrist = euclidean_distance(
            world_points[tip_index],
            world_points[0],
        ) / world_scale
        pip_to_wrist = euclidean_distance(
            world_points[pip_index],
            world_points[0],
        ) / world_scale
        image_straightness = polyline_straightness(
            [
                image_points[index][:2]
                for index in (mcp_index, pip_index, dip_index, tip_index)
            ]
        )
        extended = (
            pip_angle >= float(self.parameters["extended_pip_angle"])
            and dip_angle >= float(self.parameters["extended_dip_angle"])
        )
        curled = not extended and (
            pip_angle <= float(self.parameters["curled_pip_angle"])
            or tip_to_wrist
            <= pip_to_wrist + float(self.parameters["curled_tip_margin"])
        )
        return FingerFeatures(
            name=name,
            pip_angle=pip_angle,
            dip_angle=dip_angle,
            tip_to_wrist=tip_to_wrist,
            pip_to_wrist=pip_to_wrist,
            image_straightness=image_straightness,
            extended=extended,
            curled=curled,
        )
