"""메뉴 콜백 묶음의 기본값과 표 명령 슬롯의 상태 문구 동작을 검증"""

import unittest
from collections.abc import Callable

from src.gui.menus.menu_callbacks import TableCommandPorts, table_command_slot
from tests._gui_helpers import make_menu_callbacks


class _FakeSignal:
    """connect/disconnect/emit만 흉내 내는 누락 안내 신호 대역"""

    def __init__(self) -> None:
        self.handlers: list[Callable[[str], None]] = []

    def connect(self, slot: Callable[[str], None]) -> None:
        self.handlers.append(slot)

    def disconnect(self, slot: Callable[[str], None]) -> None:
        self.handlers.remove(slot)

    def emit(self, text: str) -> None:
        for handler in list(self.handlers):
            handler(text)


class TableCommandSlotTests(unittest.TestCase):
    """표 명령 실행 개수를 상태 문구로 바꾸는 공용 슬롯 검증"""

    def _ports(
        self,
        *,
        busy: bool = False,
        notice: _FakeSignal | None = None,
    ) -> tuple[TableCommandPorts, list[str], _FakeSignal]:
        statuses: list[str] = []
        file_notice = notice or _FakeSignal()
        ports = TableCommandPorts(
            is_busy=lambda: busy,
            set_status_text=statuses.append,
            file_notice=file_notice,  # type: ignore[arg-type]
        )
        return ports, statuses, file_notice

    def test_positive_count_uses_template(self) -> None:
        """실행 개수가 양수이면 템플릿에 개수를 넣은 문구를 남기는지 검증"""
        ports, statuses, _ = self._ports()
        slot = table_command_slot(ports, lambda: 3, "선택한 {}개 영상을 재생했습니다.")
        slot()
        self.assertEqual(statuses, ["선택한 3개 영상을 재생했습니다."])

    def test_zero_count_uses_zero_status(self) -> None:
        """실행 개수가 0이고 zero_status가 있으면 그 문구를 남기는지 검증"""
        ports, statuses, _ = self._ports()
        slot = table_command_slot(ports, lambda: 0, "선택한 {}개", zero_status="해제 상태로 되돌렸습니다.")
        slot()
        self.assertEqual(statuses, ["해제 상태로 되돌렸습니다."])

    def test_require_idle_skips_while_busy(self) -> None:
        """require_idle 슬롯은 작업 중에 동작을 호출하지 않는지 검증"""
        ports, statuses, _ = self._ports(busy=True)
        called: list[bool] = []
        slot = table_command_slot(ports, lambda: called.append(True) or 1, "{}개", require_idle=True)
        slot()
        self.assertEqual(called, [])
        self.assertEqual(statuses, [])

    def test_keep_notice_merges_and_disconnects(self) -> None:
        """keep_notice 슬롯이 누락 안내를 붙이고 finally에서 연결을 끊는지 검증"""
        ports, statuses, file_notice = self._ports()

        def action() -> int:
            file_notice.emit("일부 파일을 건너뛰었습니다.")
            return 2

        slot = table_command_slot(ports, action, "복사한 {}개", keep_notice=True)
        slot()
        self.assertEqual(statuses, ["복사한 2개 일부 파일을 건너뛰었습니다."])
        self.assertEqual(file_notice.handlers, [])


class EncodeCallbackFieldTests(unittest.TestCase):
    """인코딩 콜백 필드의 기본값과 연결 가능성을 검증"""

    def test_encode_fields_default_to_none(self) -> None:
        """인코딩 콜백 세 필드가 기본으로 None이라 기존 호출자를 깨지 않는지 검증"""
        callbacks = make_menu_callbacks()
        self.assertIsNone(callbacks.on_start_encode)
        self.assertIsNone(callbacks.on_open_encode_settings)
        self.assertIsNone(callbacks.get_encode_state)

    def test_encode_fields_can_be_assigned_after_creation(self) -> None:
        """생성 뒤에 인코딩 콜백을 대입할 수 있는지 검증"""
        callbacks = make_menu_callbacks()
        seen: list[str] = []
        callbacks.on_start_encode = lambda: seen.append("start")
        callbacks.on_start_encode()
        self.assertEqual(seen, ["start"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
