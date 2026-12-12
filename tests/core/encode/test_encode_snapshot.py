"""미디어 스냅샷과 실행 환경 값: 전체 응답, 빠진 값, 저장하면 안 되는 자유 텍스트 태그"""

import json
import unittest

from src.core.app_version import APP_VERSION
from src.core.encode.encode_snapshot import (
    build_environment,
    build_snapshot,
    environment_json,
    snapshot_json,
)
from src.core.encoder_specs import ENCODE_ARGS_REVISION
from src.core.evaluation.sample_tuner import SAMPLE_TUNER_VERSION

SECRET_TITLE: str = "가족 여행 제목"
SECRET_NAME: str = "secret-filename.mkv"


def _full_probe() -> dict[str, object]:
    """영상, 오디오, 자막, 커버, 다른 첨부, 챕터와 자유 텍스트 태그가 모두 있는 응답"""
    return {
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "hevc",
                "width": 3840,
                "height": 2160,
                "avg_frame_rate": "24000/1001",
                "r_frame_rate": "24000/1001",
                "pix_fmt": "yuv420p10le",
                "bit_rate": "8000000",
                "disposition": {"attached_pic": 0},
                "tags": {"title": SECRET_TITLE, "filename": SECRET_NAME},
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "eac3",
                "channels": 6,
                "bit_rate": "640000",
                "tags": {"language": "eng", "title": SECRET_TITLE},
            },
            {
                "index": 2,
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "tags": {"language": "kor", "filename": SECRET_NAME},
            },
            {
                "index": 3,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "width": 600,
                "height": 600,
                "disposition": {"attached_pic": 1},
            },
            {"index": 4, "codec_type": "attachment", "codec_name": "ttf"},
        ],
        "format": {
            "format_name": "matroska,webm",
            "duration": "600.500000",
            "size": "1000000",
            "bit_rate": "13333",
            "tags": {"title": SECRET_TITLE, "filename": SECRET_NAME},
        },
        "chapters": [{"id": 0}, {"id": 1}],
    }


class TestFullSnapshot(unittest.TestCase):
    """모든 값이 있는 응답의 스냅샷"""

    def test_full_response_reads_every_field(self) -> None:
        snapshot = build_snapshot(_full_probe())
        self.assertEqual(snapshot["container"], "matroska,webm")
        self.assertEqual(snapshot["duration_sec"], 600.5)
        self.assertEqual(snapshot["size_bytes"], 1000000)
        self.assertEqual(snapshot["bit_rate_bps"], 13333)
        self.assertEqual(
            snapshot["video"],
            {
                "codec": "hevc",
                "width": 3840,
                "height": 2160,
                "fps": 23.976,
                "pixel_format": "yuv420p10le",
                "bit_rate_bps": 8000000,
            },
        )
        self.assertEqual(
            snapshot["audio"],
            [{"codec": "eac3", "channels": 6, "language": "eng", "bit_rate_bps": 640000}],
        )
        self.assertEqual(snapshot["subtitles"], [{"codec": "subrip", "language": "kor"}])
        self.assertEqual(snapshot["chapter_count"], 2)
        self.assertEqual(snapshot["attached_picture_count"], 1)
        self.assertEqual(snapshot["other_attachment_count"], 1)


class TestNoFreeTextTags(unittest.TestCase):
    """파일 이름, 제목 같은 자유 텍스트 태그는 저장하지 않음"""

    def test_snapshot_json_has_no_title_or_filename_text(self) -> None:
        text = snapshot_json(_full_probe())
        self.assertNotIn(SECRET_TITLE, text)
        self.assertNotIn(SECRET_NAME, text)
        self.assertNotIn('"title"', text)
        self.assertNotIn('"filename"', text)

    def test_snapshot_dict_has_no_tag_mapping(self) -> None:
        snapshot = build_snapshot(_full_probe())
        self.assertNotIn("tags", snapshot)
        self.assertNotIn("tags", snapshot["video"] if isinstance(snapshot["video"], dict) else {})


