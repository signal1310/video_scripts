"""인코딩 탭 상태 문구 계산(FFmpeg 상태, 목표 인코딩 방식 상태)의 분기를 검증"""

import unittest
from collections.abc import Callable

from src.core.config import ENCODE_CODEC_CHOICES
from src.core.encode.encoder_trial import NOT_LISTED_REASON, TRIAL_FAILED_REASON, EncoderTrialCache
from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.gui.settings.execution_status import (
    STATUS_OBJECT_ERROR,
    STATUS_OBJECT_NORMAL,
    CodecStatus,
    codec_choices,
    codec_status,
    ffmpeg_status,
)
from src.gui.settings.execution_texts import (
    CODEC_AVAILABLE_TEXT,
    CODEC_CHECKING_TEXT,
    CODEC_UNAVAILABLE_PREFIX,
)


def _capability(
    *,
    usable: bool = True,
    version: tuple[int, int] | None = (6, 1),
    encoders: frozenset[str] = frozenset(),
    reason: str = "",
) -> FfmpegCapability:
    return FfmpegCapability("ffmpeg", "ffmpeg version", version, encoders=encoders, usable=usable, reason=reason)


def _cache(returncode: int | None) -> EncoderTrialCache:
    """시험을 바로 끝내고 지정한 종료 코드를 결과로 쓰는 캐시"""

    def runner(_command: list[str], _timeout_sec: float) -> int | None:
        return returncode

    return EncoderTrialCache(runner=runner, spawn=_run_now)


def _run_now(task: Callable[[], None]) -> None:
    task()


class FfmpegStatusTests(unittest.TestCase):
    """FFmpeg 확인 결과별 상태 문구와 객체 이름을 검증"""

    def test_usable_version_shows_major_and_minor(self) -> None:
        """버전을 아는 사용 가능 FFmpeg는 버전을 보여 주는지 검증"""
        self.assertEqual(ffmpeg_status(_capability()), (STATUS_OBJECT_NORMAL, "사용 가능: FFmpeg 6.1"))

    def test_usable_without_version_says_it_is_used_as_is(self) -> None:
        """버전을 모르는 FFmpeg는 그대로 쓴다는 안내를 보여 주는지 검증"""
        self.assertEqual(
            ffmpeg_status(_capability(version=None)),
            (STATUS_OBJECT_NORMAL, "사용 가능: 버전을 확인하지 못해 그대로 사용합니다"),
        )

    def test_unusable_shows_reason_in_error_style(self) -> None:
        """사용할 수 없는 FFmpeg는 사유를 오류 스타일로 보여 주는지 검증"""
        self.assertEqual(
            ffmpeg_status(_capability(usable=False, version=None, reason="찾을 수 없음")),
            (STATUS_OBJECT_ERROR, "사용할 수 없음: 찾을 수 없음"),
        )


class CodecStatusTests(unittest.TestCase):
    """목표 인코딩 방식의 이 PC 사용 가능 여부 상태 줄을 검증"""

    def test_not_probed_yet_gives_empty_text(self) -> None:
        """FFmpeg 확인 전에는 문구를 비우고 시험을 시작하지 않는지 검증"""
        self.assertEqual(codec_status(None, "libx264", _cache(0)), CodecStatus(STATUS_OBJECT_NORMAL, "", pending=False))

    def test_encoder_missing_from_listing_is_unusable_with_the_listing_reason(self) -> None:
        """인코더가 FFmpeg 목록에 없으면 목록 사유를 오류 스타일로 보여 주는지 검증"""
        capability = _capability(encoders=frozenset({"libx264"}))
        self.assertEqual(
            codec_status(capability, "hevc_nvenc", _cache(0)),
            CodecStatus(STATUS_OBJECT_ERROR, f"{CODEC_UNAVAILABLE_PREFIX}{NOT_LISTED_REASON}", pending=False),
        )

    def test_listed_encoder_that_passes_the_trial_is_available(self) -> None:
        """목록에 있고 시험 인코딩에 성공하면 사용 가능을 보여 주는지 검증"""
        capability = _capability(encoders=frozenset({"libx264"}))
        self.assertEqual(
            codec_status(capability, "libx264", _cache(0)),
            CodecStatus(STATUS_OBJECT_NORMAL, CODEC_AVAILABLE_TEXT, pending=False),
        )

    def test_listed_encoder_that_fails_the_trial_gives_the_trial_reason(self) -> None:
        """목록에 있어도 시험 인코딩에 실패하면 시험 실패 사유를 오류 스타일로 보여 주는지 검증"""
        capability = _capability(encoders=frozenset({"hevc_nvenc"}))
        self.assertEqual(
            codec_status(capability, "hevc_nvenc", _cache(1)),
            CodecStatus(STATUS_OBJECT_ERROR, f"{CODEC_UNAVAILABLE_PREFIX}{TRIAL_FAILED_REASON}", pending=False),
        )

    def test_trial_in_progress_shows_checking_and_asks_for_a_recheck(self) -> None:
        """시험이 끝나기 전에는 확인 중을 보이고 다시 확인이 필요하다고 알리는지 검증"""
        capability = _capability(encoders=frozenset({"hevc_nvenc"}))
        still_running = EncoderTrialCache(runner=lambda _c, _t: 0, spawn=lambda _task: None)
        self.assertEqual(
            codec_status(capability, "hevc_nvenc", still_running),
            CodecStatus(STATUS_OBJECT_NORMAL, CODEC_CHECKING_TEXT, pending=True),
        )

    def test_unusable_ffmpeg_passes_its_reason_through(self) -> None:
        """FFmpeg를 쓸 수 없으면 FFmpeg 사유를 사용 불가 문구에 그대로 넣고 시험하지 않는지 검증"""
        capability = _capability(usable=False, version=None, reason="찾을 수 없음")
        self.assertEqual(
            codec_status(capability, "libx264", _cache(0)),
            CodecStatus(STATUS_OBJECT_ERROR, f"{CODEC_UNAVAILABLE_PREFIX}찾을 수 없음", pending=False),
        )


