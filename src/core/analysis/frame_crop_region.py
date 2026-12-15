"""검은 띠 합집합과 활성 화면 확정, 사용자 지정 영역 정규화 규칙 모듈

- 검은 띠 합집합과 90% 경계, 구간별 여백 차이 감지, 가장자리 합의는 확정된 값을 따름(docs/policy/analysis.md 화질 분석: 여백 감지와 활성 화면 확정)
- 지점별 상자와 어두운 면 두께 요약만 받아 면마다 합의한 좌표로 활성 화면을 확정
- 픽셀 통계 계산은 `frame_scan.py`, 평탄 여백 확장은 `frame_margins.py`가 소유
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol

from src.core.models import ActiveFrame

# - 활성 화면 면적이 전체의 90%를 넘으면 검은 띠가 없는 것으로 봄(초기 승인값)
ACTIVE_AREA_NO_BARS_RATIO: float = 0.90
# - 검은 띠 판정을 확정하는 최소 지점 상자 수. 로고나 인트로 상자 하나로 자동 크롭을 확정하지 않음
MIN_CROP_SCAN_BOXES: int = 3
# - 각 면의 검은 여백 두께가 축 길이의 2%(또는 8px) 미만이면 어두운 가장자리 노이즈로 보고 프레임 끝으로 스냅
EDGE_SNAP_RATIO: float = 0.02
EDGE_SNAP_MIN_PX: int = 8
# - 구간별 여백 차이 판정: 스냅 기준을 넘는 차이가 축 길이의 5%를 더 넘어야 하고, 차이의 양쪽에 최소 2개 지점이 있어야 참
MARGIN_VARY_EXTRA_RATIO: float = 0.05
MARGIN_VARY_MIN_POINTS: int = 2
# - 합집합 확정에서 한 면 두께를 채택하는 지점 비율(3/4). 모자라면 전체 바깥 좌표를 씀
MARGIN_AGREE_NUMERATOR: int = 3
MARGIN_AGREE_DENOMINATOR: int = 4
# - 사용자 지정 활성 화면의 최소 크기와 짝수 정렬 단위(인코더 crop 필터는 짝수 크기를 요구)
MANUAL_FRAME_MIN_SIZE_PX: int = 32
MANUAL_FRAME_ALIGN: int = 2


class ActiveAreaThresholds(Protocol):
    """합집합 판정에 필요한 검은 띠 없음 면적 상한을 가진 판정 기준"""

    @property
    def active_area_no_bars_ratio(self) -> float:
        """활성 화면 면적이 전체의 이 비율을 넘으면 검은 띠가 없는 것으로 봄"""
        ...


@dataclass(frozen=True, slots=True)
class CropBox:
    """키프레임 휘도 스캔이 찾은 활성 화면 사각형"""

    width: int
    height: int
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class EdgeDarkness:
    """한 지점에서 프레임 네 면 안쪽으로 이어진 어두운 줄, 열 두께(px)

    - 면마다 프레임 끝에서 안쪽으로 검은 띠 줄 조건(어둡고 평탄)을 만족하는 구간의 두께
    - 합집합에서 다수 두께를 채택할 때 그 지점이 더하는 띠에 그림이 있는지 판정하는 근거
    """

    top: int
    bottom: int
    left: int
    right: int


@dataclass(frozen=True, slots=True)
class ActiveRegion:
    """검은 띠를 뺀 활성 화면 영역과 검은 띠 존재 여부, 구간별 여백 차이 여부, 어두운 근거로 지점을 무시했는지"""

    width: int
    height: int
    x: int
    y: int
    has_black_bars: bool
    # - 구간마다 여백이 달라 합집합으로만 잡을 수 있었는지. 잘라내기 판정에는 쓰지 않고 안내에만 씀
    margins_vary: bool = False
    # - 어두운 근거로 지점을 무시해 안쪽 경계를 채택했는지. 전체 프레임이면 참이 될 수 없음
    dark_outliers_ignored: bool = False

    def to_active_frame(self) -> ActiveFrame:
        """판정, 인코딩 입력용 활성 화면 크기와 시작 좌표 반환"""
        return ActiveFrame(width=self.width, height=self.height, x=self.x, y=self.y)


def align_even(value: int) -> int:
    """짝수로 내림 정렬한 값 반환(인코더 crop 크기와 좌표는 짝수여야 함)"""
    return value - value % MANUAL_FRAME_ALIGN


def normalize_manual_active_frame(
    frame: ActiveFrame,
    frame_width: int,
    frame_height: int,
) -> ActiveFrame | None:
    """사용자 지정 활성 화면을 영상 프레임 안의 짝수 좌표와 크기로 맞춤

    - 크기와 좌표는 짝수로 내림 정렬(인코더 crop 필터는 짝수 값을 요구)
    - 영상 프레임을 벗어나거나 최소 크기 미만이면 `ValueError`. 저장 값과 실제 크롭이 어긋나지 않게 조용히 자르지 않음
    - 결과가 전체 프레임과 같으면 None(자동 결과로 되돌림)
    """
    if frame_width <= 0 or frame_height <= 0:
        raise ValueError("영상 크기가 올바르지 않습니다")
    left = align_even(frame.x)
    top = align_even(frame.y)
    width = align_even(frame.width)
    height = align_even(frame.height)
    if width < MANUAL_FRAME_MIN_SIZE_PX or height < MANUAL_FRAME_MIN_SIZE_PX:
        raise ValueError(f"활성 화면 크기는 {MANUAL_FRAME_MIN_SIZE_PX}픽셀 이상이어야 합니다")
    if (
        left < 0
        or top < 0
        or left + width > frame_width
        or top + height > frame_height
    ):
        raise ValueError("활성 화면이 영상 크기를 벗어났습니다")
    if left == 0 and top == 0 and width >= align_even(frame_width) and height >= align_even(frame_height):
        return None
    return ActiveFrame(width=width, height=height, x=left, y=top)


def resolve_crop_frame(
    region: ActiveRegion,
    *,
    crop_enabled: bool = True,
    excluded: bool = False,
    is_vr_protected: bool = False,
    manual_frame: ActiveFrame | None = None,
) -> ActiveFrame | None:
    """잘라내기 확정 조건을 모두 만족하면 활성 화면, 아니면 None(전체 프레임 유지)

    - VR 보호는 직접 지정보다 우선해 잘라내지 않음
    - 직접 지정은 자동 감지 결과와 영상별 제외를 덮어쓰며, 전역 잘라내기 설정 끔과도 무관하게 적용함
      (설정 끔은 자동 검은 여백 잘라내기만 멈춤)
    - 직접 지정은 `normalize_manual_active_frame`을 거친 값이며 전체 프레임과 같은 지정은 저장 전에 None이 됨
    """
    if is_vr_protected:
        return None
    if manual_frame is not None:
        if not region.has_black_bars and manual_frame == region.to_active_frame():
            return None
        return manual_frame
    if not crop_enabled or excluded or not region.has_black_bars:
        return None
    return region.to_active_frame()


def is_area_above_no_bars_ratio(
    width: int,
    height: int,
    frame_width: int,
    frame_height: int,
    no_bars_ratio: float,
) -> bool:
    """활성 화면 면적이 전체 프레임의 검은 띠 없음 상한 비율을 넘는지"""
    return width * height > frame_width * frame_height * no_bars_ratio


def needs_crop_review(region: ActiveRegion) -> bool:
    """어두운 근거로 지점을 무시해 안쪽 경계를 채택한 영상인지(사람 확인 필요)

    - 전체 프레임이면 안쪽 경계를 채택하지 않았으므로 대상이 아님
    """
    return region.has_black_bars and region.dark_outliers_ignored


def needs_margins_vary_review(region: ActiveRegion) -> bool:
    """구간마다 여백이 달라 합집합으로만 잡힌 영상인지(사람 확인 권장)

    - 전체 프레임이면 잡은 여백 자체가 없으므로 대상이 아님
    """
    return region.has_black_bars and region.margins_vary


def review_holds_automatic_crop(
    region: ActiveRegion,
    *,
    crop_enabled: bool = True,
    is_vr_protected: bool = False,
    manual_frame: ActiveFrame | None = None,
    acknowledged: bool = False,
) -> bool:
    """어두운 근거로 지점을 무시한 자동 크롭을 보류할지

    - 어두운 근거로 안쪽 경계를 채택한 영상은 사람이 확인해야 하므로 출력 방식과 무관하게 자동 크롭을 쓰지 않음
    - 사용자 지정 활성 화면, 잘라내기 설정 끔, VR 보호는 기존 확정 규칙대로 보류 대상이 아님
    - 확인한 영상(직접 지정 저장, 자동 감지로 되돌리기, 전체 화면 유지)은 확인 표시로 보류를 풀어 자동 크롭을 그대로 씀
    """
    if manual_frame is not None or acknowledged:
        return False
    if not crop_enabled or is_vr_protected:
        return False
    return needs_crop_review(region)


def _edge_is_noise(thickness: int, axis_length: int) -> bool:
    """면 여백 두께가 노이즈 스냅 기준(축 길이의 2% 또는 8px) 미만인지"""
    limit = max(EDGE_SNAP_MIN_PX, round(axis_length * EDGE_SNAP_RATIO))
    return thickness < limit


def _edge_margins_vary(values: Sequence[int], axis_length: int) -> bool:
    """한 면의 여백 두께 목록에 양쪽 지점이 충분한 큰 차이가 있는지 판정

    - 허용 오차는 스냅 기준에 축 길이의 5%를 더한 값이라 여백이 조금씩 다른 정도는 넘지 못함
    - 정렬한 목록에서 양쪽에 `MARGIN_VARY_MIN_POINTS`개 이상이 남는 인접 차이만 봄
    """
    tolerance = max(EDGE_SNAP_MIN_PX, round(axis_length * EDGE_SNAP_RATIO)) + round(
        axis_length * MARGIN_VARY_EXTRA_RATIO
    )
    ordered = sorted(values)
    return any(
        ordered[index] - ordered[index - 1] > tolerance
        for index in range(MARGIN_VARY_MIN_POINTS, len(ordered) - MARGIN_VARY_MIN_POINTS + 1)
    )


def margins_vary(boxes: Sequence[CropBox], frame_width: int, frame_height: int) -> bool:
    """샘플 지점의 검은 여백이 구간마다 달라지는지 판정

    - 프레임 안 양수 크기 사각형만 비교해 검은 화면, 무효 지점은 자연히 빠짐
    - 네 면을 독립 비교하고 한 면이라도 차이가 크면 참(합집합이 한쪽 구간만 덮는 상황을 알림)
    - 지점 하나의 노이즈나 여백이 조금씩 다른 정도로는 참이 되지 않음
    """
    if frame_width <= 0 or frame_height <= 0:
        return False
    valid = [
        box
        for box in boxes
        if box.width > 0
        and box.height > 0
        and 0 <= box.x < frame_width
        and 0 <= box.y < frame_height
    ]
    if len(valid) < MARGIN_VARY_MIN_POINTS * 2:
        return False
    edge_values: tuple[tuple[list[int], int], ...] = (
        ([box.x for box in valid], frame_width),
        ([box.y for box in valid], frame_height),
        ([max(0, frame_width - (box.x + box.width)) for box in valid], frame_width),
        ([max(0, frame_height - (box.y + box.height)) for box in valid], frame_height),
    )
    return any(_edge_margins_vary(values, axis_length) for values, axis_length in edge_values)


def _agreed_edge(
    values: Sequence[int],
    axis_length: int,
    *,
    from_low: bool,
    dark_depths: Sequence[int | None] | None = None,
) -> tuple[int, bool]:
    """한 면 좌표 목록에서 대부분 지점이 같은 두께를 보이면 그 두께의 바깥 좌표를 씀

    - 어두운 장면처럼 일부 지점에서 띠가 검출되지 않아 합집합이 프레임 끝으로 벌어지는 것을 막음
    - 같은 두께로 볼 지점이 3/4 이상일 때만 채택하고, 모자라면 전체 바깥 좌표를 씀(구간별 두께 변동 보존)
    - 바깥으로 벌어지는 지점은 그 지점의 어두운 구간이 채택 경계까지 닿을 때만 무시함. 근거가 없거나
      모자라면 그 구간에 그림이 있을 수 있으므로 전체 바깥 좌표로 넓혀 자르지 않음(열린 매트 보호)
    - 반환하는 두 번째 값은 어두운 근거로 무시한 지점이 있었는지(안내용)
    """
    outer = _outmost_low if from_low else _outmost_high
    tolerance = max(EDGE_SNAP_MIN_PX, round(axis_length * EDGE_SNAP_RATIO))
    required = -(-len(values) * MARGIN_AGREE_NUMERATOR // MARGIN_AGREE_DENOMINATOR)
    best: list[int] = []
    for coordinate in values:
        cluster = [value for value in values if abs(value - coordinate) <= tolerance]
        if len(cluster) > len(best):
            best = cluster
    if len(best) < required:
        return (outer(values), False)
    edge = outer(best)
    depths: Sequence[int | None] = dark_depths if dark_depths is not None else (None,) * len(values)
    ignored = False
    for value, depth in zip(values, depths, strict=True):
        inside = value >= edge if from_low else value <= edge
        if inside:
            continue
        reaches_edge = depth is not None and depth >= (edge if from_low else axis_length - edge)
        if not reaches_edge:
            return (outer(values), False)
        ignored = True
    return (edge, ignored)


def _outmost_low(values: Sequence[int]) -> int:
    """가장 작은 좌표"""
    return min(values)


def _outmost_high(values: Sequence[int]) -> int:
    """가장 큰 좌표"""
    return max(values)


def merge_crop_union(
    boxes: Sequence[CropBox],
    frame_width: int,
    frame_height: int,
    *,
    is_vr: bool = False,
    thresholds: ActiveAreaThresholds | None = None,
    darkness: Sequence[EdgeDarkness | None] | None = None,
    flat_faces: Collection[str] = (),
    min_boxes: int = 1,
) -> ActiveRegion:
    """검출 사각형 전체를 포함하는 합집합 영역을 활성 화면으로 확정

    - VR 영상이거나 쓸 수 있는 사각형이 없으면 전체 프레임
    - 상, 하, 좌, 우 경계를 독립 계산해 비대칭, 편측, 4면 액자형 여백과 구간별 두께 변동을 모두 보존
    - 면별 여백이 노이즈 기준 미만이면 프레임 끝으로 스냅하고, 시작 좌표와 크기를 짝수로 정렬
    - 합집합 면적이 기준 면적 비율을 넘거나 원본 전체 크기와 같으면 검은 띠 없음 처리
    - 합집합으로 확정한 영역에는 구간별 여백 차이 여부를 함께 기록(판정은 바꾸지 않음)
    - `boxes`가 `min_boxes`보다 적으면 띠 판정 근거가 모자라므로 전체 프레임으로 둠. 로고나 인트로 상자
      하나로 자동 크롭을 확정하지 않기 위한 기준
    - `darkness`는 `boxes`와 같은 순서의 지점별 어두운 면 두께. 다수 두께와 어긋나는 지점을 무시하려면
      그 지점의 어두운 구간이 채택 경계까지 이어져야 함
    - `flat_faces`는 평탄 여백 규칙이 합의로 자른 면 이름. 그 면은 노이즈 스냅을 건너뛰어 4K에서 2% 미만의
      합의된 여백도 버리지 않음
    - `thresholds`는 검은 띠 없음으로 볼 면적 상한을 제공하며, 없으면 기본 상한을 씀
    - 어두운 근거로 지점을 무시한 사실은 채택한 영역의 `dark_outliers_ignored`에만 남기고 판정에는 쓰지 않음.
      전체 프레임으로 되돌리면 안쪽 경계를 채택하지 않았으므로 세우지 않음
    """
    if is_vr or not boxes or frame_width <= 0 or frame_height <= 0:
        return ActiveRegion(frame_width, frame_height, 0, 0, False)
    if len(boxes) < min_boxes:
        return ActiveRegion(frame_width, frame_height, 0, 0, False)
    vary = margins_vary(boxes, frame_width, frame_height)
    evidence: Sequence[EdgeDarkness | None] = (
        darkness if darkness is not None and len(darkness) == len(boxes) else (None,) * len(boxes)
    )
    left, left_ignored = _agreed_edge(
        [max(0, box.x) for box in boxes],
        frame_width,
        from_low=True,
        dark_depths=[None if edge is None else edge.left for edge in evidence],
    )
    top, top_ignored = _agreed_edge(
        [max(0, box.y) for box in boxes],
        frame_height,
        from_low=True,
        dark_depths=[None if edge is None else edge.top for edge in evidence],
    )
    right, right_ignored = _agreed_edge(
        [min(frame_width, box.x + box.width) for box in boxes],
        frame_width,
        from_low=False,
        dark_depths=[None if edge is None else edge.right for edge in evidence],
    )
    bottom, bottom_ignored = _agreed_edge(
        [min(frame_height, box.y + box.height) for box in boxes],
        frame_height,
        from_low=False,
        dark_depths=[None if edge is None else edge.bottom for edge in evidence],
    )
    ignored = left_ignored or top_ignored or right_ignored or bottom_ignored
    full_frame = ActiveRegion(
        frame_width,
        frame_height,
        0,
        0,
        False,
        margins_vary=vary,
    )
    if "left" not in flat_faces and _edge_is_noise(left, frame_width):
        left = 0
    if "right" not in flat_faces and _edge_is_noise(frame_width - right, frame_width):
        right = frame_width
    if "top" not in flat_faces and _edge_is_noise(top, frame_height):
        top = 0
    if "bottom" not in flat_faces and _edge_is_noise(frame_height - bottom, frame_height):
        bottom = frame_height
    left = align_even(left)
    top = align_even(top)
    width = align_even(max(0, right - left))
    height = align_even(max(0, bottom - top))
    if width <= 0 or height <= 0:
        return full_frame
    if width >= frame_width and height >= frame_height:
        return full_frame
    no_bars_ratio = (
        ACTIVE_AREA_NO_BARS_RATIO if thresholds is None else thresholds.active_area_no_bars_ratio
    )
    if is_area_above_no_bars_ratio(width, height, frame_width, frame_height, no_bars_ratio):
        return full_frame
    return ActiveRegion(
        width,
        height,
        left,
        top,
        True,
        margins_vary=vary,
        dark_outliers_ignored=ignored,
    )
