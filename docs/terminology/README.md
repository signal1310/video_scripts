# 용어 컨벤션

사용자에게 보이는 용어의 단일 기준 문서 묶음. 문구를 새로 쓰거나 바꿀 때 아래 도메인 문서의 표를 먼저 확인하고, 표에 없는 용어는 해당 도메인 표에 행을 추가한 뒤 사용. 계획과 정책 운영 용어는 별도 용어표에서 풀이함

## 도메인 문서 색인

| 문서 | 다루는 범위 |
|---|---|
| [common.md](common.md) | 화질 판정, 영상 정보, 용량과 시간, 작업과 상태, 분석/복원/재평가 진행, 표 열 명세와 메인 표 구성, 표 값(화질 등급, 권장 처리와 판정 사유, 필터 구간 라벨), 대시보드 카드, 분석 결과와 작업 기록 |
| [encode.md](encode.md) | 인코딩 호환성, 직접 지정과 사후 검증 목적, 인코딩 상태, 인코딩 결과 사유, 인코딩 창(요약/진행/결과 탭, 진행 칩, 필터, 폐기 행, 이전 폐기, 품질값 자동 조정, 정밀 결정, 사전 예측), 종료 확인과 종료 예약 |
| [frame_analysis.md](frame_analysis.md) | 해상도 규격과 축소, 화면 여백과 활성 화면, 화질 분석과 여백 감지, 미리 보기 창, 전후 비교 창과 확대 표시 방식 |
| [settings_dialogs.md](settings_dialogs.md) | 일반 화면 동작과 메뉴/단축키, 기준 영상 구역과 단위 칩, 환경 설정 구성과 세부 설정, 인코딩 설정 탭, 인코딩 이어하기와 완료 후 동작, 임시 파일 정리와 데이터 정리 대화상자, 진단 보고서와 개발자 모드 |
| [plan_policy.md](plan_policy.md) | 계획서 작성, 작업 상태와 검토, 정책 채택과 실측, 계획 마감과 보존에 쓰는 운영 용어 |

## 1. 적용 범위

- 대상: GUI 문구(버튼, 열 헤더, 배지, 카드, 메뉴, 설정, 대화상자, 툴팁), CSV 파일로 내보내기, 사용 가이드, README, 테스트가 단언하는 문자열
- 사용자 문구 규칙의 비대상: 내부 용어(프로빙, 메모리 캐시), [계획과 정책 용어](plan_policy.md)의 운영 문구
- 우선순위: 이 문서 묶음이 기존 코드 문구보다 우선하며, 충돌 시 코드를 이 문서에 맞춰 수정
- 문체와 문자 규칙은 `AGENTS.md` 3, 4절을 따름

## 2. 원칙

