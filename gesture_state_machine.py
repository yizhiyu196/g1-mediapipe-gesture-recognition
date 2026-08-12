"""把逐帧手势候选转换为带连续确认和防重复控制的动作事件。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from gesture_recognizer import GestureResult


GESTURE_LABELS = ("heart", "wave", "handshake")


@dataclass(frozen=True)
class CandidateSample:
    """保存候选窗口中的时间戳和本帧是否命中目标动作。"""

    timestamp_ms: int
    matched: bool


@dataclass(frozen=True)
class GestureEvent:
    """保存一次已经连续确认、可供后续行为层消费的动作事件。"""

    label: str
    confirmed_at_ms: int
    confidence: float
    candidate_score: float
    reason: str


@dataclass(frozen=True)
class GestureStateResult:
    """保存状态机在当前帧之后的完整可解释状态。"""

    state: str
    event: GestureEvent | None
    candidate_label: str | None
    candidate_progress: float
    candidate_matches: int
    candidate_samples: int
    cooldown_remaining_ms: int
    release_progress: float
    last_event_label: str | None
    reason: str


class GestureEventStateMachine:
    """连续确认候选，并在冷却和释放前阻止同一动作重复触发。"""

    def __init__(
        self,
        heart_confirm_ms: int = 350,
        wave_confirm_ms: int = 100,
        handshake_confirm_ms: int = 600,
        candidate_window_ms: int = 700,
        min_candidate_samples: int | None = None,
        heart_min_candidate_samples: int = 6,
        wave_min_candidate_samples: int = 12,
        handshake_min_candidate_samples: int = 12,
        min_candidate_ratio: float = 2.0 / 3.0,
        max_candidate_gap_ms: int = 200,
        cooldown_ms: int = 5000,
        release_ms: int = 500,
    ) -> None:
        confirm_ms = {
            "heart": heart_confirm_ms,
            "wave": wave_confirm_ms,
            "handshake": handshake_confirm_ms,
        }
        if any(value < 0 for value in confirm_ms.values()):
            raise ValueError("动作连续确认时间不能小于 0。")
        if candidate_window_ms < max(confirm_ms.values()):
            raise ValueError("候选窗口不能短于最长动作确认时间。")
        minimum_samples = {
            "heart": heart_min_candidate_samples,
            "wave": wave_min_candidate_samples,
            "handshake": handshake_min_candidate_samples,
        }
        if min_candidate_samples is not None:
            minimum_samples = {
                label: min_candidate_samples for label in GESTURE_LABELS
            }
        if any(value < 1 for value in minimum_samples.values()):
            raise ValueError("各动作候选最少样本数必须大于 0。")
        if not 0.0 < min_candidate_ratio <= 1.0:
            raise ValueError("候选命中比例必须位于 0～1。")
        if max_candidate_gap_ms <= 0:
            raise ValueError("候选最大中断时间必须大于 0。")
        if cooldown_ms < 0:
            raise ValueError("动作冷却时间不能小于 0。")
        if release_ms <= 0:
            raise ValueError("动作释放确认时间必须大于 0。")

        self.parameters = {
            "heart_confirm_ms": heart_confirm_ms,
            "wave_confirm_ms": wave_confirm_ms,
            "handshake_confirm_ms": handshake_confirm_ms,
            "candidate_window_ms": candidate_window_ms,
            "heart_min_candidate_samples": minimum_samples["heart"],
            "wave_min_candidate_samples": minimum_samples["wave"],
            "handshake_min_candidate_samples": minimum_samples["handshake"],
            "min_candidate_ratio": min_candidate_ratio,
            "max_candidate_gap_ms": max_candidate_gap_ms,
            "cooldown_ms": cooldown_ms,
            "release_ms": release_ms,
        }
        self._confirm_ms = confirm_ms
        self._minimum_samples = minimum_samples
        self._state = "IDLE"
        self._candidate_label: str | None = None
        self._candidate_started_ms: int | None = None
        self._candidate_last_match_ms: int | None = None
        self._candidate_samples: deque[CandidateSample] = deque()
        self._cooldown_until_ms: int | None = None
        self._release_started_ms: int | None = None
        self._last_event: GestureEvent | None = None
        self._last_timestamp_ms: int | None = None

    @property
    def state(self) -> str:
        """返回当前状态名称。"""
        return self._state

    @property
    def last_event(self) -> GestureEvent | None:
        """返回最近一次确认事件。"""
        return self._last_event

    def reset(self) -> None:
        """清空候选、冷却、释放和最近事件，立即返回空闲状态。"""
        self._state = "IDLE"
        self._clear_candidate()
        self._cooldown_until_ms = None
        self._release_started_ms = None
        self._last_event = None
        self._last_timestamp_ms = None

    def update(
        self,
        gesture: GestureResult,
        timestamp_ms: int,
        *,
        primary_present: bool = True,
        quality_valid: bool = True,
        reset_required: bool = False,
    ) -> GestureStateResult:
        """使用当前候选和跟踪状态推进一次，并返回可能产生的事件。"""
        if timestamp_ms < 0:
            raise ValueError("状态机时间戳不能小于 0。")
        if reset_required:
            self._handle_tracking_reset()
        if (
            self._last_timestamp_ms is not None
            and timestamp_ms <= self._last_timestamp_ms
        ):
            raise ValueError("状态机时间戳必须严格递增。")
        self._last_timestamp_ms = timestamp_ms

        if self._state == "COOLDOWN":
            return self._update_cooldown(
                gesture,
                timestamp_ms,
                primary_present,
                quality_valid,
            )
        if self._state == "WAIT_RELEASE":
            return self._update_wait_release(
                gesture,
                timestamp_ms,
                primary_present,
                quality_valid,
            )

        if not primary_present:
            self._enter_idle()
            return self._build_result("当前没有主手，候选确认已清空。")
        if not quality_valid:
            self._enter_idle()
            return self._build_result("当前主手质量无效，候选确认已清空。")

        label = gesture.label
        if label not in (*GESTURE_LABELS, "none"):
            raise ValueError(f"状态机不支持动作标签：{label}")
        if self._state == "IDLE":
            if label == "none":
                return self._build_result("等待稳定动作候选。")
            self._start_candidate(label, timestamp_ms)
            return self._build_result(f"开始确认 {label} 候选。")

        return self._update_candidate(gesture, timestamp_ms)

    def _update_candidate(
        self,
        gesture: GestureResult,
        timestamp_ms: int,
    ) -> GestureStateResult:
        """更新当前候选窗口，并在全部条件满足时生成事件。"""
        if self._candidate_label is None:
            raise RuntimeError("CANDIDATE 状态缺少候选标签。")

        if gesture.label in GESTURE_LABELS and gesture.label != self._candidate_label:
            self._start_candidate(gesture.label, timestamp_ms)
            return self._build_result(
                f"候选动作切换为 {gesture.label}，重新开始确认。"
            )

        matched = gesture.label == self._candidate_label
        self._candidate_samples.append(
            CandidateSample(timestamp_ms=timestamp_ms, matched=matched)
        )
        if matched:
            self._candidate_last_match_ms = timestamp_ms
        self._trim_candidate_window(timestamp_ms)

        if (
            self._candidate_last_match_ms is None
            or timestamp_ms - self._candidate_last_match_ms
            > int(self.parameters["max_candidate_gap_ms"])
        ):
            expired_label = self._candidate_label
            self._enter_idle()
            return self._build_result(
                f"{expired_label} 候选连续中断过久，已返回空闲状态。"
            )

        matches, samples, ratio, duration_ms = self._candidate_metrics()
        confirm_ms = self._confirm_ms[self._candidate_label]
        minimum_samples = self._minimum_samples[self._candidate_label]
        confirmed = (
            matched
            and duration_ms >= confirm_ms
            and samples >= minimum_samples
            and ratio >= float(self.parameters["min_candidate_ratio"])
        )
        if not confirmed:
            return self._build_result(
                f"正在确认 {self._candidate_label}："
                f"{duration_ms}/{confirm_ms} ms，"
                f"命中 {matches}/{samples}。"
            )

        event = GestureEvent(
            label=self._candidate_label,
            confirmed_at_ms=timestamp_ms,
            confidence=gesture.confidence,
            candidate_score=gesture.candidate_score,
            reason=(
                f"{self._candidate_label} 连续确认通过："
                f"持续 {duration_ms} ms，命中 {matches}/{samples}。"
            ),
        )
        self._last_event = event
        self._state = "COOLDOWN"
        self._cooldown_until_ms = timestamp_ms + int(
            self.parameters["cooldown_ms"]
        )
        self._release_started_ms = None
        self._clear_candidate()
        return self._build_result(event.reason, event=event)

    def _update_cooldown(
        self,
        gesture: GestureResult,
        timestamp_ms: int,
        primary_present: bool,
        quality_valid: bool,
    ) -> GestureStateResult:
        """冷却期间禁止候选积累，同时观察原动作是否已经释放。"""
        self._update_release_clock(
            gesture,
            timestamp_ms,
            primary_present,
            quality_valid,
        )
        if self._cooldown_until_ms is None:
            raise RuntimeError("COOLDOWN 状态缺少结束时间。")
        if timestamp_ms < self._cooldown_until_ms:
            return self._build_result("动作冷却中，不积累新的候选。")

        if self._release_complete(timestamp_ms):
            self._enter_idle()
            return self._build_result("冷却结束且动作已经释放，恢复空闲状态。")

        self._state = "WAIT_RELEASE"
        return self._build_result("冷却结束，等待原动作稳定释放。")

    def _update_wait_release(
        self,
        gesture: GestureResult,
        timestamp_ms: int,
        primary_present: bool,
        quality_valid: bool,
    ) -> GestureStateResult:
        """要求连续释放达到阈值后才允许开始下一次动作。"""
        self._update_release_clock(
            gesture,
            timestamp_ms,
            primary_present,
            quality_valid,
        )
        if self._release_complete(timestamp_ms):
            self._enter_idle()
            return self._build_result("动作释放确认完成，恢复空闲状态。")
        return self._build_result("等待原动作释放，不接受新的动作候选。")

    def _start_candidate(self, label: str, timestamp_ms: int) -> None:
        """从当前命中帧开始一个新的候选窗口。"""
        self._state = "CANDIDATE"
        self._candidate_label = label
        self._candidate_started_ms = timestamp_ms
        self._candidate_last_match_ms = timestamp_ms
        self._candidate_samples.clear()
        self._candidate_samples.append(
            CandidateSample(timestamp_ms=timestamp_ms, matched=True)
        )

    def _trim_candidate_window(self, timestamp_ms: int) -> None:
        """只保留配置时间窗口内的候选样本。"""
        window_ms = int(self.parameters["candidate_window_ms"])
        while (
            self._candidate_samples
            and timestamp_ms - self._candidate_samples[0].timestamp_ms
            > window_ms
        ):
            self._candidate_samples.popleft()

    def _candidate_metrics(self) -> tuple[int, int, float, int]:
        """返回候选命中数、样本数、命中率和累计持续时间。"""
        samples = len(self._candidate_samples)
        matches = sum(sample.matched for sample in self._candidate_samples)
        ratio = matches / samples if samples > 0 else 0.0
        duration_ms = (
            self._candidate_samples[-1].timestamp_ms
            - self._candidate_samples[0].timestamp_ms
            if samples >= 2
            else 0
        )
        return matches, samples, ratio, duration_ms

    def _update_release_clock(
        self,
        gesture: GestureResult,
        timestamp_ms: int,
        primary_present: bool,
        quality_valid: bool,
    ) -> None:
        """仅把可靠的 none 或主手离开视为释放，低质量帧不计时。"""
        released = not primary_present or (
            quality_valid and gesture.label == "none"
        )
        if released:
            if self._release_started_ms is None:
                self._release_started_ms = timestamp_ms
        else:
            self._release_started_ms = None

    def _release_complete(self, timestamp_ms: int) -> bool:
        """判断连续释放时间是否达到配置阈值。"""
        return (
            self._release_started_ms is not None
            and timestamp_ms - self._release_started_ms
            >= int(self.parameters["release_ms"])
        )

    def _candidate_progress(self) -> float:
        """计算候选确认各项约束中最小的完成比例。"""
        if self._candidate_label is None or not self._candidate_samples:
            return 0.0
        matches, samples, ratio, duration_ms = self._candidate_metrics()
        confirm_ms = self._confirm_ms[self._candidate_label]
        minimum_samples = self._minimum_samples[self._candidate_label]
        duration_progress = (
            1.0 if confirm_ms == 0 else min(duration_ms / confirm_ms, 1.0)
        )
        sample_progress = min(
            samples / minimum_samples,
            1.0,
        )
        ratio_progress = min(
            ratio / float(self.parameters["min_candidate_ratio"]),
            1.0,
        )
        return min(duration_progress, sample_progress, ratio_progress)

    def _release_progress(self, timestamp_ms: int) -> float:
        """返回当前连续释放时间占释放阈值的比例。"""
        if self._release_started_ms is None:
            return 0.0
        return min(
            (timestamp_ms - self._release_started_ms)
            / int(self.parameters["release_ms"]),
            1.0,
        )

    def _remaining_cooldown(self, timestamp_ms: int) -> int:
        """返回非负的剩余冷却毫秒数。"""
        if self._cooldown_until_ms is None:
            return 0
        return max(0, self._cooldown_until_ms - timestamp_ms)

    def _clear_candidate(self) -> None:
        """清空候选标签和窗口，但不修改其他状态。"""
        self._candidate_label = None
        self._candidate_started_ms = None
        self._candidate_last_match_ms = None
        self._candidate_samples.clear()

    def _handle_tracking_reset(self) -> None:
        """跟踪切换时取消未确认候选，但不得绕过冷却和释放保护。"""
        self._clear_candidate()
        if self._state in {"IDLE", "CANDIDATE"}:
            self._state = "IDLE"

    def _enter_idle(self) -> None:
        """结束候选、冷却和释放，保留最近一次事件记录。"""
        self._state = "IDLE"
        self._clear_candidate()
        self._cooldown_until_ms = None
        self._release_started_ms = None

    def _build_result(
        self,
        reason: str,
        event: GestureEvent | None = None,
    ) -> GestureStateResult:
        """根据当前内部字段生成不可变状态快照。"""
        timestamp_ms = self._last_timestamp_ms or 0
        matches, samples, _, _ = self._candidate_metrics()
        return GestureStateResult(
            state=self._state,
            event=event,
            candidate_label=self._candidate_label,
            candidate_progress=self._candidate_progress(),
            candidate_matches=matches,
            candidate_samples=samples,
            cooldown_remaining_ms=self._remaining_cooldown(timestamp_ms),
            release_progress=self._release_progress(timestamp_ms),
            last_event_label=(
                self._last_event.label if self._last_event is not None else None
            ),
            reason=reason,
        )
