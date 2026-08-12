"""在独立工作线程中串行执行 G1 视觉事件对应的预置动作。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from queue import Queue
import threading
from typing import Any, Callable, Protocol

from g1_robot_action import ACTION_DEFINITIONS, G1ActionError


class ActionClientProtocol(Protocol):
    """约束异步调度器实际需要的动作客户端接口。"""

    def execute_action(self, gesture: str) -> dict[str, Any]:
        """执行一个白名单动作并返回结果。"""

    def release_arms(self) -> dict[str, Any]:
        """释放手臂并返回结果。"""


@dataclass(frozen=True)
class ActionDispatcherSnapshot:
    """保存动作线程当前状态和累计计数。"""

    state: str
    current_action: str | None
    last_completed_action: str | None
    last_error: str | None
    accepted_events: int
    completed_actions: int
    failed_actions: int
    dropped_events: int
    release_attempts: int
    release_failures: int


class G1ActionDispatcher:
    """让视觉循环保持实时，并禁止动作重叠或排队执行。"""

    _STOP = object()

    def __init__(
        self,
        client: ActionClientProtocol,
        logger: Callable[[str], None] = print,
        join_timeout_seconds: float = 70.0,
    ) -> None:
        if join_timeout_seconds <= 0:
            raise ValueError("动作线程退出等待时间必须大于 0。")
        self._client = client
        self._logger = logger
        self._join_timeout_seconds = join_timeout_seconds
        self._queue: Queue[object] = Queue()
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._started = False
        self._closed = False
        self._reserved = False
        self._faulted = False
        self._state = "stopped"
        self._current_action: str | None = None
        self._last_completed_action: str | None = None
        self._last_error: str | None = None
        self._accepted_events = 0
        self._completed_actions = 0
        self._failed_actions = 0
        self._dropped_events = 0
        self._release_attempts = 0
        self._release_failures = 0

    def start(self) -> None:
        """启动唯一动作工作线程。"""
        with self._lock:
            if self._closed:
                raise G1ActionError("动作调度器已经关闭，不能重新启动。")
            if self._started:
                return
            self._started = True
            self._state = "ready"
            self._thread = threading.Thread(
                target=self._worker,
                name="g1-action-dispatcher",
                daemon=False,
            )
            self._thread.start()

    def submit(self, gesture: str) -> bool:
        """提交一个事件；忙碌时立即丢弃，不形成动作队列。"""
        if gesture not in ACTION_DEFINITIONS:
            raise G1ActionError(f"视觉事件不在动作白名单中：{gesture}")
        with self._lock:
            if not self._started or self._closed:
                raise G1ActionError("动作调度器尚未启动或已经关闭。")
            if self._faulted:
                raise G1ActionError(
                    "动作调度器已经故障，必须退出程序并检查机器人。"
                )
            if self._reserved:
                self._dropped_events += 1
                current = self._current_action or "待执行动作"
                self._logger(
                    f"[动作丢弃] 正在处理 {current}，忽略新事件 {gesture}。"
                )
                return False
            self._reserved = True
            self._state = "queued"
            self._current_action = gesture
            self._accepted_events += 1
            self._queue.put(gesture)
        self._logger(f"[动作入队] {gesture} 已交给唯一动作线程。")
        return True

    def close(self, send_release: bool = True) -> ActionDispatcherSnapshot:
        """等待当前动作结束，停止线程，并按需执行一次退出复位。"""
        thread: threading.Thread | None
        with self._lock:
            if self._closed:
                return self.snapshot()
            self._closed = True
            thread = self._thread
            if self._started:
                self._queue.put(self._STOP)

        if thread is not None:
            thread.join(timeout=self._join_timeout_seconds)
            if thread.is_alive():
                with self._lock:
                    self._state = "shutdown_timeout"
                    self._last_error = "动作线程未在安全等待时间内退出。"
                self._logger("[动作错误] 动作线程退出超时，请立即检查机器人状态。")
                return self.snapshot()

        if send_release:
            with self._lock:
                self._release_attempts += 1
            try:
                result = self._client.release_arms()
                self._logger(
                    "[退出复位] release_arm 完成，"
                    f"返回码={result.get('release_code')}。"
                )
            except Exception as error:
                with self._lock:
                    self._release_failures += 1
                    self._last_error = f"{type(error).__name__}: {error}"
                self._logger(f"[动作错误] 退出 release_arm 失败：{error}")

        with self._lock:
            self._state = "closed"
        return self.snapshot()

    def snapshot(self) -> ActionDispatcherSnapshot:
        """线程安全地读取当前动作状态。"""
        with self._lock:
            return ActionDispatcherSnapshot(
                state=self._state,
                current_action=self._current_action,
                last_completed_action=self._last_completed_action,
                last_error=self._last_error,
                accepted_events=self._accepted_events,
                completed_actions=self._completed_actions,
                failed_actions=self._failed_actions,
                dropped_events=self._dropped_events,
                release_attempts=self._release_attempts,
                release_failures=self._release_failures,
            )

    def summary(self) -> dict[str, Any]:
        """返回可合并到识别汇总中的动作统计。"""
        return asdict(self.snapshot())

    def preview_text(self) -> str:
        """生成预览窗口中的紧凑动作状态。"""
        snapshot = self.snapshot()
        if snapshot.state in {"queued", "running"}:
            return f"ACTION {snapshot.state.upper()}: {snapshot.current_action}"
        if snapshot.last_error:
            return "ACTION ERROR"
        if snapshot.last_completed_action:
            return f"ACTION DONE: {snapshot.last_completed_action}"
        return "ACTION READY"

    def _worker(self) -> None:
        """串行消费动作事件，任何异常都不结束工作线程。"""
        while True:
            item = self._queue.get()
            try:
                if item is self._STOP:
                    return
                gesture = str(item)
                with self._lock:
                    self._state = "running"
                    self._current_action = gesture
                    self._last_error = None
                self._logger(f"[动作开始] 正在执行 {gesture}。")
                try:
                    result = self._client.execute_action(gesture)
                except Exception as error:
                    with self._lock:
                        self._failed_actions += 1
                        self._faulted = True
                        self._state = "faulted"
                        self._last_error = f"{type(error).__name__}: {error}"
                    self._logger(f"[动作失败] {gesture}：{error}")
                else:
                    with self._lock:
                        self._completed_actions += 1
                        self._last_completed_action = gesture
                    self._logger(
                        f"[动作完成] {gesture}；"
                        f"执行返回码={result.get('execute_code')}；"
                        f"释放返回码={result.get('release_code')}。"
                    )
                finally:
                    with self._lock:
                        self._reserved = False
                        self._current_action = None
                        if not self._closed and not self._faulted:
                            self._state = "ready"
            finally:
                self._queue.task_done()