| 번호 | 원칙 | 설명 |
|---|---|---|
| P1 | 한 개념 한 이름 | 같은 대상을 화면마다 다르게 부르지 않음. 동의어가 있으면 도메인 문서의 표준어 하나만 사용 |
| P2 | 폭에 따른 표기 | 좁은 곳은 약어(BR, KF), 넉넉한 곳은 풀네임(비트레이트, 키프레임), 툴팁은 풀네임. 3절 참고 |
| P3 | 표 값은 짧게 | 열 헤더와 겹치는 말을 빼고 짧은 한국어 단어로 씀. 한 열 안에서 값끼리 구분만 되면 충분. 임의 약어는 만들지 않고 3절에 정의된 약어(BR, KF)만 허용 |
| P4 | 부호 | 이득이 +, 증가가 -. 용량 절약은 +로, 키프레임 인코딩에 따른 용량 증가는 -로 표시. 표, 카드, 가이드가 같은 규칙을 사용 |
| P5 | 판정어는 기준어 | 임계값 비교는 "초과", "미달"처럼 객관어로 씀. "미미", "불량", "억울한", "가성비" 같은 주관어는 사용하지 않음 |
| P6 | 전문 용어 | 개발자 용어와 영문 병기(프로빙, 트랜스코딩, Net, ROI, 오버헤드)는 사용자 문구에 쓰지 않음. 정의가 필요한 전문 용어(CQ, BR, KF)는 툴팁과 가이드에서 풀이 |
| P7 | 문체 | `AGENTS.md` 3.1절 문체 규칙을 따름. 명사구 툴팁 표기: 마침표 없음, 상태가 바뀌는 버튼(접기/펼치기 등)은 지금 누르면 일어날 동작, 단축키는 괄호로 덧붙여도 명사구로 봄(예: `미리 보기 (Space)`). 툴팁에 수치(퍼센트, 개수, 시간 등)나 설정값이 들어가면 문자열에 박지 않고 그 수치를 정의한 상수와 설정에서 조립(경험적 추정치는 2.1절 예외) |
| P8 | 자연스러운 한국어 | 한자어와 표준 기술 용어를 우선하고 순우리말 동사와 수식어(재다, 고르다, 견주다, 부드럽게)는 피함(재다 -> 측정, 고르다 -> 선택, 견주다 -> 비교). 직역투와 영어 음차(토글, 팝업, 리본)도 피하고, 이미 정착한 외래어(비트레이트, 코덱, 키프레임), 외부 고유명, 승인된 표준어(접다, 펼치다 등)는 허용. 새 용어는 6절 승인을 거쳐 도입 |
| P9 | 나열형 및 중복 금지 | 둘 이상의 대상을 쉼표나 `와`로 늘어놓는 문구와, 화면에 이미 보이는 이름, 선택지, 개수, 현재값, 기본값을 다시 읽어 주는 문구는 쓰지 않음. 상위 개념 하나로 묶거나 선택지별 툴팁으로 옮김(데이터 형식의 쉼표와 안전 대상은 2.1절 예외). 거부된 예: `상단의 시간과 전체 진행 막대를 숨깁니다.`, `배치 요약, 진행 상황, 처리 결과를 봅니다.` |
| P10 | 접근성 이름 | 화면에 보이지 않고 화면 읽기 프로그램과 자동화 도구가 읽는 짧은 이름. 기능 이름을 명사구 하나로 적고(2~4어절 권장), 상태가 바뀌면 지금 누르면 일어날 동작으로 갱신하며 P8, P9를 적용 |
| P11 | 구현 상세 제외 | 계산식, 내부 임계값, 측정 지점 수 등 구현 상세는 툴팁과 설정 설명에 쓰지 않고 판정 원리 도움말에 둠(경험적 추정치는 2.1절 예외) |
| P12 | 간결한 분량 | 툴팁과 설정 설명은 두 문장 이내를 기본으로 하며, 2.1절 보존 정보에 해당할 때만 초과 허용 |

### 2.1 줄이지 않는 정보와 예외

다음 정보는 P9, P11, P12보다 우선해 남기며, 이 정보를 담은 문장은 두 문장 기준을 넘을 수 있음

- 되돌릴 수 없는 동작의 대상과 결과 보존: 교체, 삭제, 초기화가 무엇을 바꾸고 무엇을 남기는지
- 선택 전 예외: 선택지를 고르기 전에 알아야 하는 제한이나 예외
- 단위와 방향: 값을 높이거나 낮출 때의 결과와 단위
- 혼동하기 쉬운 두 값의 구분: 비슷한 수치나 기능의 차이
- 데이터 형식의 쉼표 구분: 상태 사유(`단계, 사유`)나 배지처럼 데이터 형식으로 정해진 쉼표는 나열형으로 보지 않음
- 판단 근거용 경험적 추정치: 설정 상수로 정의되지 않은 실측 추정치(예: 약 5~10%, 약 1.3배)는 선택 판단 정보이므로 남기고, 툴팁 수치 테스트의 허용 목록에 사유를 기록

## 3. 폭에 따른 표기

| 구분 | 해당 위치 | 표기 |
|---|---|---|
| 좁은 곳 | GUI 표 헤더, 표 값 셀, 필터 체크리스트 값 | BR, KF |
| 넉넉한 곳 | 설정 행 제목과 설명, 판별 기준 패널, 메뉴, 카드, 대화상자, 사용 가이드, 상태 문구, 열 표시 메뉴, 열 필터 팝오버, CSV 헤더 | 비트레이트, 키프레임 |
| 툴팁 | 모든 툴팁 | 풀네임. 열 헤더 툴팁의 첫머리에 "BR(비트레이트)"처럼 약어 풀이를 한 줄 포함 |

