# TODO: 남은 과제 로드맵

> 완료한 항목은 삭제하고 남은 과제만 기록합니다. 상태 표기는 다음과 같습니다.
> * **(예정)**: 착수 대상으로 방향이 정해진 과제
> * **(선택)**: 필요성을 보고 도입 여부를 결정할 과제
> * **(보류)**: 선행 조건이나 우선순위 때문에 대기 중인 과제
> * **(추후)**: 별도 범위로 나중에 진행할 과제

## 1. GUI 2단계 과제 (`src/gui/`)

* **(추후) 정책 조사에서 발견한 결함 처리**: 현재 실사용이 없어 `policy-and-lifecycle` 이후 처리(사용자 결정).
  * **저장소/이력**: 분석 중 전체 초기화 상태 불일치/안내 누락, 이력 기록 실패 뒤 결과와 작업 상태 불일치, 기록 밖 `.part` 정리 범위, 완료 후 카운트다운 겹침 도달성 검토.
  * **판정/예외**: 쉼표 조건식 실제 처리와 도움말 불일치, 예외식 `OverflowError` 전파와 서식 폭 제한 부재, 판정과 실행의 품질값 자동 조절 한도 불일치, 예상 절약 경계와 코덱 전환 빈도 재확인.
  * **비교/미리 보기**: `frame_compare_player.py` `_frame_rate`의 `int` 메타데이터 FPS 누락 및 독스트링 불일치, `crop_edit_session.py`/`preview_crop_editor.py` `request_keep_full` 뒤 `Ctrl+Z` 시 `crop_exclusion` 미해제 및 수동 지정 저장.
  * **컨트롤러/대화상자**: 교체 실패 시 오안내([`ux-audit-fixes`](plans/ux-audit-fixes/plan.md) 1-1에서 현재 코드와 대조), `frame_analysis_controller.py`/`frame_compare_controller.py` `window.classifier is None` 기본 설정 폴백, `exception_rules_dialog.py` `set_busy(True)` 중 기존 `RuleRow` 조작 미차단.
  * **표/설정/도움말**: `column_filter_values.py` `_ACTIVE_FRAME_VALUE_SET` `"HDR"` 누락으로 필터 복원 시 제거, `video_table_view.py` 초기 행 높이 34px vs `column_sizing.py` 32px 불일치, `column_sizing.py` `DONE_SURGE_BADGE` 폭/아이콘 불일치, `glossary_data.py` 키프레임 간격 최장 시간 오설명, `help_concepts_cost.py` 예시 판정식 대용량 예외 누락, 독스트링/미사용 상수 불일치 6건(`data_cleanup_dialog.py`, `criteria_tuner_panel.py`, `settings_sections.py`, `execution_texts.py`, `settings_dialog.py`, `frame_analysis_columns.py`/`planned_commands.py`).
* **(추후) 전후 비교 GPU 렌더러 정기 리뷰 후보**: [`frame_compare_gl.py`](../src/gui/compare/frame_compare_gl.py) `draw_frame`이 바꾼 OpenGL 상태가 같은 컨텍스트의 `QPainter`에 새는지 확인(언팩 정렬 누수는 수정함, 같은 종류의 누수 점검).
  * **상태 복원**: 뷰포트, 블렌드, 깊이 테스트 변경이 `endNativePainting` 뒤에 복원되는지 확인. 가위 테스트만 되돌리고 있음. 확인은 상태를 일부러 바꿔 둔 채 이미지를 그려 보는 방식으로 함.
  * **컨텍스트 호환**: 즉시 모드(`glBegin`/`glEnd`)와 `#version 120` 셰이더는 호환 프로파일에서만 동작함. 코어 프로파일이나 ANGLE에서 초기화 실패 후 `QVideoFrame.paint` 폴백 경로가 실제로 도는지 확인.
  * **하드웨어 프레임**: `is_gl_supported_frame`은 픽셀 포맷만 보고 `map()` 성공 여부는 그릴 때 알 수 있음. 하드웨어 디코딩 프레임에서 `map()` 실패 뒤 폴백이 정상인지 확인.
  * **테스트 방식**: 같은 컨텍스트에서 `draw_frame` 뒤에 `QImage`를 그리는 시험을 폭이 4의 배수가 아닌 이미지, NV12, 회전 프레임 조합으로 구성.

