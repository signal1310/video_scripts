# 설정과 위젯 보완 조사

2026-12-15, `src/gui/settings/` 27개와 `src/gui/widgets/` 19개(총 46개)를 1행부터 끝 행까지 직접 열람해 정리했다. `docs/policy/*.md`는 수정하지 않고 반영할 정책과 경계, 닫힌 계획 흔적, 결함 후보, 미확인 수치를 기록했다.

## 1. 정책 문서별 반영 대상

### 1.1 `docs/policy/evaluation.md` 반영 대상

- **판별 기준 튜너와 기준점 입력, 작업 중 잠금**:
  - `CriteriaTunerPanel`은 6개 튜너 슬라이더 행의 드래그 중 변경을 120ms(`_TUNER_DEBOUNCE_MS`)로 묶어 `criteria_changed`를 발신하고, 슬라이더 릴리스, 스핀박스 직접 변경, 개별 복원, 선택 적용 체크박스 전환, 기준 초기화(`restore_defaults`)는 즉시 발신한다(`src/gui/settings/criteria_tuner_panel.py` 69, 189~192, 505~534, 551~565행, `src/gui/settings/tuner_slider_row.py` 289~361행).
  - `TunerSliderRow`의 선택 적용 체크박스(`exempt_saved_mb`, `optional_active_min=1.0`)는 체크 해제 시 `0.0`을 반환하고 직전 활성 값을 기억해 다시 켤 때 복원한다(`src/gui/settings/criteria_tuner_panel.py` 142~156행, `src/gui/settings/tuner_slider_row.py` 106~113, 254~258, 306~326행).
  - 백그라운드 작업 중(`set_busy(True)`)에는 판별 기준 페이지의 모든 튜너 행, 표준 기준점 행, 기준 초기화 버튼을 잠근다(`src/gui/settings/criteria_tuner_panel.py` 536~549행, `src/gui/settings/settings_dialog.py` 364~366행).
- **화질 기준값과 예상 출력 비트레이트 양방향 연동**:
  - 저장 값은 `analysis.encode.baseline_cq` 하나이며 `ui.expected_output_kbps`는 표시 전용 행이다. 화살표, 휠, 방향키 증감은 kbps가 아니라 `QUALITY_STEP`(0.25) 단위로 화질 기준값을 움직이며(고화질 방향 부호 반전), 직접 입력은 확정(`editingFinished`) 시점에 `snap_quality`로 0.25 눈금에 맞춰 저장하고 범위 밖이거나 눈금에 맞춰 조정되면 인라인 보정 안내를 표시한다(`src/gui/settings/baseline_bitrate_link.py` 25~33, 64~80, 99~102, 270~360행).
  - 목표 인코딩 방식이 바뀌면 `bitrate_range_for_encoder`로 허용 범위를 재계산해 안내하며, 입력 시작 뒤 화질 기준값이 바뀌었거나 새 범위를 벗어난 미확정 입력은 버린다(`src/gui/settings/baseline_bitrate_link.py` 83~96, 184~248행).
- **기준 영상 목표 비트레이트 코덱 단위 환산과 해상도 쌍 입력**:
  - `BaseTargetKbpsRow`와 `BaseBitrateCodecLink`는 코덱 중립 저장 스핀(`stored_spin`)과 기준 코덱 단위 표시 스핀(`display_spin`, 50kbps 단계)을 분리한다. 코덱이나 가중치가 바뀌면 저장 값은 유지하고 표시와 기본값 툴팁만 재환산하며, 직접 입력 시 위쪽 반올림(`nearest_kbps`)으로 저장한 뒤 왕복 표시 값이 다르면 인라인 보정 안내를 표시한다(`src/gui/settings/base_bitrate_unit.py` 43~45, 56~91, 120~170, 221~370행).
  - `ResolutionSettingRow`와 `ResolutionCarrierRow`는 `base_width`와 `base_height`를 화면에서 한 줄로 묶되 두 키로 분리 저장하며, `RESOLUTION_CARRIER_KEYS`로 높이 캐리어 행을 검색 목록에서 제외한다(`src/gui/settings/resolution_pair_editor.py` 28, 86~191행, `src/gui/settings/criteria_tuner_panel.py` 209~219행).
