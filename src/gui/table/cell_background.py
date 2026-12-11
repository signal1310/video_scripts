"""표 셀의 행 강조 배경 위 호버색을 한 곳에서 계산하는 모듈

- 행 강조(인코딩 진행, 일시 정지 등)가 있는 셀은 호버해도 강조가 사라지면 안 되므로
  강조색에 글자색을 조금 섞은 색을 호버색으로 씀
"""

from PyQt6.QtCore import QModelIndex, Qt
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import QStyle, QStyleOptionViewItem

from src.gui.styles.palettes import ThemePalette

# - 행 강조 배경에 섞는 글자색 비율. 다크는 살짝 밝아지고 라이트는 살짝 짙어지며,
#   명도 변화 폭이 강조 없는 행의 호버와 비슷한 값
HOVER_TINT_TEXT_SHARE: float = 0.06


def hover_tint_color(base: QColor, palette: ThemePalette) -> QColor:
    """행 강조 배경에 글자색을 조금 섞어 호버 상태를 드러낼 색을 계산"""
    text = QColor(palette.text_primary)
    share = HOVER_TINT_TEXT_SHARE
    return QColor(
        round(base.red() + (text.red() - base.red()) * share),
        round(base.green() + (text.green() - base.green()) * share),
        round(base.blue() + (text.blue() - base.blue()) * share),
    )


def cell_background(index: QModelIndex) -> QColor | None:
    """모델이 이 셀에 지정한 배경색, 없으면 None"""
    value = index.data(Qt.ItemDataRole.BackgroundRole)
    return value if isinstance(value, QColor) else None


def apply_hover_tint(
    option: QStyleOptionViewItem, index: QModelIndex, palette: ThemePalette
) -> bool:
    """스타일이 호버색으로 덮어쓸 셀의 배경 브러시를 강조를 유지한 호버색으로 바꿈

    - 행 강조가 없거나 선택된 셀은 그대로 두어 스타일의 기본 호버색, 선택색을 씀
    - 반환값은 배경 브러시를 바꿨는지 여부
    """
    if not option.state & QStyle.StateFlag.State_MouseOver:
        return False
    if option.state & QStyle.StateFlag.State_Selected:
        return False
    base = cell_background(index)
    if base is None:
        return False
    option.backgroundBrush = QBrush(hover_tint_color(base, palette))
    # - 스타일시트의 `::item:hover` 규칙이 배경 브러시를 덮지 않도록 호버 상태를 내림
    option.state &= ~QStyle.StateFlag.State_MouseOver
    return True
