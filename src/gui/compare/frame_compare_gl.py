"""전후 비교 캔버스용 OpenGL 2.0 YUV/NV12 셰이더 렌더러

- 디코딩된 `QVideoFrame`(YUV420P, NV12)을 CPU RGB 변환 없이 GPU 텍스처로 올려 색 변환, 회전, 크롭, 스케일을 한 번에 그림
- `QOpenGLWidget`의 `paintGL` 안에서 `QPainter.beginNativePainting`과 `endNativePainting` 사이에 호출
- GL 컨텍스트가 없거나 지원하지 않는 픽셀 포맷이면 호출 쪽이 기존 `QVideoFrame.paint` 경로로 폴백
- 좌표, UV, 색공간, 회전, 가위 사각형 계산은 순수 함수로 두어 오프스크린 단위 테스트로 검증
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from typing import Any, Protocol

from PyQt6.QtCore import QRect, QRectF
from PyQt6.QtGui import QOpenGLContext, QVector2D, QVector4D
from PyQt6.QtMultimedia import QVideoFrame, QVideoFrameFormat
from PyQt6.QtOpenGL import (
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLVersionFunctionsFactory,
    QOpenGLVersionProfile,
)

from src.core.analysis.frame_compare import device_ratio, to_display_scale
from src.core.settings.ui_state import (
    COMPARE_MAGNIFY_BICUBIC,
    COMPARE_MAGNIFY_BILINEAR,
    COMPARE_MAGNIFY_LANCZOS,
    COMPARE_MAGNIFY_MIN_PERCENT,
    COMPARE_MAGNIFY_NEAREST,
    DEFAULT_COMPARE_MAGNIFY_FILTER,
    VALID_COMPARE_MAGNIFY_FILTERS,
)
from src.gui.compare.frame_compare_player import frame_display_size

# - 슬롯 번호: 원본과 비교 대상을 각자 텍스처 3장으로 유지해 분할선 드래그, 확대, 이동 시 재업로드를 생략
SLOT_ORIGINAL: int = 0
SLOT_COMPARED: int = 1
SLOT_COUNT: int = 2
PLANES_PER_SLOT: int = 3

# - 셰이더 유니폼 값: 픽셀 포맷과 색공간 행렬 번호
FORMAT_ID_YUV420P: int = 0
FORMAT_ID_NV12: int = 1
COLOR_MATRIX_BT601: int = 0
COLOR_MATRIX_BT709: int = 1
COLOR_MATRIX_BT2020: int = 2

# - 색공간 메타데이터가 비어 있을 때 HD 이상은 BT.709, SD는 BT.601로 판정하는 폭 기준
HD_FALLBACK_EDGE_PX: int = 1280
# - 이 배율 이상에서만 선택한 확대 표시 방식을 적용함
_COMPARE_MAGNIFY_MIN_SCALE: float = COMPARE_MAGNIFY_MIN_PERCENT / 100.0

# - 지원하는 8비트 4:2:0 픽셀 포맷(소프트웨어/하드웨어 FFmpeg 디코더의 기본 출력)
SUPPORTED_GL_PIXEL_FORMATS: frozenset[QVideoFrameFormat.PixelFormat] = frozenset(
    {
        QVideoFrameFormat.PixelFormat.Format_YUV420P,
        QVideoFrameFormat.PixelFormat.Format_NV12,
    }
)

_ROTATION_DEGREES: dict[str, int] = {
    "Clockwise90": 90,
    "Clockwise180": 180,
    "Clockwise270": 270,
}

# - OpenGL 2.0 상수(가짜 GL 객체 테스트와 런타임이 같은 숫자 사용)
GL_TEXTURE_2D: int = 0x0DE1
GL_TEXTURE0: int = 0x84C0
GL_TEXTURE_MIN_FILTER: int = 0x2801
GL_TEXTURE_MAG_FILTER: int = 0x2800
GL_TEXTURE_WRAP_S: int = 0x2802
GL_TEXTURE_WRAP_T: int = 0x2803
GL_NEAREST: int = 0x2600
GL_LINEAR: int = 0x2601
GL_CLAMP_TO_EDGE: int = 0x812F
GL_UNPACK_ALIGNMENT: int = 0x0CF5
GL_UNPACK_ROW_LENGTH: int = 0x0CF2
# - OpenGL 기본 언팩 정렬. `QPainter`의 이미지 텍스처 업로드가 이 값을 전제로 함
GL_DEFAULT_UNPACK_ALIGNMENT: int = 4
GL_LUMINANCE: int = 0x1909
GL_LUMINANCE_ALPHA: int = 0x190A
GL_UNSIGNED_BYTE: int = 0x1401
GL_DEPTH_TEST: int = 0x0B71
GL_SCISSOR_TEST: int = 0x0C11
GL_BLEND: int = 0x0BE2
GL_TRIANGLE_STRIP: int = 0x0005

# - 프래그먼트 셰이더 샘플링 방식(uMagnifyMode 유니폼 값)
MAGNIFY_MODE_NEAREST: int = 0
MAGNIFY_MODE_LINEAR: int = 1
MAGNIFY_MODE_BICUBIC: int = 2
MAGNIFY_MODE_LANCZOS: int = 3

_VERTEX_SHADER_SRC: str = """
#version 120
attribute vec2 aPos;
attribute vec2 aTex;
varying vec2 vTex;
void main() {
    gl_Position = vec4(aPos, 0.0, 1.0);
    vTex = aTex;
}
"""

_FRAGMENT_SHADER_SRC: str = """
#version 120
uniform sampler2D uPlane0;
uniform sampler2D uPlane1;
uniform sampler2D uPlane2;
uniform int uFormat;
uniform int uRotation;
uniform int uColorMatrix;
uniform int uFullRange;
uniform vec4 uViewportUv;
uniform int uMagnifyMode;
uniform vec2 uTexel0;
uniform vec2 uTexel1;
varying vec2 vTex;