- **해설 상자와 화질 분석 대상 규격 선택**:
  - `BitrateExplainer`는 `explain_content`로 품질 척도, 기준 영상 코덱 환산 최적 비트레이트, 인코더 예상 출력 3체계와 인코더별 예상 출력 목록을 표시하며, `IntentGuide`는 목적 버튼으로 예상 출력 또는 목표 비트레이트 입력칸(기준 영상 구역 펼침 포함)으로 포커스와 스크롤을 옮긴다. 두 위젯은 쉬운 설명 표시 설정을 따른다(`src/gui/settings/bitrate_explainer.py` 102~150, 269~300, 368~433행, `src/gui/settings/criteria_tuner_panel.py` 396~414행).
  - `AnalyzeModePopup`의 `FrameMinTierControls`는 `FRAME_MIN_TIER_STEPS`(전체, 480p~4K 이상 8단계, 360p 제외, 알 수 없는 값 기본 1080p) 슬라이더를 제공하며, 화질 분석을 처음 고르면 팝업을 닫지 않고 슬라이더를 펼쳐 바로 조절하게 한다(`src/gui/widgets/analyze_mode_popup.py` 31~36, 229~241, 244~309행).

### 1.2 `docs/policy/encoding.md` 반영 대상

- **FFmpeg 실시간 배경 점검과 인코더 사용 가능 필터링**:
  - `FfmpegProbeLoader`는 배경 `QThread`에서 FFmpeg 능력을 확인하고 `(probe, path)` 키의 공유 캐시(`SHARED_FFMPEG_PROBE_CACHE`)에 저장한다. 세대 번호(`_generation`)로 최신 결과만 반영하고, 예외 발생 시 사용 불가 `FfmpegCapability`로 변환하며, `_LIVE_THREADS`로 실행 중 스레드 수거를 막는다(`src/gui/settings/execution_ffmpeg_probe.py` 23~49, 63~131행).
  - `ExecutionTabPanel`은 페이지 최초 가시화(`showEvent`), FFmpeg 경로 `editingFinished`, 상태 배지 클릭(`force=True`) 시에만 확인을 실행한다. 사용할 수 없으면 고급 설정을 자동으로 펼친다(`src/gui/settings/execution_sections.py` 627~687, 728~738행).
  - `codec_choices`는 능력 시험에 실패한 인코더를 콤보박스에서 제외하되 현재 저장된 선택 값은 항상 유지해 저장 값을 임의로 바꾸지 않는다. 시험 진행 중이면 200ms(`_TRIAL_POLL_INTERVAL_MS`) 간격으로 다시 확인한다(`src/gui/settings/execution_status.py` 87~133행, `src/gui/settings/execution_sections.py` 146, 710~727행).
- **인코딩 설정 연동, 덮어쓰기 경고, 태그 이름 검증**:
  - 목표 인코딩 방식을 바꾸면 현재 PC 기준 추천 배속(`detect_recommended_encode_speed`)과 출력 형식 설명(`build_container_desc`)을 먼저 갱신하고 변경 신호를 한 번만 보낸다(`src/gui/settings/execution_sections.py` 742~773행, `src/gui/settings/execution_texts.py` 200~226행).
  - 결과 파일 처리 방식에 따라 관련 행만 표시한다(`archive`는 `archive_dirname`, `separate`는 `output_dirname`과 `batch_subdir`, `replace`는 셋 다 숨김). 숨긴 행 키(`hidden_row_keys`)는 설정 검색 결과와 배지에서도 제외한다(`src/gui/settings/execution_sections.py` 225~228, 780~800행, `src/gui/settings/settings_dialog.py` 748~752행).
  - 같은 이름 처리에서 덮어쓰기 경고 상자(`warning_name_conflict`)는 별도 폴더 저장 + 덮어쓰기 선택 + 해당 행 표시 상태일 때만 아이콘과 문구로 보인다(`src/gui/settings/execution_sections.py` 419~465행).
  - `execution.encode_tag_name`은 `normalize_tag_name` 검증을 통과한 값만 `_tag_name`에 반영하고, 실패하면 오류 라벨을 표시하며 마지막 정상 값을 유지한다. 동시 인코딩 수 `0`은 `(자동)` 접미사를 표시한다(`src/gui/settings/execution_sections.py` 585~612, 739~740, 805~817행).
