"""용어 사전의 인코딩 설명이 실제 동작(요약 탭에서 시작한 뒤 인코딩)과 맞고 예전 문장이 남지 않았는지 검증"""

import re
import unittest

from src.core.messages import LABEL_FULL_FRAME_CELL
from src.core.resolution_tiers import (
    MAX_RESOLUTION_BASIS_BOX,
    MAX_RESOLUTION_BASIS_PIXEL_AREA,
    MAX_RESOLUTION_BASIS_SHORT_SIDE,
    RESOLUTION_TIER_BY_KEY,
    max_resolution_dimensions,
)
from src.gui.help.glossary_data import GLOSSARY_TERMS
from src.gui.settings.execution_texts import TOOLTIP_PRECISE_TIME_BUDGET
from src.gui.table.frame_analysis_columns import (
    ACTIVE_FRAME_FULL_TEXT,
    ACTIVE_FRAME_HDR_TEXT,
    ACTIVE_FRAME_KEEP_FULL_TEXT,
    CROP_REVIEW_TEXT,
)
from tests.tools._retired_terms import load_retired_terms

_OLD_SENTENCE: str = "실제 인코딩은 아직 실행하지 않습니다"
_NEW_SENTENCE: str = "인코딩 창 요약 탭에서 시작한 뒤 실제로 인코딩합니다."


