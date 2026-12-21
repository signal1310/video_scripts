"""설정 변경 컨트롤러의 초기화 전 스냅샷과 설정 변경 히스토리 병합 특성 검증"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.config import ClassifierConfig, SavingsConfig, ThresholdsConfig
from src.core.settings.app_state import AppState, load_app_state
from src.core.settings.ui_state import DEFAULT_THEME_MODE
from src.gui.controllers.encode_coordinator import EncodeCoordinator
from src.gui.settings.settings_dialog import SettingsDialog
from src.gui.theme import ThemeManager
from tests._gui_helpers import isolate_app_state
from tests._gui_window_base import GuiWindowTestCase

_APP = QApplication.instance() or QApplication([])


class SettingsChangeCharacterizationTests(GuiWindowTestCase):
    """설정 변경 컨트롤러가 유지해야 할 초기화와 히스토리 동작"""

    def setUp(self) -> None:
        super().setUp()
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        isolate_app_state(self, work.name)
        ThemeManager().set_mode(DEFAULT_THEME_MODE)
        _APP.processEvents()

    def test_reset_confirmation_keeps_pre_reset_theme_for_undo(self) -> None:
        """전체 초기화 확인 직후에 보관한 테마가 초기화 뒤 되돌리기로 복원되는지 검증"""
        mw, _ = self._loaded_window()
        manager = ThemeManager()
        manager.set_mode(ThemeManager.MODE_DARK)
        _APP.processEvents()
        self.assertEqual(mw._app_state.ui.theme_mode, ThemeManager.MODE_DARK)

        with mock.patch.object(mw, "_re_evaluate_async"):
            mw.settings_change.on_settings_reset_confirmed()
            # - 설정 창이 테마를 먼저 기본값으로 바꾸는 순서를 재현
            manager.set_mode(DEFAULT_THEME_MODE)
            _APP.processEvents()
            mw.settings_change.on_settings_reset(AppState())
            _APP.processEvents()

        self.assertEqual(manager.mode, DEFAULT_THEME_MODE)
        self.assertEqual(mw.menu.act_undo.text(), "되돌리기 (전체 초기화)")
        with mock.patch.object(mw, "_re_evaluate_async"):
            mw.shortcuts.trigger_undo()
            _APP.processEvents()
        self.assertEqual(manager.mode, ThemeManager.MODE_DARK)
        self.assertEqual(mw._app_state.ui.theme_mode, ThemeManager.MODE_DARK)

    def test_reset_is_rejected_and_snapshot_discarded_while_work_is_busy(self) -> None:
        """작업이 도는 동안 전체 초기화를 거절하고 보관한 초기화 전 스냅샷도 버리는지 검증"""
        mw, _ = self._loaded_window()
        manager = ThemeManager()
        manager.set_mode(ThemeManager.MODE_DARK)
        _APP.processEvents()
        mw.settings_change.on_settings_reset_confirmed()

        with (
            mock.patch.object(mw._tasks, "is_running", return_value=True),
            mock.patch.object(mw, "_re_evaluate_async") as reevaluate,
        ):
            mw.settings_change.on_settings_reset(AppState())

        reevaluate.assert_not_called()
        self.assertEqual(mw._app_state.ui.theme_mode, ThemeManager.MODE_DARK)
        self.assertIsNone(mw.settings_change._pre_reset_state)
        self.assertEqual(mw.shortcuts._history.undo_count, 0)

    def test_normal_reset_applies_fresh_state_and_records_undo(self) -> None:
        """정상 전체 초기화가 새 상태, 분류기, 위젯, 대화상자, 되돌리기를 모두 갱신하는지 검증"""
        mw, _ = self._loaded_window()
        manager = ThemeManager()
        manager.set_mode(ThemeManager.MODE_DARK)
        _APP.processEvents()
        mw.settings_change.on_shortcuts_changed({"view.show_logs": "Ctrl+P"})
        classifier = mw.classifier
        assert classifier is not None

        fresh = AppState()
        fresh.ui.recursive_scan = True
        fresh.ui.shortcuts = {"edit.open_settings": "Ctrl+Alt+S"}
        fresh.analysis.thresholds.over_bitrate_ratio = 1.85
        mw.settings_change.on_settings_reset_confirmed()
        with (
            mock.patch.object(mw, "_re_evaluate_async") as reevaluate,
            mock.patch.object(
                mw, "_sync_widgets_from_session", wraps=mw._sync_widgets_from_session
            ) as sync_widgets,
            mock.patch.object(mw.dialogs, "sync_criteria") as sync_criteria,
        ):
            mw.settings_change.on_settings_reset(fresh)

        self.assertIsNone(mw.settings_change._pre_reset_state)
        self.assertIsNot(mw._app_state, fresh)
        self.assertTrue(mw._app_state.ui.recursive_scan)
        self.assertEqual(
            mw._app_state.ui.shortcuts, {"edit.open_settings": "Ctrl+Alt+S"}
        )
        self.assertAlmostEqual(
            mw._app_state.analysis.thresholds.over_bitrate_ratio, 1.85
        )
        self.assertAlmostEqual(classifier.config.thresholds.over_bitrate_ratio, 1.85)
        self.assertTrue(classifier.recursive)
        self.assertEqual(classifier.exception_tokens, [])
        sync_widgets.assert_called_once()
        sync_criteria.assert_called_once_with(mw._app_state.to_classifier_config())
        reevaluate.assert_called_once()
        self.assertEqual(mw.menu.act_undo.text(), "되돌리기 (전체 초기화)")

    def test_preview_changes_save_session_and_sync_open_settings_dialog(self) -> None:
        """미리 보기 변경이 세션에 저장되고 열린 설정 대화상자 사본을 함께 맞추는지 검증"""
        mw, _ = self._loaded_window()
        mw.open_settings()
        dlg = mw.dialogs.settings_dialog
        assert dlg is not None

        mw.settings_change.on_preview_audio_changed(40, True)
        mw.settings_change.on_preview_rate_changed(1.5)
        mw.settings_change.on_preview_settings_changed()

        ui = mw._app_state.ui
        self.assertEqual((ui.preview_volume, ui.preview_muted), (40, True))
        self.assertEqual(ui.preview_playback_rate, 1.5)
        dialog_ui = dlg._app_state.ui
        self.assertEqual((dialog_ui.preview_volume, dialog_ui.preview_muted), (40, True))
        self.assertEqual(dialog_ui.preview_playback_rate, 1.5)

    def test_exception_editor_and_rule_callbacks_record_history(self) -> None:
        """예외 규칙 편집기 열기와 적용, 예외 규칙 변경이 세션과 되돌리기를 갱신하는지 검증"""
        mw, _ = self._loaded_window()
        mw.filter_bar.sync_filter_state(search="", exception_tokens=["v.codec == 'hevc'"])

        with mock.patch.object(mw.dialogs, "open_exception_editor") as open_editor:
            mw.settings_change.on_open_exception_editor()
        open_editor.assert_called_once()
        args, kwargs = open_editor.call_args
        self.assertEqual(args[0], ["v.codec == 'hevc'"])
        self.assertEqual(args[1], mw._app_state.ui.disabled_exception_tokens)
        self.assertEqual(kwargs["on_applied"], mw.settings_change.on_exception_rules_applied)
        self.assertFalse(kwargs["busy"])
        with (
            mock.patch.object(mw._tasks, "is_running", return_value=True),
            mock.patch.object(mw.dialogs, "open_exception_editor") as open_editor,
        ):
            mw.settings_change.on_open_exception_editor()
        open_editor.assert_not_called()

        with mock.patch.object(mw, "_re_evaluate_async"):
            mw.settings_change.on_exception_rules_applied(
                ["v.width >= 1280"], ["v.codec == 'hevc'"]
            )
        self.assertEqual(mw.filter_bar.get_exception_tokens(), ["v.width >= 1280"])
        self.assertEqual(mw._app_state.ui.disabled_exception_tokens, ["v.codec == 'hevc'"])
        self.assertEqual(mw.menu.act_undo.text(), "되돌리기 (예외 규칙 편집)")

        mw.filter_bar.sync_filter_state(search="", exception_tokens=["v.codec == 'hevc'"])
        with mock.patch.object(mw, "_re_evaluate_async") as reevaluate:
            mw.settings_change.on_exceptions_changed()
        reevaluate.assert_called_once()
        self.assertEqual(mw._app_state.ui.exception_tokens, ["v.codec == 'hevc'"])
        self.assertEqual(mw.menu.act_undo.text(), "되돌리기 (예외 규칙 변경)")

    def test_change_callbacks_are_ignored_while_tasks_run(self) -> None:
        """작업 실행 중 예외 규칙, 판별 기준, 설정 적용 콜백이 상태를 바꾸지 않는지 검증"""
        mw, root = self._loaded_window()
        mw.filter_bar.sync_filter_state(search="", exception_tokens=["v.codec == 'hevc'"])
        initial_ratio = mw._app_state.analysis.thresholds.over_bitrate_ratio
        with (
            mock.patch.object(mw._tasks, "is_running", return_value=True),
            mock.patch.object(mw, "_re_evaluate_async") as reevaluate,
        ):
            mw.settings_change.on_exception_rules_applied(
                ["v.width >= 1280"], ["v.codec == 'hevc'"]
            )
            mw.settings_change.on_exceptions_changed()
            mw.settings_change.on_criteria_changed(
                ThresholdsConfig(over_bitrate_ratio=1.95), SavingsConfig()
            )
            mw.settings_change.apply_settings(
                ClassifierConfig(
                    thresholds=ThresholdsConfig(over_bitrate_ratio=1.9)
                ),
                root,
            )
        reevaluate.assert_not_called()
        self.assertEqual(mw.filter_bar.get_exception_tokens(), ["v.codec == 'hevc'"])
        self.assertAlmostEqual(
            mw._app_state.analysis.thresholds.over_bitrate_ratio, initial_ratio
        )
        self.assertEqual(mw.shortcuts._history.undo_count, 0)

    def test_frame_analysis_and_encode_busy_block_settings_callbacks(self) -> None:
        """화질 분석이나 인코딩 배치 중에는 예외 편집기 열기와 설정, 기준 변경이 차단되는지 검증"""
        for label, make_busy in (
            (
                "frame",
                lambda mw: mock.patch.object(
                    type(mw.frame_analysis),
                    "is_running",
                    new_callable=mock.PropertyMock,
                    return_value=True,
                ),
            ),
            (
                "encode",
                lambda mw: mock.patch.object(
                    EncodeCoordinator,
                    "is_running",
                    new_callable=mock.PropertyMock,
                    return_value=True,
                ),
            ),
        ):
            with self.subTest(provider=label):
                mw, root = self._loaded_window()
                mw.filter_bar.sync_filter_state(
                    search="", exception_tokens=["v.codec == 'hevc'"]
                )
                initial_ratio = mw._app_state.analysis.thresholds.over_bitrate_ratio
                with (
                    make_busy(mw),
                    mock.patch.object(mw._tasks, "is_running", return_value=False),
                    mock.patch.object(mw.dialogs, "open_exception_editor") as open_editor,
                    mock.patch.object(mw, "_re_evaluate_async") as reevaluate,
                ):
                    self.assertTrue(mw._is_work_busy())
                    mw.settings_change.on_open_exception_editor()
                    mw.settings_change.on_exception_rules_applied(
                        ["v.width >= 1280"], ["v.codec == 'hevc'"]
                    )
                    mw.settings_change.on_exceptions_changed()
                    mw.settings_change.on_criteria_changed(
                        ThresholdsConfig(over_bitrate_ratio=1.95), SavingsConfig()
                    )
                    mw.settings_change.apply_settings(
                        ClassifierConfig(
                            thresholds=ThresholdsConfig(over_bitrate_ratio=1.9)
                        ),
                        root,
                    )
                open_editor.assert_not_called()
                reevaluate.assert_not_called()
                self.assertEqual(
                    mw.filter_bar.get_exception_tokens(), ["v.codec == 'hevc'"]
                )
                self.assertAlmostEqual(
                    mw._app_state.analysis.thresholds.over_bitrate_ratio, initial_ratio
                )
                self.assertEqual(mw.shortcuts._history.undo_count, 0)

    def test_settings_tab_shortcuts_and_hints_callbacks_persist_state(self) -> None:
        """설정 탭, 단축키, 쉬운 설명 콜백이 세션 상태와 저장, 메뉴, 되돌리기를 갱신하는지 검증"""
        mw, _ = self._loaded_window()
        with mock.patch.object(mw._session, "persist") as persist:
            mw.settings_change.on_settings_tab_changed(SettingsDialog.TAB_SHORTCUTS)
            self.assertEqual(
                mw._app_state.ui.layout.settings_tab, SettingsDialog.TAB_SHORTCUTS
            )
            persist.assert_called_once()
            persist.reset_mock()
            mw.settings_change.on_settings_tab_changed(SettingsDialog.TAB_SHORTCUTS)
            persist.assert_not_called()

        mw.settings_change.on_shortcuts_changed({"view.show_logs": "Ctrl+P"})
        self.assertEqual(
            mw._app_state.ui.shortcuts, {"view.show_logs": "Ctrl+P"}
        )
        self.assertEqual(mw.menu.act_show_logs.shortcut().toString(), "Ctrl+P")
        self.assertEqual(load_app_state().ui.shortcuts, {"view.show_logs": "Ctrl+P"})
        self.assertEqual(mw.menu.act_undo.text(), "되돌리기 (단축키 변경)")

        mw.settings_change.on_setting_hints_changed(False)
        self.assertFalse(mw._app_state.ui.show_setting_hints)

    def test_apply_settings_re_evaluates_same_folder_and_restores_on_folder_change(
        self,
    ) -> None:
        """같은 폴더 설정 변경의 캐시 재평가와 히스토리 병합, 폴더 변경의 뷰 초기화와 복원 시작을 검증"""
        mw, root = self._loaded_window()
        classifier = mw.classifier
        assert classifier is not None
        self.assertTrue(classifier.has_cache)
        with (
            mock.patch.object(mw, "_re_evaluate_async") as reevaluate,
            mock.patch.object(mw.dialogs, "sync_criteria") as sync_criteria,
        ):
            first_cfg = ClassifierConfig(
                thresholds=ThresholdsConfig(over_bitrate_ratio=1.9)
            )
            mw.settings_change.apply_settings(first_cfg, root)
            self.assertAlmostEqual(
                mw._app_state.analysis.thresholds.over_bitrate_ratio, 1.9
            )
            self.assertAlmostEqual(
                classifier.config.thresholds.over_bitrate_ratio, 1.9
            )
            sync_criteria.assert_called_once_with(first_cfg)
            reevaluate.assert_called_once()
            self.assertEqual(mw.shortcuts._history.undo_count, 1)
            self.assertEqual(mw.menu.act_undo.text(), "되돌리기 (환경 설정 변경)")

            second_cfg = ClassifierConfig(
                thresholds=ThresholdsConfig(over_bitrate_ratio=1.95)
            )
            mw.settings_change.apply_settings(second_cfg, root)
            self.assertEqual(mw.shortcuts._history.undo_count, 1)
            self.assertEqual(sync_criteria.call_count, 2)
            self.assertEqual(reevaluate.call_count, 2)

        with tempfile.TemporaryDirectory() as other:
            with (
                mock.patch.object(mw, "_re_evaluate_async") as reevaluate,
                mock.patch.object(mw, "_clear_analysis_view") as clear_view,
                mock.patch.object(mw._restore_flow, "start") as start_restore,
                mock.patch.object(mw.dialogs, "sync_criteria") as sync_criteria,
            ):
                mw.settings_change.apply_settings(ClassifierConfig(), other)
            clear_view.assert_called_once()
            start_restore.assert_called_once()
            reevaluate.assert_not_called()
            sync_criteria.assert_called_once()
        self.assertEqual(mw.shortcuts._history.undo_count, 1)

    def test_consecutive_criteria_changes_merge_into_one_history_step(self) -> None:
        """연속 판별 기준 변경이 하나의 되돌리기 단계로 병합되는지 검증"""
        mw, _ = self._loaded_window()
        initial_ratio = mw._app_state.analysis.thresholds.over_bitrate_ratio
        with mock.patch.object(mw, "_re_evaluate_async"):
            mw.settings_change.on_criteria_changed(
                ThresholdsConfig(over_bitrate_ratio=1.9), SavingsConfig()
            )
            mw.settings_change.on_criteria_changed(
                ThresholdsConfig(over_bitrate_ratio=1.95), SavingsConfig()
            )

        self.assertEqual(mw.shortcuts._history.undo_count, 1)
        self.assertEqual(mw.menu.act_undo.text(), "되돌리기 (판별 기준 조정)")
        with mock.patch.object(mw, "_re_evaluate_async"):
            mw.shortcuts.trigger_undo()
            _APP.processEvents()
        self.assertAlmostEqual(
            mw._app_state.analysis.thresholds.over_bitrate_ratio, initial_ratio, places=2
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