### 1.1. 레이아웃, 상호작용
* **(선택) 커스텀 제목 표시줄(Windows 11 네이티브 캡션 동치)**: 설정 창 등에 항상 위(`pin`), 도움말(`?`) 버튼을 제목 띠에 두기 위한 `FramelessWindowHint` + Win32 `WM_NCCALCSIZE`/`WM_NCHITTEST` 도입 검토(Windows 11 `46x32` DIP, `Segoe Fluent Icons`, `HTMAXBUTTON`, 8방향 리사이즈, 고DPI 다중 모니터, 전 창 일관성 검증 필요).
* **(예정) 설정창 예상 출력 비트레이트 입력 후속**: [`baseline_bitrate_link.py`](../src/gui/settings/baseline_bitrate_link.py) `_draft_is_stale`가 빈 입력을 입력 중으로 남기는 동작과 [`settings_dialog.py`](../src/gui/settings/settings_dialog.py) `_collect_search_entries`의 행 키당 1항목 한계 재현 정리.
* **(예정) 인코딩 창 `시작 전 대기열`의 맥락 보강** (2026-12-14 사용자 의견, [`ux-audit-fixes`](plans/ux-audit-fixes/plan.md) 4-1에서 진행): [`encode_pending_list.py`](../src/gui/encode/encode_pending_list.py)에 체크 뜻 노출, 남는 높이 채움([`encode_progress_layout.py`](../src/gui/encode/encode_progress_layout.py)), 줄별 크기/코덱/예상 절약 표시 검토(착수 전 HTML 시안).

### 1.2. 작업 흐름 확장
* **(예정) 배치별 하위 폴더 이름 지정** (2026-12-11 사용자 요청, 선행 완료: `batch_subdir_for` 토큰 변환기): [`encode_paths.py`](../src/core/encode/encode_paths.py) `batch_subdir_for` 고정 형식을 `{날짜}_{코덱}` 입력+미리 보기 또는 목록 선택으로 확장(착수 전 입력 방식/새 문구/HTML 시안, 금지 문자/번호 붙이기 정리).
* **(보류) 같은 작업 폴더의 오래된 열린 배치 정리**: 재개 확인은 가장 최근 배치만 묻고(사용자 결정), 나머지 열린 배치를 일괄 닫는 기능은 미구현.
* **(예정) 예외 규칙 조건식 문법 확장(파이썬 람다 수준 자유도)** (선행 완료: AST 노드별 핸들러 테이블): [`exception_rules.py`](../src/core/evaluation/exception_rules.py) AST 보안 경계를 유지하며 `VideoProps` 속성(`is_hdr`, `is_10bit`, `has_encode_tag`, `encode_keywords`, `ext`), `any`/`all`/`sum`/`int`/`float`/`str`/`bool`/컴프리헨션(반복 상한), 문자열 메서드(`replace`, `split`, `count`, `find`), `regex(pattern, text)` 추가.
* **(예정) 도움말에 예외 규칙 문법 예시 보강**: [`help_concepts_page.py`](../src/gui/help/help_concepts_page.py) 등에 내장 함수, 문자열 메서드, 비교/논리/삼항/인덱싱, `lambda v:` 실전 예시 정리.
* **(예정) 다중 폴더 배치 큐**: [`window_layout.py`](../src/gui/window_layout.py) `handle_drop_dirs_event` 이후 복수 폴더 순차 분석/분류 큐 구현.
* **(보류) 검은 여백이 구간마다 다른 영상을 여러 영상으로 분할**: 1입력 1출력 불변식(원본 교체, 이력, 재처리 방지) 및 오디오/키프레임 컷 동기화 정책과 충돌해 보류. 선행 후보: 구간별 여백 차이 툴팁, 활성 화면 수동 덮어쓰기.
* **(예정) 영상별 크기 조절 방식 지정 메뉴 개선 필요, 다시 검토** (2026-12-07 사용자 의견): 우클릭 11개 방식 메뉴의 실사용성, 자리/항목 수, 전역 `크기 조절 방식`과의 역할 중복 재검토.
* **(예정) VR 보호 전면 재검토** (2026-12-11 사용자 의견): [`frame_analysis.py`](../src/core/analysis/frame_analysis.py) `is_vr_protected` 2:1 비율(긴 변 2560+) 오탐, 우클릭 메뉴 자동 보호 체크 미표시 및 영상별 해제 불가, `VR 보호` 표기/정렬, `sv3d` 실측 표본 미확보([`QA_CHECKLIST.md`](qa_checklist.md)) 함께 검토.