- **헤더 인코딩 버튼과 하단 인코딩 칩**:
  - `HeaderBar`는 메뉴와 같은 `StartState`를 받아 인코딩 버튼 활성 여부와 비활성 사유 툴팁을 맞추며, 작업 중(`set_busy(True)`)에는 비활성화한다. `HeaderEncodeButton`은 유휴+대상 존재 시 준비 완료 강조 배색과 대상 수 배지를, 진행/일시중지 시 진행률 채움 막대를 표시한다(`src/gui/widgets/header_bar.py` 755~782, 806~810행, `src/gui/widgets/header_encode_button.py` 97~125, 190~270행).
  - `EncodeFooterChip`은 유휴(`idle`) 외 배치 상태일 때 하단에 표시되며 좌클릭, `Space`, `Enter`로 인코딩 창 열기를 요청한다(`src/gui/widgets/footer_bar.py` 67~161행).

### 1.3 `docs/policy/app-data-and-ux.md` 반영 대상

- **설정 자동 저장, 검증, 초기화, 되돌리기, 진단 모드 격리**:
  - `SettingsDialog`는 5범주(일반, 해상도 및 분석, 판별 기준, 인코딩, 단축키) + 검색 전체 결과 페이지로 구성된다. 입력 변경 시 `_auto_save`가 `apply_setting_values`(실수 4자리 반올림, `settingScale` 퍼센트 역변환, 빈 문자열은 필드 기본값 복원)와 `execution_panel`/`criteria_panel` 값을 병합해 `save_app_state`로 즉시 저장한다(`src/gui/settings/settings_dialog.py` 90~97, 635~681행, `src/gui/settings/settings_field_bindings.py` 30~116행).
  - 작업 폴더 직접 입력은 비어 있거나 모든 경로가 실존 폴더(`are_all_valid_dirs`)이고 직전 저장값과 다를 때만 자동 저장하며 최근 폴더 목록(`record_recent_roots`)을 갱신한다(`src/gui/settings/settings_dialog.py` 458~479, 652~658행).
  - 전체 초기화는 기본 선택이 `No`인 확인 창을 거친 뒤 `settings_reset_confirmed`를 먼저 발신(초기화 전 상태 캡처용)하고 `reset_app_state(preserve_root_dir=True, preserve_recent_dirs=True)`로 작업 폴더와 최근 목록만 유지한 채 복원한다(`src/gui/settings/settings_dialog.py` 603~633행).
  - 개발자 모드와 인코딩 진행 기록 보존 토글은 다음 실행부터 적용되며, 실행 중 설정 변경 로그(`log_setting_changes`)는 방금 바꾼 값이 아니라 `running_developer_mode()` 기준으로 판단한다. 진단 보고서 생성 성공 시 파일명을 알리고 진단 폴더를 연다(`src/gui/settings/diagnostics_card.py` 17~38, 76~117행, `src/gui/settings/settings_dialog.py` 388~398, 666~672행).
  - 설정 창은 되돌리기, 다시 실행, `F1` 창 소유 액션을 등록하고, 앱 범위 항상 위(`_on_pin_toggled`)를 소유자 전환(`setParent`)으로 적용한다. 숨겨 둔 대화상자 재표시(`reload_state`)와 미리 보기 설정 동기화(`sync_preview_settings`)는 내부 `AppState` 사본을 최신 값으로 맞춰 옛 값 덮어쓰기를 막는다(`src/gui/settings/settings_dialog.py` 296~308, 368~386, 504~524, 577~601행).
