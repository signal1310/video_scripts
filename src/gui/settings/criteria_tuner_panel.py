"""판별 기준 범주 페이지(화질, 키프레임, 절약, 비트레이트 기준점, 기준 영상) 모듈"""

from dataclasses import replace
from typing import cast

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QWidget,
)

from src.core.config import (
    DEFAULT_ENCODE_CODEC,
    DEFAULT_SAVINGS,
    DEFAULT_THRESHOLDS,
    SAVINGS_BASIS_CHOICES,
    ClassifierConfig,
    CodecWeightsConfig,
    EncodeConfig,
    SavingsConfig,
    ThresholdsConfig,
)
from src.core.evaluation.quality_metrics import reference_codec_weight
from src.gui.settings.base_bitrate_unit import (
    BaseBitrateCodecLink,
    BaseReferenceSummary,
    BaseTargetKbpsRow,
)
from src.gui.settings.baseline_bitrate_link import (
    BASE_CODEC_ROW_KEY,
    BASE_FPS_ROW_KEY,
    BASE_HEIGHT_ROW_KEY,
    BASE_TARGET_KBPS_ROW_KEY,
    BASE_WIDTH_ROW_KEY,
    BASELINE_CQ_ROW_KEY,
    EXPECTED_BITRATE_ROW_KEY,
    BaselineBitrateLink,
)
from src.gui.settings.bitrate_explainer import (
    BitrateExplainer,
    ExplainerInput,
    IntentGuide,
    explain_content,
)
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.resolution_pair_editor import RESOLUTION_CARRIER_KEYS
from src.gui.settings.setting_controls import (
    apply_inline_reset_button_icon,
    build_scroll_tab_shell,
)
from src.gui.settings.setting_row import SettingRow, make_combo_row
from src.gui.settings.settings_advanced_cards import (
    base_target_kbps_desc,
    build_bitrate_base_card,
    build_codecs_card,
    build_criteria_margin_card,
    build_scaling_card,
    expected_bitrate_desc,
)
from src.gui.settings.settings_field_bindings import apply_setting_values
from src.gui.settings.settings_group_card import SettingsGroupCard
from src.gui.settings.tuner_slider_row import TunerRowSpec, TunerSliderRow
from src.gui.styles.palettes import ThemePalette
from src.gui.theme import ThemeAwareMixin
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

_TUNER_DEBOUNCE_MS: int = 120
PAGE_TITLE: str = "판별 기준"


_QUALITY_SPECS: tuple[TunerRowSpec, ...] = (
    TunerRowSpec(
        key="over_bitrate_ratio",
        title="과화질 상한 배수",
        desc="목표 인코딩 코덱 기준 최적 BR(출력 BR)보다 이 배수 이상 비트레이트가 높은 영상을 과화질(용량 절약 대상)로 판정합니다.",
        hint="눈으로 구분하기 힘든 낭비 용량만 줄입니다. 낮출수록 압축 대상이 늘고, 높일수록 낭비가 확실한 영상만 남습니다.",
        section_cls=ThresholdsConfig,
        field_name="over_bitrate_ratio",
        setting_key="analysis.thresholds.over_bitrate_ratio",
        step=0.05,
        decimals=2,
        unit="x",
        slider_scale=100,
    ),
    TunerRowSpec(
        key="low_bitrate_ratio",
        title="저화질 하한 배수",
        desc="원본 코덱 기준 최적 BR 대비 이 배수 이하인 영상을 저화질로 판정해 과화질 인코딩에서 보호합니다.",
        hint="이미 많이 압축된 영상이 더 뭉개지지 않게 지킵니다. 높일수록 보호받는 영상이 늘어납니다.",
        section_cls=ThresholdsConfig,
        field_name="low_bitrate_ratio",
        setting_key="analysis.thresholds.low_bitrate_ratio",
        step=0.05,
        decimals=2,
        unit="x",
        slider_scale=100,
    ),
    TunerRowSpec(
        key="keyframe_interval_sec",
        title="키프레임 간격 상한",
        desc="최대 키프레임(I-프레임) 간격이 이 초를 초과해 구간 이동이 끊기는 영상을 인코딩 대상에 넣습니다.",
        hint="구간 이동 때 멈칫거리는 불편을 해결합니다. 낮출수록 촘촘한 키프레임을 요구해 대상이 늘어납니다.",
        section_cls=ThresholdsConfig,
        field_name="keyframe_interval_sec",
        setting_key="analysis.thresholds.keyframe_interval_sec",
        step=0.1,
        decimals=1,
        unit="초",
        slider_scale=10,
    ),
)