- 표 헤더의 full과 short는 `COLUMN_LABELS`(`src/core/messages.py`)의 `full`, `short`가 기준 정의
- 약어를 쓰는 용어는 BR(비트레이트), KF(키프레임) 두 가지로 한정. 새 약어는 추가하지 않음
- 가이드와 설정 설명에서 처음 등장할 때만 "키프레임(KF, I-프레임)"과 같이 병기하고 이후 풀네임 사용

## 4. 비적용과 예외

- CQ, CRF는 값의 이름으로 쓰지 않고 툴팁과 가이드의 풀이에만 씀(풀이 문장은 [common.md](common.md) 7.2절)
- 설정 키, `config.json` 키는 영어 유지. 코드 식별자는 8절 명명 규칙을 따름
- 외부 고유명(NVENC, QSV, AMF)과 해상도 표기(720p, 1080p)는 그대로 사용
- 제외된 과화질 카드의 `단축`, `단축 없음`은 제외로 줄어든 예상 시간을 나타내는 승인된 예외이며 다른 화면과 문서에서는 계속 `절약`을 씀([common.md](common.md) 3절, 8절 및 7절)

## 5. 기준 정의와 변경 절차

기준 정의는 같은 값이나 로직을 한 곳에서만 정의하고, 나머지는 그 정의를 참조하는 원칙. 대상별 위치는 아래 표

| 대상 | 위치 |
|---|---|
| 열 이름(full, short) | `src/core/messages.py`의 `COLUMN_LABELS` |
| 화질 등급 값 | `src/core/models.py`의 `QualityZone` |
| 권장 처리, 판정 사유, 설명 | `src/core/smart_action.py`의 `_SMART_ACTION_META` |
| 공용 라벨, 메시지, 툴팁 | `src/core/messages.py` |
| 대시보드 카드 | `src/gui/widgets/bento_dashboard.py` |
| 상단 영역, 접기/펼치기 | `src/gui/widgets/collapsible_top_area.py`, `src/gui/widgets/floating_popup.py` |
| 작업 폴더 경로 입력, 작업 폴더 선택 | `src/gui/widgets/header_bar.py` |
| 메뉴, 단축키 | 메뉴 구성 `src/gui/menus/menu_bar.py`, 공용 메뉴 설명 상수 `src/core/settings/shortcuts.py` |
| 단축키 카탈로그, 기본 단축키, 지정값 정규화와 중복 규칙 | `src/core/settings/shortcuts.py` |
| 되돌리기, 다시 실행 히스토리 | `src/core/settings/undo_history.py` |
| 단축키 적용, 메뉴와 툴팁 동기화, 되돌리기 세션 연결 | `src/gui/controllers/shortcuts_controller.py` |
| 단축키 설정 탭 | `src/gui/settings/shortcuts_panel.py` |
| 설정, 판별 기준 | `src/gui/settings/settings_sections.py`, `criteria_tuner_panel.py` |
| 사용 가이드 | `src/gui/help/help_dialog.py` |
| 사용자 용어 사전 | `src/gui/help/glossary_data.py`(데이터), `src/gui/help/glossary_view.py`(검색, 표시) |

- 같은 뜻과 같은 문체(P7)를 쓰는 문구는 한 상수를 공유하고, 메뉴 설명(문장)과 아이콘 버튼 툴팁(명사구)처럼 문체가 다르면 분리

변경 절차

1. 새 용어가 필요하면 `AGENTS.md` 3절 절차로 승인받은 뒤 해당 도메인 문서의 표를 먼저 수정
2. 위 기준 정의를 수정하고, 같은 용어를 직접 쓰는 문자열(툴팁, 카드, 설정 제목)을 함께 수정
3. 문서와 코드에서 해당 도메인 표의 `쓰지 않음` 열과 [retired_terms.json](retired_terms.json) 폐기어 목록이 남아 있지 않은지 `rg` 및 동기화 테스트로 점검
4. 문자열을 단언하는 테스트 갱신
5. `README.md`, `docs/architecture.md`, `docs/user_guide.md`의 용어 동기화
6. `scripts/check.ps1` 통과 확인

## 6. 새 용어 추가 체크리스트

1. 기존 표준어로 설명할 수 있는지 확인
   - 새 용어가 필요하면 자연스러운 한국어 후보 2~3개를 표(후보, 장단점, 추천 사유)로 사용자에게 제시하고, 선택받은 용어만 도입
   - 에이전트가 임의로 용어를 확정하지 않음
