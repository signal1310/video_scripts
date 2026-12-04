"""4.1절 표본 배정과 `--clips` 요청 해석(읽기 전용 표)

- 배정 표는 결과를 본 뒤 바꾸지 않고, `--clips`는 표본 id 단위로 해석
- 조정용과 보류용은 서로 겹치지 않으며, 반대편 배정 표본을 요청하면 거부
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from scripts.frame_analysis_common import Env

# - 4.1절 표본 배정(읽기 전용, 결과를 본 뒤 바꾸지 않음)
TUNE_CLIPS: tuple[str, ...] = (
    "video1", "video2", "video3", "video6", "video7", "video9",
    "video10", "video13", "video14", "video16", "video17",
)
HOLDOUT_CLIPS: tuple[str, ...] = ("video4", "video5", "video8", "video11", "video15", "video18")


def assignment(name: str) -> tuple[str, ...]:
    """`--set` 값에 맞는 표본 접두사 목록(4.1절 표)"""
    return TUNE_CLIPS if name == "tune" else HOLDOUT_CLIPS


def matches_assignment(stem: str, name: str) -> bool:
    """배정 표본 이름이 클립 줄기와 같은지를 봄

    - 파일 이름이 `video1_4k24`처럼 뒤에 구분자가 붙은 접두사는 같은 표본으로 봄
    - `video1`이 `video10`, `video11`까지 잡지 않도록 이름 뒤 첫 글자가 글자/숫자이면 다른 표본
    """
    if stem == name:
        return True
    if not stem.startswith(name):
        return False
    return not stem[len(name)].isalnum()


def select_clips(env: Env, names: Sequence[str], *, exact: bool) -> list[Path]:
    """이름 목록에 맞는 클립 파일을 고름

    - `exact`는 4.1절 배정 표본용(이름 경계를 지킴), 아니면 사용자가 준 `--clips` 접두사용
    """
    if not names:
        return env.select(())
    if not exact:
        return env.select(tuple(names))
    paths = sorted(path for path in env.clips_dir.iterdir() if path.is_file())
    return [path for path in paths if any(matches_assignment(path.stem, name) for name in names)]


def clip_selection(env: Env, set_name: str, clips: Sequence[str]) -> list[Path]:
    """`--clips`가 있으면 접두사로, 없으면 배정 표본을 정확한 이름으로 고름"""
    if clips:
        return select_clips(env, clips, exact=False)
    return select_clips(env, assignment(set_name), exact=True)


def allocation_names(set_name: str, requested: Sequence[str]) -> tuple[str, ...]:
    """`--clips` 문자열을 4.1절 표본 id로 해석

    - 표본 id 단위로 맞추므로 `video1`은 `video1` 하나만 가리킴(`video10`, `video11` 아님)
    - 반대편 배정(조정용 요약에 보류용 표본 등)에 속한 id는 커버리지를 부풀리므로 거부
    - 같은 id를 두 번 요청해도 한 번만 셈
    """
    owned = assignment(set_name)
    foreign = HOLDOUT_CLIPS if set_name == "tune" else TUNE_CLIPS
    names: list[str] = []
    for text in requested:
        matched = [
            name for name in (*owned, *foreign) if matches_assignment(name, text) or matches_assignment(text, name)
        ]
        rejected = [name for name in matched if name in foreign]
        if rejected:
            raise ValueError(f"다른 배정의 표본입니다: {','.join(rejected)}")
        for name in matched:
            if name not in names:
                names.append(name)
    return tuple(names)


def tune_allocation(clips: Sequence[str]) -> int:
    """커버리지 분모가 되는 조정용 표본 수

    - `--clips`가 없으면 4.1절 배정 전체
    - `--clips`도 표본 id로 해석하므로 `video1`은 `video1` 하나만 셈
    - 배정에 없는 이름이나 보류용 표본만 있으면 요청 하나를 표본 하나로 셈
    """
    if not clips:
        return len(TUNE_CLIPS)
    try:
        names = allocation_names("tune", clips)
    except ValueError:
        return len(clips)
    return len(names) or len(clips)


def summary_selection(env: Env, requested: Sequence[str]) -> tuple[list[Path], int]:
    """summary의 조정용 클립과 커버리지 분모(둘 다 표본 id 기준)

    - `--clips`가 없으면 4.1절 조정용 배정 전체
    - `--clips`는 표본 id로 해석하므로 `video1`이 `video10`, `video11`까지 잡지 않음
    - 해석된 표본이 하나도 없으면 클립은 비고, 분모는 요청 수(측정 0이면 표본 부족으로 판정)
    """
    if not requested:
        return select_clips(env, TUNE_CLIPS, exact=True), len(TUNE_CLIPS)
    names = allocation_names("tune", requested)
    if not names:
        return [], len(requested)
    return select_clips(env, names, exact=True), len(names)
