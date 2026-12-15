# 전후 비교와 미리 보기 보완 조사

2026-12-15, `src/gui/compare` 13개와 `src/gui/preview` 22개(총 35개)를 1행부터 끝 행까지 직접 열람해 정리했다. `docs/policy/analysis.md`는 수정하지 않고 반영할 항목과 차이를 기록했다.

## 1. `docs/policy/analysis.md` 전후 비교와 미리 보기 절 반영/수정 대상

### 기존 `analysis.md`와 다른 점

| 항목 | 기존 `analysis.md` | 코드 확인 결과 | 근거 |
|---|---|---|---|
| 색공간 미기재 HD 추론 기준 | 폭 1280px 기준 BT.709/BT.601 | `max(frame.width(), frame.height()) >= 1280`으로 긴 변 기준(세로 영상 포함) | `src/gui/compare/frame_compare_gl.py` 51, 434행 |
| 배율 입력 하한 | 배율 범위 0.05~8.0(5~800%)만 기재 | 상단 바 직접 입력 칸은 10~800%(캔버스 최소 배율은 5%, 여백 표시 모드는 원본 맞춤 배율까지 확장) | `src/gui/compare/frame_compare_layout.py` 59~60행, `src/gui/compare/frame_compare_viewport.py` 291~297행 |

### 추가 반영할 정책과 경계

- **GPU 셰이더 지원과 확대 필터 적용 조건**:
  - 8비트 `Format_YUV420P`/`Format_NV12`이면서 짝수 폭과 짝수 높이일 때만 OpenGL 2.0 셰이더를 사용하며, 미지원 포맷과 정지 이미지는 `QPainter`로 폴백한다(`src/gui/compare/frame_compare_gl.py` 54~59, 395~402행, `src/gui/compare/frame_compare_canvas.py` 662~706행).
  - 확대 필터 4종(`nearest`, `bilinear`, `bicubic` Catmull-Rom 4x4, `lanczos` 3엽 6x6)은 표시 배율 `>= 1.0`(100% 이상)에서만 적용된다. 100% 미만 축소는 선택과 무관하게 선형 보간 1점 샘플을 쓰며, `QPainter` 폴백은 `bicubic`/`lanczos`를 선형(`SmoothPixmapTransform`)으로 대체한다(`src/gui/compare/frame_compare_gl.py` 152~198, 543~582, 806~810행, `src/gui/compare/frame_compare_canvas.py` 692~696행).
  - 색공간은 BT.601/BT.709/BT.2020과 Full/Limited 레인지(`YCbCr_JPEG`는 BT.601+Full)를 지원하고, 2슬롯 x 3평면 텍스처는 세대 번호로 캐시해 정적 재그리기 업로드를 생략한다(`src/gui/compare/frame_compare_gl.py` 38~48, 411~436, 707~713행).
  - 소수 화면 배율에서 프레임버퍼 크기와 배경 채우기는 `ceil(w * dpr)` 올림 기준을 써 마지막 장치 화소 잔상을 막는다(`src/gui/compare/frame_compare_gl.py` 492~510행, `src/gui/compare/frame_compare_canvas.py` 285~295행).
- **비교 캔버스, 여백 표시 모드와 출력 지정**:
  - 미리 보기 설정의 영상 테두리가 켜져 있고 인코딩 결과 비교 계획에 `crop`이 있으면 원본 전체를 읽어 잘릴 여백과 원본 전체 점선을 함께 표시하며, 이동 제한과 최소 배율도 원본 전체 크기로 확장한다(축소 비교 제외, `src/gui/compare/frame_compare_view.py` 663~684행, `src/gui/compare/frame_compare_viewport.py` 285~297행).
  - 비교 창에서 축소 비교 중일 때 해당 규격을 표와 같은 직접 지정/되돌리기 경로로 1클릭 지정할 수 있으며, 결과 파일 비교/예외 규칙/HDR/동일 유효 규격 적용 중에는 비활성이다(`src/gui/compare/frame_compare_view.py` 365~457행).
  - 상단 조작 바는 접힘 시 캔버스 상단 44px 핫존에서 반투명 오버레이로 열리고 600ms 뒤 자동 숨김된다(메뉴/배율 입력 포커스/단축키 안내 열림 시 보류, `src/gui/compare/frame_compare_top_bar.py` 47~48, 224~265행, `src/gui/compare/frame_compare_view.py` 840~848행).
  - 프레임이 이미 있으면 추출 지연 250ms 뒤 상단 로딩 알약만 띄우고, 프레임이 없거나 오류/계획 불가일 때만 전체 오버레이를 표시한다(`src/gui/compare/frame_compare_status.py` 19, 35~66행).
