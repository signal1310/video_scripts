"""인코딩 상태 열의 행별 표기, 툴팁, 행 강조 색, 정렬 순위와 다시 그릴 행 구간을 만드는 모듈

- 표기는 배치 상태, 이전 폐기, 인코딩 대상 판정 순으로 정해지고, 판정과 표기를 함께 캐시해 행마다 원본 경로를 한 번만 해석
- 배치 저장소나 이전 폐기 집합이 바뀌면 캐시를 비워 표기, 강조 색, 정렬 순위가 화면과 어긋나지 않게 함
- 배치 이벤트마다 모든 행에 `dataChanged`를 내면 파일명 델리게이트가 전 행을 다시 그려 표가 수 초간 멈춤
"""

from collections.abc import Callable, Sequence

from src.core.encode.encode_batch_book import (
    STATUS_ENCODE_TARGET,
    STATUS_RUNNING,
    STATUS_RUNNING_PAUSED,
    EncodeBatchBook,
)
from src.core.encode.encode_previous_discard import PREVIOUS_DISCARD_LABEL, PREVIOUS_DISCARD_TIP
from src.core.models import VideoEvaluation
from src.core.workspace_paths import resolve_source_filepath
from src.gui.styles.palettes import ThemePalette
from src.gui.table.row_spans import RowSpan, contiguous_row_ranges
from src.gui.table.table_columns import ENCODE_STATE_BLANK_SORT_RANK, ENCODE_STATE_SORT_RANK

PreviousDiscardProvider = Callable[[Sequence[VideoEvaluation], str], frozenset[str]]
EncodeLabels = Sequence[str | None]
# - 인코딩 진행 행 강조: (행 배경색, 파일명 열 왼쪽 띠 색) 선택자
_ROW_TONE_BY_LABEL: dict[str, Callable[[ThemePalette], tuple[str, str]]] = {
    STATUS_RUNNING: lambda p: (p.row_running_bg, p.row_running_accent),
    STATUS_RUNNING_PAUSED: lambda p: (p.row_paused_bg, p.row_paused_accent),
}


