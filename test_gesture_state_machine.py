"""测试手势连续确认、冷却、等待释放和复位边界。"""

from __future__ import annotations

import unittest

from gesture_recognizer import GestureResult
from gesture_state_machine import GestureEventStateMachine


def make_result(label: str) -> GestureResult:
    """生成只包含状态机所需字段的确定性手势结果。"""
    active = label != "none"
    return GestureResult(
        label=label,
        confidence=0.9 if active else 0.0,
        candidate_score=1.0 if active else 0.0,
        reason="测试候选",
        failed_checks=(),
        evidence=(),
        candidate_scores=((label, 1.0),) if active else (),
    )


class GestureEventStateMachineTests(unittest.TestCase):
    """验证从逐帧候选到单次动作事件的完整状态转换。"""

    def test_heart_requires_duration_and_sample_count(self) -> None:
        """比心在低帧率下达到 350 毫秒和六个样本后应触发。"""
        machine = GestureEventStateMachine()
        timestamps = (0, 77, 154, 231, 308, 385)
        results = [
            machine.update(make_result("heart"), timestamp)
            for timestamp in timestamps
        ]
        self.assertTrue(all(result.event is None for result in results[:-1]))
        self.assertEqual(results[-1].event.label, "heart")
        self.assertEqual(results[-1].event.confirmed_at_ms, 385)
        self.assertEqual(results[-1].state, "COOLDOWN")

    def test_handshake_uses_longer_confirmation(self) -> None:
        """握手必须稳定到配置的 600 毫秒后才能触发。"""
        machine = GestureEventStateMachine()
        before = [
            machine.update(make_result("handshake"), index * 50)
            for index in range(12)
        ]
        confirmed = machine.update(make_result("handshake"), 600)
        self.assertTrue(all(result.event is None for result in before))
        self.assertEqual(confirmed.event.label, "handshake")

    def test_wave_uses_short_frame_confirmation_after_trajectory(self) -> None:
        """挥手规则已有完整轨迹，但仍需多个候选帧才能生成事件。"""
        machine = GestureEventStateMachine()
        results = [
            machine.update(make_result("wave"), index * 10)
            for index in range(12)
        ]
        self.assertTrue(all(result.event is None for result in results[:-1]))
        self.assertEqual(results[-1].event.label, "wave")

    def test_recent_window_allows_two_thirds_hits(self) -> None:
        """比心窗口达到三分之二命中率时允许少量单帧抖动。"""
        machine = GestureEventStateMachine()
        labels = (
            "heart",
            "heart",
            "none",
            "heart",
            "none",
            "heart",
            "heart",
            "none",
            "heart",
            "none",
            "heart",
            "heart",
        )
        event = None
        for index, label in enumerate(labels):
            result = machine.update(make_result(label), index * 50)
            if result.event is not None:
                event = result.event
                break
        self.assertIsNotNone(event)
        self.assertEqual(event.label, "heart")

    def test_long_candidate_gap_returns_to_idle(self) -> None:
        """候选连续中断超过上限时必须清空而不能继续累计。"""
        machine = GestureEventStateMachine()
        machine.update(make_result("heart"), 0)
        machine.update(make_result("none"), 100)
        result = machine.update(make_result("none"), 201)
        self.assertEqual(result.state, "IDLE")
        self.assertIsNone(result.candidate_label)

    def test_different_action_restarts_candidate(self) -> None:
        """候选标签改变时必须从新动作的第一帧重新计时。"""
        machine = GestureEventStateMachine()
        machine.update(make_result("heart"), 0)
        result = machine.update(make_result("handshake"), 100)
        self.assertEqual(result.state, "CANDIDATE")
        self.assertEqual(result.candidate_label, "handshake")
        self.assertEqual(result.candidate_samples, 1)

    def test_cooldown_and_wait_release_prevent_repeated_event(self) -> None:
        """持续保持原动作时冷却结束后仍不能重复触发。"""
        machine = GestureEventStateMachine(
            heart_confirm_ms=0,
            wave_confirm_ms=0,
            handshake_confirm_ms=0,
            min_candidate_samples=1,
            cooldown_ms=100,
            release_ms=50,
        )
        machine.update(make_result("heart"), 0)
        first = machine.update(make_result("heart"), 1)
        cooling = machine.update(make_result("heart"), 50)
        waiting = machine.update(make_result("heart"), 101)
        held = machine.update(make_result("heart"), 160)

        self.assertEqual(first.event.label, "heart")
        self.assertIsNone(cooling.event)
        self.assertEqual(waiting.state, "WAIT_RELEASE")
        self.assertEqual(held.state, "WAIT_RELEASE")
        self.assertIsNone(held.event)

        machine.update(make_result("none"), 170)
        released = machine.update(make_result("none"), 220)
        machine.update(make_result("heart"), 221)
        second = machine.update(make_result("heart"), 222)
        self.assertEqual(released.state, "IDLE")
        self.assertEqual(second.event.label, "heart")

    def test_release_during_cooldown_returns_directly_to_idle(self) -> None:
        """冷却期间已稳定释放时不应额外等待另一段释放时间。"""
        machine = GestureEventStateMachine(
            heart_confirm_ms=0,
            wave_confirm_ms=0,
            handshake_confirm_ms=0,
            min_candidate_samples=1,
            cooldown_ms=100,
            release_ms=50,
        )
        machine.update(make_result("wave"), 0)
        machine.update(make_result("wave"), 1)
        machine.update(make_result("none"), 10)
        result = machine.update(make_result("none"), 101)
        self.assertEqual(result.state, "IDLE")

    def test_invalid_quality_clears_only_unconfirmed_candidate(self) -> None:
        """低质量帧必须取消尚未确认的候选。"""
        machine = GestureEventStateMachine()
        machine.update(make_result("heart"), 0)
        result = machine.update(
            make_result("none"),
            50,
            quality_valid=False,
        )
        self.assertEqual(result.state, "IDLE")
        self.assertIsNone(result.candidate_label)

    def test_tracking_reset_cannot_bypass_cooldown(self) -> None:
        """主手切换或丢失只能取消候选，不能绕过已触发事件的冷却。"""
        machine = GestureEventStateMachine(
            heart_confirm_ms=0,
            wave_confirm_ms=0,
            handshake_confirm_ms=0,
            min_candidate_samples=1,
        )
        machine.update(make_result("heart"), 0)
        machine.update(make_result("heart"), 1)
        result = machine.update(
            make_result("none"),
            2,
            primary_present=False,
            reset_required=True,
        )
        self.assertEqual(result.state, "COOLDOWN")
        self.assertEqual(result.last_event_label, "heart")

    def test_manual_reset_clears_cooldown_and_last_event(self) -> None:
        """用户手动复位必须立即清空冷却和最近事件。"""
        machine = GestureEventStateMachine(
            heart_confirm_ms=0,
            wave_confirm_ms=0,
            handshake_confirm_ms=0,
            min_candidate_samples=1,
        )
        machine.update(make_result("heart"), 0)
        machine.update(make_result("heart"), 1)
        machine.reset()
        result = machine.update(make_result("none"), 2)
        self.assertEqual(result.state, "IDLE")
        self.assertIsNone(result.last_event_label)

    def test_timestamp_must_increase(self) -> None:
        """重复或倒退时间戳必须明确报错。"""
        machine = GestureEventStateMachine()
        machine.update(make_result("none"), 10)
        with self.assertRaises(ValueError):
            machine.update(make_result("none"), 10)


if __name__ == "__main__":
    unittest.main()