vec2 apply_rotation(vec2 t, int deg) {
    if (deg == 90) return vec2(t.y, 1.0 - t.x);
    if (deg == 180) return vec2(1.0 - t.x, 1.0 - t.y);
    if (deg == 270) return vec2(1.0 - t.y, t.x);
    return t;
}

float cubic_weight(float x) {
    float ax = abs(x);
    if (ax <= 1.0) return (1.5 * ax - 2.5) * ax * ax + 1.0;
    if (ax < 2.0) return ((-0.5 * ax + 2.5) * ax - 4.0) * ax + 2.0;
    return 0.0;
}

float sinc_weight(float x) {
    float px = 3.14159265 * x;
    if (abs(px) < 0.00001) return 1.0;
    return sin(px) / px;
}

float lanczos_weight(float x) {
    float ax = abs(x);
    if (ax >= 3.0) return 0.0;
    return sinc_weight(x) * sinc_weight(x / 3.0);
}

// - 탭 좌표를 뷰포트 안쪽 반 텍셀 경계로 자름. 크롭 경계나 패딩 밖 화소를 섞지 않게 함
vec2 clamp_tap(vec2 tc, vec4 vp, vec2 texel) {
    vec2 lo = vp.xy + texel * 0.5;
    vec2 hi = vp.xy + vp.zw - texel * 0.5;
    return clamp(tc, min(lo, hi), max(lo, hi));
}

// - 쌍삼차(Catmull-Rom) 4x4 탭. 텍스처 좌표계에서 탭 간격은 평면 텍셀 크기임
vec4 sample_bicubic(sampler2D tex, vec2 uv, vec2 texel, vec4 vp) {
    vec2 pos = uv / texel - 0.5;
    vec2 base = floor(pos);
    vec2 frac = pos - base;
    vec4 acc = vec4(0.0);
    float total = 0.0;
    for (int j = -1; j <= 2; j++) {
        float wy = cubic_weight(float(j) - frac.y);
        for (int i = -1; i <= 2; i++) {
            float wx = cubic_weight(float(i) - frac.x);
            float w = wx * wy;
            vec2 tc = clamp_tap((base + vec2(float(i), float(j)) + 0.5) * texel, vp, texel);
            acc += texture2D(tex, tc) * w;
            total += w;
        }
    }
    return acc / max(total, 0.00001);
}

// - 란초스 3엽 6x6 탭. 쌍삼차보다 윤곽이 또렷하고 주변에 얇은 테두리가 생길 수 있음
vec4 sample_lanczos(sampler2D tex, vec2 uv, vec2 texel, vec4 vp) {
    vec2 pos = uv / texel - 0.5;
    vec2 base = floor(pos);
    vec2 frac = pos - base;
    vec4 acc = vec4(0.0);
    float total = 0.0;
    for (int j = -2; j <= 3; j++) {
        float wy = lanczos_weight(float(j) - frac.y);
        if (wy == 0.0) continue;
        for (int i = -2; i <= 3; i++) {
            float wx = lanczos_weight(float(i) - frac.x);
            if (wx == 0.0) continue;
            float w = wx * wy;
            vec2 tc = clamp_tap((base + vec2(float(i), float(j)) + 0.5) * texel, vp, texel);
            acc += texture2D(tex, tc) * w;
            total += w;
        }
    }
    return acc / max(total, 0.00001);
}

vec4 sample_plane(sampler2D tex, vec2 uv, vec2 texel, int mode, vec4 vp) {
    if (mode == 2) return sample_bicubic(tex, uv, texel, vp);
    if (mode == 3) return sample_lanczos(tex, uv, texel, vp);
    return texture2D(tex, uv);
}

