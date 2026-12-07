"""범주 페이지의 고급, 기준 카드 생성 모듈

- 카드마다 수식 안내가 필요한 항목은 사용 가이드 판정 원리 앵커를 붙여 물음표 버튼을 둠
"""

from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QDoubleSpinBox, QVBoxLayout, QWidget

from src.core.config import (
    BASE_CODEC_CHOICES,
    DEFAULT_BASE_CODEC,
    DEFAULT_ENCODE_CODEC,
    BitrateModelConfig,
    CodecWeightsConfig,
    CuiConfig,
    DisplayConfig,
    EncodeConfig,
    ThresholdsConfig,
)
from src.core.encoder_specs import get_encode_codec_label
from src.core.evaluation.quality_metrics import reference_codec_weight
from src.core.messages import format_reference_video
from src.core.quality_target import BASELINE_CQ_MAX, BASELINE_CQ_MIN, format_cq_value
from src.core.resolution_tiers import (
    MAX_RESOLUTION_BASIS_BOX,
    MAX_RESOLUTION_BASIS_CHOICES,
    MAX_RESOLUTION_BASIS_PIXEL_AREA,
    MAX_RESOLUTION_BASIS_SHORT_SIDE,
    SCALE_ALGORITHM_CHOICES,
    SCALE_ALGORITHMS,
)
from src.gui.settings.base_bitrate_unit import (
    BaseTargetKbpsRow,
    codec_unit_kbps,
    reference_summary_text,
)
from src.gui.settings.baseline_bitrate_link import (
    BASE_CODEC_ROW_KEY,
    BASE_FPS_ROW_KEY,
    BASE_TARGET_KBPS_ROW_KEY,
    BASELINE_CQ_ROW_KEY,
    EXPECTED_BITRATE_ROW_KEY,
    QUALITY_STEP,
    bitrate_range_for_encoder,
)
from src.gui.settings.bitrate_explainer import (
    OUTPUT_CHIP_TEXT,
    QUALITY_CHIP_TEXT,
    BitrateExplainer,
    IntentGuide,
)
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.resolution_pair_editor import make_resolution_row
from src.gui.settings.setting_row import (
    CHIP_KIND_OUTPUT,
    CHIP_KIND_QUALITY,
    CHIP_TOOLTIPS,
    SettingRow,
    make_combo_row,
    make_float_spin_row,
    make_int_spin_row,
    make_percent_row,
)
from src.gui.settings.settings_group_card import SettingsGroupCard
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

HELP_TOOLTIP_TEMPLATE: str = "이 항목의 계산 원리를 사용 가이드 판정 원리 탭에서 엽니다."
SCALE_ALGORITHM_SETTING_TITLE: str = "크기 조절 방식"
# - 접힌 채 시작하는 `기준 영상` 구역 헤더의 풀이 툴팁. 구역 이름의 뜻을 처음 보는 사람에게 풀어 씀
REFERENCE_SECTION_TOOLTIP: str = (
    "기준 영상은 저화질/과화질 판정의 잣대로 삼는 영상입니다. "
    "여기서 정한 해상도, FPS, 코덱의 목표 비트레이트를 기준으로 삼아 모든 영상의 비트레이트가 "
    "낮은지 높은지 판단합니다. 인코딩 결과물이 아니라 판정 기준값입니다."
)
# - 선택지 툴팁의 예시 크기는 resolution_tiers의 계산 결과(2560x1080, 1080p 상한)와 같아야 함
MAX_RESOLUTION_BASIS_TOOLTIPS: dict[str, str] = {
    MAX_RESOLUTION_BASIS_SHORT_SIDE: (
        "짧은 변만 상한과 비교합니다. 2560x1080 영상을 1080p 상한에 맞출 때 짧은 변이 1080이라 "
        "크기를 그대로 두므로, 긴 변은 규격을 넘은 채로 남습니다."
    ),
    MAX_RESOLUTION_BASIS_PIXEL_AREA: (
        "규격의 화소 수(짧은 변 x 긴 변)를 상한으로 두고 모양을 유지해 줄입니다. "
        "2560x1080 영상은 1080p 화소 수에 맞춰 약 2216x932가 되며, 16:9가 아닌 영상도 모양이 그대로 남습니다."
    ),
    MAX_RESOLUTION_BASIS_BOX: (
        "16:9 규격 상자에 너비와 높이를 함께 맞춥니다. 2560x1080 영상은 상자 안에 들어가도록 "
        "1920x808로 줄어, 세 기준 중 출력 화소 수가 가장 작아집니다."
    ),
}


