"""FFmpeg가 거부하는 원본 색 태그를 다루는 모듈

- ffprobe가 보고하는 색 이름과 인코더 옵션이 받는 이름이 다르거나, 규격의 예약 값이라 옵션과 swscale이 거부하는 값이 있음
- 인코더 옵션 인자는 이름을 바꾸거나 빼고, 필터 그래프는 원색과 전달 특성 태그를 `unknown`으로 재설정해 변환 실패를 피함
"""

# - 필터 그래프 맨 앞에 두는 태그 재설정. 값이 `reserved`인 원본은 swscale이 변환을 거부(-129)하므로 `unknown`으로 바꿈
# - 원색과 전달 특성은 같은 크기와 같은 색 영역의 변환에서 쓰이지 않으므로 SDR 결과 픽셀은 같음
RESET_COLOR_TAGS_FILTER: str = "setparams=color_primaries=unknown:color_trc=unknown"
# - 값이 아예 전달 불가한 색 이름. 인자에서 뺌
COLOR_VALUES_REJECTED_BY_ENCODER: frozenset[str] = frozenset({"reserved"})
# - ffprobe 이름 -> 인코더 옵션 이름. 같은 값을 다르게 부르는 항목만 둠
_ENCODER_COLOR_ALIASES: dict[str, dict[str, str]] = {
    "-color_trc": {"bt470m": "gamma22", "bt470bg": "gamma28"},
    "-colorspace": {"gbr": "rgb"},
}


def encoder_color_value(flag: str, value: str) -> str:
    """인코더 색 옵션에 넘길 값. 전달 불가한 값이면 빈 문자열(인자에서 뺌)"""
    normalized = value.strip().lower()
    if not normalized or normalized in COLOR_VALUES_REJECTED_BY_ENCODER:
        return ""
    return _ENCODER_COLOR_ALIASES.get(flag, {}).get(normalized, normalized)


def has_rejected_color_tags(primaries: str, transfer: str) -> bool:
    """원색이나 전달 특성이 필터(swscale)가 거부하는 값인지"""
    return any(
        value.strip().lower() in COLOR_VALUES_REJECTED_BY_ENCODER for value in (primaries, transfer)
    )
