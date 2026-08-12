"""验证单手比心规则、质量门控和困难负样本条件。"""

from __future__ import annotations

from dataclasses import replace
import unittest

from gesture_recognizer import (
    HandshakeGestureRecognizer,
    HeartGestureRecognizer,
    RuleBasedGestureRecognizer,
    WaveGestureRecognizer,
)
from hand_features import HandFeatureExtractor, HandQuality
from test_hand_features import make_synthetic_hand


def make_heart_feature():
    """创建满足全部比心组合规则的确定性手部特征。"""
    base = HandFeatureExtractor().extract_hand(make_synthetic_hand(), 0)
    adjusted_fingers = []
    for finger in base.fingers:
        if finger.name == "index":
            adjusted_fingers.append(
                replace(
                    finger,
                    pip_angle=120.0,
                    dip_angle=150.0,
                    tip_to_wrist=1.15,
                    pip_to_wrist=1.10,
                    extended=False,
                    curled=True,
                )
            )
        else:
            adjusted_fingers.append(
                replace(
                    finger,
                    pip_angle=105.0,
                    dip_angle=125.0,
                    tip_to_wrist=0.65,
                    pip_to_wrist=1.00,
                    extended=False,
                    curled=True,
                )
            )
    return replace(
        base,
        fingers=tuple(adjusted_fingers),
        thumb_to_index_tip_distance=0.40,
        thumb_to_index_distance=0.25,
        thumb_to_palm_distance=0.70,
        thumb_index_z_gap=0.15,
        quality=HandQuality(valid=True, issues=()),
    )


def make_handshake_feature():
    """创建满足四指笔直并拢和拇指外展规则的确定性手部特征。"""
    base = HandFeatureExtractor().extract_hand(make_synthetic_hand(), 0)
    straight_fingers = tuple(
        replace(
            finger,
            image_straightness=0.96,
            extended=True,
            curled=False,
        )
        for finger in base.fingers
    )
    return replace(
        base,
        fingers=straight_fingers,
        adjacent_fingertip_distances=(0.30, 0.28, 0.32),
        fingertip_span=0.88,
        thumb_to_palm_distance=0.75,
        quality=HandQuality(valid=True, issues=()),
    )


def make_wave_feature(x: float = 0.50, y: float = 0.50):
    """创建张掌且可通过掌心坐标组成挥手轨迹的确定性特征。"""
    base = make_handshake_feature()
    return replace(
        base,
        palm_width=0.06,
        palm_length=0.04,
        scale=0.06,
        palm_center=(x, y, 0.0),
        adjacent_fingertip_distances=(0.60, 0.60, 0.60),
        fingertip_span=2.00,
        thumb_to_index_distance=0.80,
    )