## 2. 인코딩 연동

* **(예정) 예상 절약 예측 오차(평가 로직)**: 다중 트랙, 자막, 글꼴 첨부, 표지, 챕터 등 컨테이너 특성으로 `expected_delta_mb`와 조기 중단 추정이 빗나가는 문제를 `encode_item.output_size` 기록과 함께 분석해 평가 보정 규칙 수립, 실사용 정확도 확인.
* **(예정) VFR 원본의 키프레임 간격**: 가변 프레임 원본의 느린 구간에서 평균 fps 기반 `-g` 간격이 1초를 넘음(합성 VFR 표본 `1.752`초, [calibration.md](policy/calibration.md)). VFR 원본 전용 시간 기반 `-force_key_frames expr:gte(t,n_forced*1)` 적용 검토.
* **(선택) `libsvtav1` 품질값 18 구간**: 매핑(`2.38 x 18 - 41.675`)이 CRF 약 1이 되어 과다 출력됨([calibration.md](policy/calibration.md)). 낮은 품질값 구간 하한 또는 모델 처리 검토.
* **(선택) `libx265` `no-sao` 재측정**: 표본 5개 BD-Rate 중앙값 -2.71%로 -3.0% 기준 미달 기각([calibration.md](policy/calibration.md)). 표본 확대 후 재검토.
* **(선택) 크기 보정 계수 중복 곱셈 정리**: `size_estimator` 구조 정리 카드(참고 패치: 브리지 `queue/refs/e34a-step3-wip/e34a_step3_wip.patch`, 미적용).
* **(선택) 영상별 직접 지정 백업의 화면 연결 또는 폐기 결정**: `service/designations_backup.py` UI 미연결(연결 시 제외 폴더 건너뜀 여부와, 지정 DB 쓰기가 실패해도 적용 건수로 세는 문제를 함께 검토).
* **(예정) `measure_policy.py decode`의 상대 경로 입력**: `--clips-dir`가 상대 경로일 때 실행 폴더 차이로 MD5가 비는 도구 버그 수정.
* **(선택) MP4 `+faststart`와 `Xtra` 공존**: 로컬 재생 이득 없고 `stco`/`co64` 오프셋 보정 위험으로 보류([calibration.md](policy/calibration.md)). 스트리밍 요구 시 재검토.
* **(선택) 키프레임 증가율 실측 보정**: `keyframe_1s_increase_rate`(기본 0.06)의 1초 대 원본 키프레임 크기 차이 직접 실측 보정([calibration.md](policy/calibration.md)).
* **(보류) 비트레이트 기준점 패널 후속**: 값 변경 영향 미리보기, 실측 크기 보정 계수 사용자 설정, 판정과 예상 용량의 목표 비트레이트 결합 분리.
* **(보류) 앱 표시 이름 확정과 재인코딩 태그 이름 기본값 재논의**: [`constants.py`](../src/gui/constants.py) `APP_WINDOW_TITLE`("Video Classifier"), README("Video Scripts"), 패키지(`video-scripts`) 이름 확정 뒤 태그 기본값(`re_encoded`) 변경 검토(변경 시 이전 `re_encoded`를 태그 이력에 유지).
* **(예정) 향후 비절약(변환/교정) 인코딩 시나리오 확장** (선행 완료: 필터 체인과 크기 규칙 표 `GATE_SIZE_RULES`):
  * **인터레이스 해제(Deinterlace)**: `SKIPPED(인터레이스)` 대신 실제 필드 탐지 뒤 `yadif`/`bwdif` 변환 우선 배치(프로그레시브 오탐 방지).
  * **회전 구워 넣기(`rotate=90/270`) 및 비정방 픽셀(SAR) 정규화**: 픽셀 회전/정규화 및 회전 메타데이터 초기화.
  * **VFR -> CFR 변환 및 고프레임(120fps) 제한**: 사용자 지정 또는 기준 초과 영상만 목표 고정 FPS로 변환.
  * **색공간/비트심도 호환 변환(`HDR -> SDR`, 10비트/`4:4:4` -> 8비트 `4:2:0`)**: 기본 HDR 보존 유지, 명시 선택 및 색 변화 경고 확인 영상만 변환.
  * **오디오/자막 호환 정리 및 볼륨 정규화**: `AAC` 변환, 불필요 트랙 정리, EBU R128 평준화(비디오 `-c:v copy` 우선).
  * **손상 타임스탬프/인덱스 복구 및 앞뒤 구간 자르기**: `-c copy` 키프레임 절단 우선, 필요 시 변환 우선 재인코딩 전환.
  * **개인정보 메타데이터 제거**: `-map_metadata -1` 무손실 리먹스(필수 태그 선별 유지, `.part` 비파괴 원칙 유지).
  * **절대 용량 상한 맞추기**: 목표 용량(예: 25MB/100MB)에 맞춘 가용 비디오 비트레이트 2패스 또는 품질값 이진 탐색.

