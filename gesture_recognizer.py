"""使用可解释规则判断比心、挥手轨迹与握手候选。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import math

from hand_features import HandFeatures


@dataclass(frozen=True)
class RuleEvidence:
    """保存一条规则的通过状态、实际值和中文要求。"""

    name: str
    passed: bool
    value: bool | int | float | str
    requirement: str


@dataclass(frozen=True)
class GestureResult:
    """保存单帧动作标签、候选分数和全部规则证据。"""

    label: str
    confidence: float
    candidate_score: float
    reason: str
    failed_checks: tuple[str, ...]
    evidence: tuple[RuleEvidence, ...]
    candidate_scores: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class WaveSample:
    """保存挥手轨迹窗口中的一帧掌心位置、尺度和张掌状态。"""

    timestamp_ms: int
    x: float
    y: float
    scale: float
    open_palm: bool


class HeartGestureRecognizer:
    """根据手指收回和拇食指相对位置判断单手比心。"""

    def __init__(
        self,
        min_curled_non_index_fingers: int = 2,
        min_index_pip_angle: float = 50.0,
        max_index_pip_angle: float = 170.0,
        min_index_dip_angle: float = 140.0,
        max_tightly_curled_index_pip_angle: float = 70.0,
        min_index_tip_to_wrist: float = 0.90,
        min_foreshortened_index_dip_angle: float = 105.0,
        min_foreshortened_index_tip_to_wrist: float = 0.65,
        max_foreshortened_index_tip_to_wrist: float = 1.10,
        min_thumb_to_index_tip_distance: float = 0.25,
        max_thumb_to_index_distance: float = 0.42,
        min_thumb_to_palm_distance: float = 0.44,
        max_thumb_to_palm_distance: float = 1.10,
        max_thumb_index_z_gap: float = 0.35,
    ) -> None:
        if not 1 <= min_curled_non_index_fingers <= 3:
            raise ValueError("非食指最小收回数量必须位于 1～3。")
        if min_index_pip_angle >= max_index_pip_angle:
            raise ValueError("食指 PIP 最小角度必须小于最大角度。")
        if (
            min_foreshortened_index_tip_to_wrist
            >= max_foreshortened_index_tip_to_wrist
        ):
            raise ValueError("透视食指腕距最小值必须小于最大值。")
        if min_thumb_to_palm_distance >= max_thumb_to_palm_distance:
            raise ValueError("拇指到掌心最小距离必须小于最大距离。")
        self.parameters = {
            "min_curled_non_index_fingers": min_curled_non_index_fingers,
            "min_index_pip_angle": min_index_pip_angle,
            "max_index_pip_angle": max_index_pip_angle,
            "min_index_dip_angle": min_index_dip_angle,
            "max_tightly_curled_index_pip_angle": (
                max_tightly_curled_index_pip_angle
            ),
            "min_index_tip_to_wrist": min_index_tip_to_wrist,
            "min_foreshortened_index_dip_angle": (
                min_foreshortened_index_dip_angle
            ),
            "min_foreshortened_index_tip_to_wrist": (
                min_foreshortened_index_tip_to_wrist
            ),
            "max_foreshortened_index_tip_to_wrist": (
                max_foreshortened_index_tip_to_wrist
            ),
            "min_thumb_to_index_tip_distance": (
                min_thumb_to_index_tip_distance
            ),
            "max_thumb_to_index_distance": max_thumb_to_index_distance,
            "min_thumb_to_palm_distance": min_thumb_to_palm_distance,
            "max_thumb_to_palm_distance": max_thumb_to_palm_distance,
            "max_thumb_index_z_gap": max_thumb_index_z_gap,
        }

    def recognize(self, primary: HandFeatures | None) -> GestureResult:
        """判断当前主手并返回 heart 或 none 及逐条证据。"""
        if primary is None:
            evidence = (
                RuleEvidence(
                    name="primary_present",
                    passed=False,
                    value=False,
                    requirement="当前帧必须存在主手",
                ),
            )
            return self._build_result(evidence)

        fingers = {finger.name: finger for finger in primary.fingers}
        required_names = {"index", "middle", "ring", "pinky"}
        if set(fingers) != required_names:
            raise ValueError("动作识别要求 index、middle、ring、pinky 四指特征。")

        index = fingers["index"]
        middle = fingers["middle"]
        ring = fingers["ring"]
        pinky = fingers["pinky"]
        curled_non_index = sum(
            finger.curled for finger in (middle, ring, pinky)
        )
        foreshortened_index_posture = (
            index.dip_angle
            >= float(
                self.parameters["min_foreshortened_index_dip_angle"]
            )
            and float(
                self.parameters["min_foreshortened_index_tip_to_wrist"]
            )
            <= index.tip_to_wrist
            <= float(
                self.parameters["max_foreshortened_index_tip_to_wrist"]
            )
        )

        evidence = (
            RuleEvidence(
                name="quality_valid",
                passed=primary.quality.valid,
                value=(
                    "valid"
                    if primary.quality.valid
                    else ",".join(primary.quality.issues)
                ),
                requirement="主手质量必须有效",
            ),
            RuleEvidence(
                name="curled_non_index_count",
                passed=curled_non_index
                >= int(self.parameters["min_curled_non_index_fingers"]),
                value=curled_non_index,
                requirement=(
                    "中指、无名指和小拇指中至少 "
                    f"{self.parameters['min_curled_non_index_fingers']} 根收回"
                ),
            ),
            RuleEvidence(
                name="ring_curled",
                passed=ring.curled,
                value=ring.curled,
                requirement="无名指必须收回",
            ),
            RuleEvidence(
                name="pinky_curled",
                passed=pinky.curled,
                value=pinky.curled,
                requirement="小拇指必须收回",
            ),
            RuleEvidence(
                name="index_pip_range",
                passed=(
                    float(self.parameters["min_index_pip_angle"])
                    <= index.pip_angle
                    <= float(self.parameters["max_index_pip_angle"])
                ),
                value=index.pip_angle,
                requirement=(
                    f"食指 PIP 角度位于 "
                    f"{self.parameters['min_index_pip_angle']:.0f}°～"
                    f"{self.parameters['max_index_pip_angle']:.0f}°"
                ),
            ),
            RuleEvidence(
                name="index_distal_posture",
                passed=(
                    index.dip_angle
                    >= float(self.parameters["min_index_dip_angle"])
                    or index.pip_angle
                    <= float(
                        self.parameters["max_tightly_curled_index_pip_angle"]
                    )
                    or foreshortened_index_posture
                ),
                value=(
                    f"PIP={index.pip_angle:.1f},DIP={index.dip_angle:.1f}"
                ),
                requirement=(
                    "食指末节保持较直、整体紧弯，或符合强透视缩短视角"
                ),
            ),
            RuleEvidence(
                name="index_tip_outside_palm",
                passed=(
                    index.tip_to_wrist
                    >= float(self.parameters["min_index_tip_to_wrist"])
                    or foreshortened_index_posture
                ),
                value=index.tip_to_wrist,
                requirement=(
                    "食指尖腕距达到普通视角下限，或符合强透视缩短视角"
                ),
            ),
            RuleEvidence(
                name="thumb_not_index_tip_pinch",
                passed=primary.thumb_to_index_tip_distance
                >= float(
                    self.parameters["min_thumb_to_index_tip_distance"]
                ),
                value=primary.thumb_to_index_tip_distance,
                requirement=(
                    "拇指尖不能直接贴住食指尖，归一化指尖距离至少 "
                    f"{self.parameters['min_thumb_to_index_tip_distance']:.2f}S"
                ),
            ),
            RuleEvidence(
                name="thumb_near_index",
                passed=primary.thumb_to_index_distance
                <= float(self.parameters["max_thumb_to_index_distance"]),
                value=primary.thumb_to_index_distance,
                requirement=(
                    "拇指尖到食指指节线段距离不超过 "
                    f"{self.parameters['max_thumb_to_index_distance']:.2f}S"
                ),
            ),
            RuleEvidence(
                name="thumb_outside_palm",
                passed=primary.thumb_to_palm_distance
                >= float(self.parameters["min_thumb_to_palm_distance"]),
                value=primary.thumb_to_palm_distance,
                requirement=(
                    "拇指尖不能落入掌心中央，归一化掌心距离至少 "
                    f"{self.parameters['min_thumb_to_palm_distance']:.2f}"
                ),
            ),
            RuleEvidence(
                name="thumb_not_too_far",
                passed=primary.thumb_to_palm_distance
                <= float(self.parameters["max_thumb_to_palm_distance"]),
                value=primary.thumb_to_palm_distance,
                requirement=(
                    "拇指尖不能远离手掌，归一化掌心距离不超过 "
                    f"{self.parameters['max_thumb_to_palm_distance']:.2f}"
                ),
            ),
            RuleEvidence(
                name="thumb_index_depth",
                passed=primary.thumb_index_z_gap
                <= float(self.parameters["max_thumb_index_z_gap"]),
                value=primary.thumb_index_z_gap,
                requirement=(
                    "拇指与食指深度差不超过 "
                    f"{self.parameters['max_thumb_index_z_gap']:.2f}S"
                ),
            ),
        )
        return self._build_result(evidence)

    @staticmethod
    def _build_result(evidence: tuple[RuleEvidence, ...]) -> GestureResult:
        """根据全部证据构建最终标签、分数和失败原因。"""
        failed_checks = tuple(item.name for item in evidence if not item.passed)
        candidate_score = sum(item.passed for item in evidence) / len(evidence)
        if not failed_checks:
            return GestureResult(
                label="heart",
                confidence=candidate_score,
                candidate_score=candidate_score,
                reason="满足单手比心全部组合规则",
                failed_checks=(),
                evidence=evidence,
                candidate_scores=(("heart", candidate_score),),
            )

        failed_requirements = [
            item.requirement for item in evidence if not item.passed
        ]
        return GestureResult(
            label="none",
            confidence=1.0 - candidate_score,
            candidate_score=candidate_score,
            reason="；".join(failed_requirements),
            failed_checks=failed_checks,
            evidence=evidence,
            candidate_scores=(("heart", candidate_score),),
        )


class HandshakeGestureRecognizer:
    """根据四指笔直并拢和拇指外展判断稳定握手手型。"""

    def __init__(
        self,
        min_straight_finger_count: int = 4,
        min_finger_straightness: float = 0.82,
        max_adjacent_fingertip_distance: float = 0.80,
        max_fingertip_span: float = 1.10,
        min_foreshortened_palm_ratio: float = 4.0,
        max_foreshortened_adjacent_distance: float = 1.00,
        max_foreshortened_fingertip_span: float = 1.30,
        max_compact_aspect_adjacent_distance: float = 0.32,
        max_compact_aspect_fingertip_span: float = 0.70,
        max_compact_fingertip_convergence_ratio: float = 1.15,
        max_fingertip_convergence_ratio: float = 1.28,
        min_borderline_thumb_to_palm_distance: float = 1.25,
        min_thumb_to_palm_distance: float = 0.34,
    ) -> None:
        if not 1 <= min_straight_finger_count <= 4:
            raise ValueError("笔直手指最小数量必须位于 1～4。")
        if not 0.0 < min_finger_straightness <= 1.0:
            raise ValueError("手指最小直线度必须位于 0～1。")
        if max_adjacent_fingertip_distance <= 0 or max_fingertip_span <= 0:
            raise ValueError("指尖距离阈值必须大于 0。")
        if min_foreshortened_palm_ratio <= 1.0:
            raise ValueError("透视掌宽掌长比阈值必须大于 1。")
        if max_fingertip_convergence_ratio <= 0:
            raise ValueError("指尖收拢比例阈值必须大于 0。")
        if (
            max_compact_aspect_adjacent_distance <= 0
            or max_compact_aspect_fingertip_span <= 0
        ):
            raise ValueError("宽高比校正指尖距离阈值必须大于 0。")
        if not (
            0 < max_compact_fingertip_convergence_ratio
            < max_fingertip_convergence_ratio
        ):
            raise ValueError("紧密指尖收拢比例必须小于临界收拢比例。")
        if min_thumb_to_palm_distance <= 0:
            raise ValueError("拇指到掌心最小距离必须大于 0。")
        self.parameters = {
            "min_straight_finger_count": min_straight_finger_count,
            "min_finger_straightness": min_finger_straightness,
            "max_adjacent_fingertip_distance": (
                max_adjacent_fingertip_distance
            ),
            "max_fingertip_span": max_fingertip_span,
            "min_foreshortened_palm_ratio": min_foreshortened_palm_ratio,
            "max_foreshortened_adjacent_distance": (
                max_foreshortened_adjacent_distance
            ),
            "max_foreshortened_fingertip_span": (
                max_foreshortened_fingertip_span
            ),
            "max_compact_aspect_adjacent_distance": (
                max_compact_aspect_adjacent_distance
            ),
            "max_compact_aspect_fingertip_span": (
                max_compact_aspect_fingertip_span
            ),
            "max_compact_fingertip_convergence_ratio": (
                max_compact_fingertip_convergence_ratio
            ),
            "max_fingertip_convergence_ratio": (
                max_fingertip_convergence_ratio
            ),
            "min_borderline_thumb_to_palm_distance": (
                min_borderline_thumb_to_palm_distance
            ),
            "min_thumb_to_palm_distance": min_thumb_to_palm_distance,
        }

    def recognize(self, primary: HandFeatures | None) -> GestureResult:
        """判断当前主手并返回 handshake 或 none 及逐条证据。"""
        if primary is None:
            evidence = (
                RuleEvidence(
                    name="primary_present",
                    passed=False,
                    value=False,
                    requirement="当前帧必须存在主手",
                ),
            )
            return self._build_result(evidence)

        if len(primary.fingers) != 4:
            raise ValueError("握手识别要求 index、middle、ring、pinky 四指特征。")

        straight_finger_count = sum(
            finger.image_straightness
            >= float(self.parameters["min_finger_straightness"])
            for finger in primary.fingers
        )
        maximum_adjacent_distance = max(
            primary.adjacent_fingertip_distances
        )
        maximum_world_adjacent_distance = max(
            primary.world_adjacent_fingertip_distances
        )
        maximum_aspect_corrected_adjacent_distance = max(
            primary.aspect_corrected_adjacent_fingertip_distances
        )
        palm_projection_ratio = primary.palm_width / max(
            primary.palm_length,
            1e-9,
        )
        normalized_palm_width = primary.palm_width / max(
            primary.scale,
            1e-9,
        )
        fingertip_convergence_ratio = primary.fingertip_span / max(
            normalized_palm_width,
            1e-9,
        )
        normally_close = (
            maximum_adjacent_distance
            <= float(self.parameters["max_adjacent_fingertip_distance"])
            and primary.fingertip_span
            <= float(self.parameters["max_fingertip_span"])
        )
        foreshortened_close = (
            palm_projection_ratio
            >= float(self.parameters["min_foreshortened_palm_ratio"])
            and maximum_adjacent_distance
            <= float(
                self.parameters["max_foreshortened_adjacent_distance"]
            )
            and primary.fingertip_span
            <= float(
                self.parameters["max_foreshortened_fingertip_span"]
            )
        )
        compact_aspect_close = (
            maximum_aspect_corrected_adjacent_distance
            <= float(
                self.parameters[
                    "max_compact_aspect_adjacent_distance"
                ]
            )
            and primary.aspect_corrected_fingertip_span
            <= float(
                self.parameters["max_compact_aspect_fingertip_span"]
            )
        )
        compact_convergence = fingertip_convergence_ratio <= float(
            self.parameters["max_compact_fingertip_convergence_ratio"]
        )
        supported_borderline_convergence = (
            fingertip_convergence_ratio
            <= float(self.parameters["max_fingertip_convergence_ratio"])
            and (
                primary.thumb_to_palm_distance
                >= float(
                    self.parameters[
                        "min_borderline_thumb_to_palm_distance"
                    ]
                )
                or palm_projection_ratio
                >= float(self.parameters["min_foreshortened_palm_ratio"])
            )
        )

        evidence = (
            RuleEvidence(
                name="quality_valid",
                passed=primary.quality.valid,
                value=(
                    "valid"
                    if primary.quality.valid
                    else ",".join(primary.quality.issues)
                ),
                requirement="主手质量必须有效",
            ),
            RuleEvidence(
                name="straight_finger_count",
                passed=straight_finger_count
                >= int(self.parameters["min_straight_finger_count"]),
                value=straight_finger_count,
                requirement=(
                    "四根非拇指手指的二维关键点链必须保持笔直，直线度至少 "
                    f"{self.parameters['min_finger_straightness']:.2f}"
                ),
            ),
            RuleEvidence(
                name="fingertips_together",
                passed=(normally_close or foreshortened_close)
                and (
                    compact_aspect_close
                    or compact_convergence
                    or supported_borderline_convergence
                ),
                value=(
                    f"adjacent={maximum_adjacent_distance:.2f},"
                    f"span={primary.fingertip_span:.2f},"
                    "aspect_adjacent="
                    f"{maximum_aspect_corrected_adjacent_distance:.2f},"
                    "aspect_span="
                    f"{primary.aspect_corrected_fingertip_span:.2f},"
                    "aspect_palm_ratio="
                    f"{primary.aspect_corrected_palm_ratio:.2f},"
                    f"world_adjacent={maximum_world_adjacent_distance:.2f},"
                    f"world_span={primary.world_fingertip_span:.2f},"
                    f"palm_ratio={palm_projection_ratio:.2f},"
                    f"convergence={fingertip_convergence_ratio:.2f}"
                ),
                requirement=(
                    "相邻指尖和食指到小拇指的总跨度必须较小；"
                    "宽高比校正后的极紧密间距分别不超过 "
                    f"{self.parameters['max_compact_aspect_adjacent_distance']:.2f}"
                    " 和 "
                    f"{self.parameters['max_compact_aspect_fingertip_span']:.2f}；"
                    "紧密收拢比例不超过 "
                    f"{self.parameters['max_compact_fingertip_convergence_ratio']:.2f}；"
                    "临界收拢比例不超过 "
                    f"{self.parameters['max_fingertip_convergence_ratio']:.2f}；"
                    "临界区还必须有明显拇指外展或强透视侧掌"
                ),
            ),
            RuleEvidence(
                name="thumb_outside_palm",
                passed=primary.thumb_to_palm_distance
                >= float(self.parameters["min_thumb_to_palm_distance"]),
                value=primary.thumb_to_palm_distance,
                requirement=(
                    "拇指尖必须位于掌心外侧，归一化掌心距离至少 "
                    f"{self.parameters['min_thumb_to_palm_distance']:.2f}"
                ),
            ),
        )
        return self._build_result(evidence)

    @staticmethod
    def _build_result(evidence: tuple[RuleEvidence, ...]) -> GestureResult:
        """根据握手证据构建标签、候选分数和失败原因。"""
        failed_checks = tuple(item.name for item in evidence if not item.passed)
        candidate_score = sum(item.passed for item in evidence) / len(evidence)
        if not failed_checks:
            return GestureResult(
                label="handshake",
                confidence=candidate_score,
                candidate_score=candidate_score,
                reason="满足稳定握手手型全部组合规则",
                failed_checks=(),
                evidence=evidence,
                candidate_scores=(("handshake", candidate_score),),
            )

        return GestureResult(
            label="none",
            confidence=1.0 - candidate_score,
            candidate_score=candidate_score,
            reason="；".join(
                item.requirement for item in evidence if not item.passed
            ),
            failed_checks=failed_checks,
            evidence=evidence,
            candidate_scores=(("handshake", candidate_score),),
        )


class WaveGestureRecognizer:
    """根据张掌占比、归一化跨度和往返方向变化判断挥手轨迹。"""

    def __init__(
        self,
        window_ms: int = 2000,
        max_sample_gap_ms: int = 200,
        min_duration_ms: int = 500,
        min_samples: int = 12,
        min_straight_finger_count: int = 4,
        min_finger_straightness: float = 0.82,
        min_fingertip_convergence_ratio: float = 1.30,
        min_open_palm_ratio: float = 0.70,
        min_motion_suppression_span: float = 0.80,
        min_trajectory_span: float = 0.90,
        min_direction_changes: int = 2,
        min_direction_excursion: float = 0.35,
    ) -> None:
        if window_ms < min_duration_ms or min_duration_ms <= 0:
            raise ValueError("挥手窗口时长必须不小于最短动作时长。")
        if max_sample_gap_ms <= 0:
            raise ValueError("挥手轨迹最大采样间隔必须大于 0。")
        if min_samples < 3:
            raise ValueError("挥手轨迹最少样本数不能小于 3。")
        if not 1 <= min_straight_finger_count <= 4:
            raise ValueError("挥手笔直手指最小数量必须位于 1～4。")
        if not 0.0 < min_finger_straightness <= 1.0:
            raise ValueError("挥手手指最小直线度必须位于 0～1。")
        if not 0.0 <= min_open_palm_ratio <= 1.0:
            raise ValueError("张掌帧占比必须位于 0～1。")
        if (
            min_motion_suppression_span <= 0
            or min_trajectory_span <= 0
            or min_direction_excursion <= 0
        ):
            raise ValueError("挥手跨度和方向变化最小行程必须大于 0。")
        if min_direction_changes < 1:
            raise ValueError("挥手最小方向变化次数不能小于 1。")
        self.parameters = {
            "window_ms": window_ms,
            "max_sample_gap_ms": max_sample_gap_ms,
            "min_duration_ms": min_duration_ms,
            "min_samples": min_samples,
            "min_straight_finger_count": min_straight_finger_count,
            "min_finger_straightness": min_finger_straightness,
            "min_fingertip_convergence_ratio": (
                min_fingertip_convergence_ratio
            ),
            "min_open_palm_ratio": min_open_palm_ratio,
            "min_motion_suppression_span": min_motion_suppression_span,
            "min_trajectory_span": min_trajectory_span,
            "min_direction_changes": min_direction_changes,
            "min_direction_excursion": min_direction_excursion,
        }
        self._history: deque[WaveSample] = deque()
        self._motion_in_progress = False

    @property
    def history_size(self) -> int:
        """返回当前轨迹窗口中的样本数量。"""
        return len(self._history)

    @property
    def motion_in_progress(self) -> bool:
        """返回最近轨迹是否已构成应抑制静态握手的张掌运动。"""
        return self._motion_in_progress

    def reset(self) -> None:
        """清空主手对应的全部挥手轨迹历史。"""
        self._history.clear()
        self._motion_in_progress = False

    def recognize(
        self,
        primary: HandFeatures | None,
        timestamp_ms: int | None,
        reset_required: bool = False,
    ) -> GestureResult:
        """更新轨迹窗口并返回 wave 或 none 及完整证据。"""
        if reset_required:
            self.reset()
        if primary is None:
            return self._build_result(
                (
                    RuleEvidence(
                        name="primary_present",
                        passed=False,
                        value=False,
                        requirement="当前帧必须存在主手",
                    ),
                )
            )
        if not primary.quality.valid:
            self.reset()
            return self._build_result(
                (
                    RuleEvidence(
                        name="quality_valid",
                        passed=False,
                        value=",".join(primary.quality.issues),
                        requirement="主手质量必须有效",
                    ),
                )
            )
        if timestamp_ms is None:
            return self._build_result(
                (
                    RuleEvidence(
                        name="timestamp_available",
                        passed=False,
                        value=False,
                        requirement="挥手判断必须提供视频时间戳",
                    ),
                )
            )
        if timestamp_ms < 0:
            raise ValueError("挥手轨迹时间戳不能小于 0。")
        if self._history and timestamp_ms <= self._history[-1].timestamp_ms:
            raise ValueError("挥手轨迹时间戳必须严格递增。")
        if (
            self._history
            and timestamp_ms - self._history[-1].timestamp_ms
            > int(self.parameters["max_sample_gap_ms"])
        ):
            self.reset()

        normalized_palm_width = primary.palm_width / max(
            primary.scale,
            1e-9,
        )
        convergence_ratio = primary.fingertip_span / max(
            normalized_palm_width,
            1e-9,
        )
        straight_finger_count = sum(
            finger.image_straightness
            >= float(self.parameters["min_finger_straightness"])
            for finger in primary.fingers
        )
        current_open_palm = (
            straight_finger_count
            >= int(self.parameters["min_straight_finger_count"])
            and convergence_ratio
            >= float(
                self.parameters["min_fingertip_convergence_ratio"]
            )
        )
        self._history.append(
            WaveSample(
                timestamp_ms=timestamp_ms,
                x=primary.palm_center[0],
                y=primary.palm_center[1],
                scale=max(primary.scale, 1e-9),
                open_palm=current_open_palm,
            )
        )
        while (
            self._history
            and timestamp_ms - self._history[0].timestamp_ms
            > int(self.parameters["window_ms"])
        ):
            self._history.popleft()

        sample_count = len(self._history)
        duration_ms = (
            self._history[-1].timestamp_ms - self._history[0].timestamp_ms
            if sample_count >= 2
            else 0
        )
        open_palm_ratio = sum(
            sample.open_palm for sample in self._history
        ) / sample_count
        trajectory_span, direction_changes = self._trajectory_metrics()
        self._motion_in_progress = (
            sample_count >= int(self.parameters["min_samples"])
            and open_palm_ratio
            >= float(self.parameters["min_open_palm_ratio"])
            and trajectory_span
            >= float(self.parameters["min_motion_suppression_span"])
        )

        evidence = (
            RuleEvidence(
                name="quality_valid",
                passed=True,
                value="valid",
                requirement="主手质量必须有效",
            ),
            RuleEvidence(
                name="current_open_palm",
                passed=current_open_palm,
                value=(
                    f"straight={straight_finger_count},"
                    f"convergence={convergence_ratio:.2f}"
                ),
                requirement=(
                    "当前帧必须保持四指笔直且指尖相对掌宽明显张开"
                ),
            ),
            RuleEvidence(
                name="sample_count",
                passed=sample_count >= int(self.parameters["min_samples"]),
                value=sample_count,
                requirement=(
                    "轨迹窗口样本数至少为 "
                    f"{self.parameters['min_samples']}"
                ),
            ),
            RuleEvidence(
                name="duration",
                passed=duration_ms
                >= int(self.parameters["min_duration_ms"]),
                value=duration_ms,
                requirement=(
                    "轨迹持续时间至少为 "
                    f"{self.parameters['min_duration_ms']} ms"
                ),
            ),
            RuleEvidence(
                name="open_palm_ratio",
                passed=open_palm_ratio
                >= float(self.parameters["min_open_palm_ratio"]),
                value=open_palm_ratio,
                requirement=(
                    "张掌帧占比至少为 "
                    f"{self.parameters['min_open_palm_ratio']:.2f}"
                ),
            ),
            RuleEvidence(
                name="trajectory_span",
                passed=trajectory_span
                >= float(self.parameters["min_trajectory_span"]),
                value=trajectory_span,
                requirement=(
                    "主运动方向的归一化轨迹跨度至少为 "
                    f"{self.parameters['min_trajectory_span']:.2f}S"
                ),
            ),
            RuleEvidence(
                name="direction_changes",
                passed=direction_changes
                >= int(self.parameters["min_direction_changes"]),
                value=direction_changes,
                requirement=(
                    "达到最小行程后的有效方向变化至少为 "
                    f"{self.parameters['min_direction_changes']} 次"
                ),
            ),
        )
        return self._build_result(evidence)

    def _trajectory_metrics(self) -> tuple[float, int]:
        """沿掌心轨迹主方向计算归一化跨度和抗抖方向变化次数。"""
        if len(self._history) < 2:
            return 0.0, 0
        samples = tuple(self._history)
        mean_x = sum(sample.x for sample in samples) / len(samples)
        mean_y = sum(sample.y for sample in samples) / len(samples)
        covariance_xx = sum(
            (sample.x - mean_x) ** 2 for sample in samples
        ) / len(samples)
        covariance_yy = sum(
            (sample.y - mean_y) ** 2 for sample in samples
        ) / len(samples)
        covariance_xy = sum(
            (sample.x - mean_x) * (sample.y - mean_y)
            for sample in samples
        ) / len(samples)
        angle = 0.5 * math.atan2(
            2.0 * covariance_xy,
            covariance_xx - covariance_yy,
        )
        axis_x = math.cos(angle)
        axis_y = math.sin(angle)
        projections = [
            (sample.x - mean_x) * axis_x
            + (sample.y - mean_y) * axis_y
            for sample in samples
        ]
        sorted_scales = sorted(sample.scale for sample in samples)
        median_scale = sorted_scales[len(sorted_scales) // 2]
        trajectory_span = (
            max(projections) - min(projections)
        ) / median_scale

        minimum_excursion = float(
            self.parameters["min_direction_excursion"]
        )
        direction = 0
        pivot = projections[0]
        direction_changes = 0
        for projection in projections[1:]:
            if direction == 0:
                delta = (projection - pivot) / median_scale
                if abs(delta) >= minimum_excursion:
                    direction = 1 if delta > 0 else -1
                    pivot = projection
            elif direction > 0:
                if projection > pivot:
                    pivot = projection
                elif (pivot - projection) / median_scale >= minimum_excursion:
                    direction_changes += 1
                    direction = -1
                    pivot = projection
            else:
                if projection < pivot:
                    pivot = projection
                elif (projection - pivot) / median_scale >= minimum_excursion:
                    direction_changes += 1
                    direction = 1
                    pivot = projection
        return trajectory_span, direction_changes

    @staticmethod
    def _build_result(evidence: tuple[RuleEvidence, ...]) -> GestureResult:
        """根据挥手轨迹证据构建标签、候选分数和失败原因。"""
        failed_checks = tuple(item.name for item in evidence if not item.passed)
        candidate_score = sum(item.passed for item in evidence) / len(evidence)
        if not failed_checks:
            return GestureResult(
                label="wave",
                confidence=candidate_score,
                candidate_score=candidate_score,
                reason="满足张掌往返挥动全部组合规则",
                failed_checks=(),
                evidence=evidence,
                candidate_scores=(("wave", candidate_score),),
            )
        return GestureResult(
            label="none",
            confidence=1.0 - candidate_score,
            candidate_score=candidate_score,
            reason="；".join(
                item.requirement for item in evidence if not item.passed
            ),
            failed_checks=failed_checks,
            evidence=evidence,
            candidate_scores=(("wave", candidate_score),),
        )


class RuleBasedGestureRecognizer:
    """按 heart、wave、handshake 顺序输出统一动作结果。"""

    def __init__(
        self,
        heart_config: dict[str, int | float] | None = None,
        wave_config: dict[str, int | float] | None = None,
        handshake_config: dict[str, int | float] | None = None,
    ) -> None:
        self.heart_recognizer = HeartGestureRecognizer(**(heart_config or {}))
        self.wave_recognizer = WaveGestureRecognizer(**(wave_config or {}))
        self.handshake_recognizer = HandshakeGestureRecognizer(
            **(handshake_config or {})
        )
        self.last_heart_result: GestureResult | None = None
        self.last_wave_result: GestureResult | None = None
        self.last_handshake_result: GestureResult | None = None
        self.parameters = {
            "heart": dict(self.heart_recognizer.parameters),
            "wave": dict(self.wave_recognizer.parameters),
            "handshake": dict(self.handshake_recognizer.parameters),
            "priority": ("heart", "wave", "handshake", "none"),
        }

    def reset(self) -> None:
        """清空统一识别器中的全部连续轨迹历史。"""
        self.wave_recognizer.reset()
        self.last_heart_result = None
        self.last_wave_result = None
        self.last_handshake_result = None

    def recognize(
        self,
        primary: HandFeatures | None,
        timestamp_ms: int | None = None,
        reset_required: bool = False,
    ) -> GestureResult:
        """按优先级判断比心、挥手和握手。"""
        if reset_required:
            self.reset()
        heart = self.heart_recognizer.recognize(primary)
        self.last_heart_result = heart
        if heart.label == "heart":
            self.wave_recognizer.reset()
            self.last_wave_result = None
            self.last_handshake_result = None
            return heart

        wave = self.wave_recognizer.recognize(
            primary,
            timestamp_ms,
            reset_required=False,
        )
        self.last_wave_result = wave
        heart_evidence = RuleEvidence(
            name="heart_excluded",
            passed=True,
            value=heart.candidate_score,
            requirement="优先级更高的 heart 必须不成立",
        )
        if wave.label == "wave":
            self.last_handshake_result = None
            scores = (
                ("heart", heart.candidate_score),
                ("wave", wave.candidate_score),
            )
            return replace(
                wave,
                evidence=(heart_evidence, *wave.evidence),
                candidate_scores=scores,
            )

        if self.wave_recognizer.motion_in_progress:
            self.last_handshake_result = None
            scores = (
                ("heart", heart.candidate_score),
                ("wave", wave.candidate_score),
            )
            return replace(
                wave,
                reason=(
                    "检测到张掌运动轨迹，等待满足完整挥手往返条件；"
                    "当前抑制静态握手判断"
                ),
                evidence=(heart_evidence, *wave.evidence),
                candidate_scores=scores,
            )

        handshake = self.handshake_recognizer.recognize(primary)
        self.last_handshake_result = handshake
        scores = (
            ("heart", heart.candidate_score),
            ("wave", wave.candidate_score),
            ("handshake", handshake.candidate_score),
        )
        wave_evidence = RuleEvidence(
            name="wave_excluded",
            passed=True,
            value=wave.candidate_score,
            requirement="优先级更高的 wave 必须不成立",
        )
        if handshake.label == "handshake":
            return replace(
                handshake,
                evidence=(
                    heart_evidence,
                    wave_evidence,
                    *handshake.evidence,
                ),
                candidate_scores=scores,
            )

        closest_score = max(score for _, score in scores)
        return replace(
            handshake,
            confidence=1.0 - closest_score,
            candidate_score=closest_score,
            reason=(
                "heart 未满足；wave 未满足；"
                f"handshake 未满足：{handshake.reason}"
            ),
            evidence=(
                heart_evidence,
                wave_evidence,
                *handshake.evidence,
            ),
            candidate_scores=scores,
        )
