"""인코딩 창 요약 탭의 배치 요약, 상태 분포 칩, 성적표 문구를 만드는 순수 모듈

- 시작 전 브리핑, 진행 중 대조, 완료 후 성적표가 같은 계산을 공유하도록 값 생성을 한곳에 둠
- 화면은 이 모듈이 만든 문자열을 그대로 표시하고, 색과 배치만 맡음
- 완료 성적 카드와 주의 상자도 여기서 값만 만들고, 줄 배치는 화면이 맡음
"""

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from src.core.encode.encode_batch_book import (
    STATUS_BY_STATE,
    STATUS_DISCARDED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REPLACE_PENDING,
    STATUS_RUNNING,
    STATUS_SKIPPED,
)
from src.core.encode.encode_discard_detail import (
    DiscardReasons,
    DiscardRowLike,
    detail_summary,
    discard_detail,
)
from src.core.encode.encode_gate import (
    TRANSFORM_SIZE_SURGE_RATIO,
    GatePurpose,
    purpose_for_evaluation,
)
from src.core.encode.encode_progress_values import saved_summary_text, size_text
from src.core.encode.encode_state import EncodeState
from src.core.models import VideoEvaluation
from src.core.quality_target import format_cq_value
from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY

BRIEF_TITLE: str = "배치 요약"
BRIEF_NET_CAPTION: str = "예상 순 절약"
LIVE_SAVING_CAPTION: str = "완료분 절약"
FINAL_SAVING_CAPTION: str = "최종 성적"
NO_CHANGE_TEXT: str = "변화 없음"
SAVED_SUFFIX: str = "절약"
GREW_SUFFIX: str = "증가"
# - 절약과 증가를 가르는 MB 단위 여유. 문장과 색 판정이 같은 값을 씀
NET_SAVED_EPSILON_MB: float = 0.05
STATUS_CHIP_ORDER: tuple[str, ...] = (
    STATUS_DONE,
    STATUS_RUNNING,
    STATUS_PENDING,
    STATUS_REPLACE_PENDING,
    STATUS_DISCARDED,
    STATUS_FAILED,
    STATUS_SKIPPED,
)
ATTENTION_STATUS_ORDER: tuple[str, ...] = (STATUS_DISCARDED, STATUS_FAILED, STATUS_REPLACE_PENDING)
ATTENTION_TEMPLATE: str = "주의가 필요한 영상 {count}개: {items}"
ATTENTION_DETAIL_TEMPLATE: str = "{status} {count}"
ATTENTION_BOX_TITLE_TEMPLATE: str = "주의가 필요한 영상 {count}개"
ATTENTION_MORE_TEMPLATE: str = "외 {count}개"
# - 완료 상자에 한 번에 보이는 줄 수. 넘는 항목은 외 N개 줄로 결과 탭에 맡김
ATTENTION_ROW_LIMIT: int = 3
BRIEF_SUMMARY_SEPARATOR: str = ", "
DONE_BADGE_TEMPLATE: str = "{done}/{total}개 완료"
SAVING_COUNT_NAME: str = "용량 절약"
TRANSFORM_COUNT_NAME: str = "변환 우선"
DESIGNATION_CHIP_TEMPLATE: str = "{name} {count}개"
TRANSFORM_SURGE_TEMPLATE: str = "최대 +{percent}%"
# - 변환 우선 내역의 항목 이름. 항목이 0개면 그 줄을 빼므로 게이트 목적을 이 순서로만 나열
TRANSFORM_ITEM_ENCODE: str = "인코딩 지정"
TRANSFORM_ITEM_ACTIVE_FRAME: str = "사용자 지정 활성 화면 자르기"
TRANSFORM_ITEM_KEYFRAME: str = "키프레임 교정"
TRANSFORM_ITEM_COMPAT: str = "코덱 호환"
TRANSFORM_BREAKDOWN_TITLE: str = "변환 우선 {count}개 내역 (목적 기준)"
TRANSFORM_BREAKDOWN_ITEM_TEMPLATE: str = "{item} {count}개"
DESIGNATION_CAUTION_TEMPLATE: str = "⚠ 이미 인코딩한 영상 {count}개 포함 (직접 지정으로 대상에 들어감)"
FINAL_SPEED_TEMPLATE: str = "총 소요 {elapsed}, 평균 {average}"
_TRANSFORM_SURGE_PERCENT: int = round((TRANSFORM_SIZE_SURGE_RATIO - 1) * 100)


@dataclass(frozen=True, slots=True)
class BriefValues:
    """시작 전 브리핑 카드의 값 묶음

    - net_saved는 순 절약 문장, net_saved_grew는 그 문장이 증가를 뜻하는지(주의색 판정)
    """

    target: str
    size_change: str
    net_saved: str
    encoder: str
    result_policy: str
    net_saved_grew: bool