class CodecChoicesTests(unittest.TestCase):
    """목표 인코딩 방식 선택지가 이 PC의 시험 결과에 따라 AV1을 보이거나 숨기는지 검증"""

    def test_all_choices_before_probing(self) -> None:
        """FFmpeg 확인 전에는 전체 선택지를 그대로 둔다"""
        self.assertEqual(codec_choices(None, _cache(0), selected="hevc_nvenc").choices, ENCODE_CODEC_CHOICES)

    def test_av1_choices_show_when_their_trial_passes(self) -> None:
        """시험을 통과한 AV1 인코더가 선택지에 남고 기본 HEVC가 첫 선택으로 유지되는지 검증"""
        names = frozenset(name for _, name in ENCODE_CODEC_CHOICES)
        options = codec_choices(_capability(encoders=names), _cache(0), selected="hevc_nvenc")
        chosen = [name for _, name in options.choices]
        self.assertEqual(chosen, [name for _, name in ENCODE_CODEC_CHOICES])
        self.assertFalse(options.pending)
        self.assertEqual(options.choices[0], next(c for c in ENCODE_CODEC_CHOICES if c[1] == "hevc_nvenc"))

    def test_failed_trial_hides_only_that_encoder(self) -> None:
        """시험에 실패한 av1_nvenc만 빠지고 libsvtav1는 남는지 검증"""

        def runner(command: list[str], _timeout: float) -> int:
            return 1 if command[command.index("-c:v") + 1] == "av1_nvenc" else 0

        names = frozenset(name for _, name in ENCODE_CODEC_CHOICES)
        cache = EncoderTrialCache(runner=runner, spawn=_run_now)
        chosen = [
            name
            for _, name in codec_choices(_capability(encoders=names), cache, selected="hevc_nvenc").choices
        ]
        self.assertNotIn("av1_nvenc", chosen)
        self.assertIn("libsvtav1", chosen)
        self.assertIn("hevc_nvenc", chosen)

    def test_selected_encoder_is_kept_even_when_its_trial_fails(self) -> None:
        """시험에 실패한 선택 값도 시험을 통과한 인코더와 함께 선택지에 남는지 검증"""
        chosen = [
            name
            for _, name in codec_choices(
                _capability(encoders=frozenset({"av1_nvenc", "hevc_nvenc"})),
                _cache(1),
                selected="av1_nvenc",
            ).choices
        ]
        self.assertEqual(chosen, ["av1_nvenc"])

    def test_failed_selected_encoder_keeps_only_its_own_choice(self) -> None:
        """시험에 실패한 선택 값은 남기고, 실패한 다른 인코더는 빼는지 검증"""
        names = frozenset({"av1_nvenc", "hevc_nvenc", "libsvtav1"})
        options = codec_choices(_capability(encoders=names), _cache(1), selected="av1_nvenc")
        self.assertEqual([name for _, name in options.choices], ["av1_nvenc"])
        self.assertFalse(options.pending)

    def test_failed_selected_encoder_keeps_passing_fallback(self) -> None:
        """시험에 실패한 선택 값은 남기고 통과한 다른 인코더도 선택지에 두는지 검증"""

        def runner(command: list[str], _timeout: float) -> int:
            return 1 if command[command.index("-c:v") + 1] == "av1_nvenc" else 0

        names = frozenset({"av1_nvenc", "hevc_nvenc", "libsvtav1"})
        cache = EncoderTrialCache(runner=runner, spawn=_run_now)
        options = codec_choices(_capability(encoders=names), cache, selected="av1_nvenc")
        self.assertEqual(
            [name for _, name in options.choices],
            ["hevc_nvenc", "av1_nvenc", "libsvtav1"],
        )
        self.assertFalse(options.pending)

    def test_failed_selected_encoder_hides_failed_unselected_encoder(self) -> None:
        """선택 값이 시험에 실패해도 시험에 실패한 다른 인코더가 선택지에 남지 않는지 검증"""
        names = frozenset({"av1_nvenc", "libsvtav1", "hevc_nvenc"})
        options = codec_choices(_capability(encoders=names), _cache(1), selected="hevc_nvenc")
        self.assertEqual([name for _, name in options.choices], ["hevc_nvenc"])
        self.assertFalse(options.pending)

    def test_unfinished_trial_keeps_the_encoder_and_asks_for_a_recheck(self) -> None:
        """시험이 끝나지 않은 인코더는 선택지에 두고 다시 확인이 필요하다고 알리는지 검증"""
        still_running = EncoderTrialCache(runner=lambda _c, _t: 0, spawn=lambda _task: None)
        options = codec_choices(
            _capability(encoders=frozenset({"av1_nvenc", "hevc_nvenc"})), still_running, selected="hevc_nvenc"
        )
        self.assertTrue(options.pending)
        self.assertIn("av1_nvenc", [name for _, name in options.choices])

    def test_unusable_ffmpeg_keeps_every_choice(self) -> None:
        """FFmpeg를 쓸 수 없으면 시험하지 않고 전체 선택지를 유지하는지 검증"""
        capability = _capability(usable=False, version=None, reason="찾을 수 없음")
        self.assertEqual(codec_choices(capability, _cache(1), selected="hevc_nvenc").choices, ENCODE_CODEC_CHOICES)


if __name__ == "__main__":
    unittest.main(verbosity=2)