class HeartGestureRecognizerTests(unittest.TestCase):
    """逐项验证比心规则的正样本和主要排除条件。"""

    def setUp(self) -> None:
        """为每个测试创建独立识别器。"""
        self.recognizer = HeartGestureRecognizer()

    def test_valid_heart(self) -> None:
        """满足全部组合规则时应输出 heart。"""
        result = self.recognizer.recognize(make_heart_feature())
        self.assertEqual(result.label, "heart")
        self.assertEqual(result.candidate_score, 1.0)
        self.assertEqual(result.failed_checks, ())

    def test_missing_primary_returns_none(self) -> None:
        """当前帧没有主手时应安全输出 none。"""
        result = self.recognizer.recognize(None)
        self.assertEqual(result.label, "none")
        self.assertIn("primary_present", result.failed_checks)

    def test_low_quality_returns_none(self) -> None:
        """低质量手即使形状满足也不能成为比心候选。"""
        feature = replace(
            make_heart_feature(),
            quality=HandQuality(valid=False, issues=("near_frame_edge",)),
        )
        result = self.recognizer.recognize(feature)
        self.assertEqual(result.label, "none")
        self.assertIn("quality_valid", result.failed_checks)

    def test_open_hand_returns_none(self) -> None:
        """三根手指没有收回时应排除普通张掌。"""
        feature = make_heart_feature()
        open_fingers = tuple(
            replace(finger, extended=True, curled=False)
            if finger.name != "index"
            else finger
            for finger in feature.fingers
        )
        result = self.recognizer.recognize(
            replace(feature, fingers=open_fingers)
        )
        self.assertEqual(result.label, "none")
        self.assertIn("curled_non_index_count", result.failed_checks)

    def test_thumb_far_from_index_returns_none(self) -> None:
        """拇指远离食指时应排除普通握拳或张掌。"""
        result = self.recognizer.recognize(
            replace(make_heart_feature(), thumb_to_index_distance=0.80)
        )
        self.assertEqual(result.label, "none")
        self.assertIn("thumb_near_index", result.failed_checks)

    def test_direct_fingertip_pinch_returns_none(self) -> None:
        """拇食指尖直接相贴时应排除普通捏合。"""
        result = self.recognizer.recognize(
            replace(make_heart_feature(), thumb_to_index_tip_distance=0.10)
        )
        self.assertEqual(result.label, "none")
        self.assertIn("thumb_not_index_tip_pinch", result.failed_checks)

    def test_bent_index_pinch_returns_none(self) -> None:
        """食指 PIP、DIP 同时弯曲时应排除圆形捏合。"""
        feature = make_heart_feature()
        fingers = tuple(
            replace(finger, pip_angle=120.0, dip_angle=125.0)
            if finger.name == "index"
            else finger
            for finger in feature.fingers
        )
        result = self.recognizer.recognize(replace(feature, fingers=fingers))
        self.assertEqual(result.label, "none")
        self.assertIn("index_distal_posture", result.failed_checks)

    def test_foreshortened_side_heart_is_allowed(self) -> None:
        """下视强透视导致食指缩短时应使用单独的末节和腕距范围。"""
        feature = make_heart_feature()
        fingers = tuple(
            replace(
                finger,
                pip_angle=100.0,
                dip_angle=125.0,
                tip_to_wrist=0.80,
            )
            if finger.name == "index"
            else finger
            for finger in feature.fingers
        )
        result = self.recognizer.recognize(replace(feature, fingers=fingers))
        self.assertEqual(result.label, "heart")

    def test_thumb_inside_palm_returns_none(self) -> None:
        """拇指落入掌心中央时应排除握拳。"""
        result = self.recognizer.recognize(
            replace(make_heart_feature(), thumb_to_palm_distance=0.30)
        )
        self.assertEqual(result.label, "none")
        self.assertIn("thumb_outside_palm", result.failed_checks)

    def test_straight_index_returns_none(self) -> None:
        """食指接近完全伸直时应排除普通指向或捏合。"""
        feature = make_heart_feature()
        fingers = tuple(
            replace(finger, pip_angle=176.0, extended=True, curled=False)
            if finger.name == "index"
            else finger
            for finger in feature.fingers
        )
        result = self.recognizer.recognize(replace(feature, fingers=fingers))
        self.assertEqual(result.label, "none")
        self.assertIn("index_pip_range", result.failed_checks)

    def test_large_depth_gap_returns_none(self) -> None:
        """拇指与食指深度差过大时应排除二维投影重叠。"""
        result = self.recognizer.recognize(
            replace(make_heart_feature(), thumb_index_z_gap=0.60)
        )
        self.assertEqual(result.label, "none")
        self.assertIn("thumb_index_depth", result.failed_checks)