- **통합 설정 검색, 사이드바 자동 레일, 스크롤 기억**:
  - `SettingsSearchController`는 앞뒤 공백 제거/소문자 부분 일치로 설정(제목, 설명, 카드명, 범주명)과 단축키를 함께 검색하고, 정책 숨김 행(`forced_hidden`)은 제외한다. 검색 중 일치 없는 행/카드/범주를 숨기고 일치 항목이 든 접힌 고급 구역을 자동 펼치며, 현재 범주가 0건이면 첫 일치 범주 또는 전체 결과 페이지로 이동한다. 검색 해제 시 원래 범주와 고급 구역 접힘 상태로 복원한다(`src/gui/settings/settings_search.py` 19~42행, `src/gui/settings/settings_search_controller.py` 62~168행, `src/gui/settings/settings_pages.py` 285~317행).
  - `SettingsSidebar`는 대화상자 폭 620px(`AUTO_RAIL_WIDTH`) 미만에서 52px 아이콘 레일로 자동 축소한다(`src/gui/settings/settings_nav.py` 28~30, 321~363행, `src/gui/settings/settings_dialog.py` 683~686행).
  - `SettingsScrollMemory`는 실행 중 범주별 세로 스크롤 값을 기억해 탭 전환/재열기 시 현재 범위로 보정 복원하며, 배치 전(최대 범위 0)에는 기억 값을 0으로 덮지 않는다(`src/gui/settings/settings_scroll_memory.py` 24~83행).
- **단축키 캡처와 중복 확인**:
  - `ShortcutCaptureButton`은 대기 중 `ShortcutOverride`를 수락해 창 단축키 가로채기를 막고, 수식키 단독 입력은 무시하며, `Enter`를 `Return`으로 정규화한다. 포커스 이탈이나 외부 클릭 시 캡처를 취소한다(`src/gui/settings/shortcut_row.py` 44~55, 96~159행).
  - `ShortcutsPanel`은 단축키 지정 및 개별 기본값 복원 시 `find_conflict_action`으로 중복을 검사해 확인 창(기본 `No`) 승인 후 기존 명령을 해제하고 최소 오버라이드(`diff_shortcut_overrides`)를 발신한다. 전체 초기화도 확인 창(기본 `No`)을 거친다(`src/gui/settings/shortcuts_panel.py` 150~184, 281~305행).
