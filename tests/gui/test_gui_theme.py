"""GUI 테마, 팔레트, 스타일시트 단위 테스트"""

import ctypes
import importlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QAction, QColor, QPalette
from PyQt6.QtWidgets import QApplication, QCheckBox, QMenu, QWidget

import src.gui.styles.icons as icons_mod
from src.gui.dialogs.exception_rules_dialog import ExceptionRulesDialog
from src.gui.help.help_dialog import HelpDialog
from src.gui.styles.icons import build_svg_xml, get_active_palette, get_icon
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE, ThemePalette
from src.gui.theme import ThemeManager, apply_window_title_bar_theme, build_qpalette, build_stylesheet
from tests._gui_helpers import GuiTestCase

# 헤드리스 테스트 환경을 위한 오프스크린 설정
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])


def _parse_color(value: str) -> tuple[float, float, float, float]:
    """팔레트 색 문자열(`#rrggbb`, `rgba(r, g, b, a)`)을 0..1 채널과 알파로 해석

    - 팔레트의 반투명 색은 CSS 표기 문자열이라 QColor가 직접 해석하지 못함
    """
    text = value.strip()
    if text.startswith("rgba(") and text.endswith(")"):
        parts = [part.strip() for part in text[5:-1].split(",")]
        channels = [
            float(part.removesuffix("%")) / (100.0 if part.endswith("%") else 255.0)
            for part in parts
        ]
        return channels[0], channels[1], channels[2], channels[3]
    color = QColor(text)
    return color.redF(), color.greenF(), color.blueF(), color.alphaF()


def _luminance(value: str) -> float:
    """WCAG 상대 휘도. sRGB 채널을 선형 값으로 되돌려 가중 합산"""
    red, green, blue, _ = _parse_color(value)
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (red, green, blue)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(foreground: str, background: str) -> float:
    """두 색의 WCAG 대비비. 밝은 쪽을 분자로 두어 1 이상"""
    hi, lo = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _composite(layer: str, backdrop: str) -> str:
    """반투명 층을 불투명 배경 위에 합성한 불투명 16진 색

    - QSS는 반투명 배경을 그대로 받아 실제로는 아래 표면과 섞이므로 대비는 합성색으로 재야 함
    """
    red, green, blue, alpha = _parse_color(layer)
    base_red, base_green, base_blue, _ = _parse_color(backdrop)
    mixed = (
        red * alpha + base_red * (1 - alpha),
        green * alpha + base_green * (1 - alpha),
        blue * alpha + base_blue * (1 - alpha),
    )
    return QColor.fromRgbF(*mixed).name()


