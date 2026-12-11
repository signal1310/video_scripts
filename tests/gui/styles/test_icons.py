"""아이콘 생성 검증: SVG 색 적용, 활성 팔레트, 아이콘 버튼, 아이콘 캐시와 QSS 경로"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import QApplication, QPushButton

from src.gui.styles import icons as module
from src.gui.styles.icons import (
    build_svg_xml,
    create_icon_button,
    get_active_palette,
    get_icon,
    get_stacked_icon,
    resolve_qss_icon_path,
    set_active_palette,
    set_button_icon,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE, ThemePalette

_APP = QApplication.instance() or QApplication([])


class SvgTests(unittest.TestCase):
    """SVG 문자열과 색, 굵기"""

    def test_known_icon_uses_given_color_and_stroke(self) -> None:
        xml = build_svg_xml("compare", color="#123456", stroke_width=2.5)
        self.assertIn('stroke="#123456"', xml)
        self.assertIn("stroke-width=\"2.5\"", xml)
        self.assertIn("<rect", xml)

    def test_unknown_icon_returns_empty_body(self) -> None:
        xml = build_svg_xml("no-such-icon", color="#000000")
        self.assertIn("<svg", xml)
        self.assertNotIn("<rect", xml)

    def test_move_horizontal_icon_is_registered(self) -> None:
        """가로 양방향 화살표 아이콘이 등록되고 테마 색으로 그려지는지 검증"""
        self.assertIn('<polyline points="18 8 22 12 18 16"/>', module.SVG_TEMPLATES["move-horizontal"])
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("move-horizontal", palette=palette, size=16)
            self.assertFalse(icon.isNull())
            self.assertFalse(icon.pixmap(16, 16).isNull())
        self.assertIn("maximize-2", module.SVG_TEMPLATES)


    def test_fit_columns_width_icon_is_registered_and_renders(self) -> None:
        """열 너비 맞춤 아이콘이 양옆 막대와 양방향 화살표로 등록되고 두 테마에서 그려지는지 검증"""
        template = module.SVG_TEMPLATES["fit-columns-width"]
        for path in ("M2.5 2v20", "M21.5 2v20", "M5 12h14"):
            self.assertIn(f'<path d="{path}"/>', template)
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("fit-columns-width", palette=palette, size=14)
            self.assertFalse(icon.isNull())
            self.assertFalse(icon.pixmap(14, 14).toImage().isNull())

    def test_fit_columns_width_icon_matches_sibling_icon_bounds(self) -> None:
        """열 너비 맞춤 아이콘이 같은 크기 필터바 아이콘들의 그려진 범위만큼 넓게 채우는지 검증"""
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            fit = self._ink_bounds(palette, "fit-columns-width")
            for sibling in ("ban", "minimize-2"):
                bounds = self._ink_bounds(palette, sibling)
                self.assertGreaterEqual(fit[2] - fit[0], bounds[2] - bounds[0])
                self.assertGreaterEqual(fit[3] - fit[1], bounds[3] - bounds[1])
            self.assertGreaterEqual(fit[2] - fit[0], 12)

    @staticmethod
    def _ink_bounds(palette: ThemePalette, name: str) -> tuple[int, int, int, int]:
        """지정 아이콘을 14px로 그렸을 때 불투명 픽셀의 (좌, 상, 우, 하) 범위를 반환"""
        image = get_icon(name, palette=palette, size=14).pixmap(14, 14).toImage()
        xs = [x for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x, y).alpha() > 30]
        ys = [y for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x, y).alpha() > 30]
        assert xs and ys
        return min(xs), min(ys), max(xs), max(ys)

    def test_pencil_icon_is_registered_and_renders(self) -> None:
        """연필 아이콘이 등록되고 두 테마 색으로 그려지는지 검증"""
        self.assertIn("16.5 3.5", module.SVG_TEMPLATES["pencil"])
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("pencil", color=palette.accent_blue, size=12, palette=palette)
            self.assertFalse(icon.pixmap(12, 12).toImage().isNull())

    def test_crop_off_icon_adds_one_diagonal_slash_to_the_crop_paths(self) -> None:
        """끈 상태 아이콘이 crop 패스에 대각선 하나를 더한 모양인지 검증"""
        crop = module.SVG_TEMPLATES["crop"]
        crop_off = module.SVG_TEMPLATES["crop-off"]
        self.assertTrue(crop_off.startswith(crop))
        self.assertEqual(crop_off[len(crop) :], '<path d="m2 2 20 20"/>')
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("crop-off", color=palette.media_fg, size=16)
            self.assertFalse(icon.pixmap(16, 16).toImage().isNull())


    def test_margins_vary_icon_is_registered_and_renders_in_both_themes(self) -> None:
        """구간별 여백 차이 아이콘이 바깥 프레임과 점선 프레임으로 등록되고 두 테마에서 그려지는지 검증"""
        template = module.SVG_TEMPLATES["margins-vary"]
        self.assertIn('stroke-dasharray="2.5 2"', template)
        self.assertEqual(2, template.count("<rect"))
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("margins-vary", color=palette.fg_vary_icon, size=12, palette=palette)
            self.assertFalse(icon.pixmap(12, 12).toImage().isNull())

    def test_encode_clapper_icon_is_registered_and_renders_in_both_themes(self) -> None:
        """인코딩 전용 클래퍼보드 아이콘이 채운 재생 삼각형과 함께 등록되고 두 테마에서 그려지는지 검증"""
        template = module.SVG_TEMPLATES["encode-clapper"]
        self.assertIn('<polygon points="9.6 12.1 16.0 15.5 9.6 18.9" fill="currentColor" stroke="none"/>', template)
        self.assertIn('d="M4 10v9a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-9H4z"', template)
        self.assertEqual(template.count("<line"), 2)
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("encode-clapper", color=palette.card_highlight_val, size=14, palette=palette)
            image = icon.pixmap(14, 14).toImage()
            self.assertFalse(image.isNull())
            colors = {
                image.pixelColor(x, y).name().lower()
                for x in range(image.width())
                for y in range(image.height())
                if image.pixelColor(x, y).alpha() > 200
            }
            self.assertIn(palette.card_highlight_val.lower(), colors)

    def test_encode_clapper_fills_the_play_triangle_with_the_icon_color(self) -> None:
        """재생 삼각형이 선이 아니라 채움으로, 다른 테마 색에서는 다른 픽셀을 남기는지 검증"""
        light = get_icon("encode-clapper", color=LIGHT_PALETTE.card_highlight_val, size=24)
        dark = get_icon("encode-clapper", color=DARK_PALETTE.card_highlight_val, size=24)
        self.assertNotEqual(
            light.pixmap(24, 24).toImage(), dark.pixmap(24, 24).toImage()
        )

    def test_list_x_icon_is_registered_and_renders_in_both_themes(self) -> None:
        """예외 규칙 목록 아이콘이 줄 세 개와 x로 등록되고 두 테마에서 그려지는지 검증"""
        template = module.SVG_TEMPLATES["list-x"]
        self.assertEqual(template.count("<line"), 5)
        for line in (
            '<line x1="3" y1="6" x2="21" y2="6"/>',
            '<line x1="3" y1="12" x2="15" y2="12"/>',
            '<line x1="3" y1="18" x2="12" y2="18"/>',
            '<line x1="16" y1="14" x2="21" y2="19"/>',
            '<line x1="21" y1="14" x2="16" y2="19"/>',
        ):
            self.assertIn(line, template)
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("list-x", palette=palette, size=14)
            self.assertFalse(icon.isNull())
            self.assertFalse(icon.pixmap(14, 14).toImage().isNull())

    def test_preview_single_icon_is_registered_and_renders_in_both_themes(self) -> None:
        """단일 화면 복귀 아이콘이 프레임과 채운 삼각형으로 등록되고 두 테마에서 그려지는지 검증"""
        template = module.SVG_TEMPLATES["preview-single"]
        self.assertIn('<rect x="2" y="5" width="20" height="14" rx="2"/>', template)
        self.assertIn(
            '<polygon points="10 9 16 12 10 15" fill="currentColor" stroke="none"/>', template
        )
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            icon = get_icon("preview-single", color=palette.media_fg, size=16, palette=palette)
            self.assertFalse(icon.pixmap(16, 16).toImage().isNull())

    def test_stacked_icon_doubles_the_width_and_keeps_the_first_color(self) -> None:
        """두 아이콘을 나란히 담은 아이콘이 두 배 폭이고 왼쪽에 첫 아이콘 색을 남기는지 검증"""
        specs = [
            ("alert-triangle", DARK_PALETTE.badge_pending[1]),
            ("margins-vary", DARK_PALETTE.fg_vary_icon),
        ]
        icon = get_stacked_icon(specs, size=12, palette=DARK_PALETTE)
        self.assertEqual(QSize(24, 12), icon.availableSizes()[0])
        image = icon.pixmap(24, 12).toImage()
        left_colors = {
            image.pixelColor(x, y).name().lower()
            for x in range(12)
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255
        }
        self.assertIn(DARK_PALETTE.badge_pending[1].lower(), left_colors)


class PaletteTests(unittest.TestCase):
    """활성 팔레트 전환"""

    def test_active_palette_round_trip(self) -> None:
        original = get_active_palette()
        self.addCleanup(set_active_palette, original)
        set_active_palette(LIGHT_PALETTE)
        self.assertIs(get_active_palette(), LIGHT_PALETTE)


class IconButtonTests(unittest.TestCase):
    """아이콘, 버튼, 캐시 디렉터리와 QSS 아이콘 경로"""

    def test_get_icon_with_disabled_color_and_padding(self) -> None:
        icon = get_icon("compare", color="#FFFFFF", size=16, disabled_color="#888888", pad_right=4)
        self.assertFalse(icon.isNull())
        self.assertEqual(icon.availableSizes(), [QSize(20, 16), QSize(40, 32)])

    def test_set_button_icon_updates_icon_size(self) -> None:
        button = QPushButton()
        self.addCleanup(button.deleteLater)
        set_button_icon(button, "compare", size=14, pad_right=7)
        self.assertFalse(button.icon().isNull())
        self.assertEqual(button.iconSize(), QSize(21, 14))

    def test_create_icon_button_sets_properties_and_click(self) -> None:
        clicks: list[bool] = []
        button = create_icon_button(
            None, "툴팁", lambda: clicks.append(True), accessible_name="전후 비교", fixed_size=30
        )
        self.addCleanup(button.deleteLater)
        self.assertEqual((button.width(), button.height()), (30, 30))
        self.assertEqual(button.accessibleName(), "전후 비교")
        self.assertEqual(button.toolTip(), "툴팁")
        button.click()
        self.assertEqual(clicks, [True])

    def test_cache_dir_and_qss_icon_path_write_only_inside_temp_cache(self) -> None:
        self.assertIn(module._ICON_CACHE_SUBDIR, module._get_icon_cache_dir())
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(module, "_get_icon_cache_dir", return_value=tmp), mock.patch.object(
                module, "ASSETS_DIR", os.path.join(tmp, "missing")
            ):
                path = resolve_qss_icon_path("compare", LIGHT_PALETTE)
            self.assertTrue(path.endswith(".svg"))
            self.assertTrue(os.path.isfile(path))
            self.assertIn("compare", os.path.basename(path))

    def test_qss_icon_path_separates_size_variants(self) -> None:
        """size를 달리한 QSS 아이콘 파일 이름이 겹치지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(module, "_get_icon_cache_dir", return_value=tmp), mock.patch.object(
                module, "ASSETS_DIR", os.path.join(tmp, "missing")
            ):
                plain = resolve_qss_icon_path("check", DARK_PALETTE)
                sized = resolve_qss_icon_path("check", DARK_PALETTE, size=14)
            self.assertNotEqual(os.path.basename(plain), os.path.basename(sized))
            self.assertIn("-14px", os.path.basename(sized))
            self.assertNotIn("-14px", os.path.basename(plain))
            assert os.path.isfile(sized)
            with open(sized, encoding="utf-8") as f:
                content = f.read()
            self.assertIn('width="14" height="14"', content)
            self.assertIn('viewBox="0 0 24 24"', content)