2. 영문 약어이면 좁은 곳 전용으로 한정하고 툴팁에 풀이 추가
3. "미미", "불량" 같은 주관어가 아닌 기준어("초과", "미달")로 작성
4. 부호 규칙(P4)과 문체(P7) 확인
5. 해당 도메인 문서의 표에 행을 추가하고, 대체되는 문맥성 옛 용어는 같은 행의 `쓰지 않음` 열에 기록하며 회귀 위험이 큰 명확한 복합 금지어는 [retired_terms.json](retired_terms.json)에 추가

### 6.1 새 문구 체크리스트

1. 위치와 요소 유형(아이콘 버튼, 메뉴, 표 셀, 설정 행 등)을 먼저 기재
2. P9에 따라 화면에 보이는 이름, 선택지, 개수, 현재값, 기본값의 반복과 나열형이 없는지 점검
3. P11에 따라 계산식, 내부 임계값, 측정 지점 수를 뺐는지 점검하고, 경험적 추정치는 2.1절 예외에 해당하는지 확인
4. P12의 두 문장 기준을 넘으면 2.1절 보존 정보에 해당하는 사유를 기록
5. P7 문체, P10 접근성 이름, 5절 상수 공유, P6 전문 용어 풀이를 확인

## 7. 폐기 용어 관리

문서와 코드에서 폐기 용어가 남아 있지 않도록 점검한다(수동 점검은 `rg`로 수행). 폐기 용어는 성격에 따라 두 층으로 나누어 관리한다.

- 문맥성 대체어와 도메인별 폐기어(예: 해상도 의미의 `가로/세로`, 여백 의미의 `띠`, 재생 위치 이동 의미의 `탐색`, 개명 전 화면 용어): 해당 도메인 문서 표의 `쓰지 않음` 열에 표준어와 나란히 기록해 문맥을 보며 점검
- 명확한 복합 금지어(회귀 위험이 크고 일반 문장에 쓰이지 않는 복합어): [retired_terms.json](retired_terms.json) 공용 레지스트리를 기준으로 `tests/tools/test_metadata_sync.py`, `tests/tools/test_terminology_sync.py`, `tests/gui/help/`가 문서, 도움말, UI 문자열의 재유입을 자동 검사하며 해당 문자열 수정과 같은 변경에서 등록
- 짧은 순우리말 동사류(`재다`, `고르다`, `견주다` 등): `retired_terms.json`에 넣지 않고 도메인 문서 표의 `쓰지 않음`과 6.1절 체크리스트로 관리(짧은 어간이 다른 낱말에 걸리는 오탐 방지)
- 허용 예외: "단축"은 "단축키" 전용, "탐색"은 "탐색기", 경로 자동완성의 폴더 열기 동작(예: `선택 폴더 탐색`), 도움말의 탐색 방식 이름 `이진 탐색`에만 허용하며 재생 위치 이동에는 쓰지 않음. 제외된 과화질 카드의 `N분 단축`, `단축 없음`은 승인된 표기([common.md](common.md) 3절, 8절)
- 가이드 수식의 변수 표기(`B_opt` 등)와 "I-프레임"은 3절의 첫 등장 병기 규칙에 따라 유지
- 사용 가이드의 용어 사전 탭은 `src/gui/help/glossary_data.py`를 기준 정의로 사용하며 별도 웹 페이지는 만들지 않음

## 8. 코드 식별자 명명

- 영문 식별자는 아래 개념 대응을 따르며, 표에 없는 개념은 이 표에 먼저 추가
- 약어 `kf`는 식별자에서만 허용(`fg_kf_exceeded`, `keyframe_1s_increase_rate`)