class HandshakeGestureRecognizerTests(unittest.TestCase):
    """验证握手手型的四指、指尖间距、拇指和质量规则。"""

    def setUp(self) -> None:
        """为每个测试创建独立握手识别器。"""
        self.recognizer = HandshakeGestureRecognizer()

    def test_valid_handshake(self) -> None:
        """满足全部组合规则时应输出 handshake。"""
        result = self.recognizer.recognize(make_handshake_feature())
        self.assertEqual(result.label, "handshake")
        self.assertEqual(result.candidate_score, 1.0)
        self.assertEqual(result.failed_checks, ())

    def test_missing_primary_returns_none(self) -> None:
        """没有主手时应安全输出 none。"""
        result = self.recognizer.recognize(None)
        self.assertEqual(result.label, "none")
        self.assertIn("primary_present", result.failed_checks)

    def test_bent_finger_returns_none(self) -> None:
        """任一非拇指手指明显弯折时应排除握手。"""
        feature = make_handshake_feature()
        fingers = tuple(
            replace(finger, image_straightness=0.60)
            if finger.name == "ring"
            else finger
            for finger in feature.fingers
        )
        result = self.recognizer.recognize(replace(feature, fingers=fingers))
        self.assertEqual(result.label, "none")
        self.assertIn("straight_finger_count", result.failed_checks)

    def test_spread_fingertips_return_none(self) -> None:
        """四指明显张开时应排除静态握手手型。"""
        feature = replace(
            make_handshake_feature(),
            adjacent_fingertip_distances=(0.65, 0.70, 0.62),
            fingertip_span=1.80,
        )
        result = self.recognizer.recognize(feature)
        self.assertEqual(result.label, "none")
        self.assertIn("fingertips_together", result.failed_checks)

    def test_foreshortened_side_view_is_allowed(self) -> None:
        """掌长严重透视缩短时应使用放宽的指尖靠拢阈值。"""
        base = make_handshake_feature()
        feature = replace(
            base,
            palm_width=0.40,
            palm_length=0.05,
            scale=0.40,
            adjacent_fingertip_distances=(0.90, 0.75, 0.85),
            fingertip_span=1.25,
        )
        self.assertEqual(self.recognizer.recognize(feature).label, "handshake")

    def test_compact_aspect_corrected_fingertips_are_allowed(self) -> None:
        """俯视投影掌宽过窄时，宽高比校正后的紧密指尖应允许握手。"""
        base = make_handshake_feature()
        feature = replace(
            base,
            palm_width=0.02,
            palm_length=0.08,
            scale=0.10,
            adjacent_fingertip_distances=(0.25, 0.22, 0.28),
            fingertip_span=0.55,
            aspect_corrected_adjacent_fingertip_distances=(
                0.25,
                0.22,
                0.28,
            ),
            aspect_corrected_fingertip_span=0.55,
        )
        self.assertEqual(self.recognizer.recognize(feature).label, "handshake")

    def test_landscape_open_palm_is_excluded_after_aspect_correction(self) -> None:
        """横屏张掌二维旧值看似紧密时，校正后的真实跨度应将其排除。"""
        base = make_handshake_feature()
        feature = replace(
            base,
            palm_width=0.02,
            palm_length=0.08,
            scale=0.10,
            adjacent_fingertip_distances=(0.30, 0.28, 0.32),
            fingertip_span=0.50,
            aspect_corrected_adjacent_fingertip_distances=(
                0.33,
                0.35,
                0.36,
            ),
            aspect_corrected_fingertip_span=0.78,
        )
        result = self.recognizer.recognize(feature)
        self.assertEqual(result.label, "none")
        self.assertIn("fingertips_together", result.failed_checks)

    def test_tucked_thumb_returns_none(self) -> None:
        """拇指收进掌心时应排除握手。"""
        result = self.recognizer.recognize(
            replace(make_handshake_feature(), thumb_to_palm_distance=0.20)
        )
        self.assertEqual(result.label, "none")
        self.assertIn("thumb_outside_palm", result.failed_checks)

    def test_borderline_spread_requires_extra_support(self) -> None:
        """临界指尖收拢状态缺少强拇指外展和侧掌证据时应排除。"""
        feature = replace(
            make_handshake_feature(),
            palm_width=0.04,
            palm_length=0.06,
            scale=0.06,
            fingertip_span=0.80,
            thumb_to_palm_distance=0.75,
        )
        result = self.recognizer.recognize(feature)
        self.assertEqual(result.label, "none")
        self.assertIn("fingertips_together", result.failed_checks)

    def test_low_quality_returns_none(self) -> None:
        """低质量主手即使手型满足也不能成为握手候选。"""
        feature = replace(
            make_handshake_feature(),
            quality=HandQuality(valid=False, issues=("near_frame_edge",)),
        )
        result = self.recognizer.recognize(feature)
        self.assertEqual(result.label, "none")
        self.assertIn("quality_valid", result.failed_checks)