## 3. 실행 성능

* **선택 복원이 행 수에 따라 크게 느려짐**: 5,000행 중 2,000행 선택 복원 시 수~수십 초 소요(`SelectionKeeper`, `select_filenames`, `selectionChanged` 집계 검토).
* **(예정) 데이터 정리 창의 `불러오는 중` 지연 줄이기**: [`frame_record_repository.py`](../src/service/frame_analysis/frame_record_repository.py) `_current_file_keys`의 앞뒤 구간 반복 읽기와 [`data_cleanup_preview_loader.py`](../src/gui/dialogs/data_cleanup_preview_loader.py)의 범위 전환 중첩 읽기 개선(범위 결과 캐시, 버린 읽기 중단, 위치 행 stat 일치 재사용).
* **(보류) 파일 목록 중복 수집 제거**: `resolve_restore_keyframe_mode`, `count_pending_files`, `probe_directory_with_store`의 목록 수집 공유(15,000개 기준 약 30ms로 체감 지연 확인 시 진행).
* **(보류) `PyAV`(`av`) 인프로세스 연동**: 키프레임 측정이 단일 `ffprobe` 호출에 통합되어 우선순위 낮음.
* **(예정) 외장 HDD 지문 병렬화 측정**: USB 브리지(`UNKNOWN`)에서 `(코어+4)` 병렬이 순차보다 느리면 작업 수 1로 제한. 안전 규칙: 신규 폴더 1곳의 합성 파일만 쓰기/삭제, 기존 미디어 열거/읽기/ffprobe 금지, 드라이브/장치 정보는 실행 인자로만 전달.
* **(예정) 네트워크 드라이브 동시 실행 상한 확정**: CPU 절반 상한의 실측 후 유지 또는 `None` 복귀 결정.
* **(예정) 저장 장치 상한 정책 실효성 검토**: HDD/SSD 상한 `None` 구조에 대해 장치별 정책 상수 실측 또는 단순화 결정(`UNKNOWN`은 기본값 유지, `max_workers` 정수/PC 사양 고정 금지, Windows 외 `UNKNOWN`).
* **(선택) 지문 계산 취소 지원**: `_fingerprints_for` 배치 단위 취소 플래그 확인.
* **(예정) 화질 분석 고속화 후보**: 여백 스캔 4K 9지점 픽셀 판정(스캔 2/3) 프로세스 풀 동시 맡김. SSIM/VMAF 이중 디코딩 통합과 `cuda` 디코딩은 복잡도/역효과로 보류([calibration.md](policy/calibration.md)).
* **(보류) 프레임 스캔의 GIL 점유로 인한 화면 멈춤**: `frame_scan.py`(`_row_stats`, `_median_deviation`, `_column_stats`) 0.5~0.7초 멈춤 확인. 개발자 모드 끈 상태 버벅임 또는 `scripts/stall_native_dump.py`(`VIDEO_SCRIPTS_STALL_BEAT_FILE`) 1초+ 재발 시 `numpy` 평면 단위 계산(기존 `_ref/clips`와 합성 5종 대조 + 캐시 버전 상향) 또는 프로세스 풀 재개.
* **(선택) 시작 직후 설정창 미리 만들기 멈춤**: `dialog_coordinator.py` `prewarm_settings_dialog` 중 `shortcut_row.py` 스타일 재적용 0.5~0.6초 멈춤 개선.
* **(예정) 화질 기준값 상한 36 확대 뒤 보호 한도 확정**: `protect_cq_delta_max` 기본 하향 또는 절대 상한 40 유지 최종 결정([calibration.md](policy/calibration.md)).
* **(보류) DB 크기 관리**: `VACUUM`, `wal_checkpoint`, `quick_check`, 보존 정책. 현재 사용량에서 지연이 확인되지 않음. `encode-history` 활성화 뒤 DB가 커지거나 정리 뒤 용량이 줄지 않을 때 재검토.
* **(보류) 콜드 캐시 GUI 멈춤 측정**: 웜 캐시/빈 파일 기준 외 재부팅 콜드 측정 미수행.
* **(추후) 아키텍처 테스트 자식 프로세스 멈춤 원인 조사**: [`test_architecture.py`](../tests/tools/test_architecture.py)가 자식 프로세스 실행에 제한 시간과 닫힌 표준 입력을 적용하고 멈춤과 비정상 종료를 한국어 실패 메시지로 바꾸지만, 실제 멈춤의 원인(어느 모듈 임포트에서 멈추는지)은 재현하지 못했으므로 별도로 조사함.
* **(추후) 검증 시간 130초대 목표 미달**: `check.ps1` 전체 실행은 150초 이하를 달성했으나 130초대에는 미달. 남은 샤드 병목은 설정 대화상자, 되돌리기 등 GUI 테스트와 인코딩 서비스 테스트. GUI/FFmpeg 테스트 다이어트(불필요한 창과 스타일시트 반복 생성 축소, 실제 FFmpeg 테스트 기본 포함 여부 정리)는 미착수([`validation.md`](policy/validation.md) 통합 검증 절 참조).
* **(보류) 저장 시 미러 테스트 워처**: 사용자가 편집 루프 대기를 불편으로 확인할 때만 진행. 나머지 보조 도구 후보(`basedpyright --watch`, `ty`/`pyrefly`, CI 오프로딩)는 [`calibration.md`](policy/calibration.md) 기각 대안 절의 재검토 조건을 따름.
* **(선택) 빠른 검사의 비파이썬 변경 안내**: 변경 경로에 `.py`와 `.md`가 없으면 대상 없음 안내 없이 끝남. 현재 테스트가 이 동작을 고정하고 있어 안내 추가 여부를 정책으로 먼저 결정해야 함.
* **(선택) `check.ps1 -Quick`/`-RerunFailed` 종료 문구**: 두 모드도 끝에 `ALL CHECKS PASSED.`를 출력하고 모드 우선순위는 문서화되어 있지 않음. 문구 변경은 워커 계약에 닿으므로 [`validation.md`](policy/validation.md) 기준으로 결정 필요.