| 개념 | 식별자 |
|---|---|
| 절약량(MB) | `saved` (`saved_mb`, `min_saved_mb`, `exempt_saved_mb`, `low_saved_count`) |
| 분당 절약, 분당 미달 | `per_min` (`saved_per_min`, `low_per_min_count`, `PASS_LOW_PER_MIN`) |
| 전환 절약 미달 | `codec_saved` (`PASS_CODEC_SAVED`) |
| 순 절약 | `net_saved` (`net_saved_mb`) |
| 절약 기준 설정 | `savings` (`SavingsConfig`, `analysis.savings`) |
| 인코딩 설정 | `encode` (`EncodeConfig`, `analysis.encode`) |
| 해상도 규격 | `tier` (`ResolutionTier`, `RESOLUTION_TIERS`, `TIER_BOUNDARIES`) |
| 원본 해상도 규격 | `source_tier` (`find_source_tier`) |
| 출력 해상도 | `scaled` (`calc_scaled_dimensions`, `build_scale_expression`) |
| 축소 판정 | `downscale` (`is_meaningful_downscale`, `MIN_DOWNSCALE_AREA_RATIO`) |
| 가로형, 세로형 | `Orientation` (`LANDSCAPE`, `PORTRAIT`) |
| 예외 규칙, 대용량 절약 예외 | `exempt` (`exempt_saved_mb`) |
| 과화질, 저화질, 적정 | `over`, `low`, `optimal` (`QualityZone`) |
| 키프레임 간격 초과 | `exceeded` (`is_keyframe_exceeded`) |
| 인코딩 증가율 | `increase` (`keyframe_1s_increase_rate`, `increase_ratio`) |
| 제외분 | `excluded` (`excluded_over_count`, `excluded_over_potential_saved_mb`) |
| 분석 | `analyze` (`analyze_mode`) |
| 인코딩 | `encode` (`ENCODE_OVER`) |
| 코덱 전환 | `upgrade` (`ENCODE_CODEC_UPGRADE`) |
| 코덱 호환 | `compat` (`ENCODE_COMPAT`, `force_legacy_compat`) |
| 하위 폴더 포함 | `recursive` (`recursive_scan`) |
| 작업 폴더 추가, 다중 작업 폴더 | `root_dirs` (`add_root_dir`) |
| 프로그램 버전 | `app_version` (`APP_VERSION`) |
| 인코딩 태그 | `encode_tag` (`encode_tag_mode`, `encode_tag_name`, `normalize_tag_name`, `has_tag_name_keyword`) |
| 오디오 비트레이트 | `aud_kbps` (`AUDIO_BITRATE`) |
| 오디오 비율 | `audio_share` (`AUDIO_SHARE`) |
| 10비트 | `is_10bit` (`TEN_BIT`) |
| HDR | `is_hdr` (`HDR`) |
| 오디오 코덱 | `audio_codec` (`AUDIO_CODEC`) |
| 오디오 트랙 수 | `audio_tracks` (`AUDIO_TRACKS`) |
| 자막 수 | `subtitle_count` (`SUBTITLE_COUNT`) |
| 첨부 수 | `attachment_count` (`ATTACHMENT_COUNT`) |
| 표지 이미지 | `cover_image` (`COVER_IMAGE`, `has_cover`) |
| 인터레이스 | `interlaced` (`INTERLACED`, `is_interlaced`) |
| VR 부가 정보 | `vr_info` (`VR_INFO`, `vr_types`) |
| 확장자 | `file_ext` (`FILE_EXT`) |
| 수정 날짜 | `modified_date` (`MODIFIED_DATE`, `COL_MODIFIED_DATE`, `format_modified_date`) |
| 조기 중단 | `early_stop` (`EarlyStopJudge`, `EarlyStopWatch`, `EARLY_STOP_REASON`, `EARLY_STOP_MIN_PROGRESS`, `EARLY_STOP_MARGIN`, `EARLY_STOP_RECHECK_SEC`, `early_stop_progress`, `early_stop_estimate_bytes`) |
| 인코딩 이력 지문 | `encode_fingerprint` (`EncodeFingerprint`, `compute_encode_fingerprint`) |
| 인코딩 결과 사유 | `encode_reasons` (`gate_failure`, `processing_error`, `encode_failed`, `encode_retry_failed`, `replace_pending`, `tag_write_failed`) |
| MP4 상자 | `mp4_boxes` (`BoxHeader`, `iter_boxes`, `find_box`) |
| MP4 Windows 속성 저장 영역 | `mp4_xtra` (`XtraItem`, `XtraValue`, `read_mp4_xtra_items`, `write_mp4_xtra`) |

- 설정 키나 UI 상태 키를 바꿀 때는 신규 키를 우선 읽고, 신규 키가 없을 때만 이전 키를 승계(`ClassifierConfig.from_dict`, `state_codec.py`)
- 호환 처리는 저장된 사용자 설정을 보존하는 범위로만 두고, 승계 후에는 이전 키를 다시 쓰지 않음