class _CardRowBuilder:
    def __init__(
        self,
        card: SettingsGroupCard,
        rows: dict[str, SettingRow],
        container: QVBoxLayout | None = None,
    ) -> None:
        self._rows = rows
        # - 카드 안 접이식 구역에 행을 넣을 때는 카드 대신 그 구역의 본문 레이아웃을 씀
        self._container: QVBoxLayout | SettingsGroupCard = container if container is not None else card

    def flt(
        self,
        cfg_cls: type[Any],
        attr: str,
        title: str,
        desc: str,
        step: float,
        decimals: int,
        unit: str = "",
        *,
        row_key: str,
    ) -> QDoubleSpinBox:
        return make_float_spin_row(
            self._rows,
            self._container,
            cfg_cls,
            attr,
            title,
            desc,
            step,
            decimals,
            unit,
            row_key=row_key,
        )

    def integer(
        self,
        cfg_cls: type[Any],
        attr: str,
        title: str,
        desc: str,
        step: int,
        unit: str = "",
        *,
        row_key: str,
    ) -> CustomIntegerSpinBox:
        return make_int_spin_row(
            self._rows,
            self._container,
            cfg_cls,
            attr,
            title,
            desc,
            step,
            unit,
            row_key=row_key,
        )

    def percent(
        self,
        cfg_cls: type[Any],
        attr: str,
        title: str,
        desc: str,
        step_percent: float,
        *,
        row_key: str,
    ) -> QDoubleSpinBox:
        return make_percent_row(
            self._rows,
            self._container,
            cfg_cls,
            attr,
            title,
            desc,
            step_percent,
            row_key=row_key,
        )

    def combo(
        self,
        cfg_cls: type[Any],
        attr: str,
        title: str,
        desc: str,
        choices: tuple[tuple[str, Any], ...],
        *,
        row_key: str,
    ) -> QComboBox:
        return make_combo_row(
            self._rows,
            self._container,
            cfg_cls,
            attr,
            title,
            desc,
            choices,
            row_key=row_key,
        )


def _card(
    rows: dict[str, SettingRow],
    icon_name: str,
    title: str,
    subtitle: str = "",
    *,
    help_anchor: str = "",
) -> tuple[SettingsGroupCard, _CardRowBuilder]:
    card = SettingsGroupCard(
        icon_name=icon_name,
        title=title,
        subtitle=subtitle,
        help_anchor=help_anchor,
        help_tooltip=HELP_TOOLTIP_TEMPLATE if help_anchor else "",
    )
    return card, _CardRowBuilder(card, rows)


def build_display_format_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """표 열의 소수점 자릿수와 FPS 정수 표기 방식 카드 생성"""
    card, b = _card(rows, "sliders", "표 서식", "소수점 자릿수, FPS 정수 표기")

    def _dec(attr: str, title: str, desc: str) -> CustomIntegerSpinBox:
        return b.integer(DisplayConfig, attr, title, desc, 1, "자리", row_key=f"display.{attr}")

    _dec(
        "fps_decimals",
        "FPS 소수점 자릿수",
        "FPS 열의 소수점 자릿수입니다. 예: 2자리면 29.97로 표시합니다.",
    )
    b.combo(
        DisplayConfig,
        "fps_trim_whole",
        "FPS 정수 표기 방식",
        "FPS가 정수일 때 30 또는 30.00 중 표기를 고릅니다.",
        (
            ("정수 생략 (30)", True),
            ("고정 (30.00)", False),
        ),
        row_key="display.fps_trim_whole",
    )
    _dec(
        "duration_decimals",
        "길이(초) 소수점 자릿수",
        "길이(초) 열의 소수점 자릿수입니다. 예: 1자리면 125.4로 표시합니다.",
    )
    _dec(
        "ratio_decimals",
        "BR 비율 소수점 자릿수",
        "BR 비율 열의 소수점 자릿수입니다. 예: 2자리면 1.35로 표시합니다.",
    )
    _dec(
        "keyframe_decimals",
        "키프레임 간격 소수점 자릿수",
        "키프레임 간격 열의 소수점 자릿수입니다.",
    )
    _dec(
        "size_decimals",
        "현재 용량 소수점 자릿수",
        "현재 용량 열의 소수점 자릿수입니다.",
    )
    _dec(
        "after_size_decimals",
        "예상 용량 소수점 자릿수",
        "예상 용량 열의 소수점 자릿수입니다.",
    )
    _dec(
        "saved_size_decimals",
        "예상 절약 소수점 자릿수",
        "예상 절약 열의 소수점 자릿수입니다.",
    )
    return card