- **상단 헤더, 경로 자동완성, 대시보드, 접이식 상단 영역**:
  - `HeaderBar`는 경로 버튼 클릭 시 입력창으로 전환하며 `Enter` 확정 시 비어 있거나 동일하면 원복, 존재하지 않는 폴더가 있으면 입력 내용을 보존한 채 오류 상태/툴팁/`path_rejected`를 알린다. 포커스 이탈 시 미변경이면 복귀하고 변경된 입력은 유지한다. 일반 분석 중에는 경로/분석/인코딩 버튼을 잠그고 분석 버튼을 중단 버튼으로 전환하며, 화질 분석/여백 감지 중에는 분석 버튼만 해당 중단 이름으로 바꾼다(`src/gui/widgets/header_bar.py` 628~662, 724~745, 793~838행).
  - `PathAutocomplete`는 `FILTER_DEBOUNCE_MS`(250ms, 입력 시작 시 즉시) 뒤 데몬 스레드에서 하위 폴더를 자연 정렬로 최대 200개(`PATH_AC_MAX_FOLDERS`)까지 읽는다. 세미콜론 다중 경로는 마지막 항목만 대상으로 하고, 드라이브 문자만 입력(`F:`)하면 루트로 올리며, 드라이브/UNC 공유 루트 위에는 `..`를 두지 않는다. IME 조합 중 키 가로채기를 멈추고 조합 문자열로 목록을 읽으며, `Tab`/`Enter`는 선택 폴더를 채워 하위 탐색을 이어 가고 선택 없는 `Enter`는 경로를 확정한다(`src/gui/widgets/path_autocomplete.py` 35, 80~197, 200~235, 440~628행).
  - `BentoDashboard`는 4개 핵심 지표 카드를 표시하며 재계산 중 `계산 중` 배지와 불투명도 0.55로 이전 수치를 유지하고, 순 절약이 음수면 `증가`로, 제외 단축 시간이 1초 미만이면 `단축 없음`으로 표기한다(`src/gui/widgets/bento_dashboard.py` 32~37, 117~127, 286~445행).
  - `CollapsibleTopArea`는 상단 영역을 접힌 탭 줄로 전환하고, 접힌 상태에서 탭 클릭 시 해당 위젯을 `TopAreaPopup`으로 옮겨 테이블 위에 띄우며 닫힐 때 원래 위치로 복원한다(`src/gui/widgets/collapsible_top_area.py` 76~111, 274~329행).
- **필터 바, 행 묶기 메뉴, 하단 진행 중재, 공용 플로팅 팝업**:
  - `FilterTuningBar`는 검색 입력을 150ms(`SEARCH_DEBOUNCE_MS`) 디바운스하고 비우면 즉시 반영한다. 폭이 좁아지면 1단계(여백 칩 접기 + 개수 배지) -> 2단계(열 프리셋/행 묶기 접기 + 검색창 최소 폭 220px -> 140px)로 단계별 축소하며, 여백 칩 대상 수가 0이 되면 체크를 자동 해제하고 숨긴다(`src/gui/widgets/filter_bar.py` 68, 77~84, 499~690, 802~819행).
  - `RowGroupButton`은 메뉴 열기 직전 `menu_opening`을 발신하고, 선택 처리 중이나 메뉴 표시 중에는 메뉴 재구성을 지연해 실행 중인 액션 소멸을 막으며, 묶기 없음 상태에서는 모두 펼치기/접기를 비활성화한다(`src/gui/widgets/row_group_menu.py` 348~362, 514~566행).
  - `FooterBar`는 표시/선택 합계 2그룹이 모두 있을 때 클릭/`Space`/`Enter`로 상세 범위를 전환한다. 일반 작업(`_busy`)이나 화질 분석(`_frame_progress_text`)이 진행 막대를 쓰는 동안 재계산 진행 표시는 미루었다가 종료 후 이어 그리며, 재계산이 덮어쓴 이전 상태 문구는 다른 새 안내가 덮지 않았을 때만 복원한다(`src/gui/widgets/footer_bar.py` 163~206, 317~368, 388~461, 536~579행).
  - `FloatingPopupFrame`은 마우스 그랩 없는 `Tool` 팝업으로 외부 클릭, `Esc`(자식 팝업 없을 때), 앱 비활성화 시 닫히며, 토글 영역 클릭을 소비하고, 앵커 호스트 창의 이동/크기 변경을 추적해 화면 가용 영역과 창 영역의 교차 범위 안으로 보정한다(`src/gui/widgets/floating_popup.py` 50~54, 100~223, 273~302행).

## 2. 닫힌 계획 흔적

46개 파일 전체에서 `결정 N`, `12.N절`, `done/`, `6a`, `5b`, 프로토타입 참조 등 닫힌 계획 흔적은 확인되지 않았다.

## 3. 후속 결함 후보 (`TODO.md`용)