class GlossaryReencodeDescriptionTests(unittest.TestCase):
    """인코딩 용어 설명 문장을 검증"""

    def test_no_term_text_keeps_internal_plan_numbers(self) -> None:
        """용어 이름, 설명, 검색어에 닫힌 계획의 내부 번호가 남지 않았는지 검증"""
        pattern = re.compile(r"결정\s*\d|\(6[a-z]\)")
        for term in GLOSSARY_TERMS:
            texts = (
                term.term,
                term.desc,
                term.example,
                term.keywords,
                *(value.name for value in term.values),
                *(value.meaning for value in term.values),
            )
            with self.subTest(term=term.term):
                self.assertFalse(any(pattern.search(text) for text in texts))

    def test_reencode_term_describes_the_summary_start_then_encode_flow(self) -> None:
        """인코딩 용어 설명이 요약 탭에서 시작한 뒤 실제로 인코딩한다고 적는지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "인코딩")
        self.assertIn(_NEW_SENTENCE, term.desc)

    def test_no_term_keeps_the_old_not_yet_running_sentence(self) -> None:
        """예전 설명 문장이 어떤 용어에도 남아 있지 않은지 검증"""
        self.assertFalse(any(_OLD_SENTENCE in term.desc for term in GLOSSARY_TERMS))

    def test_frame_analysis_terms_are_registered(self) -> None:
        """화질 분석, 활성 화면, 축소 후보, VMAF 용어와 VR 보호 설명이 있는지 검증"""
        terms = {term.term: term for term in GLOSSARY_TERMS}
        for name in ("화질 분석", "활성 화면", "축소 후보", "VMAF"):
            self.assertIn(name, terms)
        vr_value = next(value for value in terms["활성 화면"].values if value.name == "VR 보호")
        self.assertIn("축소 후보는 정상 측정", vr_value.meaning)
        failed_value = next(value for value in terms["활성 화면"].values if value.name == "감지 실패")
        self.assertIn("읽지 못한 지점", failed_value.meaning)
        self.assertIn("다시 감지하면 재시도합니다", failed_value.meaning)

    def test_max_resolution_basis_example_matches_the_calculation(self) -> None:
        """최대 해상도 기준 설명의 2560x1080 예시 크기가 계산 함수 결과와 같은지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "최대 해상도 기준")
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        self.assertIn("화면 여백을 잘라낸 뒤 실제로 보이는 그림", term.desc)
        for basis in (MAX_RESOLUTION_BASIS_SHORT_SIDE, MAX_RESOLUTION_BASIS_PIXEL_AREA, MAX_RESOLUTION_BASIS_BOX):
            width, height = max_resolution_dimensions(2560, 1080, tier, basis)
            with self.subTest(basis=basis):
                self.assertIn(f"{width}x{height}", term.desc)

    def test_hdr_term_explains_metadata_is_not_carried_over(self) -> None:
        """HDR 보존 설명이 8비트 기준이 아니라 색 기준 정보 미전달을 근거로 적는지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "HDR 보존")
        self.assertNotIn("8비트 기준이라", term.desc)
        self.assertIn("밝기와 색 기준 정보", term.desc)
        self.assertIn("원본을 보존", term.desc)
        self.assertIn("10비트", term.desc)

    def test_active_frame_values_match_table_constants(self) -> None:
        """활성 화면 용어 값과 설명이 표가 쓰는 단일 기준 상수와 같은지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "활성 화면")
        names = {value.name for value in term.values}
        self.assertIn(ACTIVE_FRAME_FULL_TEXT, names)
        self.assertIn(ACTIVE_FRAME_HDR_TEXT, names)
        self.assertIn(ACTIVE_FRAME_KEEP_FULL_TEXT, names)
        self.assertIn(CROP_REVIEW_TEXT, names)
        # - 원본 그대로를 뜻하는 `전체`와 영상별 제외를 뜻하는 `전체 화면 유지`는 다른 값으로 둠
        self.assertEqual(ACTIVE_FRAME_FULL_TEXT, LABEL_FULL_FRAME_CELL)
        self.assertNotEqual(ACTIVE_FRAME_FULL_TEXT, ACTIVE_FRAME_KEEP_FULL_TEXT)
        for text in (ACTIVE_FRAME_FULL_TEXT, ACTIVE_FRAME_HDR_TEXT):
            with self.subTest(text=text):
                self.assertIn(text, term.desc)

    def test_no_term_points_to_numbered_settings_tabs(self) -> None:
        """모든 용어의 보이는 곳 문구가 번호 탭이 아니라 설정 범주 이름을 쓰는지 검증"""
        for term in GLOSSARY_TERMS:
            with self.subTest(term=term.term):
                self.assertNotIn("번째 탭", term.where)

    def test_where_fields_follow_the_current_menu_locations(self) -> None:
        """옮겨진 항목의 보이는 곳이 새 메뉴 위치를 쓰는지 검증"""
        terms = {term.term: term for term in GLOSSARY_TERMS}
        self.assertIn("Ctrl+T", terms["판별 기준"].where)
        self.assertNotIn("편집 메뉴", terms["판별 기준"].where)
        self.assertIn("데이터 정리 및 초기화", terms["분석"].desc)
        self.assertNotIn("데이터 정리 창에서", terms["분석"].desc)

    def test_compare_terms_include_modes_zoom_and_downscale_explanation(self) -> None:
        """전후 비교 용어에 모드 3종, 1:1 확대, 축소 비교 풀이가 있는지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "전후 비교")
        values = {value.name: value.meaning for value in term.values}
        self.assertEqual(set(values), {"분할선", "즉시 전환", "좌우 비교", "1:1", "축소 비교"})
        self.assertIn("100%", values["1:1"])
        self.assertIn("원본 크기로 되돌린", values["축소 비교"])

    def test_retired_terms_and_phrases_are_absent(self) -> None:
        """폐기한 검은 띠, 인코딩 중 자동 조정, 사유 열에서 표현이 남아 있지 않은지 검증"""
        registry = load_retired_terms()
        black_bar = registry.term("검은 띠")
        old_auto = registry.term("인코딩 중 자동 조정")
        for term in GLOSSARY_TERMS:
            with self.subTest(term=term.term):
                for text in (term.desc, term.keywords):
                    self.assertNotIn(black_bar, text)
        quality_value = next(term for term in GLOSSARY_TERMS if term.term == "품질값")
        self.assertIn("품질값 자동 조정", quality_value.desc)
        self.assertNotIn(old_auto, quality_value.desc)
        quality_encode = next(term for term in GLOSSARY_TERMS if term.term == "품질 인코딩")
        self.assertIn("판정 사유 열에서", quality_encode.desc)

    def test_active_frame_term_uses_screen_margin_wording(self) -> None:
        """활성 화면 용어가 폐기한 검은 띠 대신 화면 여백을 쓰는지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "활성 화면")
        self.assertIn("화면 여백", term.desc)
        self.assertIn("화면 여백", term.keywords)

    def test_ten_bit_sdr_margin_term_explains_output_bit_depth_per_codec(self) -> None:
        """10비트 SDR 과화질 여유가 인코더별 출력 비트 깊이를 정확히 설명하는지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "10비트 SDR 과화질 여유")
        self.assertIn("H.264", term.desc)
        self.assertIn("HEVC", term.desc)
        self.assertIn("AV1", term.desc)
        self.assertIn("10비트를 그대로 유지", term.desc)
        self.assertNotIn("색 경계가 뭉개지지", term.desc)

    def test_hidden_column_terms_do_not_repeat_the_visibility_sentence(self) -> None:
        """기본 숨김 열 용어마다 같은 표시 방법 문장이 반복되지 않는지 검증"""
        for term in GLOSSARY_TERMS:
            with self.subTest(term=term.term):
                self.assertNotIn("기본으로는 숨겨져 있으며", term.desc)

    def test_precise_time_budget_term_matches_the_setting_description(self) -> None:
        """정밀 결정 제한 시간 용어 설명이 설정 행 설명과 같은 문장을 쓰는지 검증"""
        term = next(term for term in GLOSSARY_TERMS if term.term == "정밀 결정 제한 시간")
        self.assertEqual(term.desc, TOOLTIP_PRECISE_TIME_BUDGET)
        self.assertIn("영상 한 개의 품질값 정밀 결정에 사용하는 최대 시간입니다.", term.desc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
