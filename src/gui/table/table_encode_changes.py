"""인코딩 상태 배치 이벤트에서 실제로 표기가 바뀐 행 구간만 골라내는 표 공용 도우미

- 배치 이벤트마다 모든 행에 `dataChanged`를 내면 파일명 델리게이트가 전 행을 다시 그려 표가 수 초간 멈춤
- 진행 중 -> 완료처럼 행 배경도 바뀌는 전환을 놓치지 않도록 바뀐 행은 그 행의 모든 열을 다시 그림
"""

from collections.abc import Sequence

from src.gui.table.row_spans import RowSpan, contiguous_row_ranges

EncodeLabels = Sequence[str | None]


def changed_encode_row_spans(
    previous: EncodeLabels, current: EncodeLabels, *, repaint_all: bool
) -> list[RowSpan]:
    """이전, 새 인코딩 상태 표기 목록을 비교해 다시 그릴 행 구간 목록 반환

    - 처음 연결하거나 이전 폐기 집합이 바뀐 `repaint_all`은 어느 행이든 바뀔 수 있어 전체 행 한 구간
    - 표기가 같은 행은 빼고 바뀐 행만 연속 구간으로 묶어 관계없는 행의 다시 그리기를 막음
    """
    if repaint_all:
        return [(0, len(current) - 1)] if current else []
    changed = [row for row, (old, new) in enumerate(zip(previous, current, strict=False)) if old != new]
    return contiguous_row_ranges(changed)


__all__ = ["EncodeLabels", "changed_encode_row_spans"]
