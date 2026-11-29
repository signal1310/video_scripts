"""미리 보기 정보의 여백 확인 후보와 적용 영역 분리를 검증"""

import unittest

from src.core.config import ClassifierConfig
from src.core.models import ActiveFrame
from src.gui.preview.preview_info_items import PreviewVideoInfo
from tests._factories import make_eval, make_video


class PreviewVideoInfoTests(unittest.TestCase):
    """미리 보기에 넘기는 자동 감지 후보 상태"""

    def test_review_candidate_stays_separate_from_the_evaluation(self) -> None:
        evaluation = make_eval(video=make_video(filename="clip.mp4"))
        candidate = ActiveFrame(640, 360, 0, 60)

        info = PreviewVideoInfo(evaluation, ClassifierConfig(), {}, 0, review_candidate=candidate)

        self.assertIs(info.ev, evaluation)
        self.assertIsNone(info.ev.active_frame)
        self.assertEqual(info.review_candidate, candidate)