_SAVINGS_SPECS: tuple[TunerRowSpec, ...] = (
    TunerRowSpec(
        key="min_saved_mb",
        title="최소 총 절약량",
        desc="과화질이라도 예상 절약 용량이 이 값 미만이면 절약 효과가 작아 원본을 그대로 보존합니다.",
        hint="몇 MB만 아끼자고 인코딩 시간을 쓰는 낭비를 막습니다. 높일수록 절약이 큰 파일만 남습니다.",
        section_cls=SavingsConfig,
        field_name="min_saved_mb",
        setting_key="analysis.savings.min_saved_mb",
        step=1.0,
        decimals=1,
        unit="MB",
        slider_scale=10,
    ),
    TunerRowSpec(
        key="min_mb_per_min",
        title="분당 최소 절약량",
        desc="선택한 절약 선별 기준(재생 시간 1분당 또는 예상 인코딩 시간 1분당)의 절약(MB/분)이 이 기준 미만이면 인코딩 시간 대비 절약이 적어 제외합니다.",
        hint="길이에 비해 줄어드는 용량이 적은 작업을 걸러냅니다. 높일수록 짧은 시간 대비 절약이 큰 파일만 남습니다.",
        section_cls=SavingsConfig,
        field_name="min_mb_per_min",
        setting_key="analysis.savings.min_mb_per_min",
        step=0.5,
        decimals=1,
        unit="MB/분",
        slider_scale=10,
    ),
    TunerRowSpec(
        key="exempt_saved_mb",
        title="대용량 절약 예외 허용",
        desc="재생 시간 기준에서만 적용됩니다. 분당 절약이 낮더라도 총 예상 절약량이 이 값 이상이면 예외적으로 인코딩 대상에 포함합니다.",
        hint="분당 절약은 낮아도 한 번에 크게 줄어드는 대용량 파일은 놓치지 않고 압축합니다. 체크를 끄면 쓰지 않습니다.",
        section_cls=SavingsConfig,
        field_name="exempt_saved_mb",
        setting_key="analysis.savings.exempt_saved_mb",
        step=5.0,
        decimals=1,
        unit="MB",
        slider_scale=1,
        optional_label="적용",
        optional_active_min=1.0,
    ),
)


