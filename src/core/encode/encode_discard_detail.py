"""결과 폐기 항목의 내막: 어느 단계에서 걸렀고 어떤 크기를 쟀으며 그 뒤 어떻게 되는지

- 화면 패널과 행 툴팁이 같은 문구를 쓰도록 값과 설명을 여기서 한 번만 만듦
- 괄호로 덧붙이는 설명 대신 이름과 값의 툴팁에 뜻을 담음
- 폐기 사유 문구는 서비스 계층에 있으므로 호출자가 DiscardReasons로 넘김. core가 service를 가져오지 않음
- 값이 없는 항목은 격자에서 빼고, 잰 크기가 없으면 원본 대비 차이도 빼서 없는 수를 지어내지 않음
"""

from dataclasses import dataclass
from typing import Protocol

from src.core.encode.encode_previous_discard import PREVIOUS_DISCARD_TIP
from src.core.formatting import format_size_mb
from src.core.models import BYTES_PER_MB

SIZE_DECIMALS: int = 1
DISCARD_EXPECTED_LABEL: str = "판정 예상"
DISCARD_RESULT_LABEL: str = "결과"
DISCARD_ESTIMATE_LABEL: str = "추정"
DISCARD_SAMPLE_LABEL: str = "사전 예측"
DISCARD_LARGER_WORD: str = "큼"
DISCARD_SMALLER_WORD: str = "작음"
STAGE_SAMPLE: str = "사전 예측"
STAGE_EARLY_STOP: str = "진행 중 판정"
STAGE_POST_CHECK: str = "사후 검사"
STAGE_ORDER: tuple[str, str, str] = (STAGE_SAMPLE, STAGE_EARLY_STOP, STAGE_POST_CHECK)
STAGE_TIPS: dict[str, str] = {
    STAGE_SAMPLE: (
        "본 인코딩에 들어가기 전에 작은 구간만 먼저 인코딩해 전체 크기를 예측하는 단계입니다. "
        "예상 크기가 원본보다 크면 인코딩을 시작하지 않습니다."
    ),
    STAGE_EARLY_STOP: (
        "인코딩을 진행하면서 그때까지 만든 부분으로 전체 크기를 환산해 보는 단계입니다. "
        "예상 크기가 원본보다 커지면 그 자리에서 중단합니다."
    ),
    STAGE_POST_CHECK: (
        "인코딩을 마친 결과 파일의 크기와 무결성을 재는 단계입니다. 결과가 원본보다 크면 결과를 폐기합니다."
    ),
}
SOURCE_LABEL: str = "원본 크기"
SOURCE_TIP: str = "인코딩 대상 원본 파일의 크기입니다."
EXPECTED_TIP: str = "인코딩 대상으로 판정할 때 계획한 예상 결과 크기입니다."
MEASURED_TIPS: dict[str, str] = {
    DISCARD_SAMPLE_LABEL: "본 인코딩 전에 작은 구간을 먼저 인코딩해 환산한 예상 결과 크기입니다.",
    DISCARD_ESTIMATE_LABEL: "중단하기 전까지 만든 부분을 전체로 환산한 예상 결과 크기입니다.",
    DISCARD_RESULT_LABEL: "사후 검사에서 잰 결과 파일의 실제 크기입니다.",
}
OUTCOME_LABEL: str = "그 뒤"
OUTCOME_BASE_TEXT: str = "임시 결과 파일은 지웠고 원본은 그대로입니다."
OUTCOME_PREVIOUS_DISCARD_TEXT: str = (
    "원본과 인코더, 화질 기준값이 그대로면 다음 인코딩에서는 이전 폐기로 대상에서 제외합니다."
)
OUTCOME_TEXT: str = f"{OUTCOME_BASE_TEXT} {OUTCOME_PREVIOUS_DISCARD_TEXT}"
HINT_LABEL: str = "해볼 수 있는 것"
HINT_TEXT: str = "영상별로 직접 지정하거나 인코더나 화질 기준값을 바꾸면 다시 인코딩합니다."
DIFFERENCE_TEMPLATE: str = "원본보다 {size} {word}"
DETAIL_STAGE_TEMPLATE: str = "단계: {stage}"
# - 요약은 상자 한 줄에 들어가야 하므로 값들을 쉼표로 잇고, 문장은 첫 마침표에서 끊음
SUMMARY_SEPARATOR: str = ", "
SUMMARY_SENTENCE_END: str = "."


class DiscardRowLike(Protocol):
    """상세를 만들 폐기 항목이 가진 값. core의 DiscardRow가 이 모양을 채움"""

    @property
    def source_bytes(self) -> int:
        """원본 파일 크기(바이트)"""
        ...

    @property
    def expected_bytes(self) -> int | None:
        """계획의 예상 결과 크기. 없으면 None"""
        ...

    @property
    def measured_bytes(self) -> int | None:
        """잰 결과 크기나 추정 크기. 없으면 None"""
        ...

    @property
    def estimated(self) -> bool:
        """측정이 아니라 추정 값인지"""
        ...

    @property
    def sample_predicted(self) -> bool:
        """본 인코딩 전 사전 예측으로 폐기했는지"""
        ...

    @property
    def user_discarded(self) -> bool:
        """사용자가 교체 대기 행을 직접 폐기했는지"""
        ...


@dataclass(frozen=True, slots=True)
class DiscardReasons:
    """폐기 사유 문구 세 가지. core가 service 문구를 가져오지 않도록 호출자가 채워 넘김"""

    early_stop: str = ""
    sample_predict: str = ""
    larger_than_source: str = ""