- **실시간 비교 재생과 동기화 세부 경계**:
  - 두 파일 비교 재생은 `QVideoFrame`을 `toImage()` 변환 없이 캔버스로 직접 넘기며, 캔버스가 새 프레임 그리기 시간(`frame_painted`)을 엔진에 돌려줘 벽시계 갱신 간격을 조정한다(`src/gui/compare/frame_compare_player.py` 373~381, 655~665행, `src/gui/compare/frame_compare_canvas.py` 82~84, 457~489행).
  - 짝 선택은 되감기(`newest_primary_us < last_primary_us`) 시 종 통과 대기 없이 최신 주 프레임으로 즉시 고른다(`src/gui/compare/frame_compare_playback_rules.py` 118~120행).
  - 고배속(`> 1.0`)에서 이미 감속해 수렴한 상태면 오차가 2프레임 안으로 들어와도 감속 배속을 유지하고, 직전 틱보다 시각 차가 1프레임 이상 줄고 있으면 추가 감속을 보류한다(`src/gui/compare/frame_compare_playback_rules.py` 208~230행). 고배속 강제 시크는 주/종을 함께 이동하고 양쪽 버퍼를 비운다(`src/gui/compare/frame_compare_player.py` 490~503행).
  - 일시중지 안착 시점은 두 파일 비교에서 마지막 화면 출력 원본 프레임의 실제 PTS(`last_pair_position_sec`)를 우선 사용한다(`src/gui/compare/frame_compare_player.py` 351~355행, `src/gui/compare/frame_compare_view.py` 503~511행).
  - 공유 파일 핸들 열기 실패 시 로컬 파일 URL로 폴백한다(`src/gui/compare/frame_compare_player.py` 391~402행).
- **미리 보기 창 수명, 위치 기억, 소유자와 여백 편집**:
  - 인메모리 위치 기억은 LRU 상한 500건, OS 정규화 경로 기준이다(`src/gui/preview/preview_controller.py` 36~71행). 일반 모드 미로드/대기 시점 상태에서는 저장을 건너뛴다(`src/gui/preview/video_preview_window.py` 694~699행).
  - 항상 위(`preview_always_on_top`)가 켜지면 요청 창(없으면 메인 창)을 소유자로 두어 앱 범위 고정을 유지하고, 소유 창 숨김 시 연결 해제 및 소유 창 소멸 직전 `setParent(None)`으로 미리 보기 창을 보호한다. 꺼지면 소유자 없이 메인 창 최소화/복원에 연동한다(`src/gui/preview/preview_controller.py` 265~318, 544~604행, `src/gui/preview/preview_window_owner.py` 39~123행).
  - 최소화나 자발적 숨김(`spontaneous()`)은 재생만 일시중지하고 세션을 유지하며, 명시적 숨김은 위치 저장 후 재생/추출 중지, 경로 비움, 여백 편집 초기화, 전체화면 상태 저장을 수행한다(`src/gui/preview/video_preview_window.py` 625~661행). 비교 뷰 최초 생성 시 `QOpenGLWidget` 부착으로 발생하는 합성 `hideEvent`는 전환 플래그로 보호한다(`src/gui/preview/preview_modes.py` 378~406행).
  - 수동 여백 편집은 화질 분석 결과가 없어도 영상 크기를 알면 전체 프레임 기준으로 열 수 있다(`src/gui/preview/preview_crop_editor.py` 207~217행). 확인 보류 영역(`review_candidate`)은 전역 자동 잘라내기가 켜진 동안 표시용 후보로 분리한다(`src/gui/preview/crop_edit_session.py` 106~133행). `Esc`는 끌기 중일 때만 끌기 취소, `Ctrl+Z`는 창 세션 내 되돌리기(영상 변경 시 초기화)로 먼저 가로챈다(`src/gui/preview/video_preview_window.py` 727~733행, `src/gui/preview/preview_crop_editor.py` 193~205행, `src/gui/preview/crop_edit_session.py` 118~120행).
  - `WM_NCHITTEST` `HTCLIENT` 보호는 편집 중 영상 영역 전체 또는 유지 영역 손잡이 띠(8px)에 적용한다(`src/gui/preview/crop_resize_guard.py` 68~89행, `src/gui/preview/video_preview_window.py` 594~612행).
  - 정보 표시 오버레이는 비교 모드에서 숨기며 250ms 주기로 갱신하고 최근 1.0초 창으로 재생 FPS를 실측한다(`src/gui/preview/preview_info_presenter.py` 36~37, 80~86, 155~206행).
  - 키 입력은 팝업/모달/`FloatingPopupFrame`/텍스트 입력 포커스 시 가로채지 않으며, 비교 모드에서는 `compare.*`가 `preview.*`보다 우선하고 `Space`/`Esc`(Shift 제외)는 메뉴 -> 단축키 안내 -> 전체화면 -> 창 순으로 닫는다(`src/gui/preview/preview_keys.py` 102~116, 336~367행, `src/gui/compare/frame_compare_shortcuts.py` 233~307행).

