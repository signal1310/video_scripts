"""전후 비교 GPU YUV/NV12 셰이더 렌더러 검증

- 순수 좌표, UV, 색공간, 회전, 가위 사각형 계산을 오프스크린에서 단위 검증
- 가짜 OpenGL 2.0 함수와 셰이더 프로그램으로 초기화, 텍스처 업로드 캐시, 포맷 전환, 해제를 검증
"""

from __future__ import annotations

import os
import unittest
from typing import Any
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect, QRectF, QSize
from PyQt6.QtGui import QImage, QOpenGLContext, QVector4D
from PyQt6.QtMultimedia import QtVideo, QVideoFrame, QVideoFrameFormat
from PyQt6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram
from PyQt6.QtWidgets import QApplication

from src.gui.compare.frame_compare_gl import (
    _FRAGMENT_SHADER_SRC,
    COLOR_MATRIX_BT601,
    COLOR_MATRIX_BT709,
    COLOR_MATRIX_BT2020,
    FORMAT_ID_NV12,
    FORMAT_ID_YUV420P,
    GL_LINEAR,
    GL_LUMINANCE,
    GL_LUMINANCE_ALPHA,
    GL_NEAREST,
    GL_SCISSOR_TEST,
    GL_TEXTURE_MAG_FILTER,
    GL_TEXTURE_MIN_FILTER,
    GL_UNPACK_ALIGNMENT,
    GL_UNPACK_ROW_LENGTH,
    MAGNIFY_MODE_BICUBIC,
    MAGNIFY_MODE_LANCZOS,
    MAGNIFY_MODE_LINEAR,
    MAGNIFY_MODE_NEAREST,
    SLOT_COMPARED,
    SLOT_ORIGINAL,
    CompareGLRenderer,
    _default_gl_factory,
    _default_shader_factory,
    _normalize_texture_ids,
    compute_display_uv_bounds,
    compute_gl_quad_ndc,
    compute_scissor_rect,
    frame_color_params,
    frame_rotation_degrees,
    frame_viewport_uv,
    framebuffer_logical_size,
    framebuffer_size,
    is_gl_supported_frame,
    magnify_paint_smooth,
    magnify_shader_mode,
    magnify_texture_linear,
    plane_upload_specs,
    sanitize_magnify_filter,
    should_smooth_scale,
)

_APP = QApplication.instance() or QApplication([])


def _make_video_frame(
    width: int = 16,
    height: int = 8,
    *,
    pixel_format: QVideoFrameFormat.PixelFormat = QVideoFrameFormat.PixelFormat.Format_YUV420P,
    rotation: QtVideo.Rotation = QtVideo.Rotation.None_,
    ycbcr: QVideoFrameFormat.YCbCrColorSpace = QVideoFrameFormat.YCbCrColorSpace.YCbCr_BT709,
    color_range: QVideoFrameFormat.ColorRange = QVideoFrameFormat.ColorRange.ColorRange_Video,
    viewport: QRect | None = None,
) -> QVideoFrame:
    fmt = QVideoFrameFormat(QSize(width, height), pixel_format)
    fmt.setRotation(rotation)
    fmt.setYCbCrColorSpace(ycbcr)
    fmt.setColorRange(color_range)
    if viewport is not None:
        fmt.setViewport(viewport)
    return QVideoFrame(fmt)


class _FakeContext:
    def __init__(self, *, valid: bool = True) -> None:
        self._valid = valid

    def isValid(self) -> bool:
        return self._valid


