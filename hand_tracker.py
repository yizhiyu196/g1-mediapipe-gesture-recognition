"""在最多两只手之间选择并连续跟踪主手。"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from hand_features import HandFeatures


@dataclass(frozen=True)
class TrackingResult:
    """保存当前帧主手、跟踪事件和是否需要清空动作历史。"""

    primary_hand_index: int | None
    primary_features: HandFeatures | None
    track_id: int | None
    event: str
    reset_required: bool
    match_distance: float | None
    missing_frames: int


class PrimaryHandTracker:
    """按掌心位置和手部尺度维持跨帧主手身份。"""

    def __init__(
        self,
        max_match_distance: float = 1.50,
        max_missing_frames: int = 10,
        similar_area_ratio: float = 0.85,
    ) -> None:
        if max_match_distance <= 0:
            raise ValueError("最大匹配距离必须大于 0。")
        if max_missing_frames < 0:
            raise ValueError("最大丢失帧数不能小于 0。")
        if not 0 < similar_area_ratio <= 1:
            raise ValueError("相似面积比例必须位于 0～1。")
        self.parameters = {
            "max_match_distance": max_match_distance,
            "max_missing_frames": max_missing_frames,
            "similar_area_ratio": similar_area_ratio,
        }
        self._track_id = 0
        self._active_track_id: int | None = None
        self._previous_center: tuple[float, float, float] | None = None
        self._previous_scale = 0.0
        self._missing_frames = 0

    def reset(self) -> None:
        """清空当前主手身份和连续丢失状态。"""
        self._active_track_id = None
        self._previous_center = None
        self._previous_scale = 0.0
        self._missing_frames = 0

    def update(self, features: Sequence[HandFeatures]) -> TrackingResult:
        """使用当前帧全部手部特征更新主手身份。"""
        if not features:
            return self._handle_missing()

        if self._previous_center is None or self._active_track_id is None:
            selected = self._select_initial(features)
            self._begin_track(selected)
            return TrackingResult(
                primary_hand_index=selected.hand_index,
                primary_features=selected,
                track_id=self._active_track_id,
                event="acquired",
                reset_required=False,
                match_distance=None,
                missing_frames=0,
            )

        matched, normalized_distance = self._nearest_match(features)
        if normalized_distance <= float(self.parameters["max_match_distance"]):
            self._previous_center = matched.palm_center
            self._previous_scale = matched.scale
            self._missing_frames = 0
            return TrackingResult(
                primary_hand_index=matched.hand_index,
                primary_features=matched,
                track_id=self._active_track_id,
                event="tracked",
                reset_required=False,
                match_distance=normalized_distance,
                missing_frames=0,
            )

        selected = self._select_initial(features)
        self._begin_track(selected)
        return TrackingResult(
            primary_hand_index=selected.hand_index,
            primary_features=selected,
            track_id=self._active_track_id,
            event="switched",
            reset_required=True,
            match_distance=normalized_distance,
            missing_frames=0,
        )

    def _handle_missing(self) -> TrackingResult:
        """处理当前帧无手，并在超过容忍帧数后结束主手轨迹。"""
        if self._active_track_id is None:
            return TrackingResult(
                primary_hand_index=None,
                primary_features=None,
                track_id=None,
                event="none",
                reset_required=False,
                match_distance=None,
                missing_frames=0,
            )

        self._missing_frames += 1
        if self._missing_frames <= int(self.parameters["max_missing_frames"]):
            return TrackingResult(
                primary_hand_index=None,
                primary_features=None,
                track_id=self._active_track_id,
                event="missing",
                reset_required=False,
                match_distance=None,
                missing_frames=self._missing_frames,
            )

        lost_track_id = self._active_track_id
        missing_frames = self._missing_frames
        self.reset()
        return TrackingResult(
            primary_hand_index=None,
            primary_features=None,
            track_id=lost_track_id,
            event="lost",
            reset_required=True,
            match_distance=None,
            missing_frames=missing_frames,
        )

    def _select_initial(
        self,
        features: Sequence[HandFeatures],
    ) -> HandFeatures:
        """优先按面积选择主手，面积相近时选择更靠近画面中心的手。"""
        largest_area = max(feature.bbox_area for feature in features)
        area_threshold = largest_area * float(
            self.parameters["similar_area_ratio"]
        )
        similar = [
            feature for feature in features if feature.bbox_area >= area_threshold
        ]
        return min(
            similar,
            key=lambda feature: math.hypot(
                feature.palm_center[0] - 0.5,
                feature.palm_center[1] - 0.5,
            ),
        )

    def _nearest_match(
        self,
        features: Sequence[HandFeatures],
    ) -> tuple[HandFeatures, float]:
        """返回与上一帧掌心最近的手及按手部尺度归一化的距离。"""
        if self._previous_center is None:
            raise RuntimeError("没有上一帧掌心，无法执行主手匹配。")

        candidates: list[tuple[float, HandFeatures]] = []
        for feature in features:
            distance = math.hypot(
                feature.palm_center[0] - self._previous_center[0],
                feature.palm_center[1] - self._previous_center[1],
            )
            normalization_scale = max(
                self._previous_scale,
                feature.scale,
                1e-9,
            )
            candidates.append((distance / normalization_scale, feature))
        normalized_distance, selected = min(candidates, key=lambda item: item[0])
        return selected, normalized_distance

    def _begin_track(self, feature: HandFeatures) -> None:
        """创建新的主手轨迹并保存当前掌心和尺度。"""
        self._track_id += 1
        self._active_track_id = self._track_id
        self._previous_center = feature.palm_center
        self._previous_scale = feature.scale
        self._missing_frames = 0
