"""윈도우 탐색기 방식 자연 정렬 토큰 생성 및 비교 유틸리티 모듈"""

import re
from functools import lru_cache

_NATURAL_SPLIT_RE: re.Pattern[str] = re.compile(r"(\d+)")
_SORT_CACHE_MAXSIZE: int = 16384


@lru_cache(maxsize=_SORT_CACHE_MAXSIZE)
def _tokenize_windows_name(name: str) -> tuple[int | str, ...]:
    """정규식 캡처 그룹의 짝, 홀수 인덱스 패리티를 이용해 숫자, 문자열 토큰을 캐싱 분할"""
    return tuple(
        int(token) if (idx & 1) else token.lower()
        for idx, token in enumerate(_NATURAL_SPLIT_RE.split(name))
    )


def WindowsNameOrder(name: str) -> list[int | str]:
    """파일명을 윈도우 탐색기 자연 정렬 규칙에 맞게 분할

    숫자와 문자가 섞인 문자열에서 숫자 토큰을 정수로 변환해 수치 순서대로 정렬
    """
    return list(_tokenize_windows_name(str(name)))


def natural_sort_key(name: str) -> list[tuple[int, int | str]]:
    """sorted() 등 키 기반 자연 정렬에 사용하는 타입 안전 토큰 시퀀스 생성"""
    return [
        (0, tok) if isinstance(tok, int) else (1, tok)
        for tok in _tokenize_windows_name(str(name))
    ]