## 5. 표준화 잔여

* **(예정) 용어 전체 점검: 영어 표기와 한국어 현지화 수위 검토**: 구현 완료 뒤 별도 점검. 대상: (1) 알고리즘 이름(`쌍선형`/`쌍삼차` vs `Bilinear`/`Bicubic`, `bicubic`/`bicublin` 중복 표기 해소), (2) 코덱/지표/인코딩 설정의 영어 원어 복원 또는 병기, (3) 어색한 번역투/과한 현지화 점검, (4) [`glossary_data.py`](../src/gui/help/glossary_data.py) 영어 병기 방식.
* **(예정) 사용 가이드 세부 수치 코드 대조**: [`user_guide.md`](user_guide.md)로 옮긴 팝업 폭, 지연 시간 등 세부 수치 일부가 옛 서술을 그대로 옮겨 코드와 다시 대조하지 않은 값이므로 현재 코드와 대조해 확인하고 고침.
* **(예정) 정책, 용어 문서의 문구 규칙 전수 점검** (2026-12-21 사용자 의견): [`docs/terminology/`](terminology/README.md)와 `docs/policy/`의 사용자 노출 문구를 새 규칙(툴팁 문체는 `AGENTS.md` 3.1절, 순우리말 배제, 나열형 금지, 전문 고정 해제 여부)으로 훑어 어긋난 곳을 목록화. 순우리말, 나열형 규칙을 원칙표(P8 등)에 먼저 반영한 뒤 진행(문구 감사 보고서 v4의 M9, M10).
  - `~/.worker-bridge/prototypes/reports/policy-terminology-rule-audit-20261221.md`