class CriteriaTunerPanel(QWidget, ThemeAwareMixin):
    """판별 기준 범주 페이지. 슬라이더와 기준점 입력을 한 화면에서 조정"""

    criteria_changed = pyqtSignal(object, object)
    changed = pyqtSignal()

    def __init__(
        self,
        thresholds: ThresholdsConfig,
        savings: SavingsConfig,
        parent: QWidget | None = None,
        *,
        config: ClassifierConfig | None = None,
        show_hints: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CriteriaTunerPanel")

        self._base_thresholds = thresholds
        self._base_savings = savings
        self._config: ClassifierConfig = config or ClassifierConfig()
        self._show_hints: bool = show_hints
        self._syncing: bool = False
        self._busy: bool = False
        self._rows: dict[str, TunerSliderRow] = {}
        self._standard_rows: dict[str, SettingRow] = {}
        self._cards: list[SettingsGroupCard] = []
        self.section_advanced: CollapsibleSection | None = None

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(_TUNER_DEBOUNCE_MS)
        self._debounce_timer.timeout.connect(self._emit_criteria)

        self._init_ui()
        self.sync_from_config(thresholds, savings)
        self.init_theme_listener()

    @property
    def rows(self) -> dict[str, TunerSliderRow]:
        """키별 튜너 슬라이더 행 위젯 매핑 반환"""
        return self._rows

    @property
    def standard_rows(self) -> dict[str, SettingRow]:
        """슬라이더가 아닌 기준점 입력 행 매핑 반환(설정 키 기준)"""
        return self._standard_rows

    @property
    def setting_rows(self) -> dict[str, SettingRow | TunerSliderRow]:
        """저장 키 기준으로 튜너 행과 기준점 입력 행을 합친 매핑 반환

        - 해상도 높이의 캐리어 행은 화면에 없고 너비 행과 같은 입력을 가리키므로 검색 목록에서 뺌
        """
        merged: dict[str, SettingRow | TunerSliderRow] = {
            key: row for key, row in self._standard_rows.items() if key not in RESOLUTION_CARRIER_KEYS
        }
        for spec in (*_QUALITY_SPECS, *_SAVINGS_SPECS):
            merged[spec.setting_key] = self._rows[spec.key]
        return merged

    @property
    def cards(self) -> list[SettingsGroupCard]:
        """페이지 내 그룹 카드 목록 반환"""
        return self._cards

    def _add_tuner_rows(
        self,
        card: SettingsGroupCard,
        specs: tuple[TunerRowSpec, ...],
    ) -> None:
        for spec in specs:
            row = TunerSliderRow(
                spec,
                config=self._config,
                show_hint=self._show_hints,
                parent=card,
            )
            row.value_committed.connect(self._on_row_committed)
            self._rows[spec.key] = row
            card.add_row(row)

    def _init_ui(self) -> None:
        self.scroll_area, _body, body_layout, self.btn_reset_all = build_scroll_tab_shell(
            self,
            reset_button_text="기준 초기화",
            reset_tooltip="화질, 키프레임, 절약, 비트레이트 기준을 모두 기본값으로 되돌립니다.",
            on_reset=self.restore_defaults,
        )

        card_quality = SettingsGroupCard(
            icon_name="sliders",
            title="화질, 키프레임",
            subtitle="과화질, 저화질 비율 및 구간 이동 기준",
            help_anchor="ratio",
        )
        self._cards.append(card_quality)
        self._add_tuner_rows(card_quality, _QUALITY_SPECS)
        make_combo_row(
            self._standard_rows,
            card_quality,
            EncodeConfig,
            "force_legacy_compat",
            "구형 코덱 호환 인코딩",
            "하드웨어 디코딩을 지원하지 않는 구형 코덱(WMV3, VC-1, VP8, FLV1 등)을 "
            "절약 선별 없이 표준 코덱과 1초 키프레임으로 인코딩합니다.",
            (
                ("사용 안 함 (기본)", False),
                ("사용", True),
            ),
            row_key="analysis.encode.force_legacy_compat",
        )
        body_layout.addWidget(card_quality)

        card_savings = SettingsGroupCard(
            icon_name="zap",
            title="절약, 분당 절약",
            subtitle="인코딩 작업 대비 절약 기준",
            help_anchor="savings",
        )
        self._cards.append(card_savings)
        self.selection_basis_combo = make_combo_row(
            self._standard_rows,
            card_savings,
            SavingsConfig,
            "selection_basis",
            "절약 선별 기준",
            "과화질 영상 중 인코딩 작업 1분당 절약이 기준보다 적은 영상을 건너뜁니다. "
            "재생 시간 기준은 영상 재생 시간 1분당 절약을, 예상 인코딩 시간 기준은 인코딩에 걸릴 시간 1분당 절약을 봅니다. "
            "재생 시간 기준만 대용량 절약 예외를 적용합니다.",
            SAVINGS_BASIS_CHOICES,
            row_key="analysis.savings.selection_basis",
        )
        self._add_tuner_rows(card_savings, _SAVINGS_SPECS)
        body_layout.addWidget(card_savings)

        card_bitrate = build_bitrate_base_card(self._standard_rows)
        self._cards.append(card_bitrate)
        body_layout.addWidget(card_bitrate)
        # - 카드 안 해설 상자와 의도 안내는 세 숫자 체계 안내라 쉬운 설명 표시를 따름
        self.bitrate_explainer: BitrateExplainer | None = card_bitrate.findChild(BitrateExplainer)
        self.intent_guide: IntentGuide | None = card_bitrate.findChild(IntentGuide)
        # - 화질 기준값과 예상 출력 비트레이트는 저장 값이 화질 기준값 하나이므로 두 입력을 서로 맞춤
        self.section_basis: CollapsibleSection | None = card_bitrate.findChild(CollapsibleSection)
        # - 기준 영상 구역 헤더 요약은 남이 바꾼 값도 그대로 반영하도록 행 입력값에서 다시 만듦
        self.base_reference_summary: BaseReferenceSummary | None = (
            BaseReferenceSummary(
                self.section_basis,
                self._standard_rows,
                codec_weights_provider=self._current_codec_weights,
            )
            if self.section_basis is not None
            else None
        )
        self.baseline_link = BaselineBitrateLink(
            quality_spin=cast("QDoubleSpinBox", self._standard_rows[BASELINE_CQ_ROW_KEY].value_widget),
            bitrate_spin=cast(
                "CustomIntegerSpinBox",
                self._standard_rows[EXPECTED_BITRATE_ROW_KEY].value_widget,
            ),
            encoder_provider=self._current_encoder,
            base_target_provider=self._current_base_target_kbps,
            notice_provider=self._set_bitrate_notice,
        )

        # - 목표 비트레이트 행은 저장 값이 코덱 중립 단위라 화면에 고른 코덱 단위로 환산해 보여 줌
        target_row = self._standard_rows[BASE_TARGET_KBPS_ROW_KEY]
        assert isinstance(target_row, BaseTargetKbpsRow)
        self.base_target_link = BaseBitrateCodecLink(
            target_row,
            codec_provider=self._current_base_codec,
            codec_weights_provider=self._current_codec_weights,
            notice_provider=self._set_base_target_notice,
        )
        self._standard_rows[BASE_CODEC_ROW_KEY].value_changed.connect(self.base_target_link.refresh)

        self.section_advanced = CollapsibleSection(
            title="고급 설정",
            subtitle="(판별 여유, 코덱 가중치, 스케일링)",
            is_expanded=False,
        )
        for card in (
            build_criteria_margin_card(self._standard_rows),
            build_codecs_card(self._standard_rows),
            build_scaling_card(self._standard_rows),
        ):
            self._cards.append(card)
            self.section_advanced.add_widget(card)
        body_layout.addWidget(self.section_advanced)
        body_layout.addStretch(1)

        basis_key = "analysis.savings.selection_basis"
        for key, row in self._standard_rows.items():
            if key == EXPECTED_BITRATE_ROW_KEY:
                # - 예상 출력 비트레이트 행은 화질 기준값 행이 저장 값을 가지므로, 이 행이 값을 확정해도
                #   화질 기준값 행의 변경 알림으로 저장 경로가 한 번만 돌게 함
                continue
            handler = self._on_selection_basis_changed if key == basis_key else self._on_standard_row_changed
            row.value_changed.connect(handler)

        # - 목표 비트레이트는 예상 출력 비트레이트 표시의 출발점이라, 값이 바뀌면 표시도 새 값으로 맞춤
        self._standard_rows[BASE_TARGET_KBPS_ROW_KEY].value_changed.connect(self._on_base_target_changed)
        # - 해상도와 FPS는 표시 문구의 기준 영상을 바꾸므로 설명도 함께 다시 만듦
        for key in (
            BASE_WIDTH_ROW_KEY,
            BASE_HEIGHT_ROW_KEY,
            BASE_FPS_ROW_KEY,
        ):
            self._standard_rows[key].value_changed.connect(self._refresh_bitrate_desc)

        # - 해설 상자는 화질 기준값, 인코더, 코덱, 해상도, FPS, 목표 비트레이트가 바뀔 때마다 다시 만듦
        for key in (
            BASELINE_CQ_ROW_KEY,
            EXPECTED_BITRATE_ROW_KEY,
            BASE_TARGET_KBPS_ROW_KEY,
            BASE_CODEC_ROW_KEY,
            BASE_WIDTH_ROW_KEY,
            BASE_HEIGHT_ROW_KEY,
            BASE_FPS_ROW_KEY,
        ):
            self._standard_rows[key].value_changed.connect(self._refresh_explainer)

        # - 테스트와 외부 호출이 쓰는 직접 참조 별칭 유지
        self.spin_over_ratio: QDoubleSpinBox = self._rows["over_bitrate_ratio"].spin
        self.spin_low_ratio: QDoubleSpinBox = self._rows["low_bitrate_ratio"].spin
        self.spin_kf_threshold: QDoubleSpinBox = self._rows["keyframe_interval_sec"].spin
        self.spin_min_saved: QDoubleSpinBox = self._rows["min_saved_mb"].spin
        self.spin_min_mb_per_min: QDoubleSpinBox = self._rows["min_mb_per_min"].spin
        self.spin_exempt_saved: QDoubleSpinBox = self._rows["exempt_saved_mb"].spin
        self.chk_exempt_saved: QCheckBox | None = self._rows["exempt_saved_mb"].chk_enable
        # - 처음 화면에도 저장 값과 같은 예상 출력 비트레이트가 보이도록 한 번 맞춤
        self.baseline_link.refresh()
        # - 해설 상자와 의도 안내가 처음부터 현재 설정 값을 담도록 한 번 채움
        self._refresh_explainer()
        self._apply_hints_visibility()

    def set_hints_visible(self, visible: bool) -> None:
        """모든 기준 행의 쉬운 설명, 실시간 예시 표시 여부를 일괄 전환

        - 비트레이트 기준점 카드의 해설 상자와 의도 안내도 같은 설정을 따름
        """
        self._show_hints = visible
        for row in self._rows.values():
            row.set_hint_visible(visible)
        for row in self._standard_rows.values():
            row.set_hint_visible(visible)
        self._apply_hints_visibility()

    def _apply_hints_visibility(self) -> None:
        """해설 상자와 의도 안내를 쉬운 설명 표시 상태에 맞춤"""
        if self.bitrate_explainer is not None:
            self.bitrate_explainer.setVisible(self._show_hints)
        if self.intent_guide is not None:
            self.intent_guide.setVisible(self._show_hints)

    def _refresh_explainer(self) -> None:
        """현재 행 입력값과 설정으로 해설 상자 문구를 다시 만듦

        - 값은 행 입력 위젯에서 읽어 설정 저장 전에도 화면에 보이는 값을 그대로 씀
        """
        if self.bitrate_explainer is None:
            return
        self.bitrate_explainer.set_content(
            explain_content(
                ExplainerInput(
                    baseline_cq=self._current_float(BASELINE_CQ_ROW_KEY),
                    encoder=self._current_encoder() or DEFAULT_ENCODE_CODEC,
                    base_target_kbps=self._current_base_target_kbps(),
                    codec=self._current_base_codec(),
                    codec_weight=reference_codec_weight(self._current_codec_weights(), self._current_base_codec()),
                    width=self._current_int(BASE_WIDTH_ROW_KEY),
                    height=self._current_int(BASE_HEIGHT_ROW_KEY),
                    fps=self._current_float(BASE_FPS_ROW_KEY),
                )
            )
        )

    def set_config(self, config: ClassifierConfig) -> None:
        """기준 비트레이트 모델 변경을 모든 튜너 행의 실시간 예시에 반영

        - 목표 인코딩 방식이 바뀌면 같은 화질 기준값의 예상 출력 비트레이트 표시도 새 인코더 기준으로 다시 맞힘
        - 코덱 가중치가 바뀌면 기준 영상 구역 요약의 환산 kbps도 새 가중치로 다시 만듦
        """
        self._config = config
        self._update_examples()
        self.baseline_link.refresh()
        self.base_target_link.refresh()
        self._refresh_bitrate_desc()
        self._refresh_explainer()
        if self.base_reference_summary is not None:
            self.base_reference_summary.refresh()

    def has_standard_changes(self, cfg: ClassifierConfig) -> bool:
        """기준점 입력 행 값이 주어진 설정과 다른지 반환

        - 슬라이더 행과 달리 기준점 행은 설정 병합 대상이 아니므로 행 입력값과 직접 비교
        """
        rows: dict[str, SettingRow | TunerSliderRow] = dict(self._standard_rows)
        return apply_setting_values(cfg, rows) != cfg

    def current_thresholds(self) -> ThresholdsConfig:
        """현재 슬라이더 입력값을 ThresholdsConfig로 반환"""
        return replace(
            self._base_thresholds,
            over_bitrate_ratio=self._rows["over_bitrate_ratio"].value(),
            low_bitrate_ratio=self._rows["low_bitrate_ratio"].value(),
            keyframe_interval_sec=self._rows["keyframe_interval_sec"].value(),
        )

    def current_savings(self) -> SavingsConfig:
        """현재 슬라이더 입력값을 반영한 SavingsConfig 반환"""
        basis = self.selection_basis_combo.currentData()
        return replace(
            self._base_savings,
            min_saved_mb=self._rows["min_saved_mb"].value(),
            min_mb_per_min=self._rows["min_mb_per_min"].value(),
            exempt_saved_mb=self._rows["exempt_saved_mb"].value(),
            selection_basis=str(basis) if basis is not None else self._base_savings.selection_basis,
        )

    def sync_from_config(
        self,
        thresholds: ThresholdsConfig,
        savings: SavingsConfig,
    ) -> None:
        """외부 설정 상태를 신호 방출 없이 모든 기준 행에 동기화"""
        self._debounce_timer.stop()
        self._syncing = True
        try:
            self._base_thresholds = thresholds
            self._base_savings = savings
            self._rows["over_bitrate_ratio"].set_value(thresholds.over_bitrate_ratio)
            self._rows["low_bitrate_ratio"].set_value(thresholds.low_bitrate_ratio)
            self._rows["keyframe_interval_sec"].set_value(thresholds.keyframe_interval_sec)
            self._rows["min_saved_mb"].set_value(savings.min_saved_mb)
            self._rows["min_mb_per_min"].set_value(savings.min_mb_per_min)
            self._rows["exempt_saved_mb"].set_value(savings.exempt_saved_mb)
            index = self.selection_basis_combo.findData(savings.selection_basis)
            if index >= 0:
                self.selection_basis_combo.setCurrentIndex(index)
            self._update_examples()
            self._update_reset_all_state()
        finally:
            self._syncing = False

    def restore_defaults(self) -> None:
        """23개 판별 기준을 모두 기본값으로 복원하고 즉시 변경 신호 방출"""
        if self._busy:
            return
        self._syncing = True
        try:
            # - 이후 조정이 엉뚱한 기준 위에 얹히지 않도록 기본값 사본도 함께 되돌림
            self._base_thresholds = DEFAULT_THRESHOLDS
            self._base_savings = DEFAULT_SAVINGS
            defaults = {
                "over_bitrate_ratio": DEFAULT_THRESHOLDS.over_bitrate_ratio,
                "low_bitrate_ratio": DEFAULT_THRESHOLDS.low_bitrate_ratio,
                "keyframe_interval_sec": DEFAULT_THRESHOLDS.keyframe_interval_sec,
                "min_saved_mb": DEFAULT_SAVINGS.min_saved_mb,
                "min_mb_per_min": DEFAULT_SAVINGS.min_mb_per_min,
                "exempt_saved_mb": DEFAULT_SAVINGS.exempt_saved_mb,
            }
            for key, value in defaults.items():
                self._rows[key].set_value(value)
            for key, row in self._standard_rows.items():
                if key == EXPECTED_BITRATE_ROW_KEY:
                    # - 표시 행은 저장 값이 없어 되돌릴 기본값도 없음. 화질 기준값이 곧 이 값
                    continue
                row.reset_to_default()
            self._update_examples()
            self._update_reset_all_state()
        finally:
            self._syncing = False
        # - 설정 창은 criteria_changed로 설정 사본과 저장을 한 번에 처리하므로 changed는 보내지 않음
        self.criteria_changed.emit(self.current_thresholds(), self.current_savings())

    def set_busy(self, busy: bool) -> None:
        """백그라운드 작업 중 기준 조작 잠금 전환"""
        self._busy = busy
        for row in self._rows.values():
            row.set_busy(busy)
        for row in self._standard_rows.values():
            row.setEnabled(not busy)
        self._update_reset_all_state()

    def _update_reset_all_state(self) -> None:
        has_custom = any(not row.is_default_value() for row in self._rows.values()) or any(
            not row.is_default_value() for row in self._standard_rows.values()
        )
        self.btn_reset_all.setEnabled((not self._busy) and has_custom)

    def _on_row_committed(self, immediate: bool) -> None:
        if self._syncing:
            return
        self._update_reset_all_state()
        if immediate:
            self._debounce_timer.stop()
            self._emit_criteria()
        else:
            self._debounce_timer.start()

    def _emit_criteria(self) -> None:
        if self._syncing or self._busy:
            return
        self.criteria_changed.emit(self.current_thresholds(), self.current_savings())

    def _on_standard_row_changed(self) -> None:
        if self._syncing or self._busy:
            return
        self._update_reset_all_state()
        self.changed.emit()

    def _current_encoder(self) -> str | None:
        """현재 목표 인코딩 방식. 예상 출력 비트레이트 환산 기준"""
        return self._config.encode.encode_codec or None

    def _current_codec_weights(self) -> CodecWeightsConfig:
        """현재 코덱 가중치 설정. 기준 영상 구역 요약의 코덱 단위 환산 기준"""
        return self._config.codec_weights

    def _current_base_codec(self) -> str:
        """현재 기준 코덱. 목표 비트레이트 행의 표시 단위 기준

        - 이 행은 설정 사본이 저장되기 전에도 사용자가 바로 바꿀 수 있으므로 입력 위젯 값을 기준으로 삼음
        """
        combo = cast("QComboBox", self._standard_rows[BASE_CODEC_ROW_KEY].value_widget)
        return str(combo.currentData())

    def _set_base_target_notice(self, text: str) -> None:
        """목표 비트레이트 행 아래에 코덱 단위 왕복 보정 안내 문구를 표시"""
        self._standard_rows[BASE_TARGET_KBPS_ROW_KEY].set_notice(text)

    def _current_base_target_kbps(self) -> float:
        """현재 목표 비트레이트. 예상 출력 비트레이트 환산 출발점

        - 이 행은 설정 사본이 저장되기 전에도 사용자가 바로 바꿀 수 있으므로 입력 위젯 값을 기준으로 삼음
        """
        spin = cast(
            "CustomIntegerSpinBox",
            self._standard_rows[BASE_TARGET_KBPS_ROW_KEY].value_widget,
        )
        return float(spin.value())

    def _on_selection_basis_changed(self) -> None:
        if self._syncing:
            return
        self._update_examples()
        self._update_reset_all_state()
        self.changed.emit()

    def _on_base_target_changed(self) -> None:
        """목표 비트레이트 행이 바뀌면 예상 출력 비트레이트 표시를 새 값으로 다시 맞춤

        - 허용 범위 문구도 이 값에 비례하므로 설명을 함께 다시 만듦
        """
        self.baseline_link.refresh()
        self._refresh_bitrate_desc()

    def _set_bitrate_notice(self, text: str) -> None:
        """예상 출력 비트레이트 행 아래에 보정 안내 문구를 표시"""
        self._standard_rows[EXPECTED_BITRATE_ROW_KEY].set_notice(text)

    def _refresh_bitrate_desc(self) -> None:
        """기준 영상 값이 바뀌면 기준 영상을 담은 두 행 설명을 다시 만듦

        - 예상 출력 비트레이트 행은 현재 인코더의 허용 범위까지 담으므로 함께 갱신
        """
        base_width = self._current_int(BASE_WIDTH_ROW_KEY)
        base_height = self._current_int(BASE_HEIGHT_ROW_KEY)
        base_fps = self._current_float(BASE_FPS_ROW_KEY)
        self._standard_rows[BASE_TARGET_KBPS_ROW_KEY].set_desc(base_target_kbps_desc(base_width, base_height, base_fps))
        desc = expected_bitrate_desc(
            self._current_encoder(),
            self._current_base_target_kbps(),
            base_width,
            base_height,
            base_fps,
        )
        self._standard_rows[EXPECTED_BITRATE_ROW_KEY].set_desc(desc, include_setting_key=False)

    def _current_int(self, key: str) -> int:
        """기준 행 입력 위젯의 정수 값 반환"""
        return int(cast("CustomIntegerSpinBox", self._standard_rows[key].value_widget).value())

    def _current_float(self, key: str) -> float:
        """기준 행 입력 위젯의 실수 값 반환"""
        return float(cast("QDoubleSpinBox", self._standard_rows[key].value_widget).value())

    def _update_examples(self) -> None:
        basis = self.selection_basis_combo.currentData()
        savings = replace(
            self._config.savings,
            selection_basis=str(basis) if basis is not None else self._config.savings.selection_basis,
        )
        cfg = replace(self._config, savings=savings)
        for row in self._rows.values():
            row.set_config(cfg)

    def apply_theme(self, palette: ThemePalette) -> None:
        """활성 테마 팔레트에 맞춰 상단 복원 버튼 아이콘 색상 갱신"""
        apply_inline_reset_button_icon(self.btn_reset_all, palette)