class IconPixmapCacheTests(unittest.TestCase):
    """동일 인자 반복 호출 시 SVG 렌더 결과 재사용"""

    def setUp(self) -> None:
        module.clear_icon_cache()

    def tearDown(self) -> None:
        module.clear_icon_cache()

    def _render_count(self) -> mock.MagicMock:
        """QSvgRenderer 생성 횟수를 세는 패치 객체 반환"""
        patcher = mock.patch.object(module, "QSvgRenderer", wraps=module.QSvgRenderer)
        renderer = patcher.start()
        self.addCleanup(patcher.stop)
        return renderer

    def test_repeated_get_icon_renders_svg_once(self) -> None:
        """같은 (이름, 색, 크기, 여백) 반복 호출은 QSvgRenderer를 한 번만 생성하는지 검증"""
        renderer = self._render_count()
        for _ in range(5):
            icon = get_icon("compare", color="#123456", size=16, pad_right=4)
            self.assertFalse(icon.isNull())
        self.assertEqual(renderer.call_count, 1)

    def test_different_arguments_render_again(self) -> None:
        """색, 크기, 우측 여백이 다르면 캐시 키가 달라 다시 렌더링하는지 검증"""
        get_icon("compare", color="#123456", size=16, pad_right=0)
        renderer = self._render_count()
        get_icon("compare", color="#654321", size=16, pad_right=0)
        self.assertEqual(renderer.call_count, 1)
        get_icon("compare", color="#654321", size=20, pad_right=0)
        self.assertEqual(renderer.call_count, 2)
        get_icon("compare", color="#654321", size=20, pad_right=4)
        self.assertEqual(renderer.call_count, 3)
        get_icon("compare", color="#654321", size=20, pad_right=4)
        self.assertEqual(renderer.call_count, 3)

    def test_clear_icon_cache_forces_rerender(self) -> None:
        """캐시를 비우면 다음 호출이 다시 렌더링하는지 검증"""
        get_icon("compare", color="#123456", size=16)
        module.clear_icon_cache()
        renderer = self._render_count()
        get_icon("compare", color="#123456", size=16)
        self.assertEqual(renderer.call_count, 1)

    def test_cached_icon_matches_fresh_render_in_both_themes(self) -> None:
        """캐시된 픽스맵이 캐시 없이 새로 그린 결과와 두 테마 모두 같은지 검증"""
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            first = get_icon("folder", palette=palette, size=16, pad_right=2)
            module.clear_icon_cache()
            second = get_icon("folder", palette=palette, size=16, pad_right=2)
            self.assertEqual(
                first.pixmap(18, 16).toImage(), second.pixmap(18, 16).toImage()
            )

    def test_cached_calls_return_independent_qicon_instances(self) -> None:
        """캐시를 써도 호출마다 별도 QIcon을 돌려주는지 검증"""
        first = get_icon("folder", color="#123456", size=16)
        second = get_icon("folder", color="#123456", size=16)
        self.assertIsNot(first, second)
        self.assertEqual(first.availableSizes(), second.availableSizes())

    def test_hidpi_icons_set_device_pixel_ratio(self) -> None:
        """단일 아이콘과 겹친 아이콘이 2배율 HiDPI 픽스맵과 배율을 함께 가지는지 검증"""
        single = get_icon("folder", palette=DARK_PALETTE, size=14)
        hi_single = single.pixmap(QSize(14, 14), 2.0)
        self.assertEqual(hi_single.devicePixelRatio(), 2.0)
        self.assertEqual(hi_single.size(), QSize(28, 28))

        stacked = get_stacked_icon(
            [("folder", DARK_PALETTE.text_primary), ("copy", DARK_PALETTE.accent_blue)],
            size=14,
            palette=DARK_PALETTE,
        )
        hi_stacked = stacked.pixmap(QSize(28, 14), 2.0)
        self.assertEqual(hi_stacked.devicePixelRatio(), 2.0)
        self.assertEqual(hi_stacked.size(), QSize(56, 28))

    def test_stroke_width_separates_cache_and_changes_pixels(self) -> None:
        """선 굵기 인자가 캐시 키를 구분하고 실제 렌더 픽셀에도 반영되는지 검증"""
        thin = get_icon("check", color="#ffffff", size=12, stroke_width=2.0)
        thick = get_icon("check", color="#ffffff", size=12, stroke_width=2.6)
        thin_img = thin.pixmap(12, 12).toImage()
        thick_img = thick.pixmap(12, 12).toImage()
        self.assertNotEqual(thin_img, thick_img)
        thin_alpha = sum(
            thin_img.pixelColor(x, y).alpha() for y in range(12) for x in range(12)
        )
        thick_alpha = sum(
            thick_img.pixelColor(x, y).alpha() for y in range(12) for x in range(12)
        )
        self.assertGreater(thick_alpha, thin_alpha)


if __name__ == "__main__":
    unittest.main(verbosity=2)
