"""验证手部几何特征、伸屈状态和质量门控。"""

from __future__ import annotations

from dataclasses import replace
import math
import unittest

from hand_features import (
    HandFeatureExtractor,
    euclidean_distance,
    joint_angle,
    point_to_segment_distance,
    polyline_straightness,
)
from hand_landmarker import DetectedHand, LandmarkPoint


def make_synthetic_hand(
    image_factor: float = 0.10,
    image_shift_x: float = 0.0,
) -> DetectedHand:
    """创建四指伸直且位于画面中央的确定性合成手。"""
    world = [
        (0.00, 0.00, 0.00),
        (-0.30, -0.10, 0.00),
        (-0.45, -0.30, 0.00),
        (-0.55, -0.50, 0.00),
        (-0.65, -0.65, 0.00),
        (-0.30, -0.40, 0.00),
        (-0.30, -0.70, 0.00),
        (-0.30, -0.95, 0.00),
        (-0.30, -1.20, 0.00),
        (-0.10, -0.40, 0.00),
        (-0.10, -0.75, 0.00),
        (-0.10, -1.05, 0.00),
        (-0.10, -1.35, 0.00),
        (0.10, -0.40, 0.00),
        (0.10, -0.72, 0.00),
        (0.10, -1.00, 0.00),
        (0.10, -1.28, 0.00),
        (0.30, -0.38, 0.00),
        (0.30, -0.66, 0.00),
        (0.30, -0.90, 0.00),
        (0.30, -1.12, 0.00),
    ]
    image = [
        (
            0.5 + image_shift_x + x * image_factor,
            0.55 + y * image_factor,
            z * image_factor,
        )
        for x, y, z in world
    ]

    def convert(points: list[tuple[float, float, float]]) -> tuple[LandmarkPoint, ...]:
        return tuple(
            LandmarkPoint(index=index, name=str(index), x=x, y=y, z=z)
            for index, (x, y, z) in enumerate(points)
        )

    return DetectedHand(
        handedness="Right",
        handedness_score=0.99,
        image_landmarks=convert(image),
        world_landmarks=convert(world),
    )


class GeometryTests(unittest.TestCase):
    """验证纯数学辅助函数。"""

    def test_distance(self) -> None:
        """欧氏距离应支持二维和三维坐标。"""
        self.assertAlmostEqual(euclidean_distance((0, 0), (3, 4)), 5.0)
        self.assertAlmostEqual(euclidean_distance((0, 0, 0), (1, 2, 2)), 3.0)

    def test_joint_angle(self) -> None:
        """直线关节为 180 度，直角关节为 90 度。"""
        self.assertAlmostEqual(joint_angle((0, 0), (1, 0), (2, 0)), 180.0)
        self.assertAlmostEqual(joint_angle((0, 1), (0, 0), (1, 0)), 90.0)

    def test_point_to_segment_distance(self) -> None:
        """投影在线段内外时都应返回正确最短距离。"""
        self.assertAlmostEqual(
            point_to_segment_distance((1, 1), (0, 0), (2, 0)),
            1.0,
        )
        self.assertAlmostEqual(
            point_to_segment_distance((3, 0), (0, 0), (2, 0)),
            1.0,
        )

    def test_polyline_straightness(self) -> None:
        """共线关键点链的直线度应为 1，弯折后应明显下降。"""
        self.assertAlmostEqual(
            polyline_straightness(((0, 0), (1, 0), (2, 0))),
            1.0,
        )
        self.assertLess(
            polyline_straightness(((0, 0), (1, 1), (2, 0))),
            1.0,
        )


class HandFeatureExtractorTests(unittest.TestCase):
    """验证完整特征提取和质量问题。"""

    def setUp(self) -> None:
        """为每个测试创建独立的特征提取器。"""
        self.extractor = HandFeatureExtractor(
            min_hand_scale=0.04,
            min_edge_margin=0.01,
        )

    def test_open_hand_features(self) -> None:
        """合成张掌应得到稳定尺度、掌心和四指伸展状态。"""
        feature = self.extractor.extract_hand(make_synthetic_hand(), 0)
        self.assertAlmostEqual(feature.scale, 0.06, places=3)
        self.assertTrue(feature.quality.valid)
        self.assertTrue(all(finger.extended for finger in feature.fingers))
        self.assertTrue(all(not finger.curled for finger in feature.fingers))
        self.assertTrue(
            all(finger.image_straightness > 0.99 for finger in feature.fingers)
        )
        self.assertEqual(len(feature.adjacent_fingertip_distances), 3)
        self.assertGreater(feature.fingertip_span, 0.0)
        self.assertEqual(
            len(feature.aspect_corrected_adjacent_fingertip_distances),
            3,
        )
        self.assertGreater(feature.aspect_corrected_fingertip_span, 0.0)
        self.assertEqual(len(feature.world_adjacent_fingertip_distances), 3)
        self.assertGreater(feature.world_fingertip_span, 0.0)
        self.assertTrue(math.isfinite(feature.thumb_to_index_distance))

    def test_small_hand_is_low_quality(self) -> None:
        """远距离小手应保留特征但禁止参与动作判断。"""
        feature = self.extractor.extract_hand(
            make_synthetic_hand(image_factor=0.03),
            0,
        )
        self.assertFalse(feature.quality.valid)
        self.assertIn("hand_too_small", feature.quality.issues)

    def test_world_features_are_distance_invariant(self) -> None:
        """改变图像中手的大小不应改变世界坐标归一化特征。"""
        near = self.extractor.extract_hand(
            make_synthetic_hand(image_factor=0.12),
            0,
        )
        far = self.extractor.extract_hand(
            make_synthetic_hand(image_factor=0.06),
            0,
        )
        self.assertAlmostEqual(
            near.thumb_to_index_distance,
            far.thumb_to_index_distance,
        )
        self.assertAlmostEqual(
            near.world_fingertip_span,
            far.world_fingertip_span,
        )
        self.assertEqual(
            [finger.extended for finger in near.fingers],
            [finger.extended for finger in far.fingers],
        )

    def test_curled_finger_is_not_extended(self) -> None:
        """明显弯曲的食指应只标记为弯曲，不能同时标记为伸展。"""
        hand = make_synthetic_hand()
        world = list(hand.world_landmarks)
        for index, coordinates in {
            7: (-0.10, -0.55, 0.0),
            8: (0.00, -0.45, 0.0),
        }.items():
            world[index] = replace(
                world[index],
                x=coordinates[0],
                y=coordinates[1],
                z=coordinates[2],
            )
        feature = self.extractor.extract_hand(
            replace(hand, world_landmarks=tuple(world)),
            0,
        )
        index_finger = feature.fingers[0]
        self.assertTrue(index_finger.curled)
        self.assertFalse(index_finger.extended)

    def test_edge_hand_is_low_quality(self) -> None:
        """关键点接近或超出画面边缘时应产生边缘问题。"""
        feature = self.extractor.extract_hand(
            make_synthetic_hand(image_shift_x=-0.48),
            0,
        )
        self.assertFalse(feature.quality.valid)
        self.assertIn("near_frame_edge", feature.quality.issues)


if __name__ == "__main__":
    unittest.main()