class TestGUIThemeModule(GuiTestCase):
    """ThemeManager 팔레트, QSS 전환, SVG 아이콘 동적 색칠, 캐시 폴백 및 레지스트리 핸들 해제를 검증"""

    def test_native_palette_follows_the_app_theme_on_every_mode_change(self) -> None:
        """QSS가 없는 네이티브 위젯도 OS 색상 모드와 무관하게 선택한 앱 테마의 색을 쓰는지 검증"""
        app = QApplication.instance()
        self.assertIsInstance(app, QApplication)
        assert isinstance(app, QApplication)
        mgr = ThemeManager()
        self.addCleanup(mgr.set_mode, mgr.mode)
        mgr.set_mode(ThemeManager.MODE_LIGHT)
        self.assertEqual(app.palette().color(QPalette.ColorRole.Base), QColor(LIGHT_PALETTE.bg_input))
        self.assertEqual(app.palette().color(QPalette.ColorRole.Text), QColor(LIGHT_PALETTE.text_primary))
        mgr.set_mode(ThemeManager.MODE_DARK)
        self.assertEqual(app.palette().color(QPalette.ColorRole.Window), QColor(DARK_PALETTE.bg_base))
        self.assertEqual(app.palette().color(QPalette.ColorRole.Base), QColor(DARK_PALETTE.bg_input))

    def test_build_qpalette_maps_tokens_and_muted_disabled_text(self) -> None:
        palette = build_qpalette(LIGHT_PALETTE)
        self.assertEqual(palette.color(QPalette.ColorRole.Highlight), QColor(LIGHT_PALETTE.bg_selected))
        self.assertEqual(palette.color(QPalette.ColorRole.Accent), QColor(LIGHT_PALETTE.accent_blue))
        self.assertEqual(
            palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Accent),
            QColor(LIGHT_PALETTE.text_muted),
        )
        self.assertEqual(
            palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text),
            QColor(LIGHT_PALETTE.text_muted),
        )

    def test_preview_order_list_has_a_named_stylesheet_rule(self) -> None:
        self.assertIn("QListWidget#PreviewOrderList {", build_stylesheet(LIGHT_PALETTE))
        self.assertIn("QListWidget#PreviewOrderList::item:selected", build_stylesheet(DARK_PALETTE))

    def test_theme_manager_modes_and_palette_switch(self) -> None:
        """ThemeManager의 다크(무채색), 라이트, 시스템 모드 전환 및 QSS 생성을 검증"""
        mgr = ThemeManager()
        self.addCleanup(mgr.set_mode, mgr.mode)
        # 1. 다크 모드 (무채색 계열) 검증
        mgr.set_mode(ThemeManager.MODE_DARK)
        self.assertEqual(mgr.mode, ThemeManager.MODE_DARK)
        self.assertTrue(mgr.current_palette.is_dark)
        self.assertEqual(mgr.current_palette.bg_base, "#121212")

        # 2. 라이트 모드 (고대비 깔끔한 톤) 검증
        mgr.set_mode(ThemeManager.MODE_LIGHT)
        self.assertEqual(mgr.mode, ThemeManager.MODE_LIGHT)
        self.assertFalse(mgr.current_palette.is_dark)
        self.assertEqual(mgr.current_palette.bg_base, "#F5F6F8")

        # 3. QSS 스타일시트 렌더링 무결성 검증
        qss_dark = build_stylesheet(DARK_PALETTE)
        self.assertIn("#121212", qss_dark)
        self.assertIn("QMenuBar", qss_dark)
        self.assertIn("QFrame#ExceptionRulesPopoverCard", qss_dark)
        qss_light = build_stylesheet(LIGHT_PALETTE)
        self.assertIn("#F5F6F8", qss_light)
        self.assertIn("QMenuBar", qss_light)
        self.assertIn("QFrame#ExceptionRulesPopoverCard", qss_light)
        self.assertIn("QListWidget#ColumnFilterValueList::item:selected", qss_light)
        self.assertIn(f"selection-color: {LIGHT_PALETTE.text_primary}", qss_light)

        # 3-1. 예외 규칙 편집기 및 사용 가이드 다크/라이트 테마 적용 검증
        rules_dlg = ExceptionRulesDialog(["sample"], ["disabled_tag"])
        self.addCleanup(rules_dlg.close)
        rules_dlg.apply_theme(LIGHT_PALETTE)
        self.assertIn("#F5F6F8", rules_dlg.styleSheet())
        rules_dlg.apply_theme(DARK_PALETTE)
        self.assertIn("#121212", rules_dlg.styleSheet())

        help_dlg = HelpDialog()
        self.addCleanup(help_dlg.close)
        help_dlg.apply_theme(LIGHT_PALETTE)
        self.assertIn("#F5F6F8", help_dlg.styleSheet())
        self.assertIn(
            LIGHT_PALETTE.text_primary.lower(),
            help_dlg.browser_guide.toHtml().lower(),
        )
        help_dlg.apply_theme(DARK_PALETTE)
        self.assertIn("#121212", help_dlg.styleSheet())

        # 4. 시스템 적응형 모드 설정 검증
        mgr.set_mode(ThemeManager.MODE_SYSTEM)
        self.assertEqual(mgr.mode, ThemeManager.MODE_SYSTEM)
        self.assertIn(mgr.current_palette, (DARK_PALETTE, LIGHT_PALETTE))

    def test_svg_icon_rendering(self) -> None:
        """SVG 템플릿으로부터 QIcon 인스턴스가 인메모리에서 정상 생성되고 유효한 픽스맵을 갖는지 검증"""
        svg_xml = build_svg_xml("settings", color="#2563EB")
        self.assertIn("<svg", svg_xml)
        self.assertIn("#2563EB", svg_xml)

        icon = get_icon("settings", size=16)
        self.assertFalse(icon.isNull())
        pixmap = icon.pixmap(16, 16)
        self.assertEqual(pixmap.width(), 16)
        self.assertEqual(pixmap.height(), 16)

        for rotate_name in ("rotate-cw", "rotate-ccw", "rotate-180"):
            rot_icon = get_icon(rotate_name, size=12)
            self.assertFalse(rot_icon.isNull())

    def test_icon_theme_adaptation_and_contrast(self) -> None:
        """라이트/다크 테마에 따라 get_icon 기본 색상이 고대비로 자동 전환되는지 검증"""
        mgr = ThemeManager()
        self.addCleanup(mgr.set_mode, mgr.mode)

        # 라이트 모드 강제 적용
        mgr.set_mode(ThemeManager.MODE_LIGHT)
        self.assertEqual(get_active_palette().name, "light")
        icon_light = get_icon("folder", size=16)
        img_l = icon_light.pixmap(16, 16).toImage()
        # 불투명 픽셀 색상 수집 (라이트 모드는 진한 차콜 톤이어야 함)
        cols_l = {
            img_l.pixelColor(x, y).name()
            for x in range(16)
            for y in range(16)
            if img_l.pixelColor(x, y).alpha() > 100
        }
        self.assertTrue(any(c.startswith("#0e") or c.startswith("#0f") for c in cols_l))

        # 다크 모드로 전환
        mgr.set_mode(ThemeManager.MODE_DARK)
        self.assertEqual(get_active_palette().name, "dark")
        icon_dark = get_icon("folder", size=16)
        img_d = icon_dark.pixmap(16, 16).toImage()
        cols_d = {
            img_d.pixelColor(x, y).name()
            for x in range(16)
            for y in range(16)
            if img_d.pixelColor(x, y).alpha() > 100
        }
        self.assertTrue(any(c.startswith("#ed") or c.startswith("#ee") for c in cols_d))

    def test_icons_no_import_disk_write_and_cache_fallback(self) -> None:
        """icons 모듈 임포트 시 소스 트리에 파일 쓰기를 하지 않고 누락 시 캐시 폴더로 우회 생성하는지 검증"""
        with (
            patch("os.makedirs") as mock_makedirs,
            patch("builtins.open") as mock_open,
        ):
            importlib.reload(icons_mod)
            mock_makedirs.assert_not_called()
            mock_open.assert_not_called()

        with tempfile.TemporaryDirectory() as tmpdir:
            missing_assets = os.path.join(tmpdir, "readonly_missing")
            cache_dir = os.path.join(tmpdir, "user_cache")
            with (
                patch.object(icons_mod, "ASSETS_DIR", missing_assets),
                patch.object(icons_mod, "_get_icon_cache_dir", return_value=cache_dir),
            ):
                resolved = icons_mod.resolve_qss_icon_path("chevron-up", DARK_PALETTE)
                self.assertTrue(resolved.startswith(cache_dir.replace("\\", "/")))
                self.assertTrue(os.path.isfile(resolved))
                self.assertFalse(os.path.exists(missing_assets))

    def test_theme_manager_closes_windows_registry_key(self) -> None:
        """OS 다크 모드 레지스트리 조회 시 HKEY 핸들을 컨텍스트 매니저로 즉시 닫는지 검증"""
        mock_key = MagicMock()
        mock_key.__enter__.return_value = mock_key
        mock_key.__exit__.return_value = False
        mock_winreg = SimpleNamespace(
            HKEY_CURRENT_USER=object(),
            OpenKey=MagicMock(return_value=mock_key),
            QueryValueEx=MagicMock(return_value=(0, 4)),
        )

        with (
            patch.object(sys, "platform", "win32"),
            patch.dict(sys.modules, {"winreg": mock_winreg}),
            patch("src.gui.theme.QApplication.instance", return_value=None),
        ):
            self.assertTrue(ThemeManager.is_os_dark_mode())

        mock_key.__enter__.assert_called_once()
        mock_key.__exit__.assert_called_once()

    def test_windows_title_bar_theme_sync_and_fallback(self) -> None:
        """Windows DWM 제목 표시줄 테마 동기화, Win10 속성 폴백 및 offscreen 안전 차단을 검증"""
        win = QWidget()
        self.addCleanup(win.close)

        # 창 핸들 생성 전 / offscreen 환경에서는 안전하게 False 반환
        self.assertFalse(apply_window_title_bar_theme(win, is_dark=True))
        win.show()
        _APP.processEvents()
        self.assertFalse(apply_window_title_bar_theme(win, is_dark=True))

        recorded: list[tuple[int, int]] = []

        def _make_dwm_stub(*, fail_attr: int | None = None) -> Any:
            def _stub(
                _hwnd: Any, attr: ctypes.c_uint, val_ptr: Any, _size: Any
            ) -> int:
                val = ctypes.cast(val_ptr, ctypes.POINTER(ctypes.c_int)).contents.value
                recorded.append((attr.value, val))
                return 1 if fail_attr is not None and attr.value == fail_attr else 0

            return _stub

        fake_dwmapi = SimpleNamespace(
            DwmSetWindowAttribute=MagicMock(side_effect=_make_dwm_stub())
        )
        fake_user32 = SimpleNamespace(SetWindowPos=MagicMock())
        fake_windll = SimpleNamespace(dwmapi=fake_dwmapi, user32=fake_user32)

        with (
            patch.object(sys, "platform", "win32"),
            patch.object(_APP, "platformName", return_value="windows"),
            patch("src.gui.theme.ctypes.windll", fake_windll, create=True),
        ):
            self.assertTrue(apply_window_title_bar_theme(win, is_dark=True))
            self.assertEqual(recorded[-1], (20, 1))
            fake_user32.SetWindowPos.assert_called()

            # ThemeManager 모드 전환 시 열려 있는 최상위 창 제목 표시줄까지 동기화
            mgr = ThemeManager()
            prev_mode = mgr.mode
            self.addCleanup(mgr.set_mode, prev_mode)
            mgr.set_mode(ThemeManager.MODE_LIGHT)
            self.assertIn((20, 0), recorded)

            # Win10 구형 빌드(attr=20 실패) -> attr=19 폴백 검증
            recorded.clear()
            fake_dwmapi.DwmSetWindowAttribute.side_effect = _make_dwm_stub(fail_attr=20)
            self.assertTrue(apply_window_title_bar_theme(win, is_dark=True))
            self.assertEqual(recorded, [(20, 1), (19, 1)])

    def test_fg_cell_muted_softer_than_text_muted_in_both_themes(self) -> None:
        """다크/라이트 팔레트의 fg_cell_muted가 text_muted보다 배경에 가깝고 배경과 구분됨을 검증"""
        dark_bg = QColor(DARK_PALETTE.bg_card).lightness()
        dark_muted = QColor(DARK_PALETTE.text_muted).lightness()
        dark_cell = QColor(DARK_PALETTE.fg_cell_muted).lightness()
        self.assertGreater(dark_cell, dark_bg)
        self.assertLess(dark_cell, dark_muted)

        light_bg = QColor(LIGHT_PALETTE.bg_table_alt).lightness()
        light_muted = QColor(LIGHT_PALETTE.text_muted).lightness()
        light_cell = QColor(LIGHT_PALETTE.fg_cell_muted).lightness()
        self.assertGreater(light_cell, light_muted)
        self.assertLess(light_cell, light_bg)

    def test_fg_cell_muted_keeps_two_to_one_contrast(self) -> None:
        """일부러 흐리게 두는 fg_cell_muted가 두 테마의 표 기본 배경에서 같은 대비(2:1)임을 검증"""
        for pal in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=pal.name):
                self.assertAlmostEqual(_contrast(pal.fg_cell_muted, pal.bg_card), 2.0, places=2)

    def test_text_muted_meets_aa_contrast_on_surfaces(self) -> None:
        """text_muted가 카드, 기본 배경 위에서 WCAG AA 일반 텍스트 대비(4.5:1) 이상임을 검증"""
        for pal in (DARK_PALETTE, LIGHT_PALETTE):
            for surface in (pal.bg_card, pal.bg_base):
                with self.subTest(theme=pal.name, surface=surface):
                    self.assertGreaterEqual(_contrast(pal.text_muted, surface), 4.5)

    def test_interactive_foreground_pairs_meet_aa_contrast(self) -> None:
        """선택 배경, 높은 표면, 예외 강조 표면 위 핵심 글자색이 두 테마 모두 AA 대비를 넘는지 검증"""

        def _pairs(pal: ThemePalette) -> list[tuple[str, str, str]]:
            """(이름, 글자색, 배경색) 목록. 반투명 배경은 카드 위에 합성한 색을 씀"""
            soft_on_card = _composite(pal.exception_soft, pal.bg_card)
            return [
                # - 선택된 설정 탭, 요약 배지, 초기화 버튼은 선택 배경 위 액센트 글자
                ("settings_nav_checked", pal.fg_accent, pal.bg_selected),
                ("encode_summary_badge", pal.fg_accent, pal.bg_selected),
                ("clear_all_filters", pal.fg_accent, pal.bg_selected),
                ("encode_summary_badge_hover", pal.fg_accent, pal.bg_hover),
                # - 경로 자동완성 선택 줄은 진한 파랑 채움 위 흰 글자
                ("path_autocomplete_selected", pal.text_on_accent, pal.action_primary_bg),
                # - ffmpeg 상태 배지는 높은 표면 위 상태 글자
                ("ffmpeg_status_error", pal.fg_danger, pal.bg_elevated),
                ("ffmpeg_status_error_hover", pal.fg_danger, pal.bg_hover),
                ("ffmpeg_status_ok", pal.fg_saved_pos, pal.bg_elevated),
                # - 예외 규칙 알약, 배지, 도움말 탭은 예외 강조 표면 위 빨강 글자
                ("exception_match_pill", pal.exception_fg, soft_on_card),
                ("exception_match_badge", pal.exception_fg, soft_on_card),
                ("exception_helper_tab_checked", pal.exception_fg, pal.bg_card),
                ("exception_mode_pill", pal.exception_expr_fg, soft_on_card),
            ]

        for pal in (DARK_PALETTE, LIGHT_PALETTE):
            for name, foreground, background in _pairs(pal):
                with self.subTest(theme=pal.name, pair=name):
                    self.assertGreaterEqual(_contrast(foreground, background), 4.5)

    def test_vary_badge_tokens_are_distinct_warm_taupe_in_both_themes(self) -> None:
        """구간별 여백 차이 배지 토큰이 두 테마에서 각자 정의되고 따뜻한 갈색 계열인지 검증"""
        for pal in (DARK_PALETTE, LIGHT_PALETTE):
            background, foreground, border = pal.badge_vary
            self.assertEqual(3, len({background, foreground, border}), pal.name)
            # - 배경, 글자, 테두리 모두 빨강이 파랑보다 큰 따뜻한 색
            for token in (background, foreground, border, pal.fg_vary_icon):
                color = QColor(token)
                with self.subTest(theme=pal.name, token=token):
                    self.assertGreater(color.red(), color.blue())
        # - 두 테마의 같은 토큰이 서로 다른 값이어야 밝기 전환이 실제로 일어남
        self.assertNotEqual(DARK_PALETTE.badge_vary, LIGHT_PALETTE.badge_vary)
        self.assertNotEqual(DARK_PALETTE.fg_vary_icon, LIGHT_PALETTE.fg_vary_icon)

    def test_drop_overlay_is_nearly_opaque(self) -> None:
        """뒤의 빈 상태 안내 글자가 드롭 안내 문구와 겹쳐 읽히지 않을 만큼 불투명한지 검증"""
        for pal in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=pal.name):
                alpha = int(pal.drop_overlay_bg.rstrip(")").rsplit(",", 1)[1])
                self.assertGreaterEqual(alpha, 240)

    def test_stylesheet_uses_palette_tokens_for_overlay_colors(self) -> None:
        """드롭 오버레이, 분할 버튼 구분선 색상이 팔레트 토큰에서 오고 QSS 소스에 rgba 리터럴이 없음을 검증"""
        for pal in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(pal)
            self.assertIn(pal.drop_overlay_bg, qss)
            self.assertIn(pal.split_divider, qss)
        self.assertNotEqual(DARK_PALETTE.drop_overlay_bg, LIGHT_PALETTE.drop_overlay_bg)
        source = importlib.import_module("src.gui.styles.stylesheet")
        with open(source.__file__ or "", encoding="utf-8") as f:
            self.assertNotIn("rgba(", f.read())

    def test_checkbox_indicator_renders_bundled_check_icon(self) -> None:
        """체크된 QCheckBox 인디케이터에 번들 SVG 체크 이미지와 액센트 채움이 함께 렌더링되는지 검증"""
        assets_dir_norm = icons_mod.ASSETS_DIR.replace("\\", "/")
        for pal in (DARK_PALETTE, LIGHT_PALETTE):
            resolved = icons_mod.resolve_qss_icon_path(
                "check",
                pal,
                color=pal.text_on_accent,
                stroke_width=icons_mod.CHECK_QSS_STROKE_WIDTH,
            )
            self.assertTrue(resolved.startswith(assets_dir_norm))
            self.assertTrue(os.path.isfile(resolved))

            chk = QCheckBox("적용")
            self.addCleanup(chk.close)
            chk.setChecked(True)
            chk.setStyleSheet(build_stylesheet(pal))
            chk.adjustSize()
            chk.show()
            _APP.processEvents()

            img = chk.grab().toImage()
            has_accent = False
            has_white_check = False
            accent = QColor(pal.accent_blue)
            for x in range(min(22, img.width())):
                for y in range(img.height()):
                    c = img.pixelColor(x, y)
                    if c == accent:
                        has_accent = True
                    if c.red() >= 230 and c.green() >= 230 and c.blue() >= 230:
                        has_white_check = True
            self.assertTrue(has_accent, f"{pal.name}: accent 채움 픽셀 누락")
            self.assertTrue(has_white_check, f"{pal.name}: 흰색 체크 아이콘 픽셀 누락")

    def test_style_hints_color_scheme_follows_the_theme_mode(self) -> None:
        """고정 테마에서 Qt 네이티브 스타일이 같은 색상 모드를 쓰도록 QStyleHints를 맞추는지 검증"""
        app = QApplication.instance()
        self.assertIsInstance(app, QApplication)
        assert isinstance(app, QApplication)
        mgr = ThemeManager()
        self.addCleanup(mgr.set_mode, mgr.mode)
        hints = MagicMock()
        with patch.object(app, "styleHints", return_value=hints):
            mgr.set_mode(ThemeManager.MODE_LIGHT)
            hints.setColorScheme.assert_called_with(Qt.ColorScheme.Light)
            mgr.set_mode(ThemeManager.MODE_DARK)
            hints.setColorScheme.assert_called_with(Qt.ColorScheme.Dark)
            mgr.set_mode(ThemeManager.MODE_SYSTEM)
        hints.unsetColorScheme.assert_called_once_with()

    def test_system_mode_unsets_the_scheme_before_reading_the_os_mode(self) -> None:
        """시스템 모드로 돌아갈 때 강제한 색상 모드를 먼저 지워 OS 값을 다시 읽는지 검증"""
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        mgr = ThemeManager()
        self.addCleanup(mgr.set_mode, mgr.mode)
        mgr.set_mode(ThemeManager.MODE_DARK)
        hints = MagicMock()
        unset_before_resolve: list[bool] = []
        real_resolve = ThemeManager._resolve_palette

        def spy(manager: ThemeManager, mode: str) -> ThemePalette:
            if mode == ThemeManager.MODE_SYSTEM:
                unset_before_resolve.append(hints.unsetColorScheme.called)
            return real_resolve(manager, mode)

        with (
            patch.object(app, "styleHints", return_value=hints),
            patch.object(ThemeManager, "_resolve_palette", spy),
        ):
            mgr.set_mode(ThemeManager.MODE_SYSTEM)
        self.assertEqual(unset_before_resolve, [True])

    def test_event_filter_wraps_menu_checks_and_still_syncs_title_bars(self) -> None:
        """메뉴 표시 이벤트는 체크 상태 그림을, 일반 창 표시는 제목 표시줄 테마를 처리하는지 검증"""
        mgr = ThemeManager()
        self.addCleanup(mgr.set_mode, mgr.mode)
        menu = QMenu()
        self.addCleanup(menu.close)
        action = QAction("인코딩 지정", menu)
        action.setCheckable(True)
        menu.addAction(action)

        show_event = QEvent(QEvent.Type.Show)
        self.assertFalse(mgr.eventFilter(menu, show_event))
        self.assertFalse(action.icon().isNull())
        applied_key = action.icon().cacheKey()
        self.assertFalse(mgr.eventFilter(menu, show_event))
        self.assertEqual(action.icon().cacheKey(), applied_key)

        window = QWidget()
        self.addCleanup(window.close)
        with patch("src.gui.theme.apply_window_title_bar_theme") as apply_title:
            self.assertFalse(mgr.eventFilter(window, QEvent(QEvent.Type.Show)))
        apply_title.assert_called_once_with(window, mgr.current_palette.is_dark)

        with (
            patch("src.gui.theme.apply_menu_check_indicators") as apply_checks,
            patch("src.gui.theme.apply_window_title_bar_theme") as apply_title,
        ):
            self.assertFalse(mgr.eventFilter(window, QEvent(QEvent.Type.Hide)))
        apply_checks.assert_not_called()
        apply_title.assert_not_called()

    def test_scheme_change_signal_ignored_while_applying_the_theme(self) -> None:
        """QStyleHints를 바꾸며 올라온 색상 모드 신호로 테마를 다시 계산하지 않는지 검증"""
        mgr = ThemeManager()
        with patch.object(mgr, "_apply_native_palette") as apply_native:
            mgr._syncing_scheme = True
            try:
                mgr._on_system_scheme_changed()
            finally:
                mgr._syncing_scheme = False
        apply_native.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
