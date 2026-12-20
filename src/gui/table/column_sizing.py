"""테이블 열 폭 계산, 1회 크기 맞춤과 좁게 보기, 기본 열 순서와 숨김 모듈

- 표본 행의 표시 텍스트, 헤더 단어, 배지 필요 폭 중 가장 큰 값으로 열 폭을 정하고 파일명 열은 상한을 둠
- 보이는 열을 한 번에 맞추거나 좁게 보기 여백과 행 높이를 켜고 끄는 계산을 한곳에 모음
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QFontMetrics
from PyQt6.QtWidgets import QTableView, QWidget

from src.core.encode.encode_batch_book import STATUS_DONE
from src.core.encode.encode_gate import DONE_SURGE_BADGE
from src.core.encode.encode_previous_discard import PREVIOUS_DISCARD_LABEL
from src.core.smart_action import SMART_ACTION_REASONS
from src.gui.constants import (
    COMPACT_PROPERTY,
    COMPACT_VALUE_OFF,
    COMPACT_VALUE_ON,
)
from src.gui.table.delegates import (
    badge_font,
    pill_badge_cell_width,
    quiet_dot_cell_width,
    quiet_dot_font,
)
from src.gui.table.table_model import VideoTableModel

CELL_PADDING_PX: int = 24
# - 좁게 보기에서는 셀 좌우 여백을 줄여 같은 내용을 더 좁게 담음
COMPACT_CELL_PADDING_PX: int = 16
HEADER_CHROME_PX: int = 28
ICON_CELL_EXTRA_PX: int = 16
CONTENT_SAMPLE_ROWS: int = 400
NAME_COL_DEFAULT_WIDTH: int = 104
NAME_COL_MAX_WIDTH: int = 360
NAME_COL_CELL_PADDING_PX: int = 24

# 좁게 보기는 표와 헤더의 QSS 속성으로 여백을 바꾸고, 행 높이는 세로 헤더 기본값으로 정함
NORMAL_ROW_HEIGHT_PX: int = 32
COMPACT_ROW_HEIGHT_PX: int = 26


# 열 최소 폭, 실제 폭은 측정한 내용 폭과 이 값 중 큰 쪽을 따름
MIN_COL_WIDTHS: dict[int, int] = {
    VideoTableModel.COL_NAME: NAME_COL_DEFAULT_WIDTH,
    VideoTableModel.COL_WIDTH: 42,
    VideoTableModel.COL_HEIGHT: 42,
    VideoTableModel.COL_ROTATE: 44,
    VideoTableModel.COL_CODEC: 46,
    VideoTableModel.COL_FPS: 40,
    VideoTableModel.COL_DURATION: 50,
    VideoTableModel.COL_BITRATE: 46,
    VideoTableModel.COL_OPT_BITRATE: 50,
    VideoTableModel.COL_RATIO: 46,
    VideoTableModel.COL_TARGET_RATIO: 46,
    VideoTableModel.COL_ZONE: 56,
    VideoTableModel.COL_KEYFRAME: 56,
    VideoTableModel.COL_SIZE: 72,
    VideoTableModel.COL_AFTER_SIZE: 72,
    VideoTableModel.COL_SAVED_SIZE: 78,
    VideoTableModel.COL_SAVED_PER_MIN: 86,
    VideoTableModel.COL_EST_ENCODE_TIME: 60,
    VideoTableModel.COL_OUTPUT_RES: 84,
    VideoTableModel.COL_ACTIVE_FRAME: 78,
    VideoTableModel.COL_DOWNSCALE_CANDIDATE: 72,
    VideoTableModel.COL_QUALITY_METRIC: 72,
    VideoTableModel.COL_ACTION: 84,
    VideoTableModel.COL_QUALITY_VALUE: 52,
    VideoTableModel.COL_REASON: 74,
    VideoTableModel.COL_OUT_BITRATE: 50,
    VideoTableModel.COL_FFMPEG_ARGS: 90,
    VideoTableModel.COL_ENCODE_STATE: 64,
    VideoTableModel.COL_AUDIO_BITRATE: 54,
    VideoTableModel.COL_AUDIO_SHARE: 54,
    VideoTableModel.COL_TEN_BIT: 44,
    VideoTableModel.COL_HDR: 40,
    VideoTableModel.COL_ENCODE_TAG: 78,
    VideoTableModel.COL_AUDIO_CODEC: 62,
    VideoTableModel.COL_AUDIO_TRACKS: 58,
    VideoTableModel.COL_SUBTITLE_COUNT: 48,
    VideoTableModel.COL_ATTACHMENT_COUNT: 48,
    VideoTableModel.COL_COVER_IMAGE: 44,
    VideoTableModel.COL_INTERLACED: 58,
    VideoTableModel.COL_VR_INFO: 60,
    VideoTableModel.COL_FILE_EXT: 50,
    VideoTableModel.COL_MODIFIED_DATE: 112,
}
# - 값 목록이 고정된 열은 표본 행 대신 목록 전체의 폭으로 잼. 표본 밖 행에만 있는 긴 값이 잘리는 것을 막음
FIXED_VALUE_COLUMNS: dict[int, tuple[str, ...]] = {
    VideoTableModel.COL_REASON: SMART_ACTION_REASONS,
}
# 판정 -> 효과 -> 해상도 판정 -> 영상 사양 -> 비트레이트 -> 오디오와 구성 -> 파일 -> 고급 순서
DEFAULT_COL_ORDER: tuple[int, ...] = (
    # 판정
    VideoTableModel.COL_NAME,
    VideoTableModel.COL_ACTION,
    VideoTableModel.COL_QUALITY_VALUE,
    VideoTableModel.COL_REASON,
    VideoTableModel.COL_ENCODE_STATE,
    VideoTableModel.COL_ZONE,
    # 효과
    VideoTableModel.COL_SAVED_SIZE,
    VideoTableModel.COL_SIZE,
    VideoTableModel.COL_AFTER_SIZE,
    VideoTableModel.COL_DURATION,
    VideoTableModel.COL_EST_ENCODE_TIME,
    VideoTableModel.COL_SAVED_PER_MIN,
    # 해상도 판정
    VideoTableModel.COL_OUTPUT_RES,
    VideoTableModel.COL_ACTIVE_FRAME,
    VideoTableModel.COL_DOWNSCALE_CANDIDATE,
    VideoTableModel.COL_QUALITY_METRIC,
    # 영상 사양
    VideoTableModel.COL_CODEC,
    VideoTableModel.COL_WIDTH,
    VideoTableModel.COL_HEIGHT,
    VideoTableModel.COL_FPS,
    VideoTableModel.COL_ROTATE,
    VideoTableModel.COL_KEYFRAME,
    VideoTableModel.COL_TEN_BIT,
    VideoTableModel.COL_HDR,
    VideoTableModel.COL_INTERLACED,
    VideoTableModel.COL_VR_INFO,
    # 비트레이트
    VideoTableModel.COL_BITRATE,
    VideoTableModel.COL_OPT_BITRATE,
    VideoTableModel.COL_RATIO,
    VideoTableModel.COL_OUT_BITRATE,
    VideoTableModel.COL_TARGET_RATIO,
    # 오디오와 구성
    VideoTableModel.COL_AUDIO_BITRATE,
    VideoTableModel.COL_AUDIO_SHARE,
    VideoTableModel.COL_AUDIO_CODEC,
    VideoTableModel.COL_AUDIO_TRACKS,
    VideoTableModel.COL_SUBTITLE_COUNT,
    VideoTableModel.COL_ATTACHMENT_COUNT,
    VideoTableModel.COL_COVER_IMAGE,
    # 파일
    VideoTableModel.COL_FILE_EXT,
    VideoTableModel.COL_MODIFIED_DATE,
    VideoTableModel.COL_ENCODE_TAG,
    # 고급
    VideoTableModel.COL_FFMPEG_ARGS,
)
ALL_COLUMNS: frozenset[int] = frozenset(range(len(VideoTableModel.HEADERS)))
DEFAULT_HIDDEN_COLS: frozenset[int] = frozenset(
    {
        VideoTableModel.COL_ROTATE,
        VideoTableModel.COL_OPT_BITRATE,
        VideoTableModel.COL_RATIO,
        VideoTableModel.COL_TARGET_RATIO,
        VideoTableModel.COL_AFTER_SIZE,
        VideoTableModel.COL_ACTIVE_FRAME,
        VideoTableModel.COL_DOWNSCALE_CANDIDATE,
        VideoTableModel.COL_QUALITY_METRIC,
        VideoTableModel.COL_FFMPEG_ARGS,
        VideoTableModel.COL_AUDIO_BITRATE,
        VideoTableModel.COL_AUDIO_SHARE,
        VideoTableModel.COL_TEN_BIT,
        VideoTableModel.COL_HDR,
        VideoTableModel.COL_ENCODE_TAG,
        VideoTableModel.COL_AUDIO_CODEC,
        VideoTableModel.COL_AUDIO_TRACKS,
        VideoTableModel.COL_SUBTITLE_COUNT,
        VideoTableModel.COL_ATTACHMENT_COUNT,
        VideoTableModel.COL_COVER_IMAGE,
        VideoTableModel.COL_INTERLACED,
        VideoTableModel.COL_VR_INFO,
        VideoTableModel.COL_FILE_EXT,
        VideoTableModel.COL_MODIFIED_DATE,
    }
)


ICON_COLUMNS: frozenset[int] = frozenset(
    {
        VideoTableModel.COL_ROTATE,
        VideoTableModel.COL_KEYFRAME,
        VideoTableModel.COL_ACTIVE_FRAME,
    }
)
# - 글자를 알약에 넣어 그리는 열은 좌우 알약 여백만큼 폭을 더 확보해 문구가 잘리지 않게 함(활성 화면)
PILL_COLUMNS: frozenset[int] = frozenset({VideoTableModel.COL_ACTIVE_FRAME})
PILL_CELL_EXTRA_PX: int = 16
# - 델리게이트가 배지로 그리는 열은 글자 폭이 아니라 배지가 필요로 하는 폭으로 맞춤
DOT_BADGE_COLUMNS: frozenset[int] = frozenset({VideoTableModel.COL_ZONE})
PILL_BADGE_COLUMNS: frozenset[int] = frozenset(
    {VideoTableModel.COL_ACTION, VideoTableModel.COL_ENCODE_STATE}
)
# - 열 선택지에 없는 값도 배지로 나오므로 열 폭 계산에 함께 넣음
BADGE_EXTRA_LABELS: dict[int, tuple[str, ...]] = {
    VideoTableModel.COL_ENCODE_STATE: (PREVIOUS_DISCARD_LABEL,),
}
# - 배지 안에 아이콘을 함께 그리는 표기는 아이콘 폭까지 확보
BADGE_ICON_LABELS: frozenset[str] = frozenset({STATUS_DONE, DONE_SURGE_BADGE})


def _badge_labels(col: int) -> tuple[str, ...]:
    """배지로 그려질 수 있는 표기 목록, 열 선택지와 데이터에 없는 추가 표기를 합침"""
    preset = VideoTableModel.get_column_spec(col).preset_values
    return (*preset, *BADGE_EXTRA_LABELS.get(col, ()))


def _badge_content_width(col: int, cache: TextWidthCache) -> int:
    """델리게이트가 배지로 그리는 열의 배지 필요 폭, 배지 열이 아니면 0

    - 글자 폭만으로 맞추면 굵은 배지 글꼴과 알약 여백, 점이 빠져 문구가 잘리므로 델리게이트와 같은 폭 계산을 씀
    - 배치 진행에 따라 값이 바뀌는 열도 표본 행과 무관하게 가장 넓은 배지가 들어가도록 선택지 전체를 잼
    """
    if col in DOT_BADGE_COLUMNS:
        dot_widths = cache.for_font(quiet_dot_font())
        return max(
            (quiet_dot_cell_width(dot_widths.advance(label)) for label in _badge_labels(col)),
            default=0,
        )
    if col in PILL_BADGE_COLUMNS:
        pill_widths = cache.for_font(badge_font())
        return max(
            (
                pill_badge_cell_width(
                    pill_widths.advance(label), has_icon=label in BADGE_ICON_LABELS
                )
                for label in _badge_labels(col)
            ),
            default=0,
        )
    return 0


def _cell_extra_px(col: int) -> int:
    """셀 아이콘과 알약 여백으로 더해야 하는 폭"""
    extra = ICON_CELL_EXTRA_PX if col in ICON_COLUMNS else 0
    return extra + PILL_CELL_EXTRA_PX if col in PILL_COLUMNS else extra


def _displayed_content_width(
    model: VideoTableModel,
    col: int,
    base_font: QFont,
    cache: TextWidthCache,
    *,
    pad_reduction: int = 0,
) -> int:
    """표에 실제로 표시되는 값 중 가장 넓은 텍스트 폭, 파일명 열은 전체 행 기준

    - 아이콘이 붙는 열은 아이콘과 간격만큼, 알약을 쓰는 열은 알약 좌우 여백만큼 폭을 더함
    - 배지로 그리는 열은 델리게이트의 배지 폭을 함께 봐 굵은 글꼴과 여백 때문에 문구가 잘리지 않게 함
    - pad_reduction은 좁게 보기에서 줄어드는 셀 좌우 여백이며, 배지 폭은 줄이지 않음
    """
    if col == VideoTableModel.COL_NAME:
        return measure_name_content_width(model, base_font, cache)
    bold_font = QFont(base_font)
    bold_font.setBold(True)
    bold_widths = cache.for_font(bold_font)
    widest = _widest_cell_text(model, col, 1, bold_widths, bold_font, cache)
    text_width = widest + CELL_PADDING_PX - pad_reduction + _cell_extra_px(col)
    return max(max(text_width, 0), _badge_content_width(col, cache))


def _compact_reduction() -> int:
    """좁게 보기에서 셀 좌우 여백이 줄어드는 크기"""
    return CELL_PADDING_PX - COMPACT_CELL_PADDING_PX


def auto_fit_visible_columns(
    model: VideoTableModel, view: QTableView, *, compact: bool = False
) -> dict[int, int]:
    """보이는 열을 표 셀에 적힌 값 폭에 맞춰 1회 조정하고 적용한 폭을 반환

    - 열 제목 폭은 세지 않음. 제목이 두 줄로 줄바꿈되어도 값 폭만 따름
    - 파일명 열은 내용 폭을 NAME_COL_MAX_WIDTH로 제한하고 좁게 보기면 여백 감소분만큼 줄임
    - 나머지 열은 내용 폭과 최소 폭 중 큰 값을 씀
    """
    header = view.horizontalHeader()
    if header is None:
        return {}
    base_font = view.font()
    reduction = _compact_reduction() if compact else 0
    cache = TextWidthCache()
    applied: dict[int, int] = {}
    # - 다른 열 폭 변경이 이름 열 자동 채움을 다시 계산하므로 이름 열은 마지막에 맞춤
    order = sorted(range(model.columnCount()), key=lambda col: col == VideoTableModel.COL_NAME)
    for col in order:
        if view.isColumnHidden(col):
            continue
        content_w = _displayed_content_width(
            model, col, base_font, cache, pad_reduction=reduction
        )
        if col == VideoTableModel.COL_NAME:
            width = min(max(NAME_COL_DEFAULT_WIDTH, content_w), NAME_COL_MAX_WIDTH)
        else:
            width = max(content_w, MIN_COL_WIDTHS.get(col, 0))
        header.resizeSection(col, width)
        applied[col] = width
    return applied


def apply_compact_mode(view: QTableView, enabled: bool) -> None:
    """표와 헤더의 compact QSS 속성과 세로 헤더 행 높이로 좁게 보기를 켜고 끔"""
    value = COMPACT_VALUE_ON if enabled else COMPACT_VALUE_OFF
    header = view.horizontalHeader()
    widgets: list[QWidget] = [view]
    if header is not None:
        widgets.append(header)
    for widget in widgets:
        widget.setProperty(COMPACT_PROPERTY, value)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
    vheader = view.verticalHeader()
    if vheader is not None:
        vheader.setDefaultSectionSize(COMPACT_ROW_HEIGHT_PX if enabled else NORMAL_ROW_HEIGHT_PX)



class _FontWidths:
    """한 글꼴의 QFontMetrics와 문자열별 폭 캐시"""

    MAX_TEXTS: int = 50_000

    def __init__(self, font: QFont) -> None:
        self._metrics = QFontMetrics(font)
        self._widths: dict[str, int] = {}

    def advance(self, text: str) -> int:
        """문자열의 가로 폭, 캐시에 없으면 계산해 보관"""
        cached = self._widths.get(text)
        if cached is not None:
            return cached
        # - 파일명이 계속 바뀌는 긴 세션에서 메모리가 무한히 늘지 않도록 상한을 넘으면 비움
        if len(self._widths) >= self.MAX_TEXTS:
            self._widths.clear()
        width = self._metrics.horizontalAdvance(text)
        self._widths[text] = width
        return width


class TextWidthCache:
    """글꼴별 표시 폭 캐시, 재설정마다 같은 파일명과 셀 값의 폭을 다시 재지 않도록 보관

    QFontMetrics 생성과 폭 계산은 Python 호출 비용이 커서 셀마다 반복하면 재설정 시간을 지배함
    """

    MAX_FONTS: int = 8

    def __init__(self) -> None:
        self._fonts: dict[str, _FontWidths] = {}

    def for_font(self, font: QFont) -> _FontWidths:
        """글꼴에 대응하는 폭 캐시, 글꼴 종류가 너무 많아지면 전체를 비움"""
        key = font.key()
        widths = self._fonts.get(key)
        if widths is None:
            if len(self._fonts) >= self.MAX_FONTS:
                self._fonts.clear()
            widths = _FontWidths(font)
            self._fonts[key] = widths
        return widths


def _font_or_bold(value: object, bold_font: QFont) -> QFont:
    """셀 글꼴 데이터가 QFont면 그 글꼴, 아니면 굵은 글꼴"""
    return value if isinstance(value, QFont) else bold_font


def _widest_cell_text(
    model: VideoTableModel,
    col: int,
    stride: int,
    bold_widths: _FontWidths,
    bold_font: QFont,
    cache: TextWidthCache,
) -> int:
    """고정 값 열은 값 목록 전체, 그 밖의 열은 표본 행 중 가장 넓은 표시 텍스트 폭. 셀 글꼴과 굵은 글꼴 중 큰 쪽을 사용"""
    fixed_values = FIXED_VALUE_COLUMNS.get(col)
    if fixed_values is not None:
        cell_widths = cache.for_font(
            _font_or_bold(model.index(0, col).data(Qt.ItemDataRole.FontRole), bold_font)
        )
        return max(
            (max(bold_widths.advance(value), cell_widths.advance(value)) for value in fixed_values),
            default=0,
        )
    row_count = model.rowCount()
    # - 글꼴이 행 값에 따라 달라지는 열만 셀마다 글꼴을 조회하고, 나머지는 첫 행의 글꼴을 공유
    varies = model.column_font_varies(col)
    shared_widths = (
        None
        if varies
        else cache.for_font(_font_or_bold(model.index(0, col).data(Qt.ItemDataRole.FontRole), bold_font))
    )
    widest = 0
    for row in range(0, row_count, stride):
        ev = model.get_evaluation_row(row)
        text = None if ev is None else model.display_data(ev, col)
        if not text:
            continue
        text_str = str(text)
        if shared_widths is not None:
            cell_widths = shared_widths
        else:
            cell_font = _font_or_bold(
                model.index(row, col).data(Qt.ItemDataRole.FontRole), bold_font
            )
            cell_widths = cache.for_font(cell_font)
        widest = max(widest, bold_widths.advance(text_str), cell_widths.advance(text_str))
    return widest


def measure_column_content_widths(
    model: VideoTableModel,
    base_font: QFont,
    cache: TextWidthCache,
    *,
    cell_padding: int = CELL_PADDING_PX,
    is_hidden: Callable[[int], bool] = lambda _col: False,
) -> dict[int, int]:
    """표본 행의 표시 텍스트와 헤더 단어의 최대 폭으로 파일명 열을 제외한 열별 필요 폭을 계산

    - 배지로 그리는 열은 델리게이트의 배지 폭도 필요 폭에 넣어 굵은 글꼴, 여백 때문에 배지가 잘리지 않게 함
    - is_hidden이 참인 열은 표시 값을 읽지 않아 재측정 비용을 줄임
      (다시 표시하면 호출자가 재측정을 예약해야 그 열의 내용 폭이 반영됨)
    """
    row_count = model.rowCount()
    if row_count <= 0:
        return {}
    bold_font = QFont(base_font)
    bold_font.setBold(True)
    bold_widths = cache.for_font(bold_font)
    # 표본 행 수를 상한으로 두어 대용량 목록에서도 데이터 로드 비용을 일정하게 유지
    stride = max(1, row_count // CONTENT_SAMPLE_ROWS)
    widths: dict[int, int] = {}
    for col in range(model.columnCount()):
        if col == VideoTableModel.COL_NAME or is_hidden(col):
            continue
        widest_text = _widest_cell_text(model, col, stride, bold_widths, bold_font, cache)
        header_text = model.headerData(
            col, Qt.Orientation.Horizontal, int(Qt.ItemDataRole.DisplayRole)
        )
        widest_word = max(
            (bold_widths.advance(word) for word in str(header_text or "").split()),
            default=0,
        )
        icon_extra = _cell_extra_px(col)
        widths[col] = max(
            widest_text + cell_padding + icon_extra,
            widest_word + HEADER_CHROME_PX,
            _badge_content_width(col, cache),
        )
    return widths


def measure_name_content_width(
    model: VideoTableModel, base_font: QFont, cache: TextWidthCache
) -> int:
    """파일명 열이 표시할 최대 텍스트 폭을 전체 행 기준으로 계산하고 상한으로 제한"""
    target_w = NAME_COL_DEFAULT_WIDTH
    row_count = model.rowCount()
    if row_count <= 0:
        return target_w
    name_widths = cache.for_font(base_font)
    for row in range(row_count):
        raw_name = model.index(row, VideoTableModel.COL_NAME).data(
            Qt.ItemDataRole.DisplayRole
        )
        if not raw_name:
            continue
        measured = name_widths.advance(str(raw_name)) + NAME_COL_CELL_PADDING_PX
        if measured >= NAME_COL_MAX_WIDTH:
            return NAME_COL_MAX_WIDTH
        if measured > target_w:
            target_w = measured
    return target_w