class WaveGestureRecognizerTests(unittest.TestCase):
    """验证挥手轨迹、张掌门控、方向变化和历史清空。"""

    PATH = (
        0.44,
        0.46,
        0.49,
        0.52,
        0.56,
        0.53,
        0.50,
        0.47,
        0.44,
        0.47,
        0.50,
        0.53,
        0.56,
    )

    def setUp(self) -> None:
        """为每个测试创建独立挥手识别器。"""
        self.recognizer = WaveGestureRecognizer()

    def feed_path(self, path: tuple[float, ...]):
        """按 100 毫秒间隔向识别器输入一段水平掌心轨迹。"""
        result = None
        for index, x in enumerate(path):
            result = self.recognizer.recognize(
                make_wave_feature(x=x),
                timestamp_ms=index * 100,
            )
        return result

    def test_valid_wave(self) -> None:
        """张掌完成两次有效方向变化后应输出 wave。"""
        result = self.feed_path(self.PATH)
        self.assertIsNotNone(result)
        self.assertEqual(result.label, "wave")
        self.assertEqual(result.failed_checks, ())

    def test_static_open_palm_returns_none(self) -> None:
        """张掌保持静止时不能输出 wave。"""
        result = self.feed_path((0.50,) * 20)
        self.assertEqual(result.label, "none")
        self.assertIn("trajectory_span", result.failed_checks)

    def test_one_way_motion_returns_none(self) -> None:
        """手掌只向单一方向移动时不能输出 wave。"""
        result = self.feed_path(tuple(0.44 + index * 0.006 for index in range(20)))
        self.assertEqual(result.label, "none")
        self.assertIn("direction_changes", result.failed_checks)

    def test_closed_hand_motion_returns_none(self) -> None:
        """轨迹满足但指尖没有张开时不能输出 wave。"""
        result = None
        for index, x in enumerate(self.PATH):
            feature = replace(make_wave_feature(x=x), fingertip_span=0.60)
            result = self.recognizer.recognize(feature, index * 100)
        self.assertEqual(result.label, "none")
        self.assertIn("open_palm_ratio", result.failed_checks)

    def test_low_quality_clears_history(self) -> None:
        """低质量主手必须立即清空已经积累的轨迹。"""
        self.feed_path(self.PATH[:6])
        low_quality = replace(
            make_wave_feature(),
            quality=HandQuality(valid=False, issues=("near_frame_edge",)),
        )
        result = self.recognizer.recognize(low_quality, 600)
        self.assertEqual(result.label, "none")
        self.assertEqual(self.recognizer.history_size, 0)

    def test_reset_required_clears_history(self) -> None:
        """主手切换或丢失事件必须清空轨迹。"""
        self.feed_path(self.PATH[:6])
        self.recognizer.recognize(None, 600, reset_required=True)
        self.assertEqual(self.recognizer.history_size, 0)


class RuleBasedGestureRecognizerTests(unittest.TestCase):
    """验证 heart、wave、handshake 的统一优先级。"""

    def test_handshake_is_returned_after_heart_is_excluded(self) -> None:
        """非比心、非挥手的握手手型应输出 handshake 和三类候选分数。"""
        result = RuleBasedGestureRecognizer().recognize(
            make_handshake_feature()
        )
        self.assertEqual(result.label, "handshake")
        self.assertEqual(dict(result.candidate_scores)["handshake"], 1.0)
        self.assertEqual(result.evidence[0].name, "heart_excluded")

    def test_heart_short_circuits_handshake(self) -> None:
        """比心成立后不得继续执行低优先级握手规则。"""
        recognizer = RuleBasedGestureRecognizer()

        class FailingHandshakeRecognizer:
            """在被错误调用时立即让测试失败。"""

            def recognize(self, primary):
                raise AssertionError("比心成立后不应继续判断握手。")

        recognizer.handshake_recognizer = FailingHandshakeRecognizer()
        result = recognizer.recognize(make_heart_feature())
        self.assertEqual(result.label, "heart")

    def test_wave_short_circuits_handshake(self) -> None:
        """挥手成立后不得继续执行低优先级握手规则。"""
        recognizer = RuleBasedGestureRecognizer()
        for index, x in enumerate(WaveGestureRecognizerTests.PATH[:-1]):
            recognizer.wave_recognizer.recognize(
                make_wave_feature(x=x),
                timestamp_ms=index * 100,
            )

        class FailingHandshakeRecognizer:
            """在被错误调用时立即让测试失败。"""

            def recognize(self, primary):
                raise AssertionError("挥手成立后不应继续判断握手。")

        recognizer.handshake_recognizer = FailingHandshakeRecognizer()
        result = recognizer.recognize(
            make_wave_feature(x=WaveGestureRecognizerTests.PATH[-1]),
            timestamp_ms=(len(WaveGestureRecognizerTests.PATH) - 1) * 100,
        )
        self.assertEqual(result.label, "wave")

    def test_unknown_shape_returns_none(self) -> None:
        """同时不满足三类动作规则时应统一输出 none。"""
        feature = replace(
            make_handshake_feature(),
            fingertip_span=1.80,
            adjacent_fingertip_distances=(0.70, 0.70, 0.70),
            thumb_to_index_distance=0.80,
        )
        result = RuleBasedGestureRecognizer().recognize(feature)
        self.assertEqual(result.label, "none")
        self.assertEqual(
            {label for label, _ in result.candidate_scores},
            {"heart", "wave", "handshake"},
        )


if __name__ == "__main__":
    unittest.main()
