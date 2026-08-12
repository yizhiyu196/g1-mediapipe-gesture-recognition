"""验证 G1 相机程序启用机器人动作时的双重确认参数。"""

from __future__ import annotations

from argparse import Namespace
import unittest

from g1_camera_gesture_test import _validate_robot_action_options


class RobotActionOptionTests(unittest.TestCase):
    def test_actions_are_disabled_by_default(self) -> None:
        args = Namespace(
            enable_robot_actions=False,
            robot_in_motion_mode=False,
        )
        _validate_robot_action_options(args)

    def test_enable_requires_motion_mode_confirmation(self) -> None:
        args = Namespace(
            enable_robot_actions=True,
            robot_in_motion_mode=False,
        )
        with self.assertRaisesRegex(ValueError, "--robot-in-motion-mode"):
            _validate_robot_action_options(args)

    def test_motion_mode_confirmation_cannot_enable_actions_alone(self) -> None:
        args = Namespace(
            enable_robot_actions=False,
            robot_in_motion_mode=True,
        )
        with self.assertRaisesRegex(ValueError, "--enable-robot-actions"):
            _validate_robot_action_options(args)

    def test_double_confirmation_is_accepted(self) -> None:
        args = Namespace(
            enable_robot_actions=True,
            robot_in_motion_mode=True,
        )
        _validate_robot_action_options(args)


if __name__ == "__main__":
    unittest.main()