class _FakeGL:
    def __init__(self, *, init_ok: bool = True, gen_ids: Any = None) -> None:
        self.init_ok = init_ok
        self.gen_ids = gen_ids
        self.tex_image_calls: list[tuple[int, int, int]] = []
        self.tex_sub_calls: list[tuple[int, int, int]] = []
        self.filter_params: list[tuple[int, int]] = []
        self.scissor_calls: list[tuple[int, int, int, int]] = []
        self.enabled: list[int] = []
        self.disabled: list[int] = []
        self.deleted: list[Any] = []
        self.attribs: list[tuple[int, float, float]] = []
        self.viewport_calls: list[tuple[int, int, int, int]] = []
        self.draw_count: int = 0
        # - OpenGL 기본값(정렬 4바이트, 행 길이 0)에서 시작하는 픽셀 언팩 상태
        self.pixel_store: dict[int, int] = {GL_UNPACK_ALIGNMENT: 4, GL_UNPACK_ROW_LENGTH: 0}

    def initializeOpenGLFunctions(self) -> bool:
        return self.init_ok

    def glGenTextures(self, n: int) -> Any:
        if self.gen_ids is not None:
            return self.gen_ids
        return list(range(10, 10 + n))

    def glDeleteTextures(self, n: int, textures: Any) -> None:
        # - 실제 PyQt6 함수처럼 개수와 목록을 함께 받음
        assert n == len(textures)
        self.deleted.append(list(textures))

    def glActiveTexture(self, texture: int) -> None:
        del texture

    def glBindTexture(self, target: int, texture: int) -> None:
        del target, texture

    def glTexParameteri(self, target: int, pname: int, param: int) -> None:
        del target
        if pname in (GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER):
            self.filter_params.append((pname, param))

    def glPixelStorei(self, pname: int, param: int) -> None:
        self.pixel_store[pname] = param

    def glTexImage2D(
        self,
        target: int,
        level: int,
        internalformat: int,
        width: int,
        height: int,
        border: int,
        format: int,
        type: int,
        pixels: Any,
    ) -> None:
        del target, level, internalformat, border, type, pixels
        self.tex_image_calls.append((width, height, format))

    def glTexSubImage2D(
        self,
        target: int,
        level: int,
        xoffset: int,
        yoffset: int,
        width: int,
        height: int,
        format: int,
        type: int,
        pixels: Any,
    ) -> None:
        del target, level, xoffset, yoffset, type, pixels
        self.tex_sub_calls.append((width, height, format))

    def glViewport(self, x: int, y: int, width: int, height: int) -> None:
        self.viewport_calls.append((x, y, width, height))

    def glEnable(self, cap: int) -> None:
        self.enabled.append(cap)

    def glDisable(self, cap: int) -> None:
        self.disabled.append(cap)

    def glScissor(self, x: int, y: int, width: int, height: int) -> None:
        self.scissor_calls.append((x, y, width, height))

    def glBegin(self, mode: int) -> None:
        del mode

    def glVertexAttrib2f(self, index: int, x: float, y: float) -> None:
        self.attribs.append((index, x, y))

    def glEnd(self) -> None:
        self.draw_count += 1


class _FakeShader:
    def __init__(self, *, compile_ok: bool = True, link_ok: bool = True) -> None:
        self.compile_ok = compile_ok
        self.link_ok = link_ok
        self.uniforms: dict[str, Any] = {}
        self.bound_count: int = 0

    def addShaderFromSourceCode(self, type: QOpenGLShader.ShaderTypeBit, source: str, /) -> bool:
        del type, source
        return self.compile_ok

    def bindAttributeLocation(self, name: str, location: int, /) -> None:
        del name, location

    def link(self) -> bool:
        return self.link_ok

    def bind(self) -> bool:
        self.bound_count += 1
        return True

    def release(self) -> None:
        pass

    def setUniformValue(self, name: str, value: Any, /) -> None:
        self.uniforms[name] = value