@dataclass(frozen=True, slots=True)
class AttentionItem:
    """주의 상자 한 줄: 상태 배지, 영상 이름, 한 줄 사유, 원본 경로"""

    status: str
    name: str
    reason: str
    source_path: str


@dataclass(frozen=True, slots=True)
class AttentionBox:
    """주의 상자 값 묶음. title은 제목, items는 보이는 줄, more_text는 남는 줄 안내, total은 전체 개수"""

    title: str
    items: tuple[AttentionItem, ...] = ()
    more_text: str = ""
    total: int = 0


def delta_text(delta_mb: float) -> str:
    """절약은 양수, 증가는 음수로 받은 값을 문장으로 바꿈

    - 문장과 색 판정이 같은 여유값(NET_SAVED_EPSILON_MB)을 쓰도록 이 함수 하나만 둠
    """
    if abs(delta_mb) <= NET_SAVED_EPSILON_MB:
        return NO_CHANGE_TEXT
    if delta_mb > 0:
        return f"{size_text(delta_mb)} {SAVED_SUFFIX}"
    return f"{size_text(abs(delta_mb))} {GREW_SUFFIX}"


def net_saved_text(source_mb: float, output_mb: float) -> str:
    """원본 총합과 결과 총합의 차이를 절약 또는 증가 문장으로 바꿈"""
    return delta_text(source_mb - output_mb)


def net_saved_grew(delta_mb: float) -> bool:
    """절약 합계(MB, 양수가 절약)가 여유값을 넘는 증가인지. 타일을 주의색으로 칠할 때 씀"""
    return delta_mb < -NET_SAVED_EPSILON_MB


def target_line(target: str, size_change: str) -> str:
    """대상 수와 예상 용량 변화를 한 줄로 씀"""
    return f"대상 {target}, {size_change}"


def brief_summary_text(target: str, encoder: str, chips: str) -> str:
    """접힌 배치 요약 한 줄: 인코더와 화질 기준값, 대상과 용량 변화, 목적 칩 문구를 쉼표로 이어 씀

    - 완료 뒤 시작 때 카드를 접어도 무엇으로 몇 개를 인코딩했는지 한 줄로 남김. 빈 값은 뺌
    """
    parts = [part for part in (encoder, target, chips) if part]
    return BRIEF_SUMMARY_SEPARATOR.join(parts)


def brief_values(
    evaluations: Sequence[VideoEvaluation],
    *,
    baseline_quality: float,
    encoder_label: str,
    result_policy_label: str,
) -> BriefValues:
    """대상 목록과 설정으로 시작 전 브리핑 값을 만듦"""
    current_mb = sum(ev.video.vid_size_MB for ev in evaluations)
    expected_mb = sum(max(ev.expected_after_mb, 0.0) for ev in evaluations)
    net_mb = sum(ev.expected_delta_mb for ev in evaluations)
    return BriefValues(
        target=f"{len(evaluations)}개",
        size_change=f"{size_text(current_mb)} -> {size_text(expected_mb)}",
        net_saved=delta_text(net_mb),
        encoder=f"{encoder_label}, 화질 기준값 {format_cq_value(baseline_quality)}",
        result_policy=result_policy_label,
        net_saved_grew=net_saved_grew(net_mb),
    )


def status_counts(items: Iterable[tuple[str, EncodeState, str]]) -> dict[str, int]:
    """배치 항목의 상태 표기별 개수"""
    counts = dict.fromkeys(STATUS_CHIP_ORDER, 0)
    for _path, state, _reason in items:
        status = STATUS_BY_STATE[state]
        counts[status] = counts.get(status, 0) + 1
    return counts


def status_chips(counts: Mapping[str, int]) -> tuple[tuple[str, int], ...]:
    """0개가 아닌 상태를 고정 순서로 돌려줌"""
    return tuple((status, counts[status]) for status in STATUS_CHIP_ORDER if counts.get(status, 0) > 0)


def attention_text(counts: Mapping[str, int]) -> str:
    """주의가 필요한 상태(결과 폐기, 실패, 교체 대기)가 있으면 한 줄 안내. 없으면 빈 문자열"""
    parts = [
        ATTENTION_DETAIL_TEMPLATE.format(status=status, count=counts.get(status, 0))
        for status in ATTENTION_STATUS_ORDER
        if counts.get(status, 0) > 0
    ]
    if not parts:
        return ""
    total = sum(counts.get(status, 0) for status in ATTENTION_STATUS_ORDER)
    return ATTENTION_TEMPLATE.format(count=total, items=", ".join(parts))