| 파일 | 줄 | 현상과 확인 근거 |
|---|---|---|
| `src/gui/settings/criteria_tuner_panel.py` | 506 | `restore_defaults` 독스트링이 `"23개 판별 기준"`으로 적혀 있으나 실제 등록된 저장 설정 행은 튜너 6개와 기준점/고급 표준 행 18개(`ui.expected_output_kbps` 제외)로 총 24개임 |
| `src/gui/settings/settings_sections.py` | 221 | `build_resolution_page` 독스트링에 `"판별 여유"`가 포함되어 있으나 판별 여유 카드는 판별 기준 페이지에 있고 이 페이지에는 화질 분석 및 여백 기준, 해상도 상한, 해상도 축소 보간 카드가 배치됨 |
| `src/gui/settings/execution_texts.py` | 47 | `TOOLTIP_FFMPEG`가 `"아래 FFmpeg 상태에 사유가 나오고"`라고 안내하나 실제 FFmpeg 상태 배지(`btn_ffmpeg_status`)는 인코딩 페이지 상단 헤더 줄에 배치되어 있고 `ffmpeg_path` 입력칸은 하단 고급 설정 안에 있음(`execution_sections.py` 235~246, 345~359행) |
| `src/gui/settings/settings_dialog.py` | 84 | 모듈 상수 `_NO_RESULT_TEXT`가 정의되어 있으나 파일 내에서 참조되지 않음(검색 결과 문구는 `settings_search_view.py`의 `NO_RESULT_TEXT`를 사용) |

## 4. 선정 이유 미확인 수치와 정책 후보 (`reason-review.md`용)

| 영역 | 현행 값과 정책 | 근거 |
|---|---|---|
| 판별 기준 튜너 디바운스 | 슬라이더 드래그 변경 묶음 지연 120ms(`_TUNER_DEBOUNCE_MS`) | `src/gui/settings/criteria_tuner_panel.py` 69행 |
| 목표 비트레이트 스핀 단계 | 기준 영상 목표 비트레이트 표시/저장 스핀 증감 단위 50kbps(`TARGET_KBPS_STEP`) | `src/gui/settings/base_bitrate_unit.py` 43행 |
| 인코더 시험 폴링 간격 | 인코딩 탭 목표 인코더 능력 시험 대기 재확인 주기 200ms(`_TRIAL_POLL_INTERVAL_MS`) | `src/gui/settings/execution_sections.py` 146행 |
| 설정 사이드바 자동 레일 경계 | 창 폭 620px(`AUTO_RAIL_WIDTH`) 미만에서 52px(`WIDTH_RAIL`) 아이콘 레일로 축소 | `src/gui/settings/settings_nav.py` 28~30행 |
| 필터 바 검색 디바운스와 접힘 폭 | 검색 입력 디바운스 150ms(`SEARCH_DEBOUNCE_MS`), 검색창 최소 폭 220px -> 140px, 안전 여유 6px | `src/gui/widgets/filter_bar.py` 68, 81~84행 |
| 경로 자동완성 상한 | 하위 폴더 표시 상한 200개(`PATH_AC_MAX_FOLDERS`) | `src/gui/widgets/path_autocomplete.py` 35행 |
| 대시보드 재계산 흐림과 단축 하한 | 재계산 중 불투명도 0.55(`_REEVALUATING_OPACITY`), 제외 단축 없음 경계 1.0초(`_MIN_EXCLUDED_SAVED_SEC`) | `src/gui/widgets/bento_dashboard.py` 32~34행 |
| 스핀박스 연속 증감과 배수 | `PageUp`/`PageDown` 10배(`PAGE_STEP_MULTIPLIER`), 버튼 자동 반복 시작 350ms/간격 60ms | `src/gui/widgets/custom_spinbox.py` 21~23행 |
| 화질 분석 측정 대상 단계 제외 | `FRAME_MIN_TIER_STEPS`에서 `360p`를 제외하고 `480p`부터 8단계(기본 `1080p`)를 두는 기준 | `src/gui/widgets/analyze_mode_popup.py` 31~36행 |