def build_scale_algorithm_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """축소 보간 방식을 고르는 고급 카드 생성

    - 선택지 항목마다 보간 방식의 특성과 트레이드오프를 툴팁으로 붙임
    """
    card, b = _card(
        rows,
        "minimize-2",
        "해상도 축소 보간",
        "축소할 때 쓰는 보간 방식",
    )
    combo = b.combo(
        EncodeConfig,
        "scale_algorithm",
        SCALE_ALGORITHM_SETTING_TITLE,
        "해상도 축소와 화질 분석, 화질 비교에 같은 보간 방식을 씁니다. "
        "방식을 바꾸면 기존 화질 분석 결과를 다시 재야 하므로 다음 분석에서 새로 잽니다. "
        "기본값은 FFmpeg 기본값과 같은 bicubic입니다.",
        SCALE_ALGORITHM_CHOICES,
        row_key="analysis.encode.scale_algorithm",
    )
    for index, algorithm in enumerate(SCALE_ALGORITHMS):
        combo.setItemData(index, algorithm.tooltip, Qt.ItemDataRole.ToolTipRole)
    return card


def build_max_resolution_basis_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """최대 해상도 상한을 비교하는 기준을 고르는 고급 카드 생성

    - 세 기준은 세로가 긴 초광각, 여백이 있는 영상처럼 16:9 박스와 모양이 다른 원본에서 출력 크기가 갈림
    """
    card, b = _card(
        rows,
        "maximize-2",
        "해상도 상한",
        "최대 해상도를 판단할 때 쓰는 기준",
    )
    combo = b.combo(
        EncodeConfig,
        "max_resolution_basis",
        "최대 해상도 기준",
        "최대 해상도는 화면 여백을 잘라낸 뒤 실제로 보이는 그림을 비교합니다. 그 그림의 어느 크기를 "
        "상한과 견줄지 고르는 설정입니다. 예를 들어 1080p 상한의 2560x1080 영상은 기준에 따라 결과 크기가 "
        "달라지며, 선택지마다 그 크기를 설명해 두었습니다.",
        MAX_RESOLUTION_BASIS_CHOICES,
        row_key="analysis.encode.max_resolution_basis",
    )
    for index, (_label, value) in enumerate(MAX_RESOLUTION_BASIS_CHOICES):
        combo.setItemData(index, MAX_RESOLUTION_BASIS_TOOLTIPS[value], Qt.ItemDataRole.ToolTipRole)
    return card


def build_frame_threshold_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """축소 후보 판정 기준과 검은 여백 무시 면적 상한 카드 생성"""
    card, b = _card(
        rows,
        "analyze",
        "화질 분석 및 여백 기준",
        "축소 후보 판정 점수, 여백 무시 기준",
        help_anchor="frame-analysis",
    )
    b.flt(
        EncodeConfig,
        "roundtrip_vmaf_threshold",
        "축소 후보 VMAF 기준",
        "왕복 화질 점수가 이 값 이상인 가장 낮은 해상도를 축소 후보로 정합니다. "
        "낮출수록 더 많이 줄이지만 화질 차이가 커질 수 있습니다. 기본값은 98.0점입니다.",
        0.1,
        1,
        "점",
        row_key="analysis.encode.roundtrip_vmaf_threshold",
    )
    b.flt(
        EncodeConfig,
        "roundtrip_ssim_threshold",
        "축소 후보 SSIM 기준",
        "VMAF를 쓸 수 없을 때 대신 쓰는 구조 유사도 기준입니다. 1에 가까울수록 원본과 비슷합니다. "
        "기본값은 0.996입니다.",
        0.001,
        3,
        row_key="analysis.encode.roundtrip_ssim_threshold",
    )
    b.percent(
        EncodeConfig,
        "active_area_no_bars_ratio",
        "화면 여백 무시 면적 상한",
        "화면 여백을 잘라낸 활성 화면이 원본 면적에서 차지하는 비율이 이 값 이상이면 "
        "여백이 없는 영상으로 보고 잘라내지 않습니다. 기본값은 90 %입니다.",
        1,
        row_key="analysis.encode.active_area_no_bars_ratio",
    )
    return card