def attention_box(
    items: Iterable[tuple[str, EncodeState, str]],
    discards: Mapping[str, DiscardRowLike] | None = None,
    reasons: DiscardReasons | None = None,
) -> AttentionBox:
    """주의가 필요한 항목을 상자 값으로 만듦. 상태 순서대로 모으고 앞의 몇 줄만 남김

    - 폐기 줄은 폐기 상세에서 한 줄 사유를 만들고, 실패와 교체 대기는 항목 사유의 첫 줄을 씀
    - 남는 항목은 외 N개 문구로 묶어 결과 탭에 맡김
    """
    rows: list[AttentionItem] = []
    order = {status: index for index, status in enumerate(ATTENTION_STATUS_ORDER)}
    for path, state, reason in items:
        status = STATUS_BY_STATE[state]
        if status not in order:
            continue
        rows.append(
            AttentionItem(
                status=status,
                name=os.path.basename(path),
                reason=_attention_reason(path, status, reason, discards, reasons),
                source_path=path,
            )
        )
    rows.sort(key=lambda row: order[row.status])
    shown = tuple(rows[:ATTENTION_ROW_LIMIT])
    hidden = len(rows) - len(shown)
    return AttentionBox(
        title=ATTENTION_BOX_TITLE_TEMPLATE.format(count=len(rows)),
        items=shown,
        more_text="" if hidden <= 0 else ATTENTION_MORE_TEMPLATE.format(count=hidden),
        total=len(rows),
    )


def _attention_reason(
    path: str,
    status: str,
    reason: str,
    discards: Mapping[str, DiscardRowLike] | None,
    reasons: DiscardReasons | None,
) -> str:
    """주의 항목 한 줄 사유. 폐기는 상세에서, 나머지는 항목 사유의 첫 줄에서 가져옴"""
    if status == STATUS_DISCARDED and discards is not None and path in discards:
        return detail_summary(discard_detail(discards[path], reason, reasons))
    return reason.splitlines()[0] if reason else ""


def done_badge(done: int, total: int) -> str:
    """진행 배지 문구"""
    return DONE_BADGE_TEMPLATE.format(done=done, total=total)


def done_count(items: Iterable[tuple[str, EncodeState, str]]) -> int:
    """완료 상태 항목 수"""
    return sum(1 for _path, state, _reason in items if state is EncodeState.DONE)


def target_count(items: Iterable[tuple[str, EncodeState, str]]) -> int:
    """배치 대상 항목 수"""
    return sum(1 for _item in items)


def saving_text(actual_mb: float | None, expected_mb: float | None, *, finished: bool, size_change: str = "") -> str:
    """완료분 또는 최종 절약 대조 문구. 완료 후에는 최종 용량 변화를 앞에 붙임"""
    prefix = FINAL_SAVING_CAPTION if finished else LIVE_SAVING_CAPTION
    body = saved_summary_text(actual_mb, expected_mb)
    if finished and size_change:
        return f"{prefix}: {size_change}, {body}"
    return f"{prefix}: {body}"


def final_speed_text(elapsed: str, average: str) -> str:
    """완료 후 총 소요와 평균 속도 문구"""
    return FINAL_SPEED_TEMPLATE.format(elapsed=elapsed, average=average)


@dataclass(frozen=True, slots=True)
class DesignationCounts:
    """용량 절약과 변환 우선으로 나눈 대상 수 묶음(docs/policy/evaluation.md 절약 선별)

    - transform은 절약 선별을 거치지 않은 직접 지정(인코딩 지정, 사용자 지정 활성 화면) 대상
    - already_designated는 그 가운데 인코딩 표식이 있어 원래 보존 판정이었던 영상 수
    - breakdown은 변환 우선 대상을 게이트 목적별 이름과 개수로 나눈 것. 0개 항목은 넣지 않음
    """

    total: int
    saving: int
    transform: int
    already_designated: int
    breakdown: tuple[tuple[str, int], ...] = ()


def is_transform_target(evaluation: VideoEvaluation) -> bool:
    """절약 선별을 거치지 않은 직접 지정 대상인지 판별(docs/policy/evaluation.md 절약 선별)

    - `jobs_from_evaluations`와 같은 기준으로 게이트 목적을 구해 변환 우선만 셈(인코딩 지정, 사용자 지정 활성 화면,
      키프레임 초과, 호환 인코딩)
    - 인코딩 제외로 지정한 영상은 직접 지정 대상이 아니므로, 대상 목록에 섞여도 변환 우선으로 세지 않음
    """
    if evaluation.manual_target == ENCODE_EXCLUDE_KEY:
        return False
    return (
        purpose_for_evaluation(
            evaluation.smart_action,
            evaluation.is_keyframe_exceeded,
            manual_active_frame_applied=evaluation.manual_active_frame_applied,
        )
        is not GatePurpose.SAVING
    )


