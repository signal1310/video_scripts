"""인코딩 컨트롤러 테스트가 공유하는 인코더 시험 대역"""

from src.core.encode.encoder_trial import EncoderTrialCache


def sync_cache(returncode: int = 0) -> EncoderTrialCache:
    """시험을 바로 끝내는 캐시. 백그라운드 스레드를 만들지 않음"""
    return EncoderTrialCache(runner=lambda _command, _timeout: returncode, spawn=lambda task: task())