@dataclass(frozen=True, slots=True)
class DetailField:
    """상세 패널 격자 한 줄. 이름과 값, 그리고 두 칸의 툴팁"""

    label: str
    value: str
    label_tip: str = ""
    value_tip: str = ""


@dataclass(frozen=True, slots=True)
class DiscardDetail:
    """결과 폐기 한 줄의 내막. stage는 STAGE_ORDER 중 하나이고, 없는 값은 빈 문자열"""

    stage: str
    source_text: str
    expected_text: str
    measured_label: str
    measured_text: str
    difference_text: str
    outcome_text: str = OUTCOME_TEXT
    hint_text: str = HINT_TEXT


def discard_detail(row: DiscardRowLike, reason: str, reasons: DiscardReasons | None = None) -> DiscardDetail:
    """폐기 항목의 단계, 크기 값, 그 뒤 처리, 다시 해볼 방법을 한 묶음으로 만듦

    - 단계는 행의 표시(사전 예측, 추정)와 사유 문구로 판단하고, 어느 쪽도 아니면 사후 검사
    - 잰 크기가 없으면 측정 값과 원본 대비 차이를 빈 문자열로 둠
    """
    given = DiscardReasons() if reasons is None else reasons
    stage = _stage(row, reason, given)
    measured = row.measured_bytes
    return DiscardDetail(
        stage=stage,
        source_text=_size_text(row.source_bytes),
        expected_text="" if row.expected_bytes is None else _size_text(row.expected_bytes),
        measured_label=_measured_label(stage),
        measured_text="" if measured is None else _size_text(measured),
        difference_text="" if measured is None else _difference_text(measured - row.source_bytes),
        outcome_text=OUTCOME_BASE_TEXT if row.user_discarded else OUTCOME_TEXT,
        hint_text="" if row.user_discarded else HINT_TEXT,
    )


def detail_fields(detail: DiscardDetail) -> tuple[DetailField, ...]:
    """상세 패널 격자 줄. 값이 없는 항목은 빼고, 측정 줄에는 원본 대비 차이를 함께 붙임"""
    fields = [DetailField(SOURCE_LABEL, detail.source_text, SOURCE_TIP)]
    if detail.expected_text:
        fields.append(DetailField(DISCARD_EXPECTED_LABEL, detail.expected_text, EXPECTED_TIP))
    if detail.measured_text:
        value = (
            detail.measured_text
            if not detail.difference_text
            else f"{detail.measured_text}, {detail.difference_text}"
        )
        tip = MEASURED_TIPS.get(detail.measured_label, "")
        fields.append(DetailField(detail.measured_label, value, tip, detail.difference_text))
    fields.append(DetailField(OUTCOME_LABEL, detail.outcome_text, PREVIOUS_DISCARD_TIP if detail.hint_text else ""))
    if detail.hint_text:
        fields.append(DetailField(HINT_LABEL, detail.hint_text))
    return tuple(fields)


def detail_tooltip(detail: DiscardDetail) -> str:
    """행 툴팁에 넣을 상세 문구. 단계와 격자 값을 줄마다 씀"""
    lines = [DETAIL_STAGE_TEMPLATE.format(stage=detail.stage)]
    lines.extend(f"{field.label}: {field.value}" for field in detail_fields(detail))
    return "\n".join(lines)


def detail_summary(detail: DiscardDetail) -> str:
    """상자 한 줄에 넣을 요약. 걸러 낸 단계와 잰 크기, 원본 대비 차이를 쉼표로 이어 씀

    - 잰 크기가 없으면 단계에 그 뒤 처리 첫 문장을 붙여, 크기를 지어내지 않고 원본이 그대로임을 전함
    """
    parts = [detail.stage]
    if detail.measured_text:
        parts.append(f"{detail.measured_label} {detail.measured_text}")
    if detail.difference_text:
        parts.append(detail.difference_text)
    if len(parts) == 1:
        parts.append(_first_sentence(detail.outcome_text))
    return SUMMARY_SEPARATOR.join(parts)


def _first_sentence(text: str) -> str:
    """문장 하나만 남김. 마침표 뒤가 있으면 그 앞까지만 씀"""
    head, _sep, _tail = text.partition(SUMMARY_SENTENCE_END)
    return head


def _stage(row: DiscardRowLike, reason: str, reasons: DiscardReasons) -> str:
    """걸러 낸 단계. 사전 예측, 진행 중 판정 순서로 보고 어느 쪽도 아니면 사후 검사"""
    if row.sample_predicted or (reasons.sample_predict and reason == reasons.sample_predict):
        return STAGE_SAMPLE
    if row.estimated or (reasons.early_stop and reason == reasons.early_stop):
        return STAGE_EARLY_STOP
    return STAGE_POST_CHECK


def _measured_label(stage: str) -> str:
    """단계에 맞는 측정 값 이름. 사전 예측, 추정, 결과"""
    if stage == STAGE_SAMPLE:
        return DISCARD_SAMPLE_LABEL
    if stage == STAGE_EARLY_STOP:
        return DISCARD_ESTIMATE_LABEL
    return DISCARD_RESULT_LABEL


def _size_text(num_bytes: int) -> str:
    """바이트를 자동 단위 문자열로 바꿈. 진행 창의 용량 표기와 같은 형식"""
    return format_size_mb(num_bytes / BYTES_PER_MB, SIZE_DECIMALS, unit="auto")


def _difference_text(difference: int) -> str:
    """잰 크기와 원본 크기의 차이. 괄호 없이 크기와 방향만 쓰고, 같으면 빈 문자열"""
    if difference == 0:
        return ""
    word = DISCARD_LARGER_WORD if difference > 0 else DISCARD_SMALLER_WORD
    return DIFFERENCE_TEMPLATE.format(size=_size_text(abs(difference)), word=word)
