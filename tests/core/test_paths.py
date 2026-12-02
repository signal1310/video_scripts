"""작업 경로 조회, UTF-8 파일 입출력, 메시지 경로 축약 검증"""

import os
import tempfile
import unittest

from src.core.paths import base_name, strip_paths, write_utf8_file


class TestBaseName(unittest.TestCase):
    """경로에서 파일 이름만 남기는 축약 검증"""

    def test_base_name_hides_folder_structure(self) -> None:
        """경로에서 파일 이름만 남기고 빈 값은 안내 문구로 바꾸는지 검증"""
        self.assertEqual(base_name(os.path.join("C:", "videos", "clip.mp4")), "clip.mp4")
        self.assertEqual(base_name(""), "알 수 없음")

    def test_base_name_handles_both_separator_styles(self) -> None:
        """플랫폼과 무관하게 역슬래시, 슬래시 경로에서 파일 이름을 남기는지 검증"""
        self.assertEqual(base_name(r"D:\media\내 동영상\clip.mp4"), "clip.mp4")  # hygiene: ignore
        self.assertEqual(base_name("/srv/media/clip.mp4"), "clip.mp4")
        self.assertEqual(base_name("/srv/media/"), "media")


class TestStripPaths(unittest.TestCase):
    """메시지에 박힌 경로를 이름만 남기는 축약 검증"""

    def test_strip_paths_reduces_windows_path(self) -> None:
        """Windows 경로가 파일 이름만 남는지 검증"""
        text = r"열기 실패: C:\Users\secret\videos\clip.mp4"  # hygiene: ignore
        self.assertEqual(strip_paths(text), "열기 실패: clip.mp4")

    def test_strip_paths_reduces_unc_and_posix_paths(self) -> None:
        """UNC, POSIX 경로도 폴더 구조를 남기지 않는지 검증"""
        unc = r"공유 오류: \\server\share\clip.mp4"  # hygiene: ignore
        posix = "읽기 실패: /home/secret/videos/clip.mp4"  # hygiene: ignore
        self.assertEqual(strip_paths(unc), "공유 오류: clip.mp4")
        self.assertEqual(strip_paths(posix), "읽기 실패: clip.mp4")

    def test_strip_paths_keeps_units_and_plain_text(self) -> None:
        """경로가 아닌 분수, 단위 표기와 일반 문구는 건드리지 않는지 검증"""
        self.assertEqual(strip_paths("압축률 1/2 수준"), "압축률 1/2 수준")
        self.assertEqual(strip_paths("clip.mp4"), "clip.mp4")


class TestWriteUtf8File(unittest.TestCase):
    """UTF-8 파일 원자적 기록 검증"""

    def test_write_utf8_file_creates_parent_and_replaces(self) -> None:
        """상위 폴더를 만들고 기존 내용을 새 내용으로 교체하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", "state.txt")
            write_utf8_file(path, "첫 내용")
            write_utf8_file(path, "둘째 내용")
            with open(path, encoding="utf-8") as handle:
                content = handle.read()
        self.assertEqual(content, "둘째 내용")


if __name__ == "__main__":
    unittest.main()