def transform_item_name(evaluation: VideoEvaluation, purpose: GatePurpose) -> str:
    """변환 우선 대상 하나를 내역 이름으로 바꿈

    - 키프레임 초과는 판정 종류와 무관하게 keyframe 우선이므로 `키프레임 교정`으로 셈
    - 변환 우선 목적의 인코딩 지정은 `인코딩 지정`, 사용자 지정 활성 화면은 `활성 화면 자르기`
    """
    if purpose is GatePurpose.KEYFRAME_FIX:
        return TRANSFORM_ITEM_KEYFRAME
    if purpose is GatePurpose.COMPAT:
        return TRANSFORM_ITEM_COMPAT
    if evaluation.manual_target == ENCODE_DESIGNATION_KEY:
        return TRANSFORM_ITEM_ENCODE
    return TRANSFORM_ITEM_ACTIVE_FRAME


def transform_breakdown(evaluations: Sequence[VideoEvaluation]) -> tuple[tuple[str, int], ...]:
    """변환 우선 대상을 게이트 목적별 이름과 개수로 나눔. 0개 항목은 빼고 고정 순서로 돌려줌

    - `직접 지정 / 변환 우선` 줄의 툴팁 내역이며, 인코딩 제외처럼 변환 우선이 아닌 행은 세지 않음
    """
    order = (
        TRANSFORM_ITEM_ENCODE,
        TRANSFORM_ITEM_ACTIVE_FRAME,
        TRANSFORM_ITEM_KEYFRAME,
        TRANSFORM_ITEM_COMPAT,
    )
    counts = dict.fromkeys(order, 0)
    for ev in evaluations:
        if not is_transform_target(ev):
            continue
        purpose = purpose_for_evaluation(
            ev.smart_action,
            ev.is_keyframe_exceeded,
            manual_active_frame_applied=ev.manual_active_frame_applied,
        )
        counts[transform_item_name(ev, purpose)] += 1
    return tuple((name, counts[name]) for name in order if counts[name] > 0)


def designation_counts(evaluations: Sequence[VideoEvaluation]) -> DesignationCounts:
    """대상 목록을 용량 절약과 변환 우선으로 나눠 셈(docs/policy/evaluation.md 절약 선별)

    - already_designated는 판정과 같은 인코딩 근거(태그 상세, 태그 이름, 이력 지문)로 셈
    """
    transform = sum(1 for ev in evaluations if is_transform_target(ev))
    already = sum(1 for ev in evaluations if is_transform_target(ev) and ev.encoded_evidence)
    return DesignationCounts(
        total=len(evaluations),
        saving=len(evaluations) - transform,
        transform=transform,
        already_designated=already,
        breakdown=transform_breakdown(evaluations),
    )


def designation_summary_line(counts: DesignationCounts) -> str:
    """용량 절약과 변환 우선 개수를 나눠 쓴 대상 줄 문구"""
    return f"전체 인코딩 대상: {counts.total}개 ({SAVING_COUNT_NAME} {counts.saving}개, {TRANSFORM_COUNT_NAME} {counts.transform}개)"


def designation_saving_chip(counts: DesignationCounts) -> str:
    """용량 절약 칩 문구"""
    return DESIGNATION_CHIP_TEMPLATE.format(name=SAVING_COUNT_NAME, count=counts.saving)


def designation_transform_chip(counts: DesignationCounts) -> str:
    """변환 우선 칩 문구. 뒤에 용량 증가 상한 문구를 붙여 씀"""
    return DESIGNATION_CHIP_TEMPLATE.format(name=TRANSFORM_COUNT_NAME, count=counts.transform)


def transform_surge_percent() -> int:
    """변환 우선 결과의 용량 증가 상한 퍼센트. 게이트 상수에서만 만듦"""
    return _TRANSFORM_SURGE_PERCENT


def transform_surge_text(percent: int) -> str:
    """변환 우선 칩의 용량 증가 상한 문구"""
    return TRANSFORM_SURGE_TEMPLATE.format(percent=percent)


def transform_breakdown_tip(counts: DesignationCounts) -> str:
    """변환 우선 줄 툴팁: 제목과 0개가 아닌 내역을 한 줄에 하나씩. 변환 우선이 없으면 빈 문자열

    - 제목에 `목적 기준`을 적어, 키프레임 초과 행이 인코딩 지정이어도 키프레임 교정으로 세는 기준을 밝힘
    """
    if counts.transform <= 0:
        return ""
    lines = [TRANSFORM_BREAKDOWN_TITLE.format(count=counts.transform)]
    lines.extend(
        TRANSFORM_BREAKDOWN_ITEM_TEMPLATE.format(item=name, count=count)
        for name, count in counts.breakdown
    )
    return "\n".join(lines)


def designation_caution_line(counts: DesignationCounts) -> str:
    """이미 인코딩한 영상이 직접 지정으로 섞여 들어왔을 때 주의 줄 문구. 없으면 빈 문자열"""
    if counts.already_designated <= 0:
        return ""
    return DESIGNATION_CAUTION_TEMPLATE.format(count=counts.already_designated)