def base_target_kbps_desc(base_width: int, base_height: int, base_fps: float) -> str:
    """목표 비트레이트 행 설명 생성(현재 기준 영상의 해상도와 FPS를 그대로 담음)

    - 기준 영상 값이 바뀌면 문구의 기준 영상도 함께 바뀌어야 하므로 값에서 문장을 만듦
    - 해상도 규격별 최대 비트레이트 상한은 기본 기준으로 계산한 고정값이라 이 값과 따로 움직임을 밝힘
    """
    reference = format_reference_video(base_width, base_height, base_fps)
    return (
        f"기준 영상({reference})이 화질 기준값 수준의 화질을 "
        "내기에 충분하다고 보는 비트레이트입니다. "
        "원본 코덱 기준 저화질 보호 판정과 화질 기준값 환산의 출발점이라, 올리면 최적 비트레이트가 커져 "
        "저화질 보호 대상이 늘고 내리면 줄어듭니다. "
        "예상 출력 비트레이트는 이 값을 화질 기준값과 인코더에 맞춰 환산한 값입니다. "
        "해상도 규격별 최대 비트레이트 상한은 기본 기준으로 계산한 고정값이라 이 값을 따르지 않습니다."
    )


def expected_bitrate_desc(
    encoder: str | None,
    base_target_kbps: float,
    base_width: int,
    base_height: int,
    base_fps: float,
) -> str:
    """예상 출력 비트레이트 행 설명 생성(현재 인코더의 허용 범위와 기준 영상을 담음)

    - 숫자는 기준 영상에 대한 대표값이며 실제 출력은 영상 내용에 따라 달라진다는 점을 밝힘
    - 화질 기준값 범위가 고정이라 허용 범위는 인코더와 목표 비트레이트로만 달라짐
    """
    low, high = bitrate_range_for_encoder(encoder, base_target_kbps)
    reference = format_reference_video(base_width, base_height, base_fps)
    return (
        f"지금 화질 기준값과 목표 인코딩 방식({get_encode_codec_label(encoder or DEFAULT_ENCODE_CODEC)}), "
        f"목표 비트레이트로 기준 영상({reference})을 인코딩할 때의 예상 출력 비트레이트입니다. "
        "기준 영상에 대한 대표값이라 실제 비트레이트는 영상 내용에 따라 달라집니다. "
        f"화질 기준값은 {format_cq_value(BASELINE_CQ_MIN)}~{format_cq_value(BASELINE_CQ_MAX)} 범위라 "
        "입력할 수 있는 비트레이트 범위는 인코더마다 다르며, "
        f"지금 목표 인코딩 방식에서는 {low:,}~{high:,} kbps입니다. "
        "화질 기준값과 같은 설정을 kbps로 보여 주는 값이라, 여기서 바꾼 값은 화질 기준값에 반영됩니다. "
        f"화살표, 휠, 방향키로 조절하면 화질 기준값 눈금({QUALITY_STEP:g} 단위)만큼 함께 움직입니다."
    )


