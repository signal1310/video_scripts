"""요약 탭의 시작 전 브리핑 카드와 목적 칩

- 제목 줄(설정 링크, 접기 버튼, 한 줄 요약)과 본문(순 절약 타일, 대상/인코더 줄, 목적 칩, 주의 줄)을 한 카드가 소유
- 접힘 플래그, 대상 수와 직접 지정 요약 같은 카드 표시 상태도 카드가 직접 보관
"""

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.core.config import RESULT_POLICY_REPLACE, RESULT_POLICY_SEPARATE
from src.core.encode.encode_summary import (
    BRIEF_NET_CAPTION,
    BRIEF_TITLE,
    BriefValues,
    DesignationCounts,
    brief_summary_text,
    delta_text,
    designation_caution_line,
    designation_counts,
    designation_saving_chip,
    designation_summary_line,
    designation_transform_chip,
    target_line,
    transform_breakdown_tip,
    transform_surge_percent,
    transform_surge_text,
)
from src.core.encode_tag import ENCODE_TAG_MODE_HIDDEN, ENCODE_TAG_MODE_OFF, ENCODE_TAG_MODE_VISIBLE
from src.core.models import VideoEvaluation
from src.core.quality_target import format_cq_value
from src.gui.encode.encode_summary_cards import (
    BUTTON_PX,
    CARD_MARGIN_H_PX,
    CARD_MARGIN_V_PX,
    CARD_SPACING_PX,
    CONTENT_SPACING_PX,
    FINAL_NET_SAVED_CAPTION,
    NetSavedTile,
    secondary_line,
)
from src.gui.styles.icons import create_icon_button, set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.widgets.flow_layout import FlowLayout
from src.service.encode.encode_job import EncodeSettings

BRIEF_CHIP_MARGIN_H_PX: int = 8
BRIEF_CHIP_MARGIN_V_PX: int = 1
BRIEF_CHIP_SPACING_PX: int = 4
BRIEF_NET_TIP: str = "이번 인코딩으로 줄어들 것으로 예상하는 용량입니다. 음수는 오히려 늘어남을 뜻합니다."
BRIEF_TARGET_TIP: str = "이번 인코딩 대상 영상 수와, 대상 영상의 현재 용량 합계 및 판정 단계의 예상 용량입니다."
BRIEF_ENCODER_TIP: str = (
    "이번 배치에 쓸 목표 인코딩 방식과 화질 기준값입니다. 환경 설정의 인코딩 탭에서 바꿀 수 있습니다."
)
SETTINGS_CHIP_TIP: str = "환경 설정의 인코딩 탭을 엽니다."
SETTINGS_LINK_TEXT: str = "인코딩 설정"
DESIGNATION_SAVING_TIP: str = (
    "용량 절약이 목적인 대상 {count}개입니다. 결과가 원본보다 작을 때만 배치하고, 크면 원본을 그대로 둡니다."
)
DESIGNATION_TRANSFORM_SURGE_TIP: str = "용량이 늘 수 있습니다. 결과가 원본보다 최대 {percent}%까지 커도 배치합니다."
BRIEF_TOGGLE_EXPAND_NAME: str = "시작 때 설정 보기"
BRIEF_TOGGLE_COLLAPSE_NAME: str = "시작 때 설정 접기"
BRIEF_TOGGLE_EXPAND_TIP: str = "완료 전에 정한 인코더와 대상, 목적 칩을 펼쳐 봅니다."
BRIEF_TOGGLE_COLLAPSE_TIP: str = "인코더와 대상, 목적 칩을 한 줄로 접습니다."
BRIEF_TOGGLE_ICON_COLLAPSED: str = "chevron-down"
BRIEF_TOGGLE_ICON_EXPANDED: str = "chevron-up"
TAG_CHIP_TEXTS: dict[str, str] = {
    ENCODE_TAG_MODE_VISIBLE: "인코딩 태그 {tag_name}",
    ENCODE_TAG_MODE_HIDDEN: "인코딩 태그 숨은 기록만",
    ENCODE_TAG_MODE_OFF: "인코딩 태그 기록 안 함",
}