void main() {
    vec2 rot_uv = apply_rotation(vTex, uRotation);
    vec2 uv = uViewportUv.xy + rot_uv * uViewportUv.zw;
    float y = sample_plane(uPlane0, uv, uTexel0, uMagnifyMode, uViewportUv).r;
    float u;
    float v;
    if (uFormat == 1) {
        vec4 uv_sample = sample_plane(uPlane1, uv, uTexel1, uMagnifyMode, uViewportUv);
        u = uv_sample.r;
        v = uv_sample.a;
    } else {
        u = sample_plane(uPlane1, uv, uTexel1, uMagnifyMode, uViewportUv).r;
        v = sample_plane(uPlane2, uv, uTexel1, uMagnifyMode, uViewportUv).r;
    }
    float yy;
    float uu;
    float vv;
    if (uFullRange == 1) {
        yy = y;
        uu = u - (128.0 / 255.0);
        vv = v - (128.0 / 255.0);
    } else {
        yy = (y - (16.0 / 255.0)) * (255.0 / 219.0);
        uu = (u - (128.0 / 255.0)) * (255.0 / 224.0);
        vv = (v - (128.0 / 255.0)) * (255.0 / 224.0);
    }
    vec3 rgb;
    if (uColorMatrix == 0) {
        rgb = vec3(
            yy + 1.402 * vv,
            yy - 0.344136 * uu - 0.714136 * vv,
            yy + 1.772 * uu
        );
    } else if (uColorMatrix == 2) {
        rgb = vec3(
            yy + 1.4746 * vv,
            yy - 0.164553 * uu - 0.571353 * vv,
            yy + 1.8814 * uu
        );
    } else {
        rgb = vec3(
            yy + 1.5748 * vv,
            yy - 0.187324 * uu - 0.468124 * vv,
            yy + 1.8556 * uu
        );
    }
    gl_FragColor = vec4(clamp(rgb, 0.0, 1.0), 1.0);
}
"""


class GLFunctionsProtocol(Protocol):
    """렌더러가 쓰는 OpenGL 2.0 함수 최소 집합"""

    def initializeOpenGLFunctions(self) -> bool:
        """OpenGL 함수 포인터를 초기화"""
        ...

    def glGenTextures(self, n: int) -> Any:
        """텍스처 이름 목록을 생성"""
        ...

    def glDeleteTextures(self, n: int, textures: Any) -> None:
        """텍스처 이름 목록을 삭제"""
        ...

    def glActiveTexture(self, texture: int) -> None:
        """활성 텍스처 유닛을 선택"""
        ...

    def glBindTexture(self, target: int, texture: int) -> None:
        """텍스처를 대상에 바인딩"""
        ...

    def glTexParameteri(self, target: int, pname: int, param: int) -> None:
        """텍스처 필터와 래핑 설정"""
        ...

    def glPixelStorei(self, pname: int, param: int) -> None:
        """픽셀 언팩 정렬과 행 간격 설정"""
        ...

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
        """텍스처 저장소를 할당하고 픽셀을 업로드"""
        ...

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
        """기존 텍스처 저장소에 픽셀만 갱신"""
        ...

    def glViewport(self, x: int, y: int, width: int, height: int) -> None:
        """그리기 뷰포트 사각형을 지정"""
        ...

    def glEnable(self, cap: int) -> None:
        """OpenGL 상태 기능을 켬"""
        ...

    def glDisable(self, cap: int) -> None:
        """OpenGL 상태 기능을 끔"""
        ...

    def glScissor(self, x: int, y: int, width: int, height: int) -> None:
        """가위 테스트 영역을 지정"""
        ...

    def glBegin(self, mode: int) -> None:
        """정점 프리미티브 그리기를 시작"""
        ...

    def glVertexAttrib2f(self, index: int, x: float, y: float) -> None:
        """2차원 정점 속성을 전달"""
        ...

    def glEnd(self) -> None:
        """정점 프리미티브 그리기를 끝냄"""
        ...


class ShaderProgramProtocol(Protocol):
    """렌더러가 쓰는 셰이더 프로그램 최소 집합"""

    def addShaderFromSourceCode(self, type: QOpenGLShader.ShaderTypeBit, source: str, /) -> bool:
        """셰이더 소스를 컴파일해 프로그램에 추가"""
        ...

    def bindAttributeLocation(self, name: str, location: int, /) -> None:
        """정점 속성 이름을 위치 인덱스에 연결"""
        ...

    def link(self) -> bool:
        """셰이더 프로그램을 링크"""
        ...

    def bind(self) -> bool:
        """셰이더 프로그램을 활성 상태로 바인딩"""
        ...

    def release(self) -> None:
        """셰이더 프로그램 바인딩을 해제"""
        ...

    def setUniformValue(self, name: str, value: Any, /) -> None:
        """셰이더 스칼라 유니폼 값을 설정"""
        ...


@dataclass(frozen=True)
class PlaneUploadSpec:
    """평면 1장의 텍스처 규격(포맷, 크기, 픽셀 단위 행 간격)"""

    plane_index: int
    width: int
    height: int
    gl_format: int
    bytes_per_pixel: int


@dataclass
class _TextureSlot:
    """프레임 1쪽(원본 또는 비교 대상)의 텍스처 3장과 업로드 캐시 상태"""

    textures: tuple[int, int, int]
    generation: int = -1
    plane_specs: tuple[tuple[int, int, int], ...] = ((0, 0, 0), (0, 0, 0), (0, 0, 0))
    filter_linear: bool | None = None
    format_id: int = FORMAT_ID_YUV420P
    rotation_deg: int = 0
    color_matrix: int = COLOR_MATRIX_BT709
    full_range: int = 0
    viewport_uv: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)


def is_gl_supported_frame(frame: QVideoFrame | None) -> bool:
    """GPU 셰이더 경로로 직접 그릴 수 있는 유효한 8비트 4:2:0 프레임인지"""
    if frame is None or not frame.isValid():
        return False
    width, height = frame.width(), frame.height()
    if width <= 0 or height <= 0 or (width % 2) != 0 or (height % 2) != 0:
        return False
    return frame.pixelFormat() in SUPPORTED_GL_PIXEL_FORMATS


def frame_rotation_degrees(frame: QVideoFrame) -> int:
    """프레임 표면 형식의 시계 방향 회전 각도(0, 90, 180, 270)"""
    name = getattr(frame.surfaceFormat().rotation(), "name", "")
    return _ROTATION_DEGREES.get(name, 0)


def frame_color_params(frame: QVideoFrame) -> tuple[int, int]:
    """프레임의 색공간 행렬 번호(BT.601/709/2020)와 풀 레인지 여부(0/1)"""
    fmt = frame.surfaceFormat()
    ycbcr = fmt.yCbCrColorSpace()
    color_range = fmt.colorRange()
    full_range = int(
        color_range == QVideoFrameFormat.ColorRange.ColorRange_Full
        or ycbcr == QVideoFrameFormat.YCbCrColorSpace.YCbCr_JPEG
    )
    if ycbcr in (
        QVideoFrameFormat.YCbCrColorSpace.YCbCr_BT601,
        QVideoFrameFormat.YCbCrColorSpace.YCbCr_xvYCC601,
        QVideoFrameFormat.YCbCrColorSpace.YCbCr_JPEG,
    ):
        return COLOR_MATRIX_BT601, full_range
    if ycbcr == QVideoFrameFormat.YCbCrColorSpace.YCbCr_BT2020:
        return COLOR_MATRIX_BT2020, full_range
    if ycbcr in (
        QVideoFrameFormat.YCbCrColorSpace.YCbCr_BT709,
        QVideoFrameFormat.YCbCrColorSpace.YCbCr_xvYCC709,
    ):
        return COLOR_MATRIX_BT709, full_range
    # - 색공간 메타데이터가 없는 영상은 해상도로 표준 추론(HD 이상 BT.709, SD BT.601)
    if max(frame.width(), frame.height()) >= HD_FALLBACK_EDGE_PX:
        return COLOR_MATRIX_BT709, full_range
    return COLOR_MATRIX_BT601, full_range


def frame_viewport_uv(frame: QVideoFrame) -> tuple[float, float, float, float]:
    """저장 버퍼 안에서 유효 뷰포트가 차지하는 정규화 UV 사각형(u0, v0, uw, vh)

    - 2160폭 영상을 16배수 정렬한 2176폭 버퍼의 오른쪽 패딩을 샘플링하지 않게 함
    """
    frame_w, frame_h = frame.width(), frame.height()
    if frame_w <= 0 or frame_h <= 0:
        return 0.0, 0.0, 1.0, 1.0
    viewport = frame.surfaceFormat().viewport()
    if (
        not viewport.isValid()
        or viewport.width() <= 0
        or viewport.height() <= 0
        or viewport.right() >= frame_w
        or viewport.bottom() >= frame_h
    ):
        return 0.0, 0.0, 1.0, 1.0
    return (
        viewport.x() / frame_w,
        viewport.y() / frame_h,
        viewport.width() / frame_w,
        viewport.height() / frame_h,
    )


def compute_display_uv_bounds(frame: QVideoFrame, crop: QRect | None) -> tuple[float, float, float, float]:
    """표시 좌표 기준 크롭 사각형을 정규화 UV 범위(u0, v0, u1, v1)로 변환"""
    if crop is None or crop.isEmpty():
        return 0.0, 0.0, 1.0, 1.0
    display_w, display_h = frame_display_size(frame)
    if display_w <= 0 or display_h <= 0:
        return 0.0, 0.0, 1.0, 1.0
    return (
        crop.x() / display_w,
        crop.y() / display_h,
        (crop.x() + crop.width()) / display_w,
        (crop.y() + crop.height()) / display_h,
    )


def compute_gl_quad_ndc(
    target: QRectF, widget_width: float, widget_height: float
) -> tuple[float, float, float, float]:
    """위젯 논리 좌표 사각형을 OpenGL NDC(left, right, bottom, top)로 변환"""
    width = max(widget_width, 1.0)
    height = max(widget_height, 1.0)
    ndc_left = (target.left() / width) * 2.0 - 1.0
    ndc_right = (target.right() / width) * 2.0 - 1.0
    ndc_top = 1.0 - (target.top() / height) * 2.0
    ndc_bottom = 1.0 - (target.bottom() / height) * 2.0
    return ndc_left, ndc_right, ndc_bottom, ndc_top


def framebuffer_size(widget_width: float, widget_height: float, dpr: float) -> tuple[int, int]:
    """논리 크기를 장치 화소 프레임버퍼 크기로 올림 변환

    - `QOpenGLWidget` 프레임버퍼는 논리 크기에 화면 배율을 곱한 값을 올림한 정수 크기
    - 반올림하면 소수 화면 배율에서 한 화소 모자라 마지막 장치 열/행이 이전 화면으로 남음
    """
    scale = device_ratio(dpr)
    return max(ceil(widget_width * scale), 0), max(ceil(widget_height * scale), 0)


def framebuffer_logical_size(widget_width: float, widget_height: float, dpr: float) -> tuple[float, float]:
    """프레임버퍼 전체를 덮는 논리 좌표 크기

    - 위젯 논리 사각형을 그대로 채우면 올림으로 생긴 부분 장치 화소가 남으므로,
      올림한 장치 화소 수를 다시 장치 배율로 나눠 마지막 열과 행까지 덮는 크기를 만듦
    """
    scale = device_ratio(dpr)
    fb_w, fb_h = framebuffer_size(widget_width, widget_height, dpr)
    return fb_w / scale, fb_h / scale


def compute_scissor_rect(
    clip: QRectF, widget_width: float, widget_height: float, dpr: float
) -> tuple[int, int, int, int]:
    """위젯 논리 클립 사각형을 OpenGL 가위 사각형(x, y_from_bottom, w, h)으로 변환"""
    scale = device_ratio(dpr)
    fb_w, fb_h = framebuffer_size(widget_width, widget_height, dpr)
    x0 = max(0, min(fb_w, round(clip.left() * scale)))
    x1 = max(0, min(fb_w, round(clip.right() * scale)))
    y0 = max(0, min(fb_h, round(clip.top() * scale)))
    y1 = max(0, min(fb_h, round(clip.bottom() * scale)))
    gl_w = max(0, x1 - x0)
    gl_h = max(0, y1 - y0)
    gl_y = max(0, fb_h - y1)
    return x0, gl_y, gl_w, gl_h


def should_smooth_scale(scale: float, dpr: float) -> bool:
    """그리기 배율이 원본 화소를 장치 화소보다 작게 그리는지(축소 보간 필요 여부)

    - 화면 배율을 곱해 장치 화소 기준으로 판정해야 150%처럼 1이 아닌 배율에서도 맞음
    - 1:1은 원본 화소 1개가 장치 화소 1개에 그대로 대응해 거짓
    """
    return to_display_scale(scale, dpr) < _COMPARE_MAGNIFY_MIN_SCALE


def sanitize_magnify_filter(magnify_filter: str) -> str:
    """저장된 확대 표시 방식이 목록에 없으면 선명하게(기본)로 되돌림"""
    return magnify_filter if magnify_filter in VALID_COMPARE_MAGNIFY_FILTERS else DEFAULT_COMPARE_MAGNIFY_FILTER


def magnify_paint_smooth(display_scale: float, magnify_filter: str) -> bool:
    """장치 화소 기준 표시 배율과 확대 표시 방식으로 부드러운 보간 여부 판정

    - 100% 미만(축소)은 선택과 관계없이 선형 보간을 씀
    - 100% 이상에서는 픽셀 그대로만 최근접을 쓰고, 나머지는 셰이더 탭이
      하드웨어 보간 위치를 활용하도록 선형을 유지함
    - GL 경로의 텍스처 필터와 `QPainter` 폴백 경로의 렌더 힌트가 같은 규칙을
      쓰도록 판정을 이 한 곳에 둠
    """
    if display_scale < _COMPARE_MAGNIFY_MIN_SCALE:
        return True
    return sanitize_magnify_filter(magnify_filter) != COMPARE_MAGNIFY_NEAREST


def magnify_texture_linear(scale: float, dpr: float, magnify_filter: str) -> bool:
    """텍스처 하드웨어 보간(GLenum)을 켤지 판정

    - 그리기 배율을 화면 배율로 환산해 `magnify_paint_smooth`와 같은 규칙을 씀
    """
    return magnify_paint_smooth(to_display_scale(scale, dpr), magnify_filter)


def magnify_shader_mode(scale: float, dpr: float, magnify_filter: str) -> int:
    """프래그먼트 셰이더가 평면을 샘플링하는 방식(0=한 점, 1=하드웨어 보간)

    - 100% 미만은 하드웨어 선형 보간 한 점 샘플로 기존 축소 화면을 그대로 유지
    - 100% 이상에서 쌍삼차(Catmull-Rom)와 란초스만 탭을 늘린 커널을 씀
    """
    if should_smooth_scale(scale, dpr):
        return MAGNIFY_MODE_LINEAR
    chosen = sanitize_magnify_filter(magnify_filter)
    if chosen == COMPARE_MAGNIFY_NEAREST:
        return MAGNIFY_MODE_NEAREST
    if chosen == COMPARE_MAGNIFY_BILINEAR:
        return MAGNIFY_MODE_LINEAR
    if chosen == COMPARE_MAGNIFY_LANCZOS:
        return MAGNIFY_MODE_LANCZOS
    if chosen == COMPARE_MAGNIFY_BICUBIC:
        return MAGNIFY_MODE_BICUBIC
    return MAGNIFY_MODE_LINEAR


def plane_upload_specs(pixel_format: QVideoFrameFormat.PixelFormat, width: int, height: int) -> tuple[PlaneUploadSpec, ...]:
    """픽셀 포맷과 프레임 크기에 따른 텍스처 평면별 업로드 규격"""
    chroma_w = width // 2
    chroma_h = height // 2
    if pixel_format == QVideoFrameFormat.PixelFormat.Format_NV12:
        return (
            PlaneUploadSpec(0, width, height, GL_LUMINANCE, 1),
            PlaneUploadSpec(1, chroma_w, chroma_h, GL_LUMINANCE_ALPHA, 2),
        )
    return (
        PlaneUploadSpec(0, width, height, GL_LUMINANCE, 1),
        PlaneUploadSpec(1, chroma_w, chroma_h, GL_LUMINANCE, 1),
        PlaneUploadSpec(2, chroma_w, chroma_h, GL_LUMINANCE, 1),
    )


def _plane_texel_size(slot: _TextureSlot, plane_index: int) -> QVector2D:
    """평면 텍스처 한 화소가 정규화 UV에서 차지하는 크기(1/너비, 1/높이)

    - 셰이더 커널 탭 간격으로 씀. 업로드 전이거나 크기가 0이면 화면을 바꾸지 않는 0으로 둠
    """
    width, height, _gl_format = slot.plane_specs[plane_index]
    if width <= 0 or height <= 0:
        return QVector2D(0.0, 0.0)
    return QVector2D(1.0 / width, 1.0 / height)


def _default_gl_factory(context: QOpenGLContext) -> GLFunctionsProtocol | None:
    """Qt OpenGL 2.0 함수 바인딩 생성기"""
    profile = QOpenGLVersionProfile()
    profile.setVersion(2, 0)
    gl_obj: Any = QOpenGLVersionFunctionsFactory.get(profile, context)
    if gl_obj is None:
        return None
    return gl_obj


def _default_shader_factory() -> ShaderProgramProtocol:
    """Qt 셰이더 프로그램 생성기"""
    return QOpenGLShaderProgram()


def _normalize_texture_ids(raw: Any, count: int) -> tuple[int, ...]:
    """`glGenTextures` 반환값을 정수 튜플로 정규화"""
    ids = (raw,) if isinstance(raw, int) else tuple(int(item) for item in raw)
    return ids if len(ids) == count else ()


class CompareGLRenderer:
    """원본, 비교 대상 두 슬롯의 YUV420P/NV12 프레임을 GPU 셰이더로 그리는 렌더러

    - 각 슬롯은 세대 번호(`generation`)로 마지막 업로드 프레임을 기억해,
      분할선 드래그나 확대, 이동 같은 정적 다시 그리기에서는 텍스처 업로드를 생략
    """

    def __init__(
        self,
        *,
        gl_factory: Callable[[QOpenGLContext], GLFunctionsProtocol | None] | None = None,
        shader_factory: Callable[[], ShaderProgramProtocol] | None = None,
    ) -> None:
        self._gl_factory = _default_gl_factory if gl_factory is None else gl_factory
        self._shader_factory = _default_shader_factory if shader_factory is None else shader_factory
        self._gl: GLFunctionsProtocol | None = None
        self._program: ShaderProgramProtocol | None = None
        self._slots: list[_TextureSlot] = []

    def is_ready(self) -> bool:
        """OpenGL 함수, 셰이더, 텍스처 슬롯이 모두 준비되었는지"""
        return self._gl is not None and self._program is not None and len(self._slots) == SLOT_COUNT

    def initialize(self, context: QOpenGLContext | None) -> bool:
        """현재 OpenGL 컨텍스트에서 셰이더와 슬롯 텍스처를 초기화"""
        self.cleanup()
        if context is None or not context.isValid():
            return False
        gl = self._gl_factory(context)
        if gl is None or not gl.initializeOpenGLFunctions():
            return False
        program = self._shader_factory()
        if not (
            program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERTEX_SHADER_SRC)
            and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAGMENT_SHADER_SRC)
        ):
            return False
        program.bindAttributeLocation("aPos", 0)
        program.bindAttributeLocation("aTex", 1)
        if not program.link():
            return False
        total_textures = SLOT_COUNT * PLANES_PER_SLOT
        ids = _normalize_texture_ids(gl.glGenTextures(total_textures), total_textures)
        if not ids:
            return False
        for tid in ids:
            gl.glBindTexture(GL_TEXTURE_2D, tid)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        gl.glBindTexture(GL_TEXTURE_2D, 0)
        self._slots = [
            _TextureSlot(textures=(ids[0], ids[1], ids[2])),
            _TextureSlot(textures=(ids[3], ids[4], ids[5])),
        ]
        self._gl = gl
        self._program = program
        return True

    def invalidate_slots(self) -> None:
        """모든 슬롯의 세대 번호를 비워 다음 그리기에서 새 프레임을 올리게 함"""
        for slot in self._slots:
            slot.generation = -1

    def cleanup(self) -> None:
        """할당한 텍스처와 셰이더 참조를 해제"""
        if self._gl is not None and self._slots:
            all_ids = [tid for slot in self._slots for tid in slot.textures]
            self._gl.glDeleteTextures(len(all_ids), all_ids)
        self._slots = []
        self._program = None
        self._gl = None

    def _upload_slot(self, slot: _TextureSlot, frame: QVideoFrame, generation: int) -> bool:
        """프레임이 바뀐 경우에만 YUV/NV12 평면을 GPU 텍스처로 업로드

        - 평면 업로드를 위해 바꾼 픽셀 언팩 상태(정렬, 행 길이)는 성공과 실패 모두에서 기본값으로 되돌림
          (같은 컨텍스트의 `QPainter` 이미지 업로드가 기본 정렬 4바이트를 전제로 하므로, 1바이트로 남으면
          행 바이트가 4의 배수가 아닌 이미지가 행마다 밀려 그려짐)
        """
        gl = self._gl
        if gl is None:
            return False
        if slot.generation == generation:
            return True
        if not frame.map(QVideoFrame.MapMode.ReadOnly):
            return False
        try:
            pixel_format = frame.pixelFormat()
            specs = plane_upload_specs(pixel_format, frame.width(), frame.height())
            new_plane_specs = list(slot.plane_specs)
            gl.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
            for spec in specs:
                ptr: Any = frame.bits(spec.plane_index)
                mapped_bytes = frame.mappedBytes(spec.plane_index)
                if ptr is None or mapped_bytes <= 0:
                    return False
                if hasattr(ptr, "setsize"):
                    ptr.setsize(mapped_bytes)
                stride_pixels = frame.bytesPerLine(spec.plane_index) // spec.bytes_per_pixel
                gl.glActiveTexture(GL_TEXTURE0 + spec.plane_index)
                gl.glBindTexture(GL_TEXTURE_2D, slot.textures[spec.plane_index])
                gl.glPixelStorei(GL_UNPACK_ROW_LENGTH, stride_pixels if stride_pixels != spec.width else 0)
                key = (spec.width, spec.height, spec.gl_format)
                if new_plane_specs[spec.plane_index] != key:
                    gl.glTexImage2D(
                        GL_TEXTURE_2D,
                        0,
                        spec.gl_format,
                        spec.width,
                        spec.height,
                        0,
                        spec.gl_format,
                        GL_UNSIGNED_BYTE,
                        ptr,
                    )
                    new_plane_specs[spec.plane_index] = key
                else:
                    gl.glTexSubImage2D(
                        GL_TEXTURE_2D,
                        0,
                        0,
                        0,
                        spec.width,
                        spec.height,
                        spec.gl_format,
                        GL_UNSIGNED_BYTE,
                        ptr,
                    )
            slot.plane_specs = (new_plane_specs[0], new_plane_specs[1], new_plane_specs[2])
            slot.format_id = (
                FORMAT_ID_NV12
                if pixel_format == QVideoFrameFormat.PixelFormat.Format_NV12
                else FORMAT_ID_YUV420P
            )
            slot.rotation_deg = frame_rotation_degrees(frame)
            slot.color_matrix, slot.full_range = frame_color_params(frame)
            slot.viewport_uv = frame_viewport_uv(frame)
            slot.generation = generation
            return True
        finally:
            gl.glPixelStorei(GL_UNPACK_ROW_LENGTH, 0)
            gl.glPixelStorei(GL_UNPACK_ALIGNMENT, GL_DEFAULT_UNPACK_ALIGNMENT)
            frame.unmap()

    def _apply_filter(self, slot: _TextureSlot, *, linear: bool) -> None:
        """축소나 부드러운 확대는 선형 보간, 픽셀 그대로 확대는 최근접 보간으로 전환

        - 셰이더 커널(쌍삼차, 란초스)도 하드웨어 보간 위치를 쓰므로 선형을 유지함
        - 같은 값이면 텍스처 매개변수를 다시 설정하지 않아 분할선 드래그, 이동에서 비용이 없음
        """
        gl = self._gl
        if gl is None or slot.filter_linear == linear:
            return
        mode = GL_LINEAR if linear else GL_NEAREST
        for tid in slot.textures:
            gl.glBindTexture(GL_TEXTURE_2D, tid)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, mode)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, mode)
        slot.filter_linear = linear

    def draw_frame(
        self,
        *,
        slot_index: int,
        frame: QVideoFrame,
        generation: int,
        target: QRectF,
        clip: QRectF | None,
        crop: QRect | None,
        widget_width: float,
        widget_height: float,
        dpr: float,
        scale: float,
        magnify_filter: str = DEFAULT_COMPARE_MAGNIFY_FILTER,
    ) -> bool:
        """지정 슬롯의 프레임을 대상 사각형과 클립 영역에 GPU 셰이더로 그림

        - 100% 미만 축소는 선택과 관계없이 선형 보간 한 점 샘플로 그려 지금 화면을 유지함
        - 100% 이상은 `magnify_filter`를 따라 최근접, 하드웨어 선형, 쌍삼차, 란초스 중 하나로 그림.
          쌍삼차와 란초스는 YUV 평면을 커널로 샘플링한 뒤 RGB로 바꿈
        - 셰이더 컴파일에 실패하면 렌더러가 준비되지 않아 호출 쪽이 부드럽게(선형) 폴백으로 그리므로,
          알 수 없는 값도 선형으로 다룸
        """
        gl = self._gl
        program = self._program
        if gl is None or program is None or not (0 <= slot_index < len(self._slots)):
            return False
        if not is_gl_supported_frame(frame):
            return False
        slot = self._slots[slot_index]
        if not self._upload_slot(slot, frame, generation):
            return False
        self._apply_filter(slot, linear=magnify_texture_linear(scale, dpr, magnify_filter))
        magnify_mode = magnify_shader_mode(scale, dpr, magnify_filter)

        fb_scale = device_ratio(dpr)
        fb_w, fb_h = framebuffer_size(widget_width, widget_height, dpr)
        fb_w = max(fb_w, 1)
        fb_h = max(fb_h, 1)
        scissor_enabled = False
        if clip is not None:
            sx, sy, sw, sh = compute_scissor_rect(clip, widget_width, widget_height, fb_scale)
            if sw <= 0 or sh <= 0:
                return True
            gl.glEnable(GL_SCISSOR_TEST)
            gl.glScissor(sx, sy, sw, sh)
            scissor_enabled = True
        else:
            gl.glDisable(GL_SCISSOR_TEST)

        gl.glViewport(0, 0, fb_w, fb_h)
        gl.glDisable(GL_DEPTH_TEST)
        gl.glDisable(GL_BLEND)
        for plane_index in range(PLANES_PER_SLOT):
            gl.glActiveTexture(GL_TEXTURE0 + plane_index)
            gl.glBindTexture(GL_TEXTURE_2D, slot.textures[plane_index])

        ndc_left, ndc_right, ndc_bottom, ndc_top = compute_gl_quad_ndc(target, widget_width, widget_height)
        u0, v0, u1, v1 = compute_display_uv_bounds(frame, crop)
        vp_u0, vp_v0, vp_uw, vp_vh = slot.viewport_uv

        program.bind()
        program.setUniformValue("uPlane0", 0)
        program.setUniformValue("uPlane1", 1)
        program.setUniformValue("uPlane2", 2)
        program.setUniformValue("uFormat", slot.format_id)
        program.setUniformValue("uRotation", slot.rotation_deg)
        program.setUniformValue("uColorMatrix", slot.color_matrix)
        program.setUniformValue("uFullRange", slot.full_range)
        program.setUniformValue("uViewportUv", QVector4D(vp_u0, vp_v0, vp_uw, vp_vh))
        program.setUniformValue("uMagnifyMode", magnify_mode)
        program.setUniformValue("uTexel0", _plane_texel_size(slot, 0))
        program.setUniformValue("uTexel1", _plane_texel_size(slot, 1))

        gl.glBegin(GL_TRIANGLE_STRIP)
        gl.glVertexAttrib2f(1, u0, v1)
        gl.glVertexAttrib2f(0, ndc_left, ndc_bottom)
        gl.glVertexAttrib2f(1, u1, v1)
        gl.glVertexAttrib2f(0, ndc_right, ndc_bottom)
        gl.glVertexAttrib2f(1, u0, v0)
        gl.glVertexAttrib2f(0, ndc_left, ndc_top)
        gl.glVertexAttrib2f(1, u1, v0)
        gl.glVertexAttrib2f(0, ndc_right, ndc_top)
        gl.glEnd()

        program.release()
        if scissor_enabled:
            gl.glDisable(GL_SCISSOR_TEST)
        for plane_index in range(PLANES_PER_SLOT - 1, -1, -1):
            gl.glActiveTexture(GL_TEXTURE0 + plane_index)
            gl.glBindTexture(GL_TEXTURE_2D, 0)
        return True