class PureGLMathTests(unittest.TestCase):
    """순수 포맷, 색공간, 회전, 좌표, UV, 가위 사각형 계산 검증"""

    def test_supported_format_accepts_even_yuv420p_and_nv12_only(self) -> None:
        self.assertFalse(is_gl_supported_frame(None))
        self.assertFalse(is_gl_supported_frame(QVideoFrame()))
        self.assertFalse(is_gl_supported_frame(QVideoFrame(QImage(16, 8, QImage.Format.Format_RGB32))))
        self.assertFalse(is_gl_supported_frame(_make_video_frame(15, 8)))
        self.assertTrue(is_gl_supported_frame(_make_video_frame(16, 8)))
        self.assertTrue(
            is_gl_supported_frame(
                _make_video_frame(16, 8, pixel_format=QVideoFrameFormat.PixelFormat.Format_NV12)
            )
        )

    def test_rotation_degrees_maps_all_orientations(self) -> None:
        cases = (
            (QtVideo.Rotation.None_, 0),
            (QtVideo.Rotation.Clockwise90, 90),
            (QtVideo.Rotation.Clockwise180, 180),
            (QtVideo.Rotation.Clockwise270, 270),
        )
        for rotation, expected in cases:
            self.assertEqual(frame_rotation_degrees(_make_video_frame(rotation=rotation)), expected)

    def test_color_params_resolve_matrix_and_range(self) -> None:
        self.assertEqual(
            frame_color_params(
                _make_video_frame(
                    ycbcr=QVideoFrameFormat.YCbCrColorSpace.YCbCr_BT601,
                    color_range=QVideoFrameFormat.ColorRange.ColorRange_Video,
                )
            ),
            (COLOR_MATRIX_BT601, 0),
        )
        self.assertEqual(
            frame_color_params(
                _make_video_frame(
                    ycbcr=QVideoFrameFormat.YCbCrColorSpace.YCbCr_BT709,
                    color_range=QVideoFrameFormat.ColorRange.ColorRange_Full,
                )
            ),
            (COLOR_MATRIX_BT709, 1),
        )
        self.assertEqual(
            frame_color_params(
                _make_video_frame(
                    ycbcr=QVideoFrameFormat.YCbCrColorSpace.YCbCr_BT2020,
                    color_range=QVideoFrameFormat.ColorRange.ColorRange_Video,
                )
            ),
            (COLOR_MATRIX_BT2020, 0),
        )
        self.assertEqual(
            frame_color_params(
                _make_video_frame(
                    ycbcr=QVideoFrameFormat.YCbCrColorSpace.YCbCr_JPEG,
                    color_range=QVideoFrameFormat.ColorRange.ColorRange_Unknown,
                )
            ),
            (COLOR_MATRIX_BT601, 1),
        )
        # - 색공간이 미지정이면 HD 이상은 BT.709, SD는 BT.601로 추론
        self.assertEqual(
            frame_color_params(
                _make_video_frame(1920, 1080, ycbcr=QVideoFrameFormat.YCbCrColorSpace.YCbCr_Undefined)
            ),
            (COLOR_MATRIX_BT709, 0),
        )
        self.assertEqual(
            frame_color_params(
                _make_video_frame(640, 360, ycbcr=QVideoFrameFormat.YCbCrColorSpace.YCbCr_Undefined)
            ),
            (COLOR_MATRIX_BT601, 0),
        )

    def test_viewport_uv_excludes_right_padding(self) -> None:
        padded = _make_video_frame(2176, 3840, viewport=QRect(0, 0, 2160, 3840))
        u0, v0, uw, vh = frame_viewport_uv(padded)
        self.assertAlmostEqual(u0, 0.0)
        self.assertAlmostEqual(v0, 0.0)
        self.assertAlmostEqual(uw, 2160 / 2176)
        self.assertAlmostEqual(vh, 1.0)
        self.assertEqual(frame_viewport_uv(QVideoFrame()), (0.0, 0.0, 1.0, 1.0))
        self.assertEqual(frame_viewport_uv(_make_video_frame(16, 8)), (0.0, 0.0, 1.0, 1.0))

    def test_display_uv_bounds_uses_rotated_display_size(self) -> None:
        rotated = _make_video_frame(3840, 2160, rotation=QtVideo.Rotation.Clockwise90)
        self.assertEqual(compute_display_uv_bounds(rotated, None), (0.0, 0.0, 1.0, 1.0))
        u0, v0, u1, v1 = compute_display_uv_bounds(rotated, QRect(216, 384, 1080, 1920))
        self.assertAlmostEqual(u0, 0.1)
        self.assertAlmostEqual(v0, 0.1)
        self.assertAlmostEqual(u1, 0.6)
        self.assertAlmostEqual(v1, 0.6)
        self.assertEqual(compute_display_uv_bounds(QVideoFrame(), QRect(0, 0, 10, 10)), (0.0, 0.0, 1.0, 1.0))

    def test_ndc_and_scissor_coordinates_flip_y_for_opengl(self) -> None:
        self.assertEqual(compute_gl_quad_ndc(QRectF(0, 0, 400, 200), 400.0, 200.0), (-1.0, 1.0, -1.0, 1.0))
        self.assertEqual(
            compute_gl_quad_ndc(QRectF(100, 50, 200, 100), 400.0, 200.0), (-0.5, 0.5, -0.5, 0.5)
        )
        # - 위쪽 절반 [0, 0, 200, 100]은 OpenGL 아래 기준 y=100, h=100 (DPR 2배면 2배)
        self.assertEqual(compute_scissor_rect(QRectF(0, 0, 200, 100), 400.0, 200.0, 1.0), (0, 100, 200, 100))
        self.assertEqual(compute_scissor_rect(QRectF(100, 0, 100, 50), 400.0, 200.0, 2.0), (200, 300, 200, 100))

    def test_framebuffer_size_ceils_fractional_device_pixel_ratios(self) -> None:
        """프레임버퍼 크기가 논리 크기 x 배율을 올림해 실제 장치 크기와 맞는지 검증

        - 올림과 반올림이 갈리는 폭을 함께 확인(1439*1.75 = 2518.25 -> 올림 2519, 반올림 2518)
        """
        cases = (
            (100.0, 100.0, 1.0, (100, 100)),
            (100.0, 100.0, 1.25, (125, 125)),
            (101.0, 101.0, 1.25, (127, 127)),
            (100.0, 100.0, 1.5, (150, 150)),
            (101.0, 101.0, 1.5, (152, 152)),
            (100.0, 100.0, 1.75, (175, 175)),
            (101.0, 101.0, 1.75, (177, 177)),
            (1439.0, 1439.0, 1.75, (2519, 2519)),
            (0.0, 0.0, 1.75, (0, 0)),
        )
        for width, height, dpr, expected in cases:
            with self.subTest(width=width, dpr=dpr):
                self.assertEqual(framebuffer_size(width, height, dpr), expected)
        # - 화면 배율 하한 1 미만은 1로 올려 계산
        self.assertEqual(framebuffer_size(101.0, 101.0, 0.5), (101, 101))
        # - 올림이 반올림보다 넓은 경우(2518.25 -> 2519)를 명시적으로 확인
        self.assertGreater(framebuffer_size(1439.0, 1439.0, 1.75)[0], round(1439.0 * 1.75))

    def test_framebuffer_logical_size_covers_every_device_pixel(self) -> None:
        """배경 채움 논리 크기가 마지막 장치 화소 열/행까지 덮는지 검증"""
        expected = {
            1.0: (101.0, 101.0),
            1.25: (127 / 1.25, 127 / 1.25),
            1.5: (152 / 1.5, 152 / 1.5),
            1.75: (177 / 1.75, 177 / 1.75),
        }
        for dpr, size in expected.items():
            with self.subTest(dpr=dpr):
                width, height = framebuffer_logical_size(101.0, 101.0, dpr)
                self.assertAlmostEqual(width, size[0])
                self.assertAlmostEqual(height, size[1])
                # - 이 논리 크기를 채우면 올림한 장치 화소 수 전체를 덮음
                self.assertGreaterEqual(width * dpr, framebuffer_size(101.0, 101.0, dpr)[0])
                self.assertGreaterEqual(width, 101.0)

    def test_scissor_rect_flips_y_on_the_ceil_framebuffer_height(self) -> None:
        """가위 사각형의 y 뒤집기가 반올림이 아니라 올림한 프레임버퍼 높이를 쓰는지 검증"""
        # - 1439*1.75 = 2518.25: 올림 2519, 반올림 2518이라 y 뒤집기 결과가 1 화소 갈림
        _x, y, _width, _height = compute_scissor_rect(
            QRectF(0.0, 0.0, 1439.0, 719.5), 1439.0, 1439.0, 1.75
        )
        self.assertEqual(y, 2519 - 1259)
        # - 가위 사각형은 올림한 프레임버퍼 폭/높이를 넘지 않음
        x, _y, width, height = compute_scissor_rect(
            QRectF(0.0, 0.0, 1439.0, 1439.0), 1439.0, 1439.0, 1.75
        )
        self.assertEqual((x, width), (0, 2518))
        self.assertLessEqual(width, 2519)
        self.assertLessEqual(height, 2519)

    def test_smooth_scale_follows_device_pixel_ratio(self) -> None:
        """1:1 표시는 장치 화소 1개당 원본 화소 1개라 보간하지 않고, 축소만 보간함

        - dpr 1.5에서 표시 100%는 그리기 배율 1/1.5라 장치 화소 기준으로는 1:1
        """
        self.assertFalse(should_smooth_scale(1.0, 1.0))
        self.assertFalse(should_smooth_scale(1.0 / 1.5, 1.5))
        self.assertFalse(should_smooth_scale(1.0 / 2.0, 2.0))
        self.assertTrue(should_smooth_scale(0.5 / 1.5, 1.5))
        self.assertTrue(should_smooth_scale(0.5, 1.0))
        self.assertFalse(should_smooth_scale(2.0 / 1.5, 1.5))
        # - 화면 배율이 1 미만이면 창 계산처럼 1로 올려 판정
        self.assertTrue(should_smooth_scale(0.5, 0.5))

    def test_magnify_filter_choice_maps_to_shader_and_texture_mode(self) -> None:
        """100% 미만은 선택과 관계없이 선형, 100%와 400%는 선택대로 셰이더와 필터가 정해지는지 검증"""
        for scale, dpr in ((0.5, 1.0), (0.5 / 1.5, 1.5), (0.25, 2.0)):
            for choice in ("nearest", "bilinear", "bicubic", "lanczos"):
                self.assertTrue(
                    magnify_texture_linear(scale, dpr, choice),
                    f"texture filter must stay linear below 100% ({scale}, {dpr}, {choice})",
                )
                self.assertEqual(magnify_shader_mode(scale, dpr, choice), MAGNIFY_MODE_LINEAR)

        expected = (
            ("nearest", MAGNIFY_MODE_NEAREST, False),
            ("bilinear", MAGNIFY_MODE_LINEAR, True),
            ("bicubic", MAGNIFY_MODE_BICUBIC, True),
            ("lanczos", MAGNIFY_MODE_LANCZOS, True),
        )
        for scale, dpr in ((1.0, 1.0), (1.0 / 1.5, 1.5), (4.0, 1.0), (4.0 / 1.5, 1.5)):
            for choice, mode, linear in expected:
                self.assertEqual(magnify_shader_mode(scale, dpr, choice), mode)
                self.assertEqual(magnify_texture_linear(scale, dpr, choice), linear)

    def test_magnify_paint_smooth_matches_the_gl_texture_rule(self) -> None:
        """표시 배율 0.5, 1.0, 2.0에서 네 방식의 부드러움 판정이 GL 필터와 같은지 검증

        - 100% 미만은 방식과 관계없이 부드럽게, 100% 이상은 픽셀 그대로만 최근접
        """
        filters = ("nearest", "bilinear", "bicubic", "lanczos")
        for scale in (0.5, 1.0, 2.0):
            for choice in filters:
                with self.subTest(scale=scale, magnify_filter=choice):
                    smooth = magnify_paint_smooth(scale, choice)
                    self.assertEqual(smooth, choice != "nearest" or scale < 1.0)
                    self.assertEqual(smooth, magnify_texture_linear(scale, 1.0, choice))
        # - 픽셀 그대로는 100%에서도 최근접이라 부드럽지 않음
        self.assertFalse(magnify_paint_smooth(1.0, "nearest"))
        # - 알 수 없는 값은 기본(쌍삼차)처럼 부드럽게
        self.assertTrue(magnify_paint_smooth(1.0, "unknown"))

    def test_magnify_filter_unknown_value_falls_back_to_bicubic(self) -> None:
        """알 수 없는 값은 선명하게(기본)로 되돌려 쌍삼차로 그리는지 검증"""
        self.assertEqual(sanitize_magnify_filter("cubic"), "bicubic")
        self.assertEqual(sanitize_magnify_filter(""), "bicubic")
        self.assertEqual(sanitize_magnify_filter("lanczos"), "lanczos")
        self.assertEqual(magnify_shader_mode(2.0, 1.0, "unknown"), MAGNIFY_MODE_BICUBIC)

    def test_fragment_shader_contains_kernel_branches(self) -> None:
        """프래그먼트 셰이더가 확대 표시 방식 유니폼, 두 커널 분기, 뷰포트 경계 탭 제한을 담는지 검증"""
        self.assertIn("uniform int uMagnifyMode;", _FRAGMENT_SHADER_SRC)
        self.assertIn("uniform vec2 uTexel0;", _FRAGMENT_SHADER_SRC)
        self.assertIn("uniform vec2 uTexel1;", _FRAGMENT_SHADER_SRC)
        self.assertIn("sample_bicubic", _FRAGMENT_SHADER_SRC)
        self.assertIn("sample_lanczos", _FRAGMENT_SHADER_SRC)
        self.assertIn("mode == 2", _FRAGMENT_SHADER_SRC)
        self.assertIn("mode == 3", _FRAGMENT_SHADER_SRC)
        self.assertIn("apply_rotation(vTex, uRotation)", _FRAGMENT_SHADER_SRC)
        # - 커널 탭은 뷰포트 안쪽 반 텍셀 경계로 잘라야 패딩과 크롭 밖 화소를 섞지 않음
        self.assertIn("vec2 clamp_tap(vec2 tc, vec4 vp, vec2 texel)", _FRAGMENT_SHADER_SRC)
        self.assertIn("vec4 sample_bicubic(sampler2D tex, vec2 uv, vec2 texel, vec4 vp)", _FRAGMENT_SHADER_SRC)
        self.assertIn("vec4 sample_lanczos(sampler2D tex, vec2 uv, vec2 texel, vec4 vp)", _FRAGMENT_SHADER_SRC)
        self.assertEqual(_FRAGMENT_SHADER_SRC.count("clamp_tap("), 3)

    def test_plane_upload_specs_and_helpers(self) -> None:
        yuv = plane_upload_specs(QVideoFrameFormat.PixelFormat.Format_YUV420P, 16, 8)
        self.assertEqual([(s.width, s.height, s.gl_format, s.bytes_per_pixel) for s in yuv], [
            (16, 8, GL_LUMINANCE, 1),
            (8, 4, GL_LUMINANCE, 1),
            (8, 4, GL_LUMINANCE, 1),
        ])
        nv12 = plane_upload_specs(QVideoFrameFormat.PixelFormat.Format_NV12, 16, 8)
        self.assertEqual([(s.width, s.height, s.gl_format, s.bytes_per_pixel) for s in nv12], [
            (16, 8, GL_LUMINANCE, 1),
            (8, 4, GL_LUMINANCE_ALPHA, 2),
        ])
        self.assertEqual(_normalize_texture_ids(7, 1), (7,))
        self.assertEqual(_normalize_texture_ids([1, 2, 3], 3), (1, 2, 3))
        self.assertEqual(_normalize_texture_ids([1, 2], 3), ())

    def test_default_factories_delegate_to_qt(self) -> None:
        fake_gl = _FakeGL()
        ctx = mock.MagicMock(spec=QOpenGLContext)
        with mock.patch(
            "src.gui.compare.frame_compare_gl.QOpenGLVersionFunctionsFactory.get", return_value=fake_gl
        ):
            self.assertIs(_default_gl_factory(ctx), fake_gl)
        with mock.patch(
            "src.gui.compare.frame_compare_gl.QOpenGLVersionFunctionsFactory.get", return_value=None
        ):
            self.assertIsNone(_default_gl_factory(ctx))
        program = _default_shader_factory()
        self.assertIsInstance(program, QOpenGLShaderProgram)