class BriefChip(QFrame):
    """배치 요약 카드의 목적 칩 하나. 개수 글자와 경고색 상한 글자를 나눠 담음"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("EncodeBriefChip")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(
            BRIEF_CHIP_MARGIN_H_PX, BRIEF_CHIP_MARGIN_V_PX, BRIEF_CHIP_MARGIN_H_PX, BRIEF_CHIP_MARGIN_V_PX
        )
        row.setSpacing(BRIEF_CHIP_SPACING_PX)
        self.count_label = self._chip_label("EncodeBriefChipCount")
        self.warn_label = self._chip_label("EncodeBriefChipWarn")
        row.addWidget(self.count_label)
        row.addWidget(self.warn_label)
        self.warn_label.setVisible(False)

    def _chip_label(self, object_name: str) -> QLabel:
        """칩 안 글자 하나. 문구는 그대로 그리고 색은 스타일시트가 맡음"""
        label = QLabel(self)
        label.setObjectName(object_name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def set_content(self, count_text: str, *, warn_text: str = "", tip: str = "") -> None:
        """개수 글자와 상한 글자, 툴팁을 채움. 상한 글자가 없으면 그 자리를 숨김"""
        self.count_label.setText(count_text)
        self.warn_label.setText(warn_text)
        self.warn_label.setVisible(bool(warn_text))
        self.setToolTip(tip)
        self.count_label.setToolTip(tip)
        self.warn_label.setToolTip(tip)

    def full_text(self) -> str:
        """칩에 보이는 전체 문구. 개수와 상한은 한 칸 띄워 이어 씀"""
        warn = self.warn_label.text()
        return f"{self.count_label.text()} {warn}" if warn else self.count_label.text()


class BriefChipRow(QWidget):
    """목적 칩 두 개를 담는 줄. 좁은 폭에서는 흐름 배치가 다음 줄로 넘겨 잘리지 않게 함"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.saving_chip = BriefChip(self)
        self.transform_chip = BriefChip(self)
        self.flow = FlowLayout(self)
        self.flow.setContentsMargins(0, 0, 0, 0)
        self.flow.addWidget(self.saving_chip)
        self.flow.addWidget(self.transform_chip)
        # - 칩이 두 줄로 넘어가면 칩 줄도 함께 높아져야 하므로 폭에 따른 높이를 카드 배치에 알림
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setVisible(False)

    def hasHeightForWidth(self) -> bool:
        """폭에 따라 높이가 바뀜"""
        return True

    def heightForWidth(self, width: int) -> int:
        """주어진 폭에서 칩을 줄바꿈한 높이"""
        return self.flow.heightForWidth(width)

    def sizeHint(self) -> QSize:
        """권장 높이는 칩 한 줄 높이. 폭이 좁아지면 heightForWidth가 늘림"""
        return QSize(self.flow.sizeHint().width(), self.saving_chip.sizeHint().height())


