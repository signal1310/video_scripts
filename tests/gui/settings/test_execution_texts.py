"""인코딩 탭 문구 모듈의 출력 형식 설명이 계열별 저장 규칙과 맞는지 검증"""

import unittest

from src.gui.settings.execution_texts import (
    TOOLTIP_CODEC,
    TOOLTIP_COMPAT_LEVEL,
    build_container_desc,
)

_H264_DESC: str = (
    "결과 파일의 형식입니다. 현재 목표 인코딩 방식(H.264) 기준입니다. "
    "원본 형식 유지(기본): MP4, MOV, MKV 원본은 같은 형식으로 저장하고, 그 밖의 형식은 MP4로 저장합니다. "
    "MP4로 바뀌는 형식(원본 형식 유지일 때): AVI(인코딩 태그를 기록할 수 없음), WMV(H.264 코덱을 표준으로 담지 못함), "
    "FLV(인코딩 태그를 기록할 수 없음), WebM(H.264 코덱을 표준으로 담지 못함), TS(인코딩 태그를 기록할 수 없음). "
    "항상 MP4: 모든 결과를 MP4로 저장합니다. "
    "비트맵 자막(PGS, VobSub 등)이 있는 영상은 두 방식 모두 MKV로 저장합니다. MP4에 저장할 수 없기 때문입니다."
)
_HEVC_DESC: str = (
    "결과 파일의 형식입니다. 현재 목표 인코딩 방식(HEVC) 기준입니다. "
    "원본 형식 유지(기본): MP4, MOV, MKV 원본은 같은 형식으로 저장하고, 그 밖의 형식은 MP4로 저장합니다. "
    "MP4로 바뀌는 형식(원본 형식 유지일 때): AVI(HEVC 코덱을 표준으로 담지 못함), WMV(HEVC 코덱을 표준으로 담지 못함), "
    "FLV(HEVC 코덱을 표준으로 담지 못함), WebM(HEVC 코덱을 표준으로 담지 못함), TS(인코딩 태그를 기록할 수 없음). "
    "항상 MP4: 모든 결과를 MP4로 저장합니다. "
    "비트맵 자막(PGS, VobSub 등)이 있는 영상은 두 방식 모두 MKV로 저장합니다. MP4에 저장할 수 없기 때문입니다."
)


class BuildContainerDescTests(unittest.TestCase):
    """계열별 출력 형식 설명 문장을 검증. H.264와 HEVC 문장은 규칙 도입 전 문장과 같아야 함"""

    def test_h264_sentence_is_unchanged_from_the_fixed_text(self) -> None:
        """H.264 설명이 계열 표에서 만든 값과 기존 문장이 같은지 검증"""
        self.assertEqual(build_container_desc("h264"), _H264_DESC)

    def test_hevc_sentence_is_unchanged_from_the_fixed_text(self) -> None:
        """HEVC 설명이 계열 표에서 만든 값과 기존 문장이 같은지 검증"""
        self.assertEqual(build_container_desc("hevc"), _HEVC_DESC)

    def test_av1_sentence_lists_mp4_and_mkv_as_kept_formats(self) -> None:
        """AV1은 MP4, MKV를 유지하고 나머지는 코덱 사유와 함께 MP4로 저장한다고 안내하는지 검증"""
        desc = build_container_desc("av1")
        self.assertEqual(
            desc,
            "결과 파일의 형식입니다. 현재 목표 인코딩 방식(AV1) 기준입니다. "
            "원본 형식 유지(기본): MP4, MKV 원본은 같은 형식으로 저장하고, 그 밖의 형식은 MP4로 저장합니다. "
            "MP4로 바뀌는 형식(원본 형식 유지일 때): MOV(AV1 코덱을 표준으로 담지 못함), "
            "AVI(AV1 코덱을 표준으로 담지 못함), WMV(AV1 코덱을 표준으로 담지 못함), "
            "FLV(AV1 코덱을 표준으로 담지 못함), WebM(AV1 코덱을 표준으로 담지 못함), "
            "TS(AV1 코덱을 표준으로 담지 못함). "
            "항상 MP4: 모든 결과를 MP4로 저장합니다. "
            "비트맵 자막(PGS, VobSub 등)이 있는 영상은 두 방식 모두 MKV로 저장합니다. MP4에 저장할 수 없기 때문입니다.",
        )
        self.assertNotIn("확인합니다", desc)

    def test_unknown_family_still_defers_the_rule(self) -> None:
        """표에 없는 계열은 원본 형식 목록을 지어내지 않고 확인하지 않았다고만 안내하는지 검증"""
        desc = build_container_desc("unknown_family")
        self.assertIn("확인하지 않았습니다", desc)
        self.assertNotIn("MP4, MKV 원본은 같은 형식으로", desc)

    def test_codec_tooltip_names_the_speed_row_it_controls(self) -> None:
        """목표 인코딩 방식 툴팁이 행 이름과 같은 기준 인코딩 배속을 가리키는지 검증"""
        self.assertIn("기준 인코딩 배속", TOOLTIP_CODEC)
        self.assertNotIn("1080p 예상 배속", TOOLTIP_CODEC)

    def test_codec_tooltip_explains_gpu_and_cpu_av1_and_the_hevc_default(self) -> None:
        """툴팁이 기본 HEVC, GPU NVENC와 CPU SVT-AV1의 차이를 풀어 쓰는지 검증"""
        for phrase in (
            "기본값은 HEVC (NVENC GPU)",
            "AV1 (NVENC GPU, RTX 40+)",
            "AV1 (CPU SVT-AV1)",
            "그래픽 카드",
            "CPU가 직접 처리",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, TOOLTIP_CODEC)

    def test_codec_tooltip_does_not_promise_device_support(self) -> None:
        """툴팁이 시험 실패 인코더 숨김과 재생 기기 지원 미보장을 알리는지 검증"""
        self.assertIn("시험 인코딩에 실패한 인코더는 목록에 나타나지 않으며", TOOLTIP_CODEC)
        self.assertIn("모든 재생 기기에서 재생된다는 뜻은 아닙니다", TOOLTIP_CODEC)
        self.assertNotIn("샤나", TOOLTIP_CODEC)

    def test_compat_tooltip_explains_device_support_without_shana_claim(self) -> None:
        """호환성 기준 툴팁이 재생 기기 지원, 자동 레벨, 보정 역할을 쓰고 샤나 동등 주장을 빼는지 검증"""
        for phrase in (
            "재생 기기가 감당해야 하는 기준",
            "자동(기본)은 영상의 해상도와 프레임레이트에 맞는 레벨을 인코더가 고릅니다.",
            "레벨을 6.2로 고정해 높은 비트레이트를 허용",
            "자동 설정에 가까운 용량을 내는",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, TOOLTIP_COMPAT_LEVEL)
        self.assertNotIn("샤나", TOOLTIP_COMPAT_LEVEL)
        self.assertNotIn("같은 결과를 냅니다", TOOLTIP_COMPAT_LEVEL)

    def test_compat_tooltip_does_not_promise_every_vr_player_supports_62(self) -> None:
        """모든 VR 재생기가 6.2를 지원한다고 단정하지 않고 기기 확인을 권하는지 검증"""
        self.assertIn("모든 VR 재생기가 6.2를 지원한다고 보장할 수는 없으므로", TOOLTIP_COMPAT_LEVEL)
        self.assertIn("확인해 주십시오", TOOLTIP_COMPAT_LEVEL)


if __name__ == "__main__":
    unittest.main(verbosity=2)