def build_bitrate_base_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """화질 기준값, 예상 출력 비트레이트와 기준 영상(코덱, 해상도, FPS, 목표 비트레이트) 카드 생성

    - 화질 기준값과 예상 출력 비트레이트는 같은 설정을 다른 단위로 보여 주는 두 행이며 저장 값은 화질 기준값 하나
    - 기준 영상 네 값은 저화질 보호 판정과 모델 환산의 출발점이라 `기준 영상` 구역에 두고,
      접힌 줄에 요약을 보여 주며 헤더 툴팁으로 구역의 뜻을 풀어 씀
    - 카드 맨 위 의도 안내와 두 품질 행 아래 해설 상자는 세 숫자 체계를 화면 안에서 풀어 주며 쉬운 설명을 따름
    """
    card, b = _card(
        rows,
        "gauge",
        "비트레이트 기준점",
        "모든 비트레이트 계산의 출발점",
        help_anchor="optimal-bitrate",
    )
    b.flt(
        EncodeConfig,
        "baseline_cq",
        "화질 기준값",
        "인코딩할 때 목표로 삼는 화질 기준값입니다. 다른 프로그램의 CQ(NVENC), CRF(x264, x265)에 해당합니다. "
        "낮을수록 고화질이며, 같은 값이어도 인코더에 따라 결과 크기와 화질이 다릅니다. "
        "목표 비트레이트를 이 값에 맞춰 환산합니다. 기본값은 22.0입니다.",
        QUALITY_STEP,
        2,
        row_key=BASELINE_CQ_ROW_KEY,
    )
    rows[BASELINE_CQ_ROW_KEY].set_chip(QUALITY_CHIP_TEXT, CHIP_TOOLTIPS[CHIP_KIND_QUALITY], CHIP_KIND_QUALITY)

    bitrate_spin = CustomIntegerSpinBox(
        minimum=0,
        maximum=1,
        value=0,
        wheel_requires_focus=True,
        # - 범위 밖 값을 입력하고 Enter나 포커스 이탈을 해도 확정 신호가 오도록 입력을 넓게 받음
        #   (범위 보정과 안내는 화질 기준값 연동이 확정 시점에 처리)
        lenient_input=True,
    )
    bitrate_spin.setSuffix(" kbps")
    bitrate_spin.setFixedWidth(108)
    # - 표시 행이라 기본값 비교 대상이 없어(항상 기본값) 복원 버튼은 숨김
    default_model = BitrateModelConfig()
    bitrate_desc = expected_bitrate_desc(
        DEFAULT_ENCODE_CODEC,
        default_model.base_target_kbps,
        default_model.base_width,
        default_model.base_height,
        default_model.base_fps,
    )
    bitrate_row = SettingRow(
        key=EXPECTED_BITRATE_ROW_KEY,
        title="예상 출력 비트레이트",
        desc=bitrate_desc,
        editor=bitrate_spin,
        default_val=None,
        unit="kbps",
    )
    rows[EXPECTED_BITRATE_ROW_KEY] = bitrate_row
    # - 표시 전용 행이라 저장 키를 툴팁에 넣지 않고, 값의 뜻과 기준 영상만 설명
    bitrate_row.set_desc(bitrate_desc, include_setting_key=False)
    bitrate_row.set_chip(OUTPUT_CHIP_TEXT, CHIP_TOOLTIPS[CHIP_KIND_OUTPUT], CHIP_KIND_OUTPUT)
    card.add_row(bitrate_row)

    # - 두 품질 행 아래에서 세 숫자 체계를 현재 값으로 풀어 주는 해설 상자. 문구는 패널이 채움
    explainer = BitrateExplainer()
    explainer.setVisible(False)
    card.add_row(explainer)

    # - 기준 영상 값은 카드 안 접이식 구역에 모으고, 구역 헤더 요약은 기준 영상 값으로 채움
    section = CollapsibleSection(
        title="기준 영상",
        is_expanded=False,
        summary=reference_summary_text(
            codec=DEFAULT_BASE_CODEC,
            width=default_model.base_width,
            height=default_model.base_height,
            fps=default_model.base_fps,
            kbps=codec_unit_kbps(
                default_model.base_target_kbps,
                reference_codec_weight(CodecWeightsConfig(), DEFAULT_BASE_CODEC),
            ),
        ),
    )
    basis_host = QWidget()
    section.set_header_tooltip(REFERENCE_SECTION_TOOLTIP)
    basis_layout = QVBoxLayout(basis_host)
    basis_layout.setContentsMargins(0, 0, 0, 0)
    basis_layout.setSpacing(0)
    section.add_widget(basis_host)
    basis = _CardRowBuilder(card, rows, basis_layout)
    codec_combo = basis.combo(
        BitrateModelConfig,
        "base_codec",
        "코덱",
        "기준 영상이 어떤 코덱인지 고릅니다. 목표 비트레이트를 이 코덱 단위로 보여 줄 뿐, 저화질 보호 판정과 "
        "저장되는 값은 바뀌지 않습니다.",
        BASE_CODEC_CHOICES,
        row_key=BASE_CODEC_ROW_KEY,
    )
    # - 처음 화면 요약과 복원 기본값이 같은 코덱을 가리키도록 기본 코덱을 골라 둠
    codec_combo.setCurrentIndex(codec_combo.findData(DEFAULT_BASE_CODEC))
    # - 너비와 높이는 저장 키가 둘이지만 화면에서는 한 행에서 함께 받아 순서를 코덱 다음으로 둠
    make_resolution_row(
        rows,
        basis_layout,
        "해상도",
        "비트레이트 모델이 기준으로 삼는 해상도입니다. 영상마다 이 해상도와 화면 면적을 비교해 "
        "필요한 비트레이트를 환산하므로, 바꾸면 같은 영상의 저화질 보호 판정과 예상 용량이 함께 달라집니다.",
        "해상도 높이(아래 값)를 바꾸면 너비와 곱한 화면 면적이 달라져 같은 영상의 판정과 예상 용량이 함께 달라집니다.",
    )
    basis.flt(
        BitrateModelConfig,
        "base_fps",
        "FPS",
        "비트레이트 모델이 기준으로 삼는 FPS입니다. 이보다 프레임이 많은 영상은 비트레이트가 더 필요하다고 보정하며 "
        "미세한 차이는 무시합니다. 바꾸면 프레임이 많은 영상의 판정과 예상 용량이 함께 달라집니다.",
        1.0,
        1,
        "fps",
        row_key=BASE_FPS_ROW_KEY,
    )
    # - 목표 비트레이트는 저장 값이 코덱 중립 단위라 화면에 고른 코덱 단위로 환산해 보여 줌
    target_row = BaseTargetKbpsRow(
        "목표 비트레이트",
        base_target_kbps_desc(default_model.base_width, default_model.base_height, default_model.base_fps),
        codec=DEFAULT_BASE_CODEC,
    )
    rows[BASE_TARGET_KBPS_ROW_KEY] = target_row
    basis_layout.addWidget(target_row)
    card.add_row(section)

    # - 카드 맨 위에서 목적에 맞는 입력칸으로 안내. 버튼은 해당 행 입력칸으로 포커스를 옮김
    intent = IntentGuide(
        bitrate_spin,
        target_row.display_spin,
        expand_target=lambda: section.set_expanded(True),
    )
    intent.setVisible(False)
    card.insert_row(0, intent)
    return card


