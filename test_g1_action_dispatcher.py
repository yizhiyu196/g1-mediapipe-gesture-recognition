"""验证视觉事件到 G1 动作线程之间的并发和退出保护。"""

from __future__ import annotations

import threading
import time
import unittest

from g1_action_dispatcher import G1ActionDispatcher
from g1_robot_action import G1ActionError


class BlockingActionClient:
    """让测试能够精确控制动作线程的开始和结束。"""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.allow_finish = threading.Event()
        self.executed: list[str] = []
        self.release_calls = 0

    def execute_action(self, gesture: str) -> dict[str, int]:
        self.executed.append(gesture)
        self.started.set()
        if not self.allow_finish.wait(timeout=2.0):
            raise RuntimeError("测试没有允许动作结束")
        return {"execute_code": 0, "release_code": 0}

    def release_arms(self) -> dict[str, int]:
        self.release_calls += 1
        return {"release_code": 0}


class FailingActionClient:
    """模拟动作服务失败但退出复位仍然可用。"""

    def __init__(self) -> None:
        self.release_calls = 0

    def execute_action(self, gesture: str) -> dict[str, int]:
        raise RuntimeError(f"模拟失败：{gesture}")

    def release_arms(self) -> dict[str, int]:
        self.release_calls += 1
        return {"release_code": 0}


def wait_until(predicate: object, timeout: float = 2.0) -> bool:
    """短暂轮询线程状态，避免测试依赖固定睡眠。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if callable(predicate) and predicate():
            return True
        time.sleep(0.005)
    return False


class ActionDispatcherTests(unittest.TestCase):
    def test_busy_dispatcher_drops_new_event(self) -> None:
        client = BlockingActionClient()
        logs: list[str] = []
        dispatcher = G1ActionDispatcher(client, logger=logs.append)
        dispatcher.start()

        self.assertTrue(dispatcher.submit("wave"))
        self.assertTrue(client.started.wait(timeout=1.0))
        self.assertFalse(dispatcher.submit("handshake"))
        client.allow_finish.set()
        self.assertTrue(
            wait_until(lambda: dispatcher.snapshot().completed_actions == 1)
        )
        snapshot = dispatcher.close()

        self.assertEqual(client.executed, ["wave"])
        self.assertEqual(snapshot.accepted_events, 1)
        self.assertEqual(snapshot.completed_actions, 1)
        self.assertEqual(snapshot.dropped_events, 1)
        self.assertEqual(snapshot.release_attempts, 1)
        self.assertEqual(client.release_calls, 1)
        self.assertTrue(any("动作丢弃" in line for line in logs))

    def test_failure_does_not_end_worker_and_exit_still_releases(self) -> None:
        client = FailingActionClient()
        dispatcher = G1ActionDispatcher(client, logger=lambda _: None)
        dispatcher.start()
        self.assertTrue(dispatcher.submit("heart"))
        self.assertTrue(wait_until(lambda: dispatcher.snapshot().failed_actions == 1))
        self.assertEqual(dispatcher.snapshot().state, "faulted")
        with self.assertRaisesRegex(G1ActionError, "已经故障"):
            dispatcher.submit("wave")
        snapshot = dispatcher.close()

        self.assertEqual(snapshot.failed_actions, 1)
        self.assertIn("模拟失败", snapshot.last_error or "")
        self.assertEqual(client.release_calls, 1)

    def test_close_is_idempotent(self) -> None:
        client = BlockingActionClient()
        client.allow_finish.set()
        dispatcher = G1ActionDispatcher(client, logger=lambda _: None)
        dispatcher.start()
        first = dispatcher.close()
        second = dispatcher.close()
        self.assertEqual(first.release_attempts, 1)
        self.assertEqual(second.release_attempts, 1)
        self.assertEqual(client.release_calls, 1)

    def test_rejects_unknown_or_post_close_event(self) -> None:
        client = BlockingActionClient()
        client.allow_finish.set()
        dispatcher = G1ActionDispatcher(client, logger=lambda _: None)
        dispatcher.start()
        with self.assertRaisesRegex(G1ActionError, "不在动作白名单"):
            dispatcher.submit("unknown")
        dispatcher.close()
        with self.assertRaisesRegex(G1ActionError, "已经关闭"):
            dispatcher.submit("wave")


if __name__ == "__main__":
    unittest.main()