class EncodeStateLabels:
    """인코딩 상태 열의 표기, 툴팁, 정렬 순위와 행별 표기 캐시

    - 캐시에 표기를 만들 때 본 인코딩 대상 판정을 함께 두어, 재분석으로 판정이 바뀐 행은 캐시를 비우지 않아도 다시 계산함
    """

    def __init__(self) -> None:
        # - 배치 상태 저장소. 배치를 시작하기 전에는 상태 열이 비어 있음
        self._book: EncodeBatchBook | None = None
        # - 이전 결과 폐기 기록과 원본이 같아 인코딩 대상에서 뺀 영상의 원본 경로. 데이터 설정 때마다 공급 함수로 다시 구함
        self._previous_discards: frozenset[str] = frozenset()
        self._previous_provider: PreviousDiscardProvider | None = None
        self._root_dir: str = ""
        # - 파일명 -> (표기를 만들 때 본 인코딩 대상 판정, 표기). 판정이 바뀐 행은 표기를 다시 계산함
        self._cache: dict[str, tuple[bool, str | None]] = {}

    def reset(self, evaluations: Sequence[VideoEvaluation], root_dir: str) -> None:
        """작업 폴더와 평가 결과로 이전 폐기 집합을 다시 구하고 표기 캐시를 비움"""
        self._root_dir = root_dir
        self._previous_discards = self._resolve_previous_discards(evaluations, root_dir)
        self._cache.clear()

    def set_previous_discard_provider(self, provider: PreviousDiscardProvider) -> None:
        """이전 결과 폐기 기록을 구하는 함수를 연결하고 표기 캐시를 비움"""
        self._previous_provider = provider
        self._cache.clear()

    def attach_book(self, book: EncodeBatchBook, evaluations: Sequence[VideoEvaluation]) -> bool:
        """배치 저장소와 이전 폐기 집합을 갱신하고 전 행을 다시 그려야 하는지 반환

        - 처음 연결하거나 이전 폐기 집합이 바뀌면 어느 행의 표기든 바뀔 수 있음
        """
        discards = self._resolve_previous_discards(evaluations, self._root_dir)
        repaint_all = self._book is not book or discards != self._previous_discards
        self._book, self._previous_discards = book, discards
        self._cache.clear()
        return repaint_all

    def labels(self, evaluations: Sequence[VideoEvaluation]) -> list[str | None]:
        """여러 영상의 인코딩 상태 표기 목록"""
        return [self.label_of(ev) for ev in evaluations]

    def clear(self) -> None:
        """표기 캐시를 비움. 다음 조회가 표기를 다시 계산"""
        self._cache.clear()

    def label_of(self, ev: VideoEvaluation) -> str | None:
        """영상의 인코딩 상태 표기. 배치 상태가 있으면 그것을, 없고 이전 폐기 기록이 있으면 이전 폐기, 인코딩 대상이면 대상, 그 밖은 None

        - 급증 상한을 넘고 배치된 완료 항목은 주의 배지 글자로 바꿔 씀(안 A)
        - 대상 표기는 배치 유무와 상관없이 인코딩 대상 판정이 나온 행에 쓰며, 배치 상태와 이전 폐기가 있으면 그것이 우선함
        """
        filename = ev.video.filename
        is_encode = ev.smart_action.is_encode
        cached = self._cache.get(filename)
        if cached is not None and cached[0] == is_encode:
            return cached[1]
        path = resolve_source_filepath(self._root_dir, filename)
        label = self._book.label_of(path) if self._book is not None else None
        if label is None:
            label = PREVIOUS_DISCARD_LABEL if path in self._previous_discards else None
        if label is None and is_encode:
            label = STATUS_ENCODE_TARGET
        self._cache[filename] = (is_encode, label)
        return label

    def tooltip_of(self, ev: VideoEvaluation) -> str | None:
        """영상의 인코딩 상태 툴팁 문장. 배치 상태가 있으면 그것을, 이전 폐기면 이유 문장, 그 밖은 None"""
        path = resolve_source_filepath(self._root_dir, ev.video.filename)
        if self._book is not None:
            tooltip = self._book.tooltip_of(path)
            if tooltip is not None:
                return tooltip
        return PREVIOUS_DISCARD_TIP if path in self._previous_discards else None

    def sort_rank_of(self, ev: VideoEvaluation) -> int:
        """영상의 인코딩 상태 열 정렬 순위. 표기가 없거나 모르는 표기는 빈칸 순위"""
        label = self.label_of(ev)
        if label is None:
            return ENCODE_STATE_BLANK_SORT_RANK
        return ENCODE_STATE_SORT_RANK.get(label, ENCODE_STATE_BLANK_SORT_RANK)

    def row_tone_of(self, ev: VideoEvaluation, palette: ThemePalette) -> tuple[str, str] | None:
        """인코딩 상태에 따른 (행 배경색, 왼쪽 띠 색). 진행 중과 일시중지만 강조"""
        label = self.label_of(ev)
        selector = None if label is None else _ROW_TONE_BY_LABEL.get(label)
        return None if selector is None else selector(palette)

    def _resolve_previous_discards(self, evaluations: Sequence[VideoEvaluation], root_dir: str) -> frozenset[str]:
        """이전 폐기 기록과 원본이 같아 대상에서 뺄 원본 경로 집합(공급 함수가 없으면 빈 집합)"""
        provider = self._previous_provider
        return frozenset() if provider is None else provider(evaluations, root_dir)


def changed_encode_row_spans(
    previous: EncodeLabels, current: EncodeLabels, *, repaint_all: bool
) -> list[RowSpan]:
    """이전, 새 인코딩 상태 표기 목록을 비교해 다시 그릴 행 구간 목록 반환

    - 처음 연결하거나 이전 폐기 집합이 바뀐 `repaint_all`은 어느 행이든 바뀔 수 있어 전체 행 한 구간
    - 표기가 같은 행은 빼고 바뀐 행만 연속 구간으로 묶어 관계없는 행의 다시 그리기를 막음
    - 진행 중 -> 완료처럼 행 배경도 바뀌는 전환을 놓치지 않도록 바뀐 행은 그 행의 모든 열을 다시 그림
    """
    if repaint_all:
        return [(0, len(current) - 1)] if current else []
    changed = [row for row, (old, new) in enumerate(zip(previous, current, strict=False)) if old != new]
    return contiguous_row_ranges(changed)


__all__ = ["EncodeLabels", "EncodeStateLabels", "PreviousDiscardProvider", "changed_encode_row_spans"]