def build_console_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """콘솔 표 파일명 최대 길이 카드 생성"""
    card, b = _card(rows, "file-text", "콘솔 출력", "")
    b.integer(
        CuiConfig,
        "filename_maxlen",
        "콘솔 파일명 최대 길이",
        "주피터 노트북과 터미널 표에서 파일명 열에 보여 줄 최대 글자 수입니다. "
        "이보다 긴 이름은 끝을 말줄임표로 줄여 보여 줍니다.",
        5,
        "자",
        row_key="cui.filename_maxlen",
    )
    return card


def build_criteria_margin_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """동급 코덱, 10비트 SDR 과화질 여유와 코덱 전환 최소 배수 카드 생성"""
    card, b = _card(
        rows,
        "sliders",
        "판별 여유 및 코덱 전환",
        "판정 경계를 넓히는 여유값",
        help_anchor="ratio",
    )
    b.flt(
        ThresholdsConfig,
        "same_or_better_codec_over_margin",
        "동급 코덱 과화질 여유",
        "원본 코덱이 목표 코덱 이상의 압축 성능이면 다시 인코딩할 때 세대 손실이 생기므로 "
        "과화질 판정 상한에 이 값을 더합니다. 기본값은 0.15배입니다.",
        0.01,
        2,
        "배",
        row_key="analysis.thresholds.same_or_better_codec_over_margin",
    )
    b.flt(
        ThresholdsConfig,
        "ten_bit_sdr_over_margin",
        "10비트 SDR 과화질 여유",
        "비-HDR 10비트 영상은 8비트 영상보다 색 계조와 세부 표현의 여유가 커서 다시 압축할 때 그 차이가 눈에 띌 수 있습니다. "
        "그래서 과화질 판정 상한에 이 값을 더합니다. H.264로 인코딩할 때만 재생 호환성을 위해 8비트로 내리고, "
        "HEVC나 AV1로 인코딩하면 10비트를 그대로 유지합니다. 기본값은 0.10배입니다.",
        0.01,
        2,
        "배",
        row_key="analysis.thresholds.ten_bit_sdr_over_margin",
    )
    b.flt(
        ThresholdsConfig,
        "codec_upgrade_min_gain_ratio",
        "코덱 전환 최소 압축 성능 배수",
        "원본 코덱의 압축 성능이 목표 코덱보다 이 배수 이상 낮을 때만 코덱 전환 인코딩 대상으로 봅니다. "
        "기본값은 1.25배입니다.",
        0.05,
        2,
        "배",
        row_key="analysis.thresholds.codec_upgrade_min_gain_ratio",
    )
    return card


