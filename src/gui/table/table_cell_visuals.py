"""표 셀의 배지, 글자색, 아이콘, 글꼴, 배경, 띠, 툴팁을 해석하는 모듈

- 표 모델의 셀 역할 계산을 한 곳에 모으고 색, 아이콘, 글꼴 캐시를 함께 소유
- 팔레트, 화질 분석 결과, 인코딩 표기, 예정 명령은 생성자로 주입받아 설정과 테마 변경이 조회에 바로 반영되게 함
- 셀 단위 임시 객체를 만들지 않고 `data()`에서 평가 행과 열, 설정 값을 그대로 넘겨 받음
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PyQt6.QtGui import QColor, QFont, QIcon

from src.core.config import ClassifierConfig
from src.core.encoder_specs import get_encode_codec_label
from src.core.models import VideoEvaluation
from src.gui.constants import FONT_UI_FAMILY, FONT_UI_PT, MONO_FONT_FAMILIES, make_path_font
from src.gui.styles.icons import get_icon, get_stacked_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.table.frame_analysis_cells import CELL_ICON_SIZE_PX, FrameAnalysisCells
from src.gui.table.frame_analysis_columns import FrameAnalysisResults, is_frame_analysis_column
from src.gui.table.table_cell_tooltips import append_ffmpeg_args, ffmpeg_command_tip
from src.gui.table.table_column_formats import encode_state_badge, encode_state_icon_name
from src.gui.table.table_column_styles import (
    FONT_BOLD,
    FONT_MONO,
    FONT_MONO_BOLD,
    FONT_PATH,
)
from src.gui.table.table_columns import COL_DEF_MAP
from src.gui.table.table_display_values import foreground_color
from src.gui.table.table_encode_labels import EncodeStateLabels
from src.gui.table.table_tooltips import format_output_res_tooltip, format_row_tooltip
from src.service.encode.encode_preview import PlannedCommand

FONT_KINDS: frozenset[str] = frozenset({FONT_BOLD, FONT_MONO, FONT_MONO_BOLD, FONT_PATH})


class CellFonts:
    """표 셀 글꼴 묶음과 취소선 변형 캐시"""

    def __init__(self) -> None:
        self._mono = QFont(list(MONO_FONT_FAMILIES), FONT_UI_PT)
        self._mono_bold = QFont(list(MONO_FONT_FAMILIES), FONT_UI_PT, QFont.Weight.Bold)
        self._bold = QFont(FONT_UI_FAMILY, FONT_UI_PT, QFont.Weight.Bold)
        self._path = make_path_font(FONT_UI_PT)
        self._strikeout: dict[int, QFont] = {}

    def for_kind(self, font_kind: str | None) -> QFont:
        """열 글꼴 종류에 대응하는 글꼴, 알 수 없는 종류는 고정폭 글꼴"""
        if font_kind == FONT_BOLD:
            return self._bold
        if font_kind == FONT_PATH:
            return self._path
        if font_kind == FONT_MONO_BOLD:
            return self._mono_bold
        return self._mono

    def strikeout_for(self, col: int, font_kind: str | None) -> QFont:
        """열 글꼴에 취소선만 더한 글꼴, 열마다 한 번 만들어 재사용"""
        cached = self._strikeout.get(col)
        if cached is not None:
            return cached
        strike = QFont(self.for_kind(font_kind))
        strike.setStrikeOut(True)
        self._strikeout[col] = strike
        return strike


@dataclass(frozen=True, slots=True)
class TableCellColumns:
    """셀 표시 해석이 비교할 열 번호 묶음"""

    name: int
    active_frame: int
    encode_state: int
    output_res: int
    action: int
    ffmpeg_args: int


class TableCellVisuals:
    """표 셀 역할별 표시(배지, 글자색, 아이콘, 글꼴, 배경, 띠, 툴팁)를 해석하는 도우미

    - 색과 아이콘은 키 기준으로 한 번만 만들어 재사용하며, 테마 팔레트는 호출할 때마다 공급자에서 읽음
    - 인코딩 표기와 화질 분석 결과는 주입받은 객체가 소유하므로 표시와 정렬이 같은 값을 씀
    """

    def __init__(
        self,
        *,
        frame_view: FrameAnalysisResults,
        cells: FrameAnalysisCells,
        encode_labels: EncodeStateLabels,
        planned: Callable[[VideoEvaluation], PlannedCommand | None],
        palette: Callable[[], ThemePalette],
        columns: TableCellColumns,
    ) -> None:
        self._frame_view = frame_view
        self._cells = cells
        self._encode_labels = encode_labels
        self._planned = planned
        self._palette = palette
        self._columns = columns
        self._fonts = CellFonts()
        self._color_cache: dict[str, QColor] = {}
        self._icon_cache: dict[tuple[str, str], QIcon] = {}

    def badge(self, ev: VideoEvaluation, col: int) -> Any:
        """셀 배지 색. 인코딩 상태 열과 배지 생성기가 있는 열만 값을 가짐"""
        if col == self._columns.encode_state:
            return encode_state_badge(self._encode_labels.label_of(ev), self._palette())
        col_def = COL_DEF_MAP.get(col)
        if col_def is None or col_def.badge_getter is None:
            return None
        return col_def.badge_getter(ev, self._palette())

    def foreground(
        self, ev: VideoEvaluation, col: int, *, crop_enabled: bool
    ) -> QColor | None:
        """셀 글자색. 인코딩 상태, 화질 분석 열, 열 정의 순서로 정함"""
        hex_color = foreground_color(
            ev,
            col,
            self._palette(),
            frame_view=self._frame_view,
            encode_label=self._encode_labels.label_of(ev),
            encode_state_col=self._columns.encode_state,
            crop_enabled=crop_enabled,
        )
        return self._cached_color(hex_color) if hex_color is not None else None

    def decoration(self, ev: VideoEvaluation, col: int) -> QIcon | None:
        """셀 아이콘. 열 정의나 화질 분석 플래그가 여럿이면 겹쳐 그린 아이콘"""
        palette = self._palette()
        specs = self._cells.icon_specs(ev, col, palette=palette)
        if specs:
            if len(specs) == 1:
                return self._cell_icon(specs[0][0], specs[0][1], palette)
            cache_key = (
                "stack:" + "+".join(name for name, _color in specs),
                ",".join(color for _name, color in specs),
            )
            stacked = self._icon_cache.get(cache_key)
            if stacked is None:
                stacked = get_stacked_icon(specs, size=CELL_ICON_SIZE_PX, palette=palette)
                self._icon_cache[cache_key] = stacked
            return stacked
        encode_state_col = self._columns.encode_state
        if col == encode_state_col:
            icon_name = encode_state_icon_name(self._encode_labels.label_of(ev))
        else:
            col_def = COL_DEF_MAP.get(col)
            if col_def is None or col_def.icon_getter is None:
                return None
            icon_name = col_def.icon_getter(ev)
        if not icon_name:
            return None
        if col == encode_state_col:
            badge = encode_state_badge(self._encode_labels.label_of(ev), palette)
            hex_color = badge[1] if badge is not None else palette.text_primary
        else:
            col_def = COL_DEF_MAP.get(col)
            hex_color = (
                col_def.foreground_getter(ev, palette)
                if col_def is not None and col_def.foreground_getter is not None
                else None
            ) or palette.text_primary
        return self._cell_icon(icon_name, hex_color, palette)

    def font(
        self, ev: VideoEvaluation, col: int, *, crop_enabled: bool
    ) -> QFont | None:
        """셀 글꼴. 화질 분석 활성 화면의 취소선 변형과 열 정의 글꼴 종류를 따름"""
        if is_frame_analysis_column(col):
            # - 잘라내기 꺼짐으로 흐려진 자동 감지 활성 화면 셀은 값 전체에 취소선을 그음
            strike = self._frame_view.strikeout(
                ev.video.filename, col, crop_enabled=crop_enabled
            )
            if strike:
                return self._strikeout_font(col)
            # - 원본 그대로를 뜻하는 `전체` 셀은 값을 강조하지 않도록 굵기 없는 글꼴을 씀
            frame_kind = self._frame_view.font_kind(
                ev.video.filename, col, crop_enabled=crop_enabled
            )
            if frame_kind is not None:
                return self._fonts.for_kind(frame_kind)
        col_def = COL_DEF_MAP.get(col)
        if col_def is None:
            return None
        font_kind = (
            col_def.font_kind_getter(ev)
            if col_def.font_kind_getter is not None
            else col_def.font_kind
        )
        if font_kind in FONT_KINDS:
            return self._fonts.for_kind(font_kind)
        return None

    def column_font_varies(self, col: int) -> bool:
        """열 글꼴이 행 값에 따라 달라질 수 있는지, 값 기반 글꼴 결정 함수가 있는 열만 True

        - 화질 분석 활성 화면은 잘라내기 꺼짐 행에 취소선 글꼴을 쓰므로 행마다 달라질 수 있음
        """
        if col == self._columns.active_frame:
            return True
        col_def = COL_DEF_MAP.get(col)
        return col_def is not None and col_def.font_kind_getter is not None

    def background(self, ev: VideoEvaluation, col: int) -> QColor | None:
        """셀 배경색. 화질 분석 플래그 배경이 인코딩 진행 행 강조보다 우선"""
        flag_bg = self._cells.background(ev, col, palette=self._palette())
        if flag_bg is not None:
            return self._cached_color(flag_bg)
        tone = self._encode_labels.row_tone_of(ev, self._palette())
        return self._cached_color(tone[0]) if tone is not None else None

    def accent(self, ev: VideoEvaluation) -> QColor | None:
        """파일명 열 왼쪽 띠 색. 인코딩 진행, 일시중지 행만 값을 가짐"""
        tone = self._encode_labels.row_tone_of(ev, self._palette())
        return self._cached_color(tone[1]) if tone is not None else None

    def icon_width(self, ev: VideoEvaluation, col: int) -> int | None:
        """여러 아이콘을 나란히 그린 셀의 아이콘 그림 폭. 하나거나 없으면 None"""
        return self._cells.icon_width(ev, col, palette=self._palette())

    def tooltip(
        self,
        ev: VideoEvaluation,
        col: int,
        *,
        config: ClassifierConfig,
        root_dir: str,
        crop_enabled: bool,
    ) -> str | None:
        """셀 툴팁. 화질 분석 안내, 예정 명령, 열 정의 문구 순서로 정함"""
        columns = self._columns
        if col in (columns.name, columns.active_frame):
            flag_tip = self._cells.tooltip(
                ev, col, row_tooltip=lambda: self._row_tooltip(ev, root_dir, config)
            )
            if flag_tip is not None:
                return flag_tip
        if col == columns.ffmpeg_args:
            return self._ffmpeg_command_tip(ev, config)
        if col == columns.output_res:
            return append_ffmpeg_args(
                format_output_res_tooltip(ev, config), self._planned(ev)
            )
        if is_frame_analysis_column(col):
            return self._frame_view.tooltip(
                ev.video.filename, col, crop_enabled=crop_enabled
            )
        if col == columns.encode_state and (
            state_tip := self._encode_labels.tooltip_of(ev)
        ) is not None:
            return state_tip
        if col == columns.name:
            return self._row_tooltip(ev, root_dir, config)
        if col == columns.action:
            col_def = COL_DEF_MAP[col]
            assert col_def.cell_tooltip is not None
            return append_ffmpeg_args(col_def.cell_tooltip(ev), self._planned(ev))
        cell_tooltip = COL_DEF_MAP[col].cell_tooltip
        if cell_tooltip is None:
            return COL_DEF_MAP[col].tooltip_factory(config)
        return cell_tooltip(ev)

    def _row_tooltip(
        self, ev: VideoEvaluation, root_dir: str, config: ClassifierConfig
    ) -> str:
        """파일 이름 셀의 종합 행 툴팁(코덱 표기, 직접 지정한 크기 조절 방식 반영)"""
        return format_row_tooltip(
            ev, root_dir, get_encode_codec_label(config.encode.encode_codec)
        )

    def _ffmpeg_command_tip(self, ev: VideoEvaluation, config: ClassifierConfig) -> str:
        """인자 열 셀 툴팁: 붙여 넣어 실행할 전체 명령줄. 명령이 없으면 그 사유"""
        return ffmpeg_command_tip(
            self._planned(ev),
            is_target=ev.is_encode_target,
            default_tip=COL_DEF_MAP[self._columns.ffmpeg_args].tooltip_factory(config),
        )

    def _cell_icon(self, icon_name: str, hex_color: str, palette: ThemePalette) -> QIcon:
        """이름과 색에 캐시된 셀 아이콘. 여백 확인 필요, 구간별 여백 차이, 키프레임 초과, 연필, 전체 화면 유지가 같은 캐시를 씀"""
        cache_key = (icon_name, hex_color)
        cached = self._icon_cache.get(cache_key)
        if cached is not None:
            return cached
        icon = get_icon(
            icon_name, color=hex_color, size=CELL_ICON_SIZE_PX, palette=palette
        )
        self._icon_cache[cache_key] = icon
        return icon

    def _strikeout_font(self, col: int) -> QFont:
        """열 기본 글꼴에 취소선만 더한 글꼴, 열별로 한 번 만들어 재사용"""
        col_def = COL_DEF_MAP.get(col)
        return self._fonts.strikeout_for(col, None if col_def is None else col_def.font_kind)

    def _cached_color(self, hex_str: str) -> QColor:
        """16진수 문자열에 캐시된 QColor"""
        color = self._color_cache.get(hex_str)
        if color is None:
            color = QColor(hex_str)
            self._color_cache[hex_str] = color
        return color


__all__ = ["FONT_KINDS", "CellFonts", "TableCellColumns", "TableCellVisuals"]
