"""실화면 UX 규칙 검사 오라클 6종의 참양성, 화이트리스트 음성, Esc 닫기 단위 테스트"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from typing import Any, cast
from unittest import mock

from PyQt6 import sip
from PyQt6.QtCore import QPoint, QRect, Qt, QTimer, QtMsgType
from PyQt6.QtGui import QColor, QFont, QIcon, QKeyEvent, QPalette, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QLabel,
    QMenu,
    QPushButton,
    QTabBar,
    QToolButton,
    QWidget,
)
from scripts.ux_probe_interaction import (
    RULE_ESC_CLOSE,
    RULE_RUNTIME_STALL,
    STALL_THRESHOLD_MS,
    ProbeRuntimeMonitor,
    check_esc_close,
    check_gl_release,
    check_stall,
    check_window_leaks,
    classify_qt_message,
    reveal_diagnostics_card,
    run_menu_exec,
    send_key_to_window,
)
from scripts.ux_probe_rules import (
    OVERLAP_MIN_AREA_PX2,
    RULE_OFFSCREEN,
    RULE_SIBLING_OVERLAP,
    RULE_TEXT_CLIPPING,
    Finding,
    consume_stall_excluded_ms,
    exclude_from_stall,
    find_fallback_font_findings,
    find_offscreen_findings,
    find_sibling_overlap_findings,
    find_text_clipping_findings,
    find_unsupported_glyph_char,
    is_gulim_font_family,
    is_overlap_whitelisted,
    is_text_clipping_whitelisted,
    offscreen_bounds,
    reset_stall_excluded_ms,
    wait_events,
)
from scripts.ux_probe_scenarios import ScenarioContext
from scripts.ux_probe_theme import (
    CONTRAST_MIN_RATIO,
    RULE_THEME_CONTRAST,
    collect_tree_findings,
    contrast_meets_minimum,
    contrast_ratio,
    find_contrast_findings,
    find_stale_theme_findings,
    parse_color,
)

from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.diagnostics_card import CREATE_REPORT_ACCESSIBLE_NAME
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox
from src.gui.widgets.eliding_button import ElidingPushButton


class _StubbornDialog(QDialog):
    """Esc 키를 무시하는 시험용 대화상자"""

    def keyPressEvent(self, a0: QKeyEvent | None) -> None:
        if a0 is not None:
            a0.ignore()


class RuleOracleTests(unittest.TestCase):
    """6개 규칙 수집 함수와 순수 판정 함수 검증"""

    def test_key_waits_for_the_target_dialog_to_become_active(self) -> None:
        dialog = QDialog(None, Qt.WindowType.Window)
        dialog.show()
        self.addCleanup(dialog.close)
        with (
            mock.patch.object(QApplication, "activeWindow", side_effect=[None, None, dialog]),
            mock.patch.object(dialog, "activateWindow") as activate,
            mock.patch("scripts.ux_probe_interaction._qt_key_click") as key_click,
        ):
            send_key_to_window(dialog, Qt.Key.Key_Escape)
        activate.assert_called_once_with()
        key_click.assert_called_once_with(dialog.windowHandle(), Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)

    def test_key_does_not_activate_a_non_focusable_overlay(self) -> None:
        overlay = QWidget(None, Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
        overlay.show()
        self.addCleanup(overlay.close)
        with (
            mock.patch.object(overlay, "activateWindow") as activate,
            mock.patch("scripts.ux_probe_interaction._qt_key_click") as key_click,
        ):
            send_key_to_window(overlay, Qt.Key.Key_Escape)
        activate.assert_not_called()
        key_click.assert_called_once_with(overlay.windowHandle(), Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance()
        if not isinstance(cls.app, QApplication):
            cls.app = QApplication([])

    def _show(self, widget: QWidget) -> QWidget:
        widget.show()
        QApplication.processEvents()
        wait_events(20)
        self.addCleanup(self._dispose, widget)
        return widget

    def _dispose(self, widget: QWidget) -> None:
        if sip.isdeleted(widget):
            return
        widget.close()
        widget.deleteLater()
        QApplication.processEvents()

    def test_r1_text_clipping_true_positive_and_whitelist_negative(self) -> None:
        clipped = QLabel("아주 긴 문장이 좁은 라벨에서 잘리는지 확인합니다")
        clipped.setFixedSize(30, 20)
        self._show(clipped)
        self.assertTrue(
            any(item.rule_id == RULE_TEXT_CLIPPING for item in find_text_clipping_findings([clipped]))
        )

        whitelisted = QLabel("파일명 열에서 의도적으로 잘리는 긴 이름.mp4")
        whitelisted.setObjectName("filename_column_label")
        whitelisted.setFixedSize(30, 20)
        self._show(whitelisted)
        self.assertTrue(is_text_clipping_whitelisted(whitelisted))
        self.assertEqual(find_text_clipping_findings([whitelisted]), [])

        eliding = ElidingPushButton("의도적으로 말줄임되는 버튼 문구입니다")
        eliding.setFixedSize(40, 22)
        self._show(eliding)
        self.assertTrue(is_text_clipping_whitelisted(eliding))
        self.assertEqual(find_text_clipping_findings([eliding]), [])

        button = QPushButton("A very long button caption that cannot fit")
        button.setFixedSize(40, 22)
        self._show(button)
        self.assertTrue(
            any(item.rule_id == RULE_TEXT_CLIPPING for item in find_text_clipping_findings([button]))
        )

        tab_bar = QTabBar()
        tab_bar.addTab("A very long tab title that clips")
        tab_bar.setFixedWidth(50)
        self._show(tab_bar)
        self.assertTrue(
            any(item.rule_id == RULE_TEXT_CLIPPING for item in find_text_clipping_findings([tab_bar]))
        )

        # RichText AutoText, icon-only QToolButton, eliding QTabBar는 오탐하지 않음
        rich = QLabel("<b>짧음</b>")
        rich.setFixedSize(40, 24)
        self._show(rich)
        self.assertEqual(find_text_clipping_findings([rich]), [])

        icon_btn = QToolButton()
        icon_btn.setText("아주 긴 접근성용 버튼 텍스트")
        icon_btn.setIcon(QIcon(QPixmap(16, 16)))
        icon_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        icon_btn.setFixedSize(28, 28)
        self._show(icon_btn)
        self.assertEqual(find_text_clipping_findings([icon_btn]), [])

        text_only_tool_btn = QToolButton()
        text_only_tool_btn.setText("아이콘 없이 글자만 길게 들어간 도구 버튼")
        text_only_tool_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        text_only_tool_btn.setFixedSize(28, 28)
        self._show(text_only_tool_btn)
        self.assertTrue(
            any(item.rule_id == RULE_TEXT_CLIPPING for item in find_text_clipping_findings([text_only_tool_btn]))
        )

        elide_tabs = QTabBar()
        elide_tabs.setElideMode(Qt.TextElideMode.ElideRight)
        elide_tabs.addTab("A very long elided tab title")
        elide_tabs.setFixedSize(60, 28)
        self._show(elide_tabs)
        self.assertEqual(find_text_clipping_findings([elide_tabs]), [])

    def test_r1_gulim_fallback_font_detection(self) -> None:
        self.assertTrue(is_gulim_font_family("Gulim"))
        self.assertTrue(is_gulim_font_family("굴림체"))
        self.assertFalse(is_gulim_font_family("Malgun Gothic"))
        label = QLabel("테스트")
        label.setFont(QFont("Malgun Gothic", 10))
        self._show(label)
        self.assertEqual(find_fallback_font_findings([label]), [])

        # QRawFont 글리프 미지원 경로 검증(순수 모킹)
        fake_raw = mock.Mock()
        fake_raw.isValid.return_value = True
        fake_raw.supportsCharacter.side_effect = lambda code: code < 128
        with mock.patch("scripts.ux_probe_rules.QRawFont.fromFont", return_value=fake_raw):
            self.assertEqual(find_unsupported_glyph_char(QFont("Segoe UI", 10), "ABC !? 한글"), "한")
            self.assertIsNone(find_unsupported_glyph_char(QFont("Segoe UI", 10), "ABC !? 123"))
            findings = find_fallback_font_findings([label])
            self.assertEqual(len(findings), 1)
            self.assertIn("대체 글꼴", findings[0].detail)

    def test_r2_sibling_overlap_true_positive_and_whitelist_negative(self) -> None:
        parent = QWidget()
        parent.setFixedSize(220, 120)
        first = QLabel("A", parent)
        first.setGeometry(10, 10, 80, 40)
        second = QLabel("B", parent)
        second.setGeometry(30, 20, 80, 40)
        self._show(parent)
        self.assertGreater(60 * 30, OVERLAP_MIN_AREA_PX2)
        findings = find_sibling_overlap_findings([parent])
        self.assertTrue(any(item.rule_id == RULE_SIBLING_OVERLAP for item in findings))

        overlay_parent = QWidget()
        overlay_parent.setFixedSize(220, 120)
        base = QLabel("Base", overlay_parent)
        base.setGeometry(10, 10, 80, 40)
        toast = QLabel("Toast", overlay_parent)
        toast.setObjectName("ToastOverlay")
        toast.setGeometry(30, 20, 80, 40)
        self._show(overlay_parent)
        self.assertTrue(is_overlap_whitelisted(toast))
        self.assertEqual(find_sibling_overlap_findings([overlay_parent]), [])

        spaced_parent = QWidget()
        spaced_parent.setFixedSize(220, 120)
        left = QLabel("Left", spaced_parent)
        left.setGeometry(5, 5, 50, 30)
        right = QLabel("Right", spaced_parent)
        right.setGeometry(120, 5, 50, 30)
        self._show(spaced_parent)
        self.assertEqual(find_sibling_overlap_findings([spaced_parent]), [])

    def test_r3_offscreen_true_positive_and_onscreen_negative(self) -> None:
        outside = QWidget()
        outside.setGeometry(10000, 10000, 120, 80)
        self._show(outside)
        self.assertTrue(
            any(item.rule_id == RULE_OFFSCREEN for item in find_offscreen_findings([outside]))
        )
        outside.hide()
        QApplication.processEvents()

        inside = QWidget()
        inside.setGeometry(10, 10, 120, 80)
        self._show(inside)
        self.assertEqual(find_offscreen_findings([inside]), [])

    def test_r4_esc_close_stubborn_dialog_and_normal_dialog(self) -> None:
        stubborn = _StubbornDialog()
        self._show(stubborn)
        findings = check_esc_close(stubborn, timeout_ms=120)
        self.assertTrue(any(item.rule_id == RULE_ESC_CLOSE for item in findings))

        normal = QDialog()
        self._show(normal)
        normal_findings = check_esc_close(normal, timeout_ms=200)
        self.assertEqual(normal_findings, [])
        self.assertFalse(normal.isVisible())

    def test_r4_window_leak_detects_new_top_level_widget(self) -> None:
        before = set(QApplication.topLevelWidgets())
        orphan = QWidget()
        self._show(orphan)
        findings = check_window_leaks(before)
        self.assertTrue(any(item.rule_id == RULE_ESC_CLOSE for item in findings))

        # 살아 있는 부모에 묶인 허용된 상주 오버레이는 숨은 상태에서 누수로 오탐하지 않음
        class PreviewToast(QWidget):
            pass

        owner = QWidget()
        self._show(owner)
        before_owned = set(QApplication.topLevelWidgets())
        owned_overlay = PreviewToast(owner, Qt.WindowType.Tool)
        owned_overlay.hide()
        QApplication.processEvents()
        self.assertEqual(check_window_leaks(before_owned), [])

        # 반면 숨은 부모 있는 QMenu 누적은 경고로 탐지해야 함
        before_menu = set(QApplication.topLevelWidgets())
        leaked_menu = QMenu(owner)
        leaked_menu.hide()
        QApplication.processEvents()
        menu_findings = check_window_leaks(before_menu)
        self.assertTrue(
            any(item.widget_class == "QMenu" and item.severity == "warning" for item in menu_findings)
        )
        leaked_menu.deleteLater()
        QApplication.processEvents()

        # 살아 있는 상주 창에 부모를 둔 일반 대화상자가 열린 채 남으면 누수로 탐지해야 함
        class MainWindow(QWidget):
            pass

        persistent_owner = MainWindow()
        self._show(persistent_owner)
        before_dialog = set(QApplication.topLevelWidgets())
        leaked_dialog = QDialog(persistent_owner)
        self._show(leaked_dialog)
        dialog_findings = check_window_leaks(before_dialog)
        self.assertTrue(any(item.widget_class == "QDialog" for item in dialog_findings))
        leaked_dialog.hide()
        QApplication.processEvents()

    def test_r5_stall_qt_message_opengl_and_exception_findings(self) -> None:
        self.assertIsNotNone(check_stall(STALL_THRESHOLD_MS + 1))
        self.assertIsNone(check_stall(STALL_THRESHOLD_MS - 1))
        self.assertIsNotNone(classify_qt_message("GL_INVALID_OPERATION: glDrawArrays"))
        self.assertIsNotNone(classify_qt_message("QOpenGLShaderProgram: shader compilation failed"))
        self.assertIsNone(classify_qt_message("ordinary message"))

        reset_stall_excluded_ms()
        with exclude_from_stall():
            wait_events(15)
        self.assertGreaterEqual(consume_stall_excluded_ms(), 10.0)
        self.assertEqual(consume_stall_excluded_ms(), 0.0)

        # wait_events 중 이벤트 루프에서 발생한 실제 블로킹은 제외 시간에 흡수되면 안 됨
        reset_stall_excluded_ms()
        QTimer.singleShot(0, lambda: time.sleep(0.25))
        started = time.perf_counter()
        wait_events(15)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        excluded_ms = consume_stall_excluded_ms()
        self.assertAlmostEqual(excluded_ms, 15.0, delta=1.0)
        residual_ms = max(0.0, elapsed_ms - excluded_ms)
        self.assertGreater(residual_ms, 200.0)
        self.assertIsNotNone(check_stall(residual_ms, threshold_ms=180))

        monitor = ProbeRuntimeMonitor()
        monitor.record_message(QtMsgType.QtWarningMsg, 'Unknown hw device type "none"')
        self.assertEqual(monitor.collecting_findings(), [])
        monitor.record_message(QtMsgType.QtWarningMsg, "plain Qt warning")
        monitor.record_message(QtMsgType.QtWarningMsg, "GL_INVALID_VALUE from GL")
        try:
            raise ValueError("slot boom")
        except ValueError:
            tb = sys.exc_info()[2]
            monitor.record_exception(ValueError, ValueError("slot boom"), tb)
        findings = monitor.collecting_findings()
        self.assertGreaterEqual(len(findings), 3)
        self.assertTrue(all(item.rule_id == RULE_RUNTIME_STALL for item in findings))
        self.assertTrue(any("OpenGL" in item.detail for item in findings))
        self.assertTrue(any("slot boom" in item.detail for item in findings))
        self.assertEqual(monitor.collecting_findings(), [])

    def test_r6_contrast_ratio_functions_and_qt_findings(self) -> None:
        black = parse_color("#000000")
        white = parse_color("#ffffff")
        self.assertIsNotNone(black)
        self.assertIsNotNone(white)
        assert black is not None and white is not None
        self.assertAlmostEqual(contrast_ratio(black, white), 21.0, places=1)
        self.assertTrue(contrast_meets_minimum(black, white))
        self.assertFalse(contrast_meets_minimum(parse_color("#777777") or (0, 0, 0), parse_color("#888888") or (0, 0, 0)))
        self.assertEqual(CONTRAST_MIN_RATIO, 3.0)

        low = QLabel("low contrast text")
        low.setStyleSheet("color: #777777; background-color: #888888;")
        self._show(low)
        self.assertTrue(
            any(item.rule_id == RULE_THEME_CONTRAST for item in find_contrast_findings([low]))
        )

        good = QLabel("good contrast text")
        good.setStyleSheet("color: #000000; background-color: #ffffff;")
        self._show(good)
        self.assertEqual(find_contrast_findings([good]), [])

        # 투명 배경 버튼은 검은색 (0,0,0)이 아니라 조상 배경색을 따라가야 함
        container = QWidget()
        container.setStyleSheet("background-color: #ffffff;")
        transparent_btn = QPushButton("열: 기본", container)
        pal = transparent_btn.palette()
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#0f172a"))
        pal.setColor(QPalette.ColorRole.Button, QColor(0, 0, 0, 0))
        transparent_btn.setPalette(pal)
        self._show(container)
        self.assertEqual(find_contrast_findings([container]), [])

        # 구분선 장식 라벨과 :disabled 의사 상태 색은 오탐하지 않음
        sep = QLabel("|")
        sep.setObjectName("CompareMetaSeparator")
        sep.setStyleSheet("color: #333333; background-color: #121212;")
        self._show(sep)
        self.assertEqual(find_contrast_findings([sep]), [])

        pseudo = QPushButton("정상 버튼")
        pseudo.setStyleSheet(
            "QPushButton { color: #000000; background-color: #ffffff; } "
            "QPushButton:disabled { color: #dddddd; }"
        )
        self._show(pseudo)
        self.assertEqual(find_contrast_findings([pseudo]), [])

    def test_r6_stale_theme_stylesheet_true_positive_and_current_negative(self) -> None:
        stale = QLabel("stale")
        stale.setStyleSheet(f"color: {DARK_PALETTE.text_primary}; background-color: {DARK_PALETTE.bg_base};")
        self._show(stale)
        findings = find_stale_theme_findings(LIGHT_PALETTE, DARK_PALETTE, [stale])
        self.assertTrue(any(item.rule_id == RULE_THEME_CONTRAST for item in findings))

        # 자식 위젯의 이전 테마 인라인 스타일시트도 감지해야 함
        parent = QWidget()
        child_stale = QLabel("child stale", parent)
        child_stale.setStyleSheet(f"background-color: {DARK_PALETTE.bg_base};")
        self._show(parent)
        child_findings = find_stale_theme_findings(LIGHT_PALETTE, DARK_PALETTE, [parent])
        self.assertTrue(any(item.widget_class == "QLabel" for item in child_findings))

        current = QLabel("current")
        current.setStyleSheet(f"color: {DARK_PALETTE.text_primary}; background-color: {DARK_PALETTE.bg_base};")
        self._show(current)
        self.assertEqual(find_stale_theme_findings(DARK_PALETTE, LIGHT_PALETTE, [current]), [])

    def test_capture_time_check_preserves_finding_after_widget_closes(self) -> None:
        clipped = QLabel("캡처 시점에 잘렸다가 단계 종료 전에 닫히는 라벨입니다")
        clipped.setFixedSize(30, 20)
        self._show(clipped)
        collected: list[Finding] = []
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ScenarioContext(
                window=cast("Any", clipped),
                videos_dir=tmp,
                out_dir=tmp,
                findings=collected,
                current_scenario="UC-TEST",
                current_step="popup_step",
                condition="dark_pt10_900x600",
                on_capture=lambda target, rel: collected.extend(
                    collect_tree_findings(
                        [target],
                        scenario="UC-TEST",
                        step="popup_step",
                        capture=rel,
                    )
                ),
            )
            rel = ctx.capture("popup_shot", clipped)
            clipped.hide()
            QApplication.processEvents()
            self.assertEqual(find_text_clipping_findings([clipped]), [])
            self.assertTrue(
                any(item.rule_id == RULE_TEXT_CLIPPING and item.capture == rel for item in collected)
            )

    def test_r1_styled_tab_bar_is_judged_by_tab_geometry(self) -> None:
        tab_bar = QTabBar()
        tab_bar.setStyleSheet("QTabBar::tab { font-size: 6pt; padding: 2px 4px; }")
        font = tab_bar.font()
        font.setPointSize(20)
        tab_bar.setFont(font)
        tab_bar.addTab("WWWWWWWWWW")
        self._show(tab_bar)
        self.assertEqual(find_text_clipping_findings([tab_bar]), [])

        tab_bar.setUsesScrollButtons(False)
        tab_bar.setFixedWidth(20)
        QApplication.processEvents()
        self.assertTrue(
            any(item.rule_id == RULE_TEXT_CLIPPING for item in find_text_clipping_findings([tab_bar]))
        )

    def test_r3_menu_bounds_use_full_screen_geometry(self) -> None:
        screen = mock.Mock()
        screen.geometry.return_value = QRect(0, 0, 1440, 900)
        screen.availableGeometry.return_value = QRect(0, 0, 1440, 868)
        menu = QMenu()
        window = QWidget()
        self.addCleanup(self._dispose, menu)
        self.addCleanup(self._dispose, window)
        self.assertEqual(offscreen_bounds(menu, screen), screen.geometry.return_value)
        self.assertEqual(offscreen_bounds(window, screen), screen.availableGeometry.return_value)

    def test_r4_window_leak_ignores_owned_popups_and_value_holders(self) -> None:
        owner = QWidget()
        self._show(owner)
        before = set(QApplication.topLevelWidgets())
        button = QToolButton(owner)
        button.setMenu(QMenu(button))
        combo = QComboBox(owner)
        combo.addItem("a")
        _ = combo.view()
        holder = CustomIntegerSpinBox(minimum=0, maximum=1, step=1, value=0)
        self.addCleanup(self._dispose, holder)
        QApplication.processEvents()
        self.assertEqual(check_window_leaks(before), [])

        orphan = QWidget()
        self.addCleanup(self._dispose, orphan)
        self.assertEqual([item.widget_class for item in check_window_leaks(before)], ["QWidget"])

    def test_r5_known_qt_warnings_are_kept_as_info(self) -> None:
        monitor = ProbeRuntimeMonitor()
        template = (
            "QWindowsWindow::setGeometry: Unable to set geometry 2880x1692+0+46 on window. "
            "Resulting geometry: {size}+0+45"
        )
        for message in (
            "QEventDispatcherWin32Private::registerTimer: Failed to create a precise timer",
            "QObject::disconnect: wildcard call disconnects from destroyed signal of QFFmpeg::Demuxer::unnamed",
            template.format(size="2880x1691"),
            template.format(size="2880x1400"),
        ):
            monitor.record_message(QtMsgType.QtWarningMsg, message)
        self.assertEqual(
            [item.severity for item in monitor.collecting_findings()],
            ["info", "info", "info", "warning"],
        )

    def test_r6_low_palette_contrast_is_confirmed_by_rendering(self) -> None:
        def stage(background: str, label_color: str) -> QFrame:
            frame = QFrame()
            frame.setObjectName("Stage")
            frame.setStyleSheet(
                f"QFrame#Stage {{ background-color: {background}; }} QFrame#Stage QLabel {{ color: {label_color}; }}"
            )
            label = QLabel("MMMMMMMM", frame)
            label.resize(160, 30)
            palette = label.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor("#f5f6f8"))
            label.setPalette(palette)
            frame.resize(200, 60)
            self._show(frame)
            return frame

        # - 어두운 선택자 배경 위 밝은 글자는 색 정보상 미달이어도 실제 렌더로 통과
        self.assertEqual(find_contrast_findings([stage("#101010", "#f5f5f5")]), [])
        self.assertTrue(find_contrast_findings([stage("#f0f0f0", "#e8e8e8")]))

    def test_run_menu_exec_returns_without_waiting_for_next_timer(self) -> None:
        owner = QWidget()
        self._show(owner)
        menu = QMenu(owner)
        menu.addAction("a")
        later = QTimer(owner)
        later.setSingleShot(True)
        later.start(3000)

        def handle() -> None:
            _ = check_esc_close(menu)

        def open_menu() -> None:
            _ = menu.exec(QPoint(0, 0))

        started = time.perf_counter()
        run_menu_exec(owner, handle, open_menu)
        self.assertLess(time.perf_counter() - started, 1.5)

    def test_gl_release_runs_cleanup_and_reports_gl_error(self) -> None:
        for errors, expected in (([0, 0, 0], []), ([0, 1282, 0], ["error"])):
            canvas = mock.Mock()
            gl = mock.Mock()
            gl.glGetError.side_effect = errors
            with mock.patch("scripts.ux_probe_interaction.QOpenGLVersionFunctionsFactory") as factory:
                factory.get.return_value = gl
                findings = check_gl_release(canvas)
            self.assertEqual([item.severity for item in findings], expected)
            canvas._cleanup_gl.assert_called_once_with()
            canvas.initializeGL.assert_called_once_with()

        invalid = mock.Mock()
        invalid.isValid.return_value = False
        self.assertEqual([item.severity for item in check_gl_release(invalid)], ["warning"])

    def test_reveal_diagnostics_card_expands_the_section_that_holds_the_report_button(self) -> None:
        dialog = QDialog()
        self.addCleanup(dialog.deleteLater)
        section = CollapsibleSection("고급 설정", parent=dialog)
        button = QPushButton()
        button.setAccessibleName(CREATE_REPORT_ACCESSIBLE_NAME)
        section.add_widget(button)

        reveal_diagnostics_card(dialog)

        self.assertTrue(section.is_expanded())
        with self.assertRaises(LookupError):
            reveal_diagnostics_card(QDialog(dialog))


if __name__ == "__main__":
    unittest.main(verbosity=2)
