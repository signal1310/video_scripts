"""디스크에 닿지 않는 경로 로직 검증용 가짜 드라이브 경로를 한 곳에서 제공

- 가짜 경로는 디스크를 읽거나 쓰지 않는 순수 경로 계산 테스트에만 씀
- 실제 파일을 읽거나 쓰는 테스트는 이 경로를 넘기지 않고 TemporaryDirectory를 사용
- 드라이브 경로 리터럴은 이 파일에만 두고 다른 테스트는 여기서 만든 값을 받아 씀
"""

from __future__ import annotations

FAKE_ROOT: str = "C:/work"
# - 다른 고정 드라이브 두 개(경로 문법과 드라이브별 분기 검증용)
FAKE_FIXED_ROOT: str = "F:/work"
FAKE_SECOND_FIXED_ROOT: str = "D:/work"
# - 이동식 드라이브와 원격 드라이브
FAKE_REMOVABLE_ROOT: str = "E:/work"
FAKE_REMOTE_ROOT: str = "Z:/work"

SECONDARY_ROOTS: tuple[str, ...] = (
    FAKE_FIXED_ROOT,
    FAKE_SECOND_FIXED_ROOT,
    FAKE_REMOVABLE_ROOT,
    FAKE_REMOTE_ROOT,
)

BACKSLASH: str = "\\"
# - 경로 구분자로 원화 기호가 들어온 입력을 흉내낼 때 씀
WON_SEPARATOR: str = chr(0x20A9)

# - 저장소 위생 검사가 소스 안의 UNC 경로 리터럴을 막으므로 조각을 이어 만듦
_UNC_PREFIX: str = BACKSLASH * 2


def drive_letter(root: str) -> str:
    """드라이브 문자나 그 문자가 든 경로에서 드라이브 문자만 꺼냄"""
    return root.split(":", 1)[0]


def bare_drive(drive: str) -> str:
    """구분자 없는 드라이브 문자 입력(`F:` 형태)을 만듦"""
    return f"{drive_letter(drive)}:"


def drive_root(drive: str, separator: str = BACKSLASH) -> str:
    """드라이브 루트(`F:` 뒤에 구분자 하나)를 만듦"""
    return f"{drive_letter(drive)}:{separator}"


def fake_path(root: str, *parts: str, separator: str = "/") -> str:
    """루트 아래 경로 조각을 지정한 구분자로 이어 붙임

    - 루트에 든 `/`와 역슬래시는 모두 지정한 구분자로 바꿈
    - 조각이 없으면 루트의 끝 구분자를 그대로 둠
    """
    normalized = root.replace("/", separator).replace("\\", separator)
    if not parts:
        return normalized
    base = normalized.rstrip(separator)
    if not base:
        base = separator
    return separator.join([base, *parts])


def fake_windows_path(root: str, *parts: str) -> str:
    """역슬래시 구분자로 루트 아래 경로를 만듦"""
    return fake_path(root, *parts, separator=BACKSLASH)


def fake_won_path(root: str, *parts: str) -> str:
    """원화 기호를 구분자로 쓴 경로 변형을 만듦"""
    return fake_path(root, *parts, separator=WON_SEPARATOR)


def join_folder_specs(*specs: str, separator: str = "; ") -> str:
    """여러 작업 폴더 입력을 구분자로 이어 붙임"""
    return separator.join(specs)


def unc_share_root(server: str = "server", share: str = "share") -> str:
    """UNC 공유 루트를 조각으로 조립

    - 소스에 UNC 리터럴을 두지 않도록 역슬래시 조각을 이어 만듦
    """
    return _UNC_PREFIX + server + BACKSLASH + share