## 2. 닫힌 계획 흔적

`결정 N`, `12.N절` 형태의 번호 참조는 이번 35개 파일에서 확인되지 않았다. 프로토타입 표기와 완료된 단계 문구는 아래 4곳에 남아 있다.

| 파일 | 줄 | 남아 있는 흔적 |
|---|---|---|
| `src/gui/compare/frame_compare_layout.py` | 4 | `승인된 프로토타입과 docs/terminology/frame_analysis.md 5절을 따름` |
| `src/gui/compare/frame_compare_top_bar.py` | 410 | `(프로토타입 L3 표기)` |
| `src/gui/compare/frame_compare_top_bar.py` | 496 | `(프로토타입 P2 배치)` |
| `src/gui/preview/video_preview_controls.py` | 333 | `set_guide_mode` 독스트링의 `다음 단계의 단일 창 전환에 대비` |

## 3. 후속 결함 후보 (`TODO.md`용)

| 파일 | 줄 | 현상과 확인 근거 |
|---|---|---|
| `src/gui/compare/frame_compare_player.py` | 314~317 | `_frame_rate`가 `isinstance(metadata_rate, float)`만 허용해 `int` 메타데이터 FPS를 `0.0`으로 버림(독스트링도 "없으면 30fps"로 실제 반환 `0.0`과 불일치) |
| `src/gui/preview/crop_edit_session.py`, `src/gui/preview/preview_crop_editor.py` | `crop_edit_session.py` 148~159, 249, 276, 282 / `preview_crop_editor.py` 272~278, 294~302 | `request_keep_full` 뒤 `Ctrl+Z` 되돌리기가 `_apply_manual_active_frame`만 호출하고 `_apply_crop_exclusion(..., False)`를 복원하지 않으며, 되돌리기 스택에 `None` 대신 `ActiveFrame`을 쌓아 자동 감지 상태 복귀 대신 수동 지정으로 저장됨 |

## 4. 선정 이유 미확인 수치와 정책 후보 (`reason-review.md`용)

기존 `analysis.md` 175행에 이미 등재된 항목(짝 버퍼 24장, 강제 시크 0.5~2초/쿨다운 1초, 미세 보정 +-4%, 고배속 하한 35%, 비용 평활 0.3, 시크 지연 120ms, 휠 0.0015, 배율 1.25배, 최소 크롭 32px, 되돌리기 20단계, 위치 기억 제외 0.5초/1초, 최종 대체 30fps) 외에 이번 35개에서 추가 확인한 수치와 정책 후보는 아래와 같다.

| 영역 | 현행 값과 정책 | 근거 |
|---|---|---|
| 비교 동기화/갱신 | 점검 주기 200ms, 미세 보정 오차 2프레임, 고배속 감속 조건 2틱/0.5초/재감속 0.25초와 폭 0.25/0.5배, 갱신 상한 60fps | `src/gui/compare/frame_compare_player.py` 41행, `src/gui/compare/frame_compare_playback_rules.py` 28, 42~53행 |
| 비교 추출/렌더/UI | 동일 요청 시점 오차 0.001초, 색공간 미기재 긴 변 기준 1280px, 배율 입력 하한 10%, 로딩 알약 지연 250ms, 상단 바 핫존 44px/자동 숨김 600ms | `src/gui/compare/frame_compare_worker.py` 22행, `src/gui/compare/frame_compare_gl.py` 51행, `src/gui/compare/frame_compare_layout.py` 59행, `src/gui/compare/frame_compare_status.py` 19행, `src/gui/compare/frame_compare_top_bar.py` 47~48행 |
| 미리 보기 수명/편집/표시 | 인메모리 위치 기억 LRU 상한 500건, 손잡이 판정 8px/창 테두리 폭 8px/편집 여백 20px, 정보 표시 갱신 250ms/FPS 창 1.0초, 토스트 2500ms/단축키 피드백 1200ms, 단축키 안내 호버 열림 120ms/닫힘 260ms | `src/gui/preview/preview_controller.py` 36행, `src/gui/preview/crop_edit.py` 18, 22, 25행, `src/gui/preview/preview_info_presenter.py` 36~37행, `src/gui/preview/video_preview_overlay.py` 31행, `src/gui/preview/preview_keys.py` 85행, `src/gui/preview/shortcut_guide_popover.py` 25~26행 |