* **(추후) 접근성 이름 전수조사** (2026-12-21 사용자 의견): 소스의 `setAccessibleName` 호출을 모두 목록화해 [`docs/terminology/`](terminology/README.md) 표기와 대조하고, 같은 동작의 이름 통일, 나열형과 순우리말 여부를 점검. 조사 전에 `terminology/README.md`에 접근성 이름의 정의와 분량 규칙이 있는지 먼저 정함.
* **(추후) 다국어(i18n) 대비 카탈로그** (`terminology-i18n-catalog`): [`models.py`](../src/core/models.py)/[`file_manager.py`](../src/core/analysis/file_manager.py) 한국어 직결 -> 코드/파라미터 분리, [`messages.py`](../src/core/messages.py) `gettext`/`locales/*.json` 확장, `ko`/추가 언어 키 및 플레이스홀더 검증, 메시지 키 `gui.label.*`/`tooltip.*`/`desc.*`/`error.*` 분리.

## 6. 구조 개편 (모듈 크기와 아키텍처)

> 모듈 크기 정리와 구조 건강화(진단 리포트, 테스트 비공개 접근 감시, 잔여 허브, `C901` 15 하향, 확장 축 경계)를 마쳤고, 남은 구조 과제와 6.5절 별도 후속 계획을 아래에 관리함. 줄 수와 경계는 `scripts/verify_module_size.py` 출력을 기준으로 하고 현재 구조 규칙은 [`validation.md`](policy/validation.md)를 따름.

### 6.1. 분할 여부를 다시 볼 파일

* **(선택) 여유가 작은 파일**: [`frame_analysis_controller.py`](../src/gui/controllers/frame_analysis_controller.py), [`filter_bar.py`](../src/gui/widgets/filter_bar.py) 기능 추가 전 책임 경계 확인(MainWindow 비공개 속성 의존 테스트 함께 정리).
* **(선택) 모듈 크기 소프트 경고 파일**: [`table_context_menu.py`](../src/gui/table/table_context_menu.py), [`exception_rules.py`](../src/core/evaluation/exception_rules.py)은 기능 수정 시 책임 경계 재확인.

* **(선택) `scripts/check_runner.py` 책임 분리**: 프로세스 실행과 취소, 빠른/재실행 모드, 간헐 실패 장부, 지문, 커버리지, 단계 조립(`_run_checks`, 복잡도 예외 표시 `noqa: C901`)이 한 파일에 있음. 분리는 설계 결정이 필요하며 상태를 부모에 남긴 얇은 위임 모듈로 나누지 않음.