class TestMissingAndMalformedValues(unittest.TestCase):
    """빠지거나 잘못된 값은 null로 두고 지어내지 않음"""

    def test_video_without_optional_fields_and_empty_format(self) -> None:
        snapshot = build_snapshot({"streams": [{"index": 0, "codec_type": "video"}], "format": {}})
        self.assertEqual(
            snapshot["video"],
            {
                "codec": None,
                "width": None,
                "height": None,
                "fps": None,
                "pixel_format": None,
                "bit_rate_bps": None,
            },
        )
        self.assertIsNone(snapshot["container"])
        self.assertIsNone(snapshot["duration_sec"])
        self.assertIsNone(snapshot["size_bytes"])
        self.assertIsNone(snapshot["bit_rate_bps"])
        self.assertIsNone(snapshot["chapter_count"])
        self.assertEqual(snapshot["audio"], [])
        self.assertEqual(snapshot["subtitles"], [])
        self.assertEqual(snapshot["attached_picture_count"], 0)
        self.assertEqual(snapshot["other_attachment_count"], 0)

    def test_empty_probe_has_null_video_and_container(self) -> None:
        snapshot = build_snapshot({})
        self.assertIsNone(snapshot["video"])
        self.assertIsNone(snapshot["container"])
        self.assertEqual(json.loads(json.dumps(snapshot))["video"], None)

    def test_malformed_numbers_and_frame_rate_become_null(self) -> None:
        probe = {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": "wide",
                    "height": -5,
                    "avg_frame_rate": "0/0",
                },
                {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": "many"},
            ],
            "format": {"format_name": "mp4", "duration": "abc", "size": "-1", "bit_rate": "??"},
        }
        snapshot = build_snapshot(probe)
        video = snapshot["video"]
        assert isinstance(video, dict)
        self.assertEqual(video["codec"], "h264")
        self.assertIsNone(video["width"])
        self.assertIsNone(video["height"])
        self.assertIsNone(video["fps"])
        self.assertIsNone(snapshot["duration_sec"])
        self.assertIsNone(snapshot["size_bytes"])
        self.assertIsNone(snapshot["bit_rate_bps"])
        self.assertEqual(
            snapshot["audio"],
            [{"codec": "aac", "channels": None, "language": None, "bit_rate_bps": None}],
        )

    def test_zero_average_frame_rate_falls_back_to_real_frame_rate(self) -> None:
        """평균 프레임 수가 0/0이면 실측 프레임 수를 대신 저장"""
        snapshot = build_snapshot(
            {
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "h264",
                        "avg_frame_rate": "0/0",
                        "r_frame_rate": "25/1",
                    }
                ]
            }
        )
        video = snapshot["video"]
        assert isinstance(video, dict)
        self.assertEqual(video["fps"], 25.0)

    def test_snapshot_json_is_a_json_object(self) -> None:
        """저장 문자열은 다시 읽을 수 있는 JSON 객체"""
        parsed = json.loads(snapshot_json(_full_probe()))
        self.assertEqual(parsed["container"], "matroska,webm")


class TestEnvironment(unittest.TestCase):
    """실행 환경 값: 앱 버전, FFmpeg 버전, 인코더, 인자 판, 표본 결정 판"""

    def test_environment_values_are_stored(self) -> None:
        values = build_environment("7.0-full_build", "libx265", SAMPLE_TUNER_VERSION)
        self.assertEqual(values["app_version"], APP_VERSION)
        self.assertEqual(values["ffmpeg_version"], "7.0-full_build")
        self.assertEqual(values["encoder"], "libx265")
        self.assertEqual(values["encode_args_revision"], ENCODE_ARGS_REVISION)
        self.assertEqual(values["sample_tuner_version"], SAMPLE_TUNER_VERSION)
        self.assertEqual(
            json.loads(environment_json("", "libx264", 7))["sample_tuner_version"], 7
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
