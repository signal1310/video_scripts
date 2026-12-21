"""인코딩 탭 문구 모듈의 출력 형식 설명이 계열별 저장 규칙과 맞는지 검증"""

import unittest

from src.core.evaluation.quality_metrics import REFERENCE_ENCODE_FPS, REFERENCE_ENCODE_HEIGHT
from src.gui.settings.execution_texts import (
    REFERENCE_ENCODE_LABEL,
    SPEED_DESC,
    TOOLTIP_ARCHIVE_DIR,
    TOOLTIP_CODEC,
    TOOLTIP_OUTPUT_DIR,
    TOOLTIP_SPEED_DETECT,
    TOOLTIP_TAG_NAME,
    build_container_desc,
)

_H264_DESC: str = (
    "결과 파일의 형식입니다. 현재 목표 인코딩 방식의 계열 이름(H.264)을 기준으로 합니다. "
    "원본 형식 유지(기본): MP4, MOV, MKV 원본은 같은 형식으로 저장하고, 그 밖의 형식은 MP4로 저장합니다. "
    "MP4로 바뀌는 형식(원본 형식 유지일 때): AVI(인코딩 태그를 기록할 수 없음), WMV(H.264 코덱을 표준으로 담지 못함), "
    "FLV(인코딩 태그를 기록할 수 없음), WebM(H.264 코덱을 표준으로 담지 못함), TS(인코딩 태그를 기록할 수 없음). "
    "항상 MP4: 모든 결과를 MP4로 저장합니다. "
    "비트맵 자막(PGS, VobSub 등)이 있는 영상은 두 방식 모두 MKV로 저장합니다. MP4에 저장할 수 없기 때문입니다."
)
_HEVC_DESC: str = (
    "결과 파일의 형식입니다. 현재 목표 인코딩 방식의 계열 이름(HEVC)을 기준으로 합니다. "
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
            "결과 파일의 형식입니다. 현재 목표 인코딩 방식의 계열 이름(AV1)을 기준으로 합니다. "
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
        self.assertIn("모든 재생 기기에서 재생되는 것은 아닙니다", TOOLTIP_CODEC)
        self.assertNotIn("샤나", TOOLTIP_CODEC)

    def test_archive_and_output_tooltips_state_only_where_the_folders_are_created(self) -> None:
        """보관, 출력 폴더 툴팁이 기본값 문장 없이 폴더 이름의 뜻만 설명하는지 검증"""
        self.assertEqual(
            TOOLTIP_ARCHIVE_DIR,
            "원본 보관 후 교체일 때 원본을 옮겨 둘 폴더 이름입니다. 원본 영상과 같은 폴더 안에 만듭니다.",
        )
        self.assertEqual(
            TOOLTIP_OUTPUT_DIR,
            "별도 폴더에 저장할 때 결과를 모을 폴더 이름입니다. 작업 폴더 바로 아래에 만들고 원본의 하위 폴더 구조를 유지합니다.",
        )

    def test_tag_tooltip_renders_the_exact_limit_without_the_default_name(self) -> None:
        """태그 이름 툴팁이 최대 글자 수는 남기고 기본값 문장은 두지 않는지 검증"""
        self.assertEqual(
            TOOLTIP_TAG_NAME,
            "탐색기 태그 칸에 보이는 키워드입니다. 탐색기에서 검색하거나 묶어 볼 때 쓰입니다. "
            "공백을 뺀 1자 이상, 64자 이하이며 세미콜론(;)과 제어 문자는 쓸 수 없습니다. "
            "바꾸기 전에 쓴 이름으로 된 인코딩 기록도 계속 인식합니다.",
        )

    def test_speed_copy_assembles_the_reference_label_from_definition_constants(self) -> None:
        """기준 배속 설명과 자동 감지 툴팁이 기준 해상도와 FPS 상수로 만든 표기를 쓰는지 검증"""
        expected_label = f"{REFERENCE_ENCODE_HEIGHT}p {REFERENCE_ENCODE_FPS:g}fps"
        self.assertEqual(REFERENCE_ENCODE_LABEL, expected_label)
        self.assertIn(expected_label, SPEED_DESC)
        self.assertIn(expected_label, TOOLTIP_SPEED_DETECT)
        self.assertIn("옆의 시스템 자동 감지 버튼으로 추천값을 입력할 수 있습니다", SPEED_DESC)


if __name__ == "__main__":
    unittest.main(verbosity=2)