### 6.4. 긴 함수

* **(선택) 긴 함수**: `build_stylesheet`
* **(예정) 고복잡도 함수 미분해**: [`encode_impact.py`](../src/core/encode/encode_impact.py) `summarize_encode_impact`(Ruff `C901=16`, 사유 주석 `# noqa: C901` 유지)와 [`frame_crop_region.py`](../src/core/analysis/frame_crop_region.py) `merge_crop_union`(AST McCabe 37)을 단계별 순수 함수로 분해 검토.

### 6.5. 인메모리 캐시 -> 별도 후속 계획

* **(예정) 인메모리 캐시(`CacheRegistry`, `TableCache`) 전면 리팩터링**:
  * 문제: [`cache.py`](../src/service/cache.py) `CacheRegistry._caches` 상한 없음, [`classifier_service.py`](../src/service/classifier_service.py) `cached_report_job`의 매 재평가 디스크 DB/stat 반복 조회, [`task_runner.py`](../src/gui/controllers/task_runner.py)의 전역 `DEFAULT_CACHE_REGISTRY` 결합.
  * 목표: 전역 다중 폴더 캐시를 현재 작업 폴더 1개의 통합 스냅샷(`ClassifierSession`/`VideoClassifierService`)으로 대체하고, 영구 복원은 [`analysis_store.py`](../src/service/analysis_store.py)에 일임해 설정/예외/해상도/되돌리기 재평가를 완전 0-I/O 인메모리 연산으로 전환([`external_resync.py`](../src/gui/controllers/external_resync.py) `prune_missing`, `TaskRunner.clear_analysis_cache` 함께 정리).

### 6.6. 데이터 보호와 환경 (보류)
* **(보류) 통합 데이터 백업 버튼**: 손상 파일 보존을 먼저 적용함. PC 이전이나 DB 손상 대비가 필요할 때 재검토. 연결되지 않은 `designations_backup.py`의 처리도 이때 함께 정함.
* **(보류) 스키마 이전 전 자동 백업**: `data/backups/pre-migrate-*`. 파괴적인 스키마 변경이나 롤백이 필요한 대형 이관 전에 재검토.
* **(보류) 의존성 잠금**: `requirements-lock.txt`, Python 상한, `bootstrap.ps1`. PC 교체, `.venv` 재생성 장애, Python/PyQt6 업그레이드 때 재검토.
* **(보류) 큰 GUI 클래스 분리**: `main_window.py`, `video_preview_window.py`, `frame_compare_view.py`. 900줄 선제 검토선을 넘거나 상태 꼬임 버그가 몰릴 때 재검토.
* **(선택) 커버리지 설정 표기 통일**: `pyproject.toml`의 `branch = true`와 `check_shards.py`의 `branch=False`. 검증 스크립트를 고칠 때 함께 정리.

## 7. 함수 실행 예외 줄이기

> `scripts/test_coverage_exceptions.json`의 예외 항목(기준선 122건: 미실행 120, 불안정 2)을 0으로 줄이는 장기 과제입니다. 예외 모듈 수정 시 같은 커밋에서 해소하며(`AGENTS.md` 3절), 남은 개수는 스크립트 출력을 기준으로 함.