class EncodeBriefCard(QFrame):
    """시작 전 배치 요약 카드

    - 제목 줄 아래 한 줄에 강조 타일 하나와 보조 줄 묶음을 나란히 둠
    - 완료 뒤에는 본문을 숨기고 한 줄 요약만 남겨 접으며, 접힘 상태와 토글 아이콘을 스스로 바꿈
    """

    settings_requested = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._palette: ThemePalette | None = None
        self._target_text: str = ""
        self._size_change_text: str = ""
        self._net_saved_text: str = ""
        self._net_saved_grew: bool = False
        self._designation_tip_suffix: str = ""
        self._collapsed: bool = False
        self._finished: bool = False
        self.setObjectName("EncodeBriefCard")
        # - 카드가 세로로 늘어나지 않고 내용 높이(sizeHint)를 유지하도록 최대 크기로 둠
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(CARD_MARGIN_H_PX, CARD_MARGIN_V_PX, CARD_MARGIN_H_PX, CARD_MARGIN_V_PX)
        outer.setSpacing(CARD_SPACING_PX)
        head, self.btn_settings, self.btn_toggle, self.summary = self._build_head()
        outer.addLayout(head)
        (
            self.body,
            self.tile,
            self.target_line,
            self.encoder_line,
            self.chips,
            self.designation_caution,
        ) = self._build_body()
        self.net_caption = self.tile.caption_label
        self.net_value = self.tile.value_label
        outer.addWidget(self.body)
        self.btn_settings.clicked.connect(self.settings_requested.emit)

    def _build_head(self) -> tuple[QHBoxLayout, QPushButton, QPushButton, QLabel]:
        """제목, 접힌 한 줄 요약, 설정 링크, 접기 버튼을 한 줄에 놓음"""
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        title = QLabel(BRIEF_TITLE, self)
        title.setObjectName("GroupHeaderTitle")
        btn_settings = QPushButton(SETTINGS_LINK_TEXT, self)
        btn_settings.setObjectName("EncodeSettingsChip")
        btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_settings.setAccessibleName(SETTINGS_LINK_TEXT)
        btn_settings.setToolTip(SETTINGS_CHIP_TIP)
        btn_toggle = create_icon_button(
            self,
            BRIEF_TOGGLE_COLLAPSE_TIP,
            self.toggle,
            accessible_name=BRIEF_TOGGLE_COLLAPSE_NAME,
            fixed_size=BUTTON_PX,
        )
        set_button_icon(btn_toggle, BRIEF_TOGGLE_ICON_EXPANDED, pad_right=0)
        summary = QLabel(self)
        summary.setObjectName("EncodeBriefSummary")
        summary.setWordWrap(True)
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setVisible(False)
        head.addWidget(title)
        head.addSpacing(CONTENT_SPACING_PX)
        head.addWidget(summary, 1)
        head.addWidget(btn_settings)
        head.addWidget(btn_toggle)
        return head, btn_settings, btn_toggle, summary

    def _build_body(self) -> tuple[QWidget, NetSavedTile, QLabel, QLabel, BriefChipRow, QLabel]:
        """강조 타일과 대상, 인코더, 목적 칩, 주의 줄을 담는 본문"""
        body = QWidget(self)
        body_row = QHBoxLayout(body)
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(CONTENT_SPACING_PX)
        tile = NetSavedTile(body, caption=BRIEF_NET_CAPTION, tip=BRIEF_NET_TIP)
        lines = QVBoxLayout()
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(2)
        target = secondary_line(body, BRIEF_TARGET_TIP)
        encoder = secondary_line(body, BRIEF_ENCODER_TIP)
        chips = BriefChipRow(body)
        caution = QLabel(body)
        caution.setObjectName("EncodeBriefCaution")
        caution.setWordWrap(True)
        caution.setTextFormat(Qt.TextFormat.PlainText)
        caution.setVisible(False)
        lines.addStretch(1)
        lines.addWidget(target)
        lines.addWidget(encoder)
        lines.addWidget(chips)
        lines.addWidget(caution)
        lines.addStretch(1)
        body_row.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        body_row.addLayout(lines, 1)
        return body, tile, target, encoder, chips, caution

    @property
    def target_text(self) -> str:
        """브리핑 대상 줄에 보이는 대상 수 문구(예: 12개, 1/2개)"""
        return self._target_text

    def set_values(self, values: BriefValues, evaluations: tuple[VideoEvaluation, ...]) -> None:
        """브리핑 타일 이름과 값, 보조 두 줄, 목적 칩, 주의 줄을 채움"""
        self._target_text = values.target
        self._size_change_text = values.size_change
        self._net_saved_text = values.net_saved
        self._net_saved_grew = values.net_saved_grew
        self.net_caption.setText(BRIEF_NET_CAPTION)
        self.net_value.setText(values.net_saved)
        self.target_line.setText(target_line(values.target, values.size_change))
        self.encoder_line.setText(values.encoder)
        counts = designation_counts(evaluations)
        self._designation_tip_suffix = designation_summary_line(counts)
        self._apply_target_tip()
        self._set_chips(counts)
        self._refresh_summary(target_line(values.target, values.size_change), values.encoder)
        caution = designation_caution_line(counts)
        self.designation_caution.setText(caution)
        self.designation_caution.setVisible(bool(caution))
        # - 다시 시작한 배치는 완료 후 바뀐 타일 이름과 값을 예상값으로 되돌림
        self.tile.set_grew(values.net_saved_grew)

    def set_excluded_count(self, included: int, total: int) -> None:
        """시작 전 대기열에서 제외한 영상 수를 반영해 대상 수를 다시 표시"""
        self._target_text = f"{total}개" if included >= total else f"{included}/{total}개"
        target = target_line(self._target_text, self._size_change_text)
        self.target_line.setText(target)
        self._refresh_summary(target, self.encoder_line.text())
        self._apply_target_tip()

    def set_settings_tip(
        self, *, baseline_quality: float, target_codec_label: str, settings: EncodeSettings
    ) -> None:
        """설정 링크 버튼의 툴팁에 지금 설정 값을 요약해 넣음"""
        tag_text = TAG_CHIP_TEXTS[settings.encode_tag_mode].format(tag_name=settings.encode_tag_name)
        self.btn_settings.setToolTip(
            SETTINGS_CHIP_TIP
            + f"\n화질 기준값 {format_cq_value(baseline_quality)}, 목표 인코딩 방식 {target_codec_label}, "
            + f"{result_policy_label(settings.result_policy)}, {tag_text}"
        )

    def show_final_net(self, delta_mb: float, *, grew: bool) -> None:
        """완료 뒤에는 타일 이름과 값을 최종 순 절약으로 바꿈"""
        self.net_caption.setText(FINAL_NET_SAVED_CAPTION)
        self.net_value.setText(delta_text(delta_mb))
        self.tile.set_grew(grew)

    def reset_net(self) -> None:
        """완료 결과가 없는 새 배치에서 타일을 시작 전 예상 값으로 되돌림"""
        self.net_caption.setText(BRIEF_NET_CAPTION)
        self.net_value.setText(self._net_saved_text)
        self.tile.set_grew(self._net_saved_grew)

    def set_finished(self, finished: bool) -> None:
        """완료 화면인지 기억해 접기 버튼을 접힌 상태와 함께 보이게 함"""
        self._finished = finished
        self._sync_toggle_visibility()

    def set_collapsed(self, collapsed: bool) -> None:
        """카드를 한 줄 요약으로 접거나 다시 펼침

        - 접으면 한 줄 요약이 보이고 본문은 숨기며, 펼치면 그 반대. 버튼 아이콘과 이름도 함께 바꿈
        """
        self._collapsed = collapsed
        self.body.setVisible(not collapsed)
        self.summary.setVisible(collapsed)
        name = BRIEF_TOGGLE_EXPAND_NAME if collapsed else BRIEF_TOGGLE_COLLAPSE_NAME
        tip = BRIEF_TOGGLE_EXPAND_TIP if collapsed else BRIEF_TOGGLE_COLLAPSE_TIP
        icon = BRIEF_TOGGLE_ICON_COLLAPSED if collapsed else BRIEF_TOGGLE_ICON_EXPANDED
        self.btn_toggle.setAccessibleName(name)
        self.btn_toggle.setToolTip(tip)
        set_button_icon(self.btn_toggle, icon, palette=self._palette, pad_right=0)
        self._sync_toggle_visibility()
        self.updateGeometry()

    def is_collapsed(self) -> bool:
        """지금 카드가 접혀 있는지"""
        return self._collapsed

    def toggle(self) -> None:
        """접기 버튼: 지금 상태의 반대로 접거나 펼침"""
        self.set_collapsed(not self._collapsed)

    def apply_theme(self, palette: ThemePalette) -> None:
        """접기 버튼 아이콘, 설정 칩, 순 절약 값, 주의 줄을 팔레트 토큰으로 칠함"""
        self._palette = palette
        set_button_icon(
            self.btn_toggle,
            BRIEF_TOGGLE_ICON_COLLAPSED if self._collapsed else BRIEF_TOGGLE_ICON_EXPANDED,
            palette=palette,
            pad_right=0,
        )
        self.btn_settings.setStyleSheet(_settings_chip_style(palette))
        self.tile.apply_theme(palette)
        self.designation_caution.setStyleSheet(f"color: {palette.fg_maxrate_warn};")

    def _sync_toggle_visibility(self) -> None:
        """접힌 상태이거나 완료 화면일 때만 접기 버튼을 보임"""
        self.btn_toggle.setVisible(self._collapsed or self._finished)

    def _set_chips(self, counts: DesignationCounts) -> None:
        """목적 칩 두 개의 문구와 툴팁을 채움. 변환 우선이 없으면 칩 줄 전체를 숨김

        - 용량 절약 칩은 변환 우선과 함께일 때만 뜻이 있으므로 따로 보이지 않음
        """
        if counts.transform <= 0:
            self.chips.setVisible(False)
            return
        percent = transform_surge_percent()
        saving_tip = DESIGNATION_SAVING_TIP.format(count=counts.saving)
        self.chips.saving_chip.set_content(designation_saving_chip(counts), tip=saving_tip)
        self.chips.transform_chip.set_content(
            designation_transform_chip(counts),
            warn_text=transform_surge_text(percent),
            tip=f"{transform_breakdown_tip(counts)}\n\n{DESIGNATION_TRANSFORM_SURGE_TIP.format(percent=percent)}",
        )
        self.chips.setVisible(True)

    def _chip_texts(self) -> str:
        """목적 칩 두 문구를 쉼표로 이은 한 줄. 칩이 없으면 빈 문자열"""
        if self.chips.isHidden():
            return ""
        texts = (self.chips.saving_chip.full_text(), self.chips.transform_chip.full_text())
        return ", ".join(text for text in texts if text)

    def _refresh_summary(self, target_text: str, encoder_text: str) -> None:
        """접힌 카드의 한 줄 요약을 지금 대상, 인코더, 칩 문구로 다시 씀"""
        self.summary.setText(brief_summary_text(target_text, encoder_text, self._chip_texts()))

    def _apply_target_tip(self) -> None:
        """대상 줄 툴팁을 지금 포함 대상의 직접 지정 개수까지 반영해 다시 씀"""
        self.target_line.setToolTip(f"{BRIEF_TARGET_TIP}\n{self._designation_tip_suffix}")


def result_policy_label(policy: str) -> str:
    """결과 파일 처리 설정의 화면 표기"""
    if policy == RESULT_POLICY_REPLACE:
        return "원본 교체"
    if policy == RESULT_POLICY_SEPARATE:
        return "별도 폴더에 저장"
    return "원본 보관 후 교체"


def _settings_chip_style(palette: ThemePalette) -> str:
    """설정 요약 칩 스타일

    - 높이 24px 알약 칩이라 반지름을 10px로 고정(둥글기 눈금 밖)
    """
    return (
        f"QPushButton#EncodeSettingsChip {{ background: {palette.bg_elevated};"
        f" border: 1px solid {palette.border_subtle}; border-radius: 10px;"
        f" color: {palette.text_secondary}; padding: 3px 10px; }}"
        f"QPushButton#EncodeSettingsChip:hover {{ background: {palette.bg_hover};"
        f" border: 1px solid {palette.accent_blue}; color: {palette.text_primary}; }}"
    )