def build_codecs_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """코덱별 압축 가중치 카드 생성, 기준은 H.264 대비 상대 비율"""
    card, b = _card(
        rows,
        "film",
        "코덱별 압축 가중치",
        "H.264 대비 상대 비율",
        help_anchor="optimal-bitrate",
    )
    b.flt(
        CodecWeightsConfig,
        "av1",
        "AV1 코덱 가중치",
        "AV1은 H.264보다 적은 데이터로 같은 화질을 담습니다. 기준선(최적 BR)을 이 비율로 낮춰 계산하며, "
        "예를 들어 0.65이면 H.264 기준의 65%만 있어도 충분하다고 봅니다.",
        0.05,
        2,
        "배",
        row_key="analysis.codec_weights.av1",
    )
    b.flt(
        CodecWeightsConfig,
        "hevc_vp9",
        "HEVC / VP9 코덱 가중치",
        "HEVC(H.265)와 VP9도 H.264보다 압축 성능이 좋아 더 낮은 비트레이트에서 같은 화질을 냅니다. "
        "값이 작을수록 이 코덱 영상의 기준선(최적 BR)이 낮아집니다.",
        0.05,
        2,
        "배",
        row_key="analysis.codec_weights.hevc_vp9",
    )
    b.flt(
        CodecWeightsConfig,
        "h264",
        "H.264 코덱 가중치",
        "다른 코덱 가중치를 비교하는 기준값입니다. 나머지 값이 모두 H.264 대비 상대 비율이므로 "
        "보통 1.00 그대로 두는 것을 권장합니다.",
        0.05,
        2,
        "배",
        row_key="analysis.codec_weights.h264",
    )
    b.flt(
        CodecWeightsConfig,
        "legacy",
        "구형 코덱 가중치",
        "MPEG-4, WMV 같은 구형 코덱은 같은 화질에 H.264보다 더 많은 데이터가 필요합니다. "
        "값이 클수록 이 영상의 기준선(최적 BR)이 높아져, 화질이 낮은데도 과화질로 오해하는 일을 막습니다.",
        0.05,
        2,
        "배",
        row_key="analysis.codec_weights.legacy",
    )
    return card


def build_scaling_card(rows: dict[str, SettingRow]) -> SettingsGroupCard:
    """해상도 면적, FPS 스케일링 지수와 키프레임 인코딩 용량 증가율 카드 생성"""
    card, b = _card(
        rows,
        "bar-chart",
        "스케일링 지수 및 키프레임 보정",
        "면적, FPS 비선형 보정",
        help_anchor="size",
    )
    b.flt(
        BitrateModelConfig,
        "area_scaling_exponent",
        "해상도 면적 스케일링 지수",
        "화면이 4배(예: 1080p에서 4K) 커져도 이웃한 픽셀이 비슷해 필요한 비트레이트는 4배보다 적게 늘어납니다. "
        "1에 가까울수록 면적에 비례해 늘고, 작을수록 완만하게 늘어납니다.",
        0.01,
        2,
        row_key="analysis.bitrate_model.area_scaling_exponent",
    )
    b.flt(
        BitrateModelConfig,
        "fps_scaling_exponent",
        "FPS 보정 지수",
        "프레임이 2배(30fps에서 60fps)가 돼도 앞뒤 프레임이 서로 비슷해 비트레이트가 2배까지는 필요하지 않습니다. "
        "1에 가까울수록 프레임 수에 비례해 늘어납니다.",
        0.01,
        2,
        row_key="analysis.bitrate_model.fps_scaling_exponent",
    )
    b.flt(
        ThresholdsConfig,
        "keyframe_1s_increase_rate",
        "키프레임 인코딩 용량 증가율",
        "키프레임 간격이 긴 영상을 1초 간격으로 인코딩하면 온전한 프레임이 늘어 용량이 조금 커집니다. "
        "그 증가 폭의 상한 비율로 예상 용량 계산에 쓰이며, 예를 들어 0.06이면 최대 6% 늘어납니다.",
        0.01,
        2,
        "배",
        row_key="analysis.thresholds.keyframe_1s_increase_rate",
    )
    return card