* **(예정) 비GUI 미실행 함수**: 테스트 추가, 죽은 코드 삭제, OS/외부 프로세스 기본 구현(`power_state`) 가짜 주입 테스트 또는 승인 분류.
* **(추후) GUI 모듈과 함수**: 영역별 사용자 동작 경로 우선 해소.
* **(추후) 종료 예약 취소 뒤 빈 작업자 대기**: 예약 취소 시 건너뛴 대기 항목 즉시 재투입과 회차 끝 경계 검토.
* **(추후) 진행 창 후속**: 디코딩 방식/순간 최고 비트레이트 표시, 최소 크기(380x440) 잘림, 결과 표 높이, 그래프 축 범위/라벨 겹침 개선.
* **(추후) 재평가 취소 신호**: 창 종료 때 `ReportEvaluator.shutdown`에 취소 `threading.Event` 전달.
* **(추후) FFmpeg 능력 확인 캐시**: `EncodeCoordinator` 실행 중 1회 캐시와 설정 탭 FFmpeg 새로 고침 연동 검토.
* **(선택) 전수 점검 이관 목록**(2026-12-03, 테스트 공백과 실기 확인):
  * 테스트 공백: `P1-D1`/`P1-D3`(지문, `excluded_dirnames`), `P2-D5`/`P2-D6`(`baseline_cq` 경계, 정책 우선순위), `P3-A-D6`/`P3-A-D7`(취소 중 CPU 재시도 금지, 절전, 메타데이터/색 인자), `P4-B-D1`(SSIM 캐시 복원), `P5-C-D4`(BMP 폴백 반대 순서), `P6-A-D10`(4판 미적중), `P6-B-D8`(도움말/CUI), `X1-a-D2`/`D5`/`D6`, `X1-b-D2`/`D3`/`D5`, `X2-a-D5`/`D7`\~`D9`, `X2-b-D7`/`D8`, `X3-a-D3`, `X3-b-D8`, `X4-a-D1`\~`D3`/`D7`, `X4-c-D6`.
  * 현행 유지: 명령 기록 표 영상 열 더블클릭 명령 복사([`app-data-and-ux.md`](policy/app-data-and-ux.md)).
  * 사용자 실기 확인: [`docs/qa_checklist.md`](qa_checklist.md).

## 8. 메타 문서 자동 최신화

* **(완료) 메타 문서, 정책, 용어 검증 보강**: [검증 및 메타 동기화 정책](policy/validation.md), [contracts.json](policy/contracts.json), [retired_terms.json](terminology/retired_terms.json), `scripts/meta_docs.json`, `scripts/hygiene_rules.json`, 계획 색인/대소문자 정확 검사를 구축하고 루트 문서를 `docs/` 아래로 통합했습니다.

> 경로, 링크, 점 경로와 `docs/plans/index.md`의 계획 폴더, 상태, 계획별 `scope.json` 일치는 `tests/tools/test_metadata_sync.py`가 검사합니다. 변경 파일의 적용 범위 겹침과 문서 크기 기준은 `scripts/check_meta_reminders.py`가 안내합니다.

* **(보류) 신규 메타 검증 규칙 추가**: 사용자 결정(2026-12-22)으로 당분간 추가하지 않음. 기존 계약이 어긋난 것을 고치는 일은 허용함. 불변식과 테스트 연결 표(`contracts.json` 매핑)도 불변식 회귀가 테스트 누락으로 재발할 때 재검토.
* **(보류) 책임 설명 문장과 완료 여부 자동 판정**: 정확도가 낮아 신뢰를 떨어뜨리므로 하지 않고 정기 통합 리뷰로 대신함.

## 9. 계획서 큐 체계 (`docs/plans/`)

> 계획은 `docs/plans/<이름>/plan.md`, 전체 순서와 상태는 `docs/plans/index.md`를 따릅니다. 계획 등록(`plan-new`)과 계획 마감(`plan-close`)은 해당 스킬이 맡고, 아래는 단계 실행 자동화를 위한 후속 과제입니다.

* **(예정) 화면 UX 점검 결과 수정**: [`ux-audit-fixes`](plans/ux-audit-fixes/plan.md) 계획에서 진행. [`encode-history`](plans/encode-history/plan.md)와의 통합 순서는 그 계획 6.2절.
* **(선택) 단계표 상태 표기 정리**: 단계표 상태 값이 백틱으로 감싸여 있어 단순 grep과 검사 파서 기준을 맞출지 검토.
* **(선택) `docs/plans/template.md` 세부 표기 규칙 정비**: 결정 번호 접두어(`D1`/`M1`/`V1` 등), `2.2` 결정 상태 표 열/상태 값, 단계 번호 시작 기준(`0-1` vs `1-1`), 보류 사유 기록 위치(`5절` vs `6.1절`)를 한 기준으로 정리.
