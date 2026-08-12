"""验证主手初选、跨帧匹配、切换和丢失。"""

from __future__ import annotations

from dataclasses import replace
import math
import unittest

from hand_features import HandFeatureExtractor, HandQuality
from hand_tracker import PrimaryHandTracker
from test_hand_features import make_synthetic_hand


def make_feature(
    hand_index: int,
    center_x: float,
    center_y: float,
    area: float,
    scale: float = 0.10,
    valid: bool = True,
):
    """从真实特征结构派生便于跟踪测试的确定性样本。"""
    base = HandFeatureExtractor().extract_hand(make_synthetic_hand(), hand_index)
    side = math.sqrt(area)
    return replace(
        base,
        hand_index=hand_index,
        palm_center=(center_x, center_y, 0.0),
        bbox=(
            center_x - side / 2,
            center_y - side / 2,
            center_x + side / 2,
            center_y + side / 2,
        ),
        bbox_area=area,
        scale=scale,
        quality=HandQuality(
            valid=valid,
            issues=() if valid else ("hand_too_small",),
        ),
    )


class PrimaryHandTrackerTests(unittest.TestCase):
    """验证主手跟踪器的关键状态转换。"""

    def test_largest_hand_is_selected(self) -> None:
        """面积差异明显时应选择面积更大的手。"""
        tracker = PrimaryHandTracker()
        result = tracker.update(
            (
                make_feature(0, 0.2, 0.5, area=0.12),
                make_feature(1, 0.5, 0.5, area=0.05),
            )
        )
        self.assertEqual(result.primary_hand_index, 0)
        self.assertEqual(result.event, "acquired")

    def test_center_breaks_similar_area_tie(self) -> None:
        """面积接近时应选择更靠近画面中心的手。"""
        tracker = PrimaryHandTracker(similar_area_ratio=0.85)
        result = tracker.update(
            (
                make_feature(0, 0.1, 0.1, area=0.10),
                make_feature(1, 0.5, 0.5, area=0.09),
            )
        )
        self.assertEqual(result.primary_hand_index, 1)

    def test_order_change_keeps_same_track(self) -> None:
        """当 MediaPipe 手序号互换时，应按掌心位置继续匹配原主手。"""
        tracker = PrimaryHandTracker()
        first = tracker.update(
            (
                make_feature(0, 0.25, 0.5, area=0.12),
                make_feature(1, 0.75, 0.5, area=0.08),
            )
        )
        second = tracker.update(
            (
                make_feature(0, 0.74, 0.5, area=0.08),
                make_feature(1, 0.26, 0.5, area=0.12),
            )
        )
        self.assertEqual(second.primary_hand_index, 1)
        self.assertEqual(second.track_id, first.track_id)
        self.assertEqual(second.event, "tracked")
        self.assertFalse(second.reset_required)

    def test_missing_then_lost_requests_reset(self) -> None:
        """短时丢失保持轨迹，超过容忍帧数后要求清空历史。"""
        tracker = PrimaryHandTracker(max_missing_frames=2)
        tracker.update((make_feature(0, 0.4, 0.5, area=0.1),))
        first_missing = tracker.update(())
        second_missing = tracker.update(())
        lost = tracker.update(())
        self.assertEqual(first_missing.event, "missing")
        self.assertEqual(second_missing.event, "missing")
        self.assertEqual(lost.event, "lost")
        self.assertTrue(lost.reset_required)

    def test_distant_new_hand_causes_switch(self) -> None:
        """新检测手离上一主手过远时应新建轨迹并要求清空历史。"""
        tracker = PrimaryHandTracker(max_match_distance=1.5)
        first = tracker.update((make_feature(0, 0.15, 0.5, area=0.1),))
        switched = tracker.update((make_feature(0, 0.85, 0.5, area=0.1),))
        self.assertEqual(switched.event, "switched")
        self.assertNotEqual(switched.track_id, first.track_id)
        self.assertTrue(switched.reset_required)


if __name__ == "__main__":
    unittest.main()
