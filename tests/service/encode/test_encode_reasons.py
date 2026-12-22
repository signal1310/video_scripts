"""인코딩 결과 사유 문구 검증: 승인 문구 고정, 동적 사유 형식, 검증 판정과 상태 짝"""

import errno
import unittest

from src.core.encode.encode_gate import GateVerdict
from src.core.encode.encode_state import EncodeState
from src.service.encode import encode_reasons as reasons


class EncodeReasonsTest(unittest.TestCase):
    def test_approved_wording_is_fixed(self) -> None:
        """승인된 사유 문구가 그대로 유지되는지 검증"""
        self.assertEqual(reasons.TAG_MISSING, "인코딩 태그 누락")
        self.assertEqual(reasons.TAG_NOT_RECORDED, "인코딩 태그를 기록하지 못함(지원하지 않는 파일 구조)")
        self.assertEqual(reasons.EARLY_STOP_REASON, "진행 중 중단(예상 크기 초과)")

    def test_dynamic_reasons_embed_detail(self) -> None:
        """예외 메시지와 종료 코드가 사유 문구에 들어가는 형식을 검증"""
        self.assertEqual(reasons.processing_error(ValueError("x")), "처리 중 오류: x")
        self.assertEqual(reasons.tag_write_failed(OSError("y")), "결과 태그 기록 실패: y")
        self.assertEqual(reasons.encode_failed(1), "인코딩 실패(종료 코드 1)")
        self.assertEqual(reasons.encode_failed(None), "인코딩 실패(종료 코드 None)")
        self.assertEqual(reasons.encode_retry_failed(2), "인코딩 실패(CPU 디코딩 재시도 후 종료 코드 2)")
        self.assertEqual(reasons.replace_pending(OSError("z")), "교체 대기: z")

    def test_dynamic_reasons_hide_folder_structure(self) -> None:
        """이력에 남는 사유 문구가 예외 메시지의 경로에서 파일 이름만 남기는지 검증"""
        error = OSError(r"열기 실패: C:\Users\secret\folder\clip.mp4")  # hygiene: ignore
        self.assertEqual(reasons.processing_error(error), "처리 중 오류: 열기 실패: clip.mp4")
        self.assertEqual(reasons.tag_write_failed(error), "결과 태그 기록 실패: 열기 실패: clip.mp4")
        self.assertEqual(reasons.discard_failed(error), "임시 결과 파일을 삭제하지 못했습니다: 열기 실패: clip.mp4")
        self.assertEqual(reasons.replace_pending(error), "교체 대기: 열기 실패: clip.mp4")

    def test_gate_failure_pairs_state_and_reason(self) -> None:
        """사후 검증 불통과 판정마다 상태와 사유가 짝으로 정해지는지 검증"""
        self.assertEqual(
            reasons.gate_failure(GateVerdict.DISCARD_LARGER), (EncodeState.DISCARDED, "결과가 원본보다 큼")
        )
        self.assertEqual(reasons.gate_failure(GateVerdict.FAIL_TAG), (EncodeState.FAILED, "인코딩 태그 누락"))
        self.assertEqual(
            reasons.gate_failure(GateVerdict.FAIL_INTEGRITY), (EncodeState.FAILED, "결과 파일 손상 검사 실패")
        )

    def test_transform_reasons_embed_surge_percent(self) -> None:
        """변환 우선 사유는 원본 대비 증가 폭을 퍼센트로 붙이고, 급증 사유인지 구분됨을 검증"""
        self.assertEqual(reasons.transform_priority_reason(1200, 1000), "변환 우선(원본 대비 +20%)")
        self.assertEqual(reasons.transform_surge_reason(1400, 1000), "원본 대비 +40% 급증")
        self.assertTrue(reasons.is_transform_surge_reason(reasons.transform_surge_reason(1400, 1000)))
        self.assertFalse(reasons.is_transform_surge_reason(reasons.transform_priority_reason(1200, 1000)))
        self.assertEqual(reasons.transform_surge_reason(1000, 0), "원본 대비 +0% 급증")

    def test_system_file_errors_become_korean_causes(self) -> None:
        """시스템이 만든 영문 메시지와 경로 대신 번호에 맞는 우리말 원인을 씀"""
        cases = (
            (PermissionError(errno.EACCES, "Permission denied", "root/clip.mp4"), reasons.ACCESS_DENIED),
            (FileNotFoundError(errno.ENOENT, "No such file", "root/clip.mp4"), reasons.FILE_NOT_FOUND),
            (OSError(errno.ENOSPC, "No space left"), reasons.NO_DISK_SPACE),
            (OSError(errno.EIO, "I/O error"), reasons.UNKNOWN_SYSTEM_ERROR.format(code=errno.EIO)),
        )
        for error, cause in cases:
            with self.subTest(cause=cause):
                self.assertEqual(reasons.replace_pending(error), f"교체 대기: {cause}")
                self.assertEqual(reasons.discard_failed(error), f"임시 결과 파일을 삭제하지 못했습니다: {cause}")

    def test_windows_error_number_wins_over_errno(self) -> None:
        """공유 위반처럼 errno만으로는 구분되지 않는 원인은 Windows 오류 번호로 고름"""
        error = PermissionError(errno.EACCES, "used by another process")
        error.winerror = 32
        self.assertEqual(reasons.replace_pending(error), f"교체 대기: {reasons.FILE_IN_USE}")

    def test_replace_pending_after_retry_keeps_surge_marker(self) -> None:
        """교체 재시도 실패 사유는 급증 표식을 유지해 뒤따르는 자동 교체를 막고, 일반 사유는 그대로 바꿈"""
        surge = reasons.transform_surge_reason(1400, 1000)
        kept = reasons.replace_pending_after_retry(surge, OSError("z"))
        self.assertTrue(reasons.is_transform_surge_reason(kept))
        self.assertIn(surge, kept)
        self.assertIn("교체 대기: z", kept)
        self.assertEqual(reasons.replace_pending_after_retry("교체 대기: y", OSError("z")), "교체 대기: z")

    def test_skip_and_fail_constants_are_nonempty(self) -> None:
        """건너뜀과 실패 사유 상수가 빈 문자열이 아님을 검증"""
        for text in (
            reasons.SOURCE_CHANGED,
            reasons.NO_DISK_SPACE,
            reasons.NO_PRIMARY_VIDEO,
            reasons.INTERLACED,
            reasons.NAME_EXISTS,
            reasons.ARCHIVE_EXISTS,
            reasons.PART_LEFT,
            reasons.PATH_IN_USE,
            reasons.LARGER_THAN_SOURCE,
            reasons.INTEGRITY_FAILED,
            reasons.RESUME_SOURCE_CHANGED,
            reasons.RESUME_ARGS_CHANGED,
            reasons.ARCHIVE_INTERRUPTED,
        ):
            self.assertTrue(text)


if __name__ == "__main__":
    unittest.main()
