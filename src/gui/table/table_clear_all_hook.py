"""표 우클릭 메뉴의 직접 지정 모두 해제 항목 배관(처리 함수, 표시 단축키) 모듈"""

from collections.abc import Callable
from weakref import WeakKeyDictionary

from src.core.settings.shortcuts import DEFAULT_SHORTCUTS


class ClearAllHook:
    """표 하나의 직접 지정 모두 해제 처리 함수와 표시 단축키를 담는 상태

    - 표 뷰는 행 우클릭 메뉴만 쓰고, 실제 해제는 창이 등록한 함수가 하므로 뷰 밖에 둠
    """

    def __init__(self, shortcut_key: str = DEFAULT_SHORTCUTS["manual_target.clear_all"]) -> None:
        self._handler: Callable[[], None] | None = None
        self._shortcut_key = shortcut_key

    @property
    def shortcut_key(self) -> str:
        """우클릭 메뉴 항목에 표시할 현재 단축키 문자열, 표시 전용"""
        return self._shortcut_key

    @property
    def handler(self) -> Callable[[], None] | None:
        """등록된 해제 처리 함수, 등록 전이면 None"""
        return self._handler

    def set_handler(self, handler: Callable[[], None] | None) -> None:
        """직접 지정 모두 해제 요청을 받을 함수를 등록. 창이 끝날 때 None으로 지움"""
        self._handler = handler

    def set_shortcut_key(self, key: str) -> None:
        """우클릭 메뉴 항목에 표시할 단축키 문자열 갱신, 표시 전용"""
        self._shortcut_key = key

    def trigger(self) -> bool:
        """등록된 처리 함수를 불러 해제를 요청하고 실행 여부 반환"""
        if self._handler is None:
            return False
        self._handler()
        return True


# - 표마다 하나씩 두되 표가 사라지면 함께 정리되도록 약한 참조 사전에 보관
_hooks: WeakKeyDictionary[object, ClearAllHook] = WeakKeyDictionary()


def clear_all_hook_of(view: object) -> ClearAllHook:
    """표 뷰에 딸린 직접 지정 모두 해제 배관을 반환하고, 없으면 기본값으로 만듦"""
    hook = _hooks.get(view)
    if hook is None:
        hook = ClearAllHook()
        _hooks[view] = hook
    return hook