class CompareGLRendererTests(unittest.TestCase):
    """가짜 OpenGL 백엔드로 렌더러 초기화, 업로드 캐시, 필터 전환, 해제를 검증"""

    def _ready_renderer(self) -> tuple[CompareGLRenderer, _FakeGL, _FakeShader]:
        gl = _FakeGL()
        shader = _FakeShader()
        renderer = CompareGLRenderer(gl_factory=lambda _c: gl, shader_factory=lambda: shader)
        self.assertTrue(renderer.initialize(_FakeContext()))  # type: ignore[arg-type]
        self.assertTrue(renderer.is_ready())
        return renderer, gl, shader

    def test_initialize_handles_every_failure_path_cleanly(self) -> None:
        renderer = CompareGLRenderer()
        self.assertFalse(renderer.initialize(None))
        self.assertFalse(renderer.initialize(_FakeContext(valid=False)))  # type: ignore[arg-type]
        r_no_gl = CompareGLRenderer(gl_factory=lambda _c: None)
        self.assertFalse(r_no_gl.initialize(_FakeContext()))  # type: ignore[arg-type]
        r_bad_init = CompareGLRenderer(gl_factory=lambda _c: _FakeGL(init_ok=False))
        self.assertFalse(r_bad_init.initialize(_FakeContext()))  # type: ignore[arg-type]
        r_bad_shader = CompareGLRenderer(
            gl_factory=lambda _c: _FakeGL(), shader_factory=lambda: _FakeShader(compile_ok=False)
        )
        self.assertFalse(r_bad_shader.initialize(_FakeContext()))  # type: ignore[arg-type]
        r_bad_link = CompareGLRenderer(
            gl_factory=lambda _c: _FakeGL(), shader_factory=lambda: _FakeShader(link_ok=False)
        )
        self.assertFalse(r_bad_link.initialize(_FakeContext()))  # type: ignore[arg-type]
        r_bad_tex = CompareGLRenderer(
            gl_factory=lambda _c: _FakeGL(gen_ids=[1, 2]), shader_factory=lambda: _FakeShader()
        )
        self.assertFalse(r_bad_tex.initialize(_FakeContext()))  # type: ignore[arg-type]

    def test_draw_frame_caches_uploads_reuses_textures_and_handles_nv12(self) -> None:
        renderer, gl, shader = self._ready_renderer()
        yuv_frame = _make_video_frame(16, 8, rotation=QtVideo.Rotation.Clockwise90)
        target = QRectF(0.0, 0.0, 200.0, 400.0)
        clip = QRectF(0.0, 0.0, 100.0, 400.0)

        # - 첫 그리기: 3평면 glTexImage2D로 텍스처 할당
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=yuv_frame,
                generation=1,
                target=target,
                clip=clip,
                crop=None,
                widget_width=200.0,
                widget_height=400.0,
                dpr=1.0,
                scale=1.0,
            )
        )
        self.assertEqual(len(gl.tex_image_calls), 3)
        self.assertEqual(len(gl.tex_sub_calls), 0)
        self.assertEqual(shader.uniforms["uFormat"], FORMAT_ID_YUV420P)
        self.assertEqual(shader.uniforms["uRotation"], 90)
        self.assertIsInstance(shader.uniforms["uViewportUv"], QVector4D)
        self.assertIn(GL_SCISSOR_TEST, gl.enabled)
        self.assertIn(GL_SCISSOR_TEST, gl.disabled)

        # - 같은 세대(분할선 드래그 등): 텍스처 업로드 0건, 픽셀 그대로면 필터만 NEAREST로 변경
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=yuv_frame,
                generation=1,
                target=target,
                clip=None,
                crop=QRect(0, 0, 4, 8),
                widget_width=200.0,
                widget_height=400.0,
                dpr=1.0,
                scale=4.0,
                magnify_filter="nearest",
            )
        )
        self.assertEqual(len(gl.tex_image_calls), 3)
        self.assertEqual(len(gl.tex_sub_calls), 0)
        self.assertTrue(any(param == GL_NEAREST for _pname, param in gl.filter_params))

        # - 새 세대 같은 크기, 축소 배율: glTexSubImage2D로 재할당 없이 갱신하며 선형 보간
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=yuv_frame,
                generation=2,
                target=target,
                clip=None,
                crop=None,
                widget_width=200.0,
                widget_height=400.0,
                dpr=1.0,
                scale=0.5,
            )
        )
        self.assertEqual(len(gl.tex_sub_calls), 3)
        self.assertEqual(gl.filter_params[-1], (GL_TEXTURE_MAG_FILTER, GL_LINEAR))

        # - NV12 슬롯: 2평면(LUMINANCE + LUMINANCE_ALPHA)과 uFormat=1
        nv12_frame = _make_video_frame(16, 8, pixel_format=QVideoFrameFormat.PixelFormat.Format_NV12)
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_COMPARED,
                frame=nv12_frame,
                generation=1,
                target=target,
                clip=QRectF(100.0, 0.0, 0.0, 400.0),
                crop=None,
                widget_width=200.0,
                widget_height=400.0,
                dpr=1.0,
                scale=1.0,
            )
        )
        # - 빈 클립 사각형은 업로드만 하고 그리기를 건너뜀
        before_draws = gl.draw_count
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_COMPARED,
                frame=nv12_frame,
                generation=1,
                target=target,
                clip=None,
                crop=None,
                widget_width=200.0,
                widget_height=400.0,
                dpr=1.0,
                scale=1.0,
            )
        )
        self.assertEqual(gl.draw_count, before_draws + 1)
        self.assertEqual(shader.uniforms["uFormat"], FORMAT_ID_NV12)

        # - 슬롯 무효화 후 다시 그리면 같은 세대라도 재업로드
        renderer.invalidate_slots()
        sub_before = len(gl.tex_sub_calls)
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_COMPARED,
                frame=nv12_frame,
                generation=1,
                target=target,
                clip=None,
                crop=None,
                widget_width=200.0,
                widget_height=400.0,
                dpr=1.0,
                scale=1.0,
            )
        )
        self.assertEqual(len(gl.tex_sub_calls), sub_before + 2)

        renderer.cleanup()
        self.assertFalse(renderer.is_ready())
        self.assertEqual(len(gl.deleted), 1)
        self.assertEqual(len(gl.deleted[0]), 6)

    def test_draw_frame_keeps_nearest_filter_at_one_to_one_with_fractional_dpr(self) -> None:
        """1:1 그리기(dpr 1.5의 그리기 배율 1/1.5)에서 픽셀 그대로를 고르면 최근접 필터를 쓰는지 검증

        - 기본값(선명하게)은 텍스처를 선형으로 두고 셰이더 커널이 정확히 한 점을 샘플링함
        """
        renderer, gl, _shader = self._ready_renderer()
        frame = _make_video_frame(16, 8)
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=frame,
                generation=1,
                target=QRectF(0.0, 0.0, 16.0 / 1.5, 8.0 / 1.5),
                clip=None,
                crop=None,
                widget_width=200.0,
                widget_height=200.0,
                dpr=1.5,
                scale=1.0 / 1.5,
                magnify_filter="nearest",
            )
        )
        self.assertEqual(gl.filter_params[-1], (GL_TEXTURE_MAG_FILTER, GL_NEAREST))
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=frame,
                generation=1,
                target=QRectF(0.0, 0.0, 16.0 / 1.5, 8.0 / 1.5),
                clip=None,
                crop=None,
                widget_width=200.0,
                widget_height=200.0,
                dpr=1.5,
                scale=1.0 / 1.5,
                magnify_filter="bicubic",
            )
        )
        self.assertEqual(gl.filter_params[-1], (GL_TEXTURE_MAG_FILTER, GL_LINEAR))
        # - 표시 100%보다 작은 축소는 선택과 관계없이 선형 보간으로 되돌아감
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=frame,
                generation=1,
                target=QRectF(0.0, 0.0, 8.0 / 1.5, 4.0 / 1.5),
                clip=None,
                crop=None,
                widget_width=200.0,
                widget_height=200.0,
                dpr=1.5,
                scale=0.5 / 1.5,
                magnify_filter="nearest",
            )
        )
        self.assertEqual(gl.filter_params[-1], (GL_TEXTURE_MAG_FILTER, GL_LINEAR))

    def test_draw_frame_viewport_matches_the_ceil_framebuffer_size(self) -> None:
        """draw_frame 뷰포트가 소수 화면 배율에서 올림한 실제 프레임버퍼 크기를 쓰는지 검증"""
        renderer, gl, _shader = self._ready_renderer()
        frame = _make_video_frame(16, 8)
        self.assertTrue(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=frame,
                generation=1,
                target=QRectF(0.0, 0.0, 16.0, 8.0),
                clip=None,
                crop=None,
                widget_width=1439.0,
                widget_height=809.0,
                dpr=1.75,
                scale=1.0,
            )
        )
        # - 1439*1.75 = 2518.25 -> 2519, 809*1.75 = 1415.75 -> 1416 (반올림은 2518, 1416)
        self.assertEqual(gl.viewport_calls[-1], (0, 0, 2519, 1416))

    def test_draw_frame_passes_magnify_mode_and_texel_size_to_shader(self) -> None:
        """확대 표시 방식이 셰이더 유니폼과 텍스처 필터로 전달되는지 검증"""
        renderer, gl, shader = self._ready_renderer()
        frame = _make_video_frame(16, 8)
        target = QRectF(0.0, 0.0, 64.0, 32.0)

        def draw(magnify_filter: str, scale: float) -> None:
            self.assertTrue(
                renderer.draw_frame(
                    slot_index=SLOT_ORIGINAL,
                    frame=frame,
                    generation=1,
                    target=target,
                    clip=None,
                    crop=None,
                    widget_width=200.0,
                    widget_height=200.0,
                    dpr=1.0,
                    scale=scale,
                    magnify_filter=magnify_filter,
                )
            )

        # - 400% 확대: 선택이 셰이더 모드와 텍스처 필터로 그대로 전달됨
        draw("bicubic", 4.0)
        self.assertEqual(shader.uniforms["uMagnifyMode"], MAGNIFY_MODE_BICUBIC)
        self.assertEqual(gl.filter_params[-1], (GL_TEXTURE_MAG_FILTER, GL_LINEAR))
        texel0 = shader.uniforms["uTexel0"]
        texel1 = shader.uniforms["uTexel1"]
        self.assertAlmostEqual(texel0.x(), 1.0 / 16.0)
        self.assertAlmostEqual(texel0.y(), 1.0 / 8.0)
        self.assertAlmostEqual(texel1.x(), 1.0 / 8.0)
        self.assertAlmostEqual(texel1.y(), 1.0 / 4.0)

        draw("lanczos", 4.0)
        self.assertEqual(shader.uniforms["uMagnifyMode"], MAGNIFY_MODE_LANCZOS)
        filter_calls = len(gl.filter_params)
        # - 같은 세대에서 필터 값이 같으면 텍스처 매개변수를 다시 설정하지 않음
        draw("lanczos", 4.0)
        self.assertEqual(len(gl.filter_params), filter_calls)

        draw("nearest", 2.0)
        self.assertEqual(shader.uniforms["uMagnifyMode"], MAGNIFY_MODE_NEAREST)
        self.assertEqual(gl.filter_params[-1], (GL_TEXTURE_MAG_FILTER, GL_NEAREST))

        # - 50% 축소: 선택과 관계없이 기존 선형 축소 화면
        draw("nearest", 0.5)
        self.assertEqual(shader.uniforms["uMagnifyMode"], MAGNIFY_MODE_LINEAR)
        self.assertEqual(gl.filter_params[-1], (GL_TEXTURE_MAG_FILTER, GL_LINEAR))

    def test_draw_frame_restores_default_pixel_unpack_state(self) -> None:
        """업로드 뒤 픽셀 언팩 상태가 기본값으로 돌아와 같은 컨텍스트의 `QPainter` 이미지 업로드가 어긋나지 않는지 검증

        - 정렬이 1바이트로 남으면 일시정지 이미지처럼 행 바이트가 4의 배수가 아닌(폭 242 RGB888) 이미지가 행마다 밀려 그려짐
        """
        renderer, gl, _shader = self._ready_renderer()
        yuv_frame = _make_video_frame(242, 180)

        def draw(generation: int) -> bool:
            return renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=yuv_frame,
                generation=generation,
                target=QRectF(0, 0, 242, 180),
                clip=None,
                crop=None,
                widget_width=242.0,
                widget_height=180.0,
                dpr=1.0,
                scale=1.0,
            )

        self.assertTrue(draw(1))
        self.assertEqual(gl.pixel_store, {GL_UNPACK_ALIGNMENT: 4, GL_UNPACK_ROW_LENGTH: 0})
        # - 평면 업로드 중간에 실패해도 상태를 되돌림
        with mock.patch.object(yuv_frame, "mappedBytes", side_effect=[1, 0]):
            self.assertFalse(draw(2))
        self.assertEqual(gl.pixel_store, {GL_UNPACK_ALIGNMENT: 4, GL_UNPACK_ROW_LENGTH: 0})

    def test_draw_frame_rejects_unready_unsupported_or_unmappable_frames(self) -> None:
        unready = CompareGLRenderer()
        yuv_frame = _make_video_frame(16, 8)
        self.assertFalse(
            unready.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=yuv_frame,
                generation=1,
                target=QRectF(0, 0, 16, 8),
                clip=None,
                crop=None,
                widget_width=16.0,
                widget_height=8.0,
                dpr=1.0,
                scale=1.0,
            )
        )
        renderer, _gl, _shader = self._ready_renderer()
        rgb_frame = QVideoFrame(QImage(16, 8, QImage.Format.Format_RGB32))
        self.assertFalse(
            renderer.draw_frame(
                slot_index=SLOT_ORIGINAL,
                frame=rgb_frame,
                generation=1,
                target=QRectF(0, 0, 16, 8),
                clip=None,
                crop=None,
                widget_width=16.0,
                widget_height=8.0,
                dpr=1.0,
                scale=1.0,
            )
        )
        with mock.patch.object(yuv_frame, "map", return_value=False):
            self.assertFalse(
                renderer.draw_frame(
                    slot_index=SLOT_ORIGINAL,
                    frame=yuv_frame,
                    generation=2,
                    target=QRectF(0, 0, 16, 8),
                    clip=None,
                    crop=None,
                    widget_width=16.0,
                    widget_height=8.0,
                    dpr=1.0,
                    scale=1.0,
                )
            )
        with mock.patch.object(yuv_frame, "mappedBytes", return_value=0):
            self.assertFalse(
                renderer.draw_frame(
                    slot_index=SLOT_ORIGINAL,
                    frame=yuv_frame,
                    generation=3,
                    target=QRectF(0, 0, 16, 8),
                    clip=None,
                    crop=None,
                    widget_width=16.0,
                    widget_height=8.0,
                    dpr=1.0,
                    scale=1.0,
                )
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
