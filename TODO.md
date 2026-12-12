# TODO: 남은 과제 로드맵

> 완료한 항목은 삭제하고 남은 과제만 기록합니다. 상태 표기는 다음과 같습니다.
> * **(예정)**: 착수 대상으로 방향이 정해진 과제
> * **(선택)**: 필요성을 보고 도입 여부를 결정할 과제
> * **(보류)**: 선행 조건이나 우선순위 때문에 대기 중인 과제
> * **(추후)**: 별도 범위로 나중에 진행할 과제

## 1. GUI 2단계 과제 (`src/gui/`)

### 1.1. 레이아웃, 상호작용
* **(선택) 커스텀 제목 표시줄(Windows 11 네이티브 캡션 동치)**: 설정 창 등에 항상 위에 표시(`pin`), 도움말(`?`) 버튼을 창 제목 띠(`X` 버튼 줄)에 배치하기 위해 `FramelessWindowHint` + Win32 `WM_NCCALCSIZE` / `WM_NCHITTEST` 기반 커스텀 제목 표시줄 도입 검토. Windows 11 표준 캡션 버튼 규격(`46x32` DIP, `Segoe Fluent Icons` 글리프, 최대화 버튼 `HTMAXBUTTON`으로 Snap Layout 유지), 8방향 리사이즈, 고DPI 다중 모니터 전환, 앱 전체 창 간 일관성을 함께 검증해야 함
* **(예정) 설정창 예상 출력 비트레이트 입력 후속(`E3-4b`)**
  * 빈 입력: [`baseline_bitrate_link.py`](src/gui/settings/baseline_bitrate_link.py)의 `_draft_is_stale`은 글자가 숫자일 때만 허용 범위를 보므로, 입력란을 비운 상태는 낡은 값으로 처리되지 않고 입력 중으로 남음
  * 설정 검색: [`settings_dialog.py`](src/gui/settings/settings_dialog.py)의 `_collect_search_entries`가 `_rows`의 행 키 하나당 검색 항목 하나를 만드는 구조의 한계. 재현 조건을 먼저 정리

### 1.2. 작업 흐름 확장
* **(예정) 배치별 하위 폴더 이름 지정** (2026-12-11 사용자 요청, 시간이 날 때 구현): 지금은 [`encode_paths.py`](src/core/encode/encode_paths.py)의 `batch_subdir_for`가 `날짜_시각_코덱_품질` 형식(예: `2026-12-11_1430_hevc_cq22`)으로 고정함. `yyyy-mm-dd`처럼 원하는 형식을 쓸 수 있게 함
  * 후보: `{날짜}_{코덱}` 같은 형식 직접 입력과 결과 예시 표시(검토 에이전트 추천, 사용자 선택 전), 또는 정해 둔 형식 목록에서 선택
  * 착수 전: 입력 방식 결정, 새 문구 승인, HTML 시안. 파일 이름에 못 쓰는 문자 안내와 같은 이름 폴더의 번호 붙이기를 함께 정함
* **(보류) 같은 작업 폴더의 오래된 열린 배치 정리**: 중지 뒤 다시 시작할 때마다 이전 배치가 열린 채 남음. 이어서 재인코딩 확인은 같은 폴더의 가장 최근 배치만 묻고(2026-11-20 사용자 결정), 나머지는 열린 채 쌓임. 사용자는 지금처럼 두기를 선택했고, 같은 폴더의 열린 배치를 한꺼번에 닫는 기능은 미구현
* **(예정) 예외 규칙 조건식 문법 확장(파이썬 람다 수준 자유도)** (2026-11-28 사용자 요청): [`exception_rules.py`](src/core/evaluation/exception_rules.py)의 AST 화이트리스트 보안 경계는 유지하면서 표현력을 넓힘
  * 속성 확장: [`VideoProps`](src/core/models.py)에 이미 있는 `is_hdr`, `is_10bit`, `has_encode_tag`, `encode_keywords` 노출 및 확장자 편의 속성(`ext`) 검토
  * 컴프리헨션과 내장 함수: `any`, `all`, `sum`, `int`, `float`, `str`, `bool` 및 제너레이터/리스트 컴프리헨션(반복 상한 적용) 지원
  * 문자열과 정규식: `replace`, `split`, `count`, `find` 메서드와 안전한 정규식 헬퍼(`regex(pattern, text)`) 추가
* **(예정) 도움말에 예외 규칙 문법 예시 보강** (2026-11-28 사용자 요청): 편집기 UI는 간결하게 유지하고, 도움말([`help_concepts_page.py`](src/gui/help/help_concepts_page.py) 등)에 내장 함수(`abs`, `min`, `max`, `round`, `len`), 문자열 메서드(`lower`, `startswith`, `endswith` 등), 비교/논리/삼항/인덱싱 연산자, `lambda v:` 문법의 실전 예시를 정리해 안내
* **(예정) 다중 폴더 배치 큐**: 복수 폴더 드래그 앤 드롭 등록과 순차 분석, 분류
  * 현황: 드롭 처리([`window_layout.py`](src/gui/window_layout.py) `handle_drop_dirs_event`)는 Shift 또는 Ctrl을 누른 채 드롭하면 작업 폴더를 추가하고, 그 밖에는 단일 작업 폴더로 전환. 순차 분석 큐는 미구현
* **(보류) 검은 여백이 구간마다 다른 영상을 여러 영상으로 분할**: 모음집처럼 구간마다 검은 여백이 다른 영상은 지금 모든 구간의 합집합(가장 넓은 활성 영역)으로 한 번에 잘라내므로 어느 구간도 잘리지 않지만, 구간별로 더 잘라낼 수는 없음(2026-11-25 사용자 제안)
  * 보류 사유: 1입력 1출력 불변식과 충돌. 원본은 사후 게이트 통과 뒤 교체하고 재인코딩 이력과 재처리 방지 키도 입력 하나에 출력 하나를 전제함. 컷 지점의 오디오/영상 동기와 키프레임 정확도, 결과 파일 이름과 태그 규칙도 정해야 함. 한 출력 안에서는 구간마다 크기를 바꿀 수 없고 같은 크기로 패딩하면 잘라낸 의미가 사라짐
  * 선행 후보: 구간별 여백 차이 알림(활성 화면 열 툴팁), 활성 화면 수동 조절(영상별 덮어쓰기). 분할이 필요해지면 구간 경계 제안, 사용자 확인, 출력 여러 개와 원본 처리 정책을 정하는 별도 기능으로 설계
* **(예정) 영상별 크기 조절 방식 지정 메뉴 개선 필요, 다시 검토** (2026-12-07 사용자 의견): 우클릭 편집 메뉴의 `크기 조절 방식 지정`은 용어와 화면 확인은 일단 통과했지만, 구현물을 놓고 보니 지엽적인 기능 같다는 평가. 11개 방식을 영상마다 고르는 메뉴가 실제로 쓰이는지, 메뉴 자리와 항목 수가 맞는지, 설정의 `크기 조절 방식`(전체 적용)과 역할이 겹치지 않는지 다시 검토하고 개선하거나 정리할지 정함
* **(예정) VR 보호 전면 재검토** (2026-12-11 사용자 의견): 기능이 직관적이지 않으므로 감지 알고리즘, 적용 범위, 메뉴 표시, 문구를 함께 다시 검토함
  * 현재 동작: [`frame_analysis.py`](src/core/analysis/frame_analysis.py)의 `is_vr_protected`가 VR 부가 정보, 직접 지정, 2:1 비율(긴 변 2560 이상) 중 하나면 보호. 보호 영상은 여백을 자르지 않고 직접 지정한 활성 화면도 무시하며, 해상도 축소와 인코딩은 그대로 적용
  * 메뉴 표시: 우클릭 메뉴 `VR 영상으로 보호`는 직접 지정만 체크로 보여, 자동 보호 영상은 보호 중인데 해제 상태로 보임
  * 자동 보호 해제 불가: 3840x1920처럼 2:1인 일반 영화도 여백이 잘리지 않고 끌 방법이 없음
  * 검토: 2:1 비율 추정의 오탐, 자동 보호 영상의 체크 표시와 영상별 해제, `VR 보호` 표기와 정렬 위치(`전체`와의 구분), VR 부가 정보 감지의 실제 입력 표본(7절의 `sv3d` 근거 미확보 항목)

## 2. 인코딩 연동

* **(예정) 예상 절약 예측 오차(평가 로직)**: 평가기의 예상 절약(`expected_delta_mb`)이 일부 영상에서 크게 빗나감. 2026-11-20 배치 14: video14(MKV, 다중 트랙, ASS 글꼴)와 video15(MP4, 표지, 챕터)는 예상 결과 22 MB 안팎이었으나 실제 결과는 원본(75.1 MB, 51.3 MB)보다 컸고, video2, 3, 4, 6은 조기 중단 추정이 원본보다 31~98% 컸음
  * 검토: 크기 초과 파일의 공통 특성(컨테이너, 트랙 수, 자막과 글꼴 첨부, 키프레임 간격)을 분석해 평가 보정 규칙을 정하고, 결과 크기 초과 건을 기록(`encode_item.output_size`)으로 모아 예측 오차를 측정
  * 현황: 게이트 폐기 항목은 결과 크기를 기록하고(새 실행부터), 재인코딩 목록의 폐기 행이 예상과 측정 크기를 보여 줌
  * 2026-11-20 키프레임 우선 게이트(`ecc047d`, 결정 10 개정): 키프레임 초과 영상은 크기로 폐기하지 않음. 위 배치 14의 video14와 video15도 이제 원본보다 커도 배치됨. 예상 절약 빗나감과 조기 중단 예측 문제는 그대로 남음
  * 조기 중단(결정 29 A), 샘플 크기 예측(결정 29 B), 품질값 자동 조정(결정 33)과 `5d`(일반화 `maxrate`, 연속 축소, 10비트 SDR, AV1 활성화)는 구현 완료. 인코더 크기 보정 계수는 정책 전환에서 다시 맞춤(12.38절, 12.39절, `E4` 12.40절). 남은 것은 실사용 정확도 확인
* **(예정) VFR 원본의 키프레임 간격**: 앱이 `-g`를 평균 fps(`프레임 수 / 길이`)로 환산한 프레임 수로 주므로 가변 프레임 원본의 느린 구간에서 간격이 1초를 넘음(합성 VFR 표본 1초 GOP `1.752`초, 다섯 인코더 같음, 12.34절). 시간 기반 키프레임(`-force_key_frames expr:gte(t,n_forced*1)`)을 VFR 원본에만 쓰는 안을 검토. 결정 7 원문의 제외 사유(샤나 바이트 일치)는 정책 전환으로 사라짐
* **(선택) `libsvtav1` 품질값 18 구간**: 매핑(`2.38 x 18 - 41.675`)이 CRF 약 1이 되어 거의 무손실로 인코딩되고 실제 용량이 예상의 약 7배(12.31절 비 중앙값 `7.37`, 12.38절 관찰). 낮은 품질값 구간의 매핑 하한이나 모델 처리를 검토
* **(선택) `libx265` `no-sao` 재측정**: BD-Rate 중앙값 -2.71%로 채택 기준 -3.0%에 0.29%p 모자라고 표본이 5개뿐(12.33절, 12.39.1절). 표본을 늘려 다시 재면 결론이 바뀔 수 있음
* **(선택) 예상 출력 기준 비트레이트 상수 중복**: [`quality_target.py`](src/core/quality_target.py)의 `REFERENCE_OUTPUT_TARGET_KBPS`(1500)와 [`config.py`](src/core/config.py) `BitrateModelConfig.base_target_kbps` 기본값(1500)이 같은 값을 두 곳에 정의함(AGENTS.md 1절 기준 정의 하나). 하나를 다른 쪽이 가져오도록 정리하고 같은 값임을 단언하는 테스트를 둠. `core` 안 import 순환이 없는지 먼저 확인
* **(선택) 크기 보정 계수 중복 곱셈 정리**: `E3-4a` 카드 3번(`size_estimator`의 크기 계수 중복 곱셈 제거)은 수치가 같고 구조만 바뀌어 보류함(정책 문서 8절 `E3-4` 비고). 필요하면 별도 카드로 진행. 미완 패치는 브리지 `queue/refs/e34a-step3-wip/e34a_step3_wip.patch`에 보관
* **(예정) `measure_policy.py decode`의 상대 경로 입력**: `--clips-dir`가 상대 경로이면 실행 폴더가 달라 입력을 못 열고 MD5가 빔(12.33절 도구 관찰, 절대 경로로 다시 실행해 우회). 다른 하위 명령은 영향 없음
* **(선택) MP4 `+faststart`와 `Xtra` 공존**: 로컬 재생에는 이득이 없고 `stco`/`co64` 오프셋 보정 위험이 있어 정책 전환 범위에서 뺌. 네트워크 스트리밍 요구가 생기면 검토
* **(선택) 키프레임 증가율 실측 보정**: 같은 구간을 원본 키프레임 간격과 1초 간격으로 각각 인코딩해 크기 차이로 `keyframe_1s_increase_rate`(설정 기본 0.06)를 실측 보정. 인코더별 출력 크기 편차는 정책 전환에서 크기 보정 계수로 다시 맞췄고(12.38절, 12.39절), 키프레임 쪽은 2초 대 1초 차(12.34절)만 재서 기본값을 유지함(12.38절)
* **(보류) 비트레이트 기준점 패널 후속**: 2026-12-07 패널 개편 때 뺀 세 가지. 값 변경 시 판정이 몇 개 바뀌는지 보여 주는 영향 미리보기, 인코더 크기 보정 계수를 사용자가 실측으로 맞추는 설정, 판정과 예상 용량이 목표 비트레이트를 함께 따르지 않게 분리하는 설계
* **(보류) 앱 표시 이름 확정과 재인코딩 태그 이름 기본값 재논의**: 현재 알파 버전이라 앱 이름이 확정되지 않음(창 제목 상수 [`constants.py`](src/gui/constants.py)의 `APP_WINDOW_TITLE`은 옛 이름 "Video Classifier", README는 "Video Scripts", 패키지는 `video-scripts`). 재인코딩 태그 이름 기본값은 임시로 `re_encoded`(`docs/plans/done/direct-encoding/PLAN.md` 결정 28). 앱 이름을 확정하면 프로그램 고유 이름을 넣은 기본값(예: `<앱이름>_re_encoded`)으로 바꿀지 논의
  * 바꿀 때 주의: 이전 기본값 `re_encoded`를 태그 이름 이력에 남겨 기존 결과 파일이 계속 "이미 재인코딩"으로 판정되게 함
* **(예정) 향후 비절약(변환/교정) 인코딩 시나리오 확장** (2026-11-27 사용자 확정, `GatePurpose.TRANSFORM` + 결정 33 자동 품질 조절 + 폭증 상한 구조 위에 순차 구현)
  * **인터레이스 해제(Deinterlace)**: 옛 캠코더/TV 녹화물(`.ts`, `.m2ts`, `.mpg`)의 가로 빗살 무늬를 제거함. 현재는 `SKIPPED(인터레이스)`로 건너뛰지만, `yadif`/`bwdif` 필터를 적용한 변환 우선 인코딩으로 복원함(실제 필드 구조 탐지 및 프로그레시브 오탐 방지 포함)
  * **회전 메타데이터 구워 넣기(`rotate=90/270`) 및 비정방 픽셀(SAR) 정규화**: 세로 촬영 회전 태그나 `SAR != 1:1` 영상이 일부 TV/플레이어/편집기에서 눕거나 찌그러지는 문제를 교정함. 픽셀을 실제로 회전/정규화하고 회전 메타데이터를 초기화한 뒤 변환 우선으로 배치함
  * **가변 프레임(VFR) -> 고정 프레임(CFR) 변환 및 고프레임(120fps) 제한**: 스마트폰/OBS 녹화물의 가변 프레임으로 인한 편집기 오디오 싱크 밀림과 구형 기기의 고프레임 끊김을 해소함. 목표 고정 FPS로 변환하며, 정상 CFR/표준 FPS 영상은 건드리지 않고 사용자가 지정하거나 기준을 초과한 영상에만 적용함
  * **색공간/비트심도 호환 변환(`HDR -> SDR` 톤매핑, 10비트 / `4:4:4` -> 8비트 `4:2:0`)**: 구형 TV/플레이어에서 10비트, `4:4:4` 화면 녹화, HDR 영상이 검은 화면이나 물 빠진 색으로 재생되는 문제를 해결함. 기본 HDR 보존 불변식은 유지하고, 사용자가 호환 변환을 명시 선택하고 색 변화 경고를 확인한 영상에만 톤매핑/픽셀 형식 변환을 수행함
  * **오디오/자막 호환 정리 및 볼륨 정규화**: `DTS`/`AC3`/`Opus` 무음 문제(`AAC` 변환), 불필요한 다국어 오디오/자막 트랙 정리, 소리가 너무 작거나 큰 영상의 라우드니스(EBU R128) 평준화를 지원함. 비디오 스트림은 재압축 없이 `-c:v copy` 무손실 유지를 우선해 화질 손실과 용량 증가를 피함
  * **손상된 타임스탬프/인덱스 복구 및 앞뒤 구간 자르기**: 구간 이동(시크) 먹통, 재생 끝부분 멈춤, 앞뒤 광고/무음 구간 제거를 처리함. 무손실 리먹스(`-c copy`)와 키프레임 단위 절단을 우선하고, 타임스탬프 손상이 심하거나 정밀 컷이 필요한 경우에만 변환 우선 재인코딩으로 전환함
  * **개인정보 메타데이터 제거**: 외부 공유 전 촬영 GPS 위치, 기기 모델, 생성 도구 태그를 삭제함. 비디오/오디오 재압축 없이 `-map_metadata -1` 무손실 리먹스로 처리하고(필요 시 회전/재인코딩 태그 등 필수 메타만 선별 유지), 비파괴 `.part` 교체 원칙을 그대로 따름
  * **절대 용량 상한 맞추기**: 메신저/웹 업로드 제한(예: 25MB, 100MB 이하)을 통과하도록 목표 용량에 맞춰 인코딩함. 오디오 비트레이트를 뺀 가용 비디오 비트레이트를 산출해 2패스 또는 품질값 이진 탐색으로 상한 이하 결과를 보장함(기존 `SAVING`/`TRANSFORM`과 별도 목표 용량 모드로 분리)

## 3. 실행 성능

* **(보류) 파일 목록 중복 수집 제거**: 시작 복원(`resolve_restore_keyframe_mode`), 대상 수 계산(`count_pending_files`), 분석(`probe_directory_with_store`)이 각각 전체 목록을 다시 읽음. 한 번 수집한 목록을 공유하면 되지만, 목록 한 번 조회가 15,000개 기준 약 30ms라 목표 안이므로 체감 지연이 확인될 때 진행
  * 제외한 가설: 취소 가능 pool의 `wait` 루프, 분석 DB 조회와 쓰기는 병목이 아님(측정 완료)

* **(보류) `PyAV`(`av`) 인프로세스 연동**: 외부 `ffprobe.exe` 스폰 비용(파일당 약 20ms) 제거 검토. 키프레임 측정이 메타데이터와 단일 ffprobe 호출로 통합되어 파일당 호출이 1회가 되었으므로 우선순위가 낮음

* **(예정) 외장 HDD 지문 병렬화 측정**: 지문 계산의 기본 작업 수(코어 + 4)가 외장 HDD(USB 브리지, 판별 `UNKNOWN`)에서 순차보다 느린지 확인. 새 폴더의 합성 파일로 순차와 병렬을 비교하고 기존 미디어는 읽지 않음. 느리면 `UNKNOWN` 장치의 지문 작업 수를 1로 제한
  * 측정 안전 규칙(사용자 지시): 사용자 미디어가 든 드라이브이므로 파일 손실 금지. 신규 폴더 하나에서만 쓰고, 삭제는 기록한 파일만, 기존 내용은 열거, 읽기, ffprobe 금지. 드라이브 문자와 장치 정보는 코드, 문서, 커밋에 쓰지 않고 실행 인자로만 전달
* **(예정) 네트워크 드라이브 동시 실행 상한 확정**: 이전에는 제한이 없었으나 CPU 기준 절반으로 제한하도록 바뀌었고 측정하지 않음. 측정 후 유지 또는 `None`으로 되돌림을 결정
* **(예정) 저장 장치 상한 정책 실효성 검토**: HDD와 SSD 상한이 모두 `None`이라 대기열 구조는 작동하지만 제한 효과는 없음. 측정 결과로 정책 값을 정하거나 구조를 단순화
  * 기준 결정(2026-11-17 사용자 승인): HDD 동시 실행 수는 장치 종류별 정책 상수로 두고 값은 실측으로 정함(`max_workers` 정수 하드코딩 금지는 PC 사양 고정 금지로 해석). 판별 실패(`UNKNOWN`)는 기존 기본값 유지. 사용자 직접 지정 설정은 1차에 추가하지 않고 판별 결과를 로그로만 표시. 판별은 Windows만이고 그 외 OS는 `UNKNOWN`
* **(선택) 지문 계산 취소 지원**: `_fingerprints_for`가 배치 전체를 끝까지 실행해 취소 요청 후에도 대기함. 배치 단위로 취소 플래그를 확인
* **(예정) 화질 분석 고속화 후보**: 12.43절 단계별 분해(17편 140초: 스캔 16%, SSIM 39%, VMAF 45%) 기준. 판정이 바뀌지 않는 후보만 둠
  * 여백 스캔 픽셀 판정을 프로세스 풀에 지점마다 기다리지 않고 동시에 맡김(4K 9지점 판정 약 1.5초가 스캔의 2/3). 풀 전달 비용은 구현 뒤 재측정
  * 제외: VMAF 스레드 수 4/8/16과 코어 수 맞춤(영상 4개 x 5스레드)은 시험했고 영상 1편, 영상 4개 동시 모두 이득이 산포 안이라 없음(12.43절)
  * 보류: SSIM과 VMAF의 같은 구간 이중 디코딩 합치기(최대 약 18초, 구조 복잡), 4K HEVC 폰 영상만 `cuda` 디코딩(약 10초 단축, 다른 4K는 느려짐)
* **(보류) 프레임 스캔의 GIL 점유로 인한 화면 멈춤**: 개발자 모드 멈춤 기록 조사(2026-12-09)에서 0.5~0.7초 멈춤의 GIL 보유자가 화질 분석 프레임 스캔 워커(`frame_scan.py`의 `_row_stats`, `_median_deviation`, `_column_stats`)로 외부 덤프에서 두 번 확인됨(`py-spy dump`, `active+gil`). 순수 파이썬 계산 스레드 3개가 돌면 화면 스레드의 GIL 되받기가 중앙값 14.8ms에서 45.8ms(최대 378ms)로 늘어남(시뮬레이션)
  * 덮어둔 이유(사용자 판단): 최대 0.7초이고 개발자 모드를 끈 사용에는 지장이 없음. 앞서 보인 2~8초 멈춤은 이후 4회 시험에서 재현되지 않았고 같은 원인이라는 직접 증거도 없음
  * 제외: `sys.setswitchinterval` 조정(0.2ms에서 계산 처리량이 약 8분의 1, 1ms는 지연 개선 없음)
  * 다시 열 조건: 개발자 모드를 끈 상태에서 화질 분석이나 인코딩 중 화면이 체감될 만큼 버벅일 때, 또는 `scripts/stall_native_dump.py`로 1초 넘는 멈춤의 GIL 보유자가 `frame_scan`으로 다시 잡힐 때
  * 후보(먼저): `numpy`로 평면 전체를 한 번에 계산(큰 배열 연산은 GIL을 놓음, 속도도 개선 기대). 의존성 추가와 파이썬 버전 변경은 사용자가 허용함. 행 하나씩 부르면 호출 비용만 늘므로 평면 단위 계산이 전제이고, 여백과 자막 판정이 임계값에 민감하므로 `_ref/clips` 18개와 합성 5종(5a-1 표본)으로 기존 결과와 대조하고 달라지면 캐시 버전을 올림
  * 후보(다음): 프레임 스캔을 프로세스 풀로 분리(취소, 캐시, 진행 보고 경로 재설계)
  * 진단 도구: `VIDEO_SCRIPTS_STALL_BEAT_FILE`을 준 앱과 `python scripts/stall_native_dump.py --beat-file <파일> --out <폴더>`
* **(선택) 시작 직후 설정창 미리 만들기 멈춤**: 앱 시작 때 설정창을 보이지 않게 미리 만드는 동안(`dialog_coordinator.py`의 `prewarm_settings_dialog`) 화면 스레드가 0.5~0.6초 멈춤. 2026-12-09 멈춤 기록에서 반복 확인됨. 위 프레임 스캔과 달리 화면 스레드가 직접 일하는 시간이라 인코딩과 무관함. 기록된 위치는 단축키 설정 패널에 스타일을 다시 입히는 구간(`shortcut_row.py`)
* **(예정) 화질 기준값 상한 36 확대 뒤 검증과 저화질 보호 값 한도**: 상한을 30에서 36으로 올림(2026-12-05 사용자 결정, `419ac2b`). 30을 넘는 구간은 측정하지 않음
  * 측정 완료(2026-12-05, 12.44절): hevc_nvenc 34/38/42에서 평균 VMAF 90.7/85.2/77.7, 최악 영상 82.3/72.5/59.6. 36 유지가 타당하고 38 이상 확대 근거는 없음. 보호 값 42는 과해 보여 절대 상한 40 또는 `protect_cq_delta_max` 기본 하향을 사용자 결정으로 남김(사람 확인 항목 기록)
  * 저화질 보호 값은 `protect_cq_continuous`가 기준값에 최대 `protect_cq_delta_max`(기본 6.0, 설정 0~15)를 더하고 절대 상한이 없어 기준값 36에서 최대 42가 됨(코드 확인 `evaluator.py` 154행, `quality_target.py` 213행). 42 지점 측정 결과로 보호 한도를 줄일지 정함
* **(보류) 콜드 캐시 GUI 멈춤 측정**: 목표 검증은 웜 캐시와 빈 파일 기준이며, 재부팅 후 실제 파일 기준 측정은 하지 않음

## 4. CUI / CLI 사용성 (보류)

* **(보류) 터미널 가로 폭(80~120칸) 대응 컴팩트 뷰** ([`cui_printer.py`](src/cui/cui_printer.py))
  * `view: Literal["compact", "full"]` 프리셋: `compact`에서 `너비`, `높이`를 `해상도`로 통합하고 보조 열(`회전`, `FPS`, `길이`, `예상 용량`)과 구분선 생략 검토
  * `shutil.get_terminal_size()` 기반 남은 폭 계산으로 파일명 표시 너비 자동 조절(상한 `config.cui.filename_maxlen`)

## 5. 표준화 잔여

* **(예정) 용어 전체 점검: 영어 표기와 한국어 현지화 수위 검토**
  * 모든 구현이 끝난 뒤 용어만 따로 점검할 때 결정(사용자 요청 2026-12-05). 점검 항목은 아래 네 가지
  * 알고리즘 이름: `크기 조절 방식` 선택지와 `확대 표시 방식` 항목의 알고리즘 이름(쌍선형, 쌍삼차, 최근접, 란초스 등)을 `Bilinear`, `Bicubic`, `Nearest Neighbor`, `Lanczos`처럼 영어로 바꿀지. 현재 `bicubic`과 `bicublin`이 둘 다 `쌍삼차`로 표기되는 문제도 이때 함께 해결
  * 영어 표기가 더 적절한 모든 곳: 알고리즘뿐 아니라 업계에서 영어로 통용되는 용어(코덱, 지표, 인코딩 설정 이름 등)를 전수 조사해, 한국어로 옮긴 말이 오히려 낯선 곳을 찾아 영어 또는 영어 병기로 바꿀지
  * 과한 현지화 점검: 순화하거나 새로 지은 한국어 용어가 실제 사용자(영상 작업자, 일반 사용자)에게 자연스러운지, 어색한 번역투나 "북한 문화어" 같은 인상을 주는 말은 없는지. 사용자가 이미 아는 영어 용어는 되살림
  * 용어 사전(도움말 용어 사전 탭, [`glossary_data.py`](src/gui/help/glossary_data.py))에 영어 병기를 넣을지. 표제어는 한국어 표준어를 유지하고 영어 원어를 괄호로 병기하거나 검색어로 쓰는 안을 비교
* **(추후) 다국어(i18n) 대비 카탈로그**
  * [`models.py`](src/core/models.py)(`QualityZone`, `SmartAction`), [`file_manager.py`](src/core/analysis/file_manager.py) 경고 등에서 한국어 직결을 제거하고 식별자/코드와 파라미터를 반환
  * GUI(`PyQt6`), CUI, Jupyter 겸용 순수 파이썬 `gettext(.po/.mo)` 또는 `locales/*.json` + `t(key, **params)`로 [`messages.py`](src/core/messages.py) 확장
  * `unittest`에서 기준 언어(`ko`)와 추가 언어팩 간 키, 플레이스홀더(`{count}`, `{kbps}` 등) 일치 검증
  * 도입 시 메시지 키 네이밍을 `gui.label.*`, `cui.header.*`(짧은 명사구)와 `tooltip.*`, `desc.*`, `error.*`, `cui.report.*`(존댓말 문장)로 분리

* **(선택) `call_later` 규칙 예외 후보 확인**(2026-12-09): [`exception_rule_row.py`](src/gui/dialogs/exception_rule_row.py)의 `_schedule_focus`가 `QTimer.singleShot(0, self._focus_edit)`를 씀. 지연 호출은 `call_later`로 창 수명에 묶는다는 전역 규칙(`AGENTS.md` 2절)과 어긋나는지 읽어 보고, 어긋나면 `call_later`로 바꾸거나 예외 사유를 주석으로 남김

## 6. 구조 개편 (모듈 크기)

> `scripts/verify_module_size.py`가 소프트 상한(500줄) 초과와 화이트리스트 기록 대비 증가를 보고하는 모듈입니다. 정확한 줄 수는 스크립트 출력을 기준으로 하고 문서에는 적지 않습니다. 하드 상한은 1000줄입니다.

### 6.1. 우선 분리 대상

* **(예정) 표와 뷰**: [`video_table_view.py`](src/gui/table/video_table_view.py), [`table_model.py`](src/gui/table/table_model.py), [`table_grouping.py`](src/gui/table/table_grouping.py)는 1000줄 하드 상한에 근접해 있으며 예외 등재를 두지 않음(`X4-a-D6`). 해당 파일을 수정할 일이 생기면 먼저 열 폭 관리, 스크롤 복원, 상태 열 조회, 프록시 경계 단위로 분리한 뒤 기능 변경을 넣음
* **(예정) 메인 창 배선**: [`main_window.py`](src/gui/main_window.py)는 기능을 더하기 전에 먼저 분리. 미리 보기 배선, 설정 반영 핸들러, 표 상태 동기화 연결을 별도 컨트롤러로 이동 검토
  * 분리 보류 사유(2026-11-16): 설정, 튜너, 도움말 핸들러가 `_session`, `_tasks`, `_app_state`, `dialogs` 등 MainWindow 비공개 속성에 의존. 옮기면 비공개 접근이 모듈 경계를 넘거나 테스트 참조(`open_tuner`, `_on_criteria_changed` 등)를 함께 고쳐야 함
  * [`window_layout.py`](src/gui/window_layout.py)는 필터바 배선, 표 표시, 묶기 연결이 섞여 같은 문제를 공유(2026-11-25 정기 리뷰). 표 표시와 묶기 연결을 별도 모듈로 분리하는 안을 다음 GUI 작업 착수 전에 검토
* **(예정) 컨트롤러**: [`session_controller.py`](src/gui/controllers/session_controller.py)는 초기 상태 로드, 저장 지연, 직접 지정 DB 저장, 미리 보기 음량, 재평가 위임이 혼재. [`data_cleanup_controller.py`](src/gui/controllers/data_cleanup_controller.py)는 화면과 설정 초기화가 서비스 연결과 함께 있고, [`frame_analysis_controller.py`](src/gui/controllers/frame_analysis_controller.py)는 하드 상한에 가까움. 화면 조립과 서비스 위임을 나누는 경계를 정함

### 6.2. 화면 조립 모듈

* **(선택) 사용자 작업 단위 분리**: [`settings_dialog.py`](src/gui/settings/settings_dialog.py), [`encode_progress_window.py`](src/gui/dialogs/encode_progress_window.py), [`encode_progress_card.py`](src/gui/dialogs/encode_progress_card.py), [`encode_progress_panels.py`](src/gui/dialogs/encode_progress_panels.py), [`frame_compare_view.py`](src/gui/dialogs/frame_compare_view.py), [`video_preview_window.py`](src/gui/preview/video_preview_window.py), [`header_bar.py`](src/gui/widgets/header_bar.py), [`table_columns.py`](src/gui/table/table_columns.py): 소프트 상한 초과 보고 대상. 탭, 카드, 패널 등 사용자 동작 영역 단위로 위젯을 나눌 수 있는지 검토

### 6.3. 서비스와 코어 실행 모듈

* **(선택) 실행 흐름, 캐시, IO 분리**: [`sample_tuner_service.py`](src/service/sample_tuner_service.py), [`frame_analysis_service.py`](src/service/frame_analysis_service.py), [`analysis_store.py`](src/service/analysis_store.py), [`analysis_probe.py`](src/service/analysis_probe.py), [`encode_service.py`](src/service/encode/encode_service.py), [`encode_history.py`](src/service/encode/encode_history.py), [`state_codec.py`](src/core/settings/state_codec.py), [`frame_analysis.py`](src/core/analysis/frame_analysis.py), [`frame_analysis_runner.py`](src/core/analysis/frame_analysis_runner.py), [`frame_scan.py`](src/core/analysis/frame_scan.py), [`frame_compare.py`](src/core/analysis/frame_compare.py), [`prober.py`](src/core/analysis/prober.py), [`cui_printer.py`](src/cui/cui_printer.py)는 실행 흐름, 캐시, IO가 한 모듈에 섞였는지 보고 분리 여부 결정. `scripts/`의 실측 도구는 단일 목적 스크립트라 손대지 않음

### 6.4. 화이트리스트와 의존 방향

* **(보류) [`glossary_data.py`](src/gui/help/glossary_data.py)**: 선언 데이터(용어 항목만 담고 로직 없음)로 화이트리스트에 있으나 기록한 값 대비 증가가 20% 허용선을 넘어 스크립트가 경고. 기록 갱신이나 항목 분리는 사용자 승인으로만 수행
* **(보류) [`config.py`](src/core/config.py)**: 설정 스키마(기본값, 파싱, 직렬화)라는 단일 책임으로 화이트리스트에 있으나 기록한 값 대비 증가가 20% 허용선을 넘어 스크립트가 경고. 기록 갱신이나 섹션 분리는 사용자 승인으로만 수행
* **(예정) [`messages.py`](src/core/messages.py)의 영역 역참조**: core 바로 아래 기반 모듈인 `messages.py`가 [`storage_probe.py`](src/core/analysis/storage_probe.py)의 저장 장치 타입(`StorageKind`, `StorageInfo`, `BUS_TYPE_USB`)을 참조해 core 직속과 `core/analysis`가 서로 의존. 저장 장치 문구를 analysis로 옮기거나 타입을 직속으로 옮겨 해소(코드 수정 필요). 그 부분을 수정할 때 함께 정리
* **(선택) 프로덕션 코드가 쓰지 않는 메서드 정리**: `get_rotate_type`, `register_numeric_bucket_builder`, `log_history`, `effective_headers`는 `src`에서 정의 외 사용이 없고 테스트에서만 씀(2026-11-21 확인). 긴 함수 `build_stylesheet`, `build_cli_parser`는 보고만 하고 손대지 않음

### 6.5. 인메모리 캐시

* **(예정) 인메모리 캐시(`CacheRegistry`, `TableCache`) 전면 리팩터링**: 영구 SQLite 캐시([`analysis_store.py`](src/service/analysis_store.py)) 도입 이후 다중 폴더 전역 딕셔너리 캐시의 실효성이 줄고, 재평가 경로의 디스크 I/O 분리가 미완인 구조를 단일 스냅샷 기반으로 전면 개편
  * 현황과 문제점:
    * [`cache.py`](src/service/cache.py)의 `CacheRegistry._caches`는 폴더를 전환할 때마다 상한 없이 메모리에 쌓여 명시적 무효화 전까지 해제되지 않음(GUI는 폴더 전환 시 화면을 비우므로 다중 폴더 캐시 체감 이점이 거의 없음)
    * [`classifier_service.py`](src/service/classifier_service.py)의 `cached_report_job`은 `VideoProps`만 메모리에서 읽고, 매 재평가마다 `_resolve_encoded_evidence_for`(이력 DB 열기, 지문 매칭)와 `_resolve_active_frames_for`(화질 분석 DB 열기, 전체 영상 `os.stat` 반복)를 디스크에서 다시 실행해 설정 슬라이더 조작 시 완전한 0-I/O 재평가가 되지 않음
    * [`task_runner.py`](src/gui/controllers/task_runner.py)가 전역 싱글턴 `DEFAULT_CACHE_REGISTRY.invalidate()`를 직접 호출하는 등 세션 상태와 전역 레지스트리 결합이 남아 있음
  * 리팩터링 목표:
    * 전역 다중 폴더 `CacheRegistry` / `DEFAULT_CACHE_REGISTRY`를 제거(또는 세션 소유 단일 슬롯으로 대체)하고, `ClassifierSession` / `VideoClassifierService`가 **현재 작업 폴더 1개의 통합 스냅샷**(`VideoProps` 목록, `DirSignature`, `legacy_names`, `renamed_pairs` + 화질 분석 결과 맵 + 재인코딩 이력 매칭 결과)만 보유하도록 단순화
    * 폴더 전환 시 이전 폴더의 메모리 스냅샷을 즉시 해제하고, 이전 분석 결과 복원은 영구 `AnalysisStore`(`video_cache.sqlite3`)에 일임
    * 화질 분석 완료, 여백 제외 토글, 재인코딩 완료, 외부 변경 감지가 일어날 때만 스냅샷의 `active_frames` / `encoded_evidence`를 증분 갱신하여 설정 변경, 예외 규칙, 출력 해상도 직접 지정, `Ctrl+Z` 재평가를 완전한 0-I/O 인메모리 연산으로 전환
    * [`external_resync.py`](src/gui/controllers/external_resync.py)의 `prune_missing`, `TaskRunner.clear_analysis_cache`, 노트북 파사드(`src/classifier.py`)와 관련 테스트 일괄 정리

## 7. 테스트 대응, 함수 실행 예외 줄이기

> `scripts/test_coverage_exceptions.json`의 예외 항목(기준선 234건: 대응 테스트 없는 모듈 112, 미실행 함수 120, 실행 여부 불안정 함수 2)을 0으로 줄이는 장기 과제입니다. `check.ps1`이 실행할 때마다 진행률을 출력하고, 항목이 있는 모듈을 수정할 때는 그 항목을 같은 커밋에서 해소합니다(`AGENTS.md` 3절). 남은 개수와 진행률은 스크립트 출력을 기준으로 하고 문서에는 숫자를 적지 않습니다.

* **(예정) 비GUI 미실행 함수**: 항목마다 테스트 추가, 호출처 없는 죽은 코드 삭제(`classifier.py`의 `set_*` 7개, `SummaryReport.unmeasured_keyframe_count`, `VideoClassifierService.registry`와 `invalidate_cache` 후보), 외부 프로세스와 OS 호출 기본 구현(`encode_ports`, `power_state`, `EncodeProcess.set_priority`)은 가짜 주입 지점을 통한 테스트 또는 사용자 승인 아래 분류 중에서 결정
* **(예정) 대응 테스트 없는 비GUI 모듈**: `file_fingerprint.py`, `downscale_resolver.py`, `encode_ports.py` 등. 모듈 단위로 `tests/<경로>/test_<모듈>.py` 추가
* **(추후) GUI 모듈과 함수**: 영역 단위(메뉴, 설정, 표, 미리 보기, 컨트롤러)로 나눠 진행. 사용자 동작 경로(메뉴, 단축키, 미리 보기)를 우선
* **(추후) `video_table_view.py`, `table_model.py` 분리**: 5b-2b에서 미룸. 선택 기록과 마우스 드래그 처리는 뷰의 비공개 상태에 의존하므로 Protocol 설계 후 분리. `table_model.py`는 상태 열 조회 코드가 후보
* **(추후) 종료 예약 취소 뒤 빈 작업자 대기**: `77b981e`는 예약 중 건너뛴 대기 영상을 그 회차의 모든 항목이 끝난 뒤 다시 넣음. 예약 중 한 작업자가 비었고 다른 작업자의 영상이 길면, 취소 뒤에도 그 영상이 끝날 때까지 빈 작업자가 놀음. 취소 시점에 건너뛴 항목을 바로 다시 넣는 방식 검토. 회차가 끝난 직후 취소하면 배치가 대기 항목을 남기고 끝나는 좁은 구간도 함께 확인
* **(추후) 진행 창 후속(5c 편차, 2026-11-20 결정)**: 디코딩 방식 표시(진행 이벤트에 값 추가 필요), 순간 최고 비트레이트 수치. 세부 화면 조정: 최소 크기(380x440)에서 카드 수치 잘림, 결과 표 높이 조절 사용감, 그래프 라벨 겹침, 튀는 값이 크면 선이 아래로 눌리는 축 범위, 탭 디자인 세부
* **(추후) 재평가 취소 신호**: 창 종료 때 `ReportEvaluator.shutdown`이 진행 중 재평가를 시간 제한 없이 기다림(`7f9cc64`). 영상이 아주 많은 폴더에서는 창 닫기가 몇 초 멈출 수 있음. 재평가 작업에 취소 신호(`threading.Event`)를 넘겨 창 종료 때 중단하고 연결을 닫는 방식 검토
* **(추후) FFmpeg 능력 확인 캐시**: 재인코딩 시작 조건의 FFmpeg 확인은 실행 파일 경로별로 앱 실행 중 한 번만 함(`EncodeCoordinator`). 경로를 비운 채(PATH) 실행 중 FFmpeg를 설치하면 재시작해야 반영됨. 설정 탭 FFmpeg 상태 새로 고침과 캐시를 맞출지 검토
* **(추후) `check.ps1` 병렬 실행의 1초 타임아웃 간헐 실패**: `tests.tools.test_check_runner`의 `test_fault_timeout_dumps_stack_inside_shard`가 병렬 검사에서 가끔 실패하고 단독 실행은 통과(2026-11-19). 2026-11-20 구현 작업 중 병렬 검증에서 두 번 더 실패했고 단독 실행과 재실행은 통과(테스트 대응 예외 항목에는 추가하지 않음). 원인 미조사
* **(본격 진행 예정) `check.ps1` 병렬 실행의 팝오버 Enter 테스트 간헐 실패**: `tests.gui.dialogs.test_exception_rules_dialog`의 `ExceptionRulesPopoverTests.test_acceptance_enter_keeps_popover_open`이 병렬 검사에서 `dlg.completer.is_open`이 거짓으로 실패하고 단독 실행과 재실행은 통과(2026-12-05, 하루 두 번). 타이머나 포커스 시점에 기대는 것으로 추정(미조사). 함수를 직접 호출하거나 타이머를 직접 발동하는 결정적 테스트로 고칠 후보. 2026-12-06 표 복원 테스트(`tests.gui.table.test_table_top_restore`의 `test_saved_file_stays_on_top_after_the_analysis_report_rebuilds_rows`)도 워커 두 개가 도는 부하에서 한 번 실패하고 단독 실행은 통과했으므로 같은 묶음으로 조사해, 병렬 부하에서 깨지는 시점 의존 테스트를 결정적으로 고침(사용자 결정 2026-12-06)
* **(추후) 실행 여부가 실행마다 달라지는 함수(남은 1건)**: 타이머로 호출되는 함수라 테스트가 타이머 시점에 기대고 있어 간헐적으로 실행되지 않음. 임시로 불안정 목록(`nondeterministic_functions`)에 두었고, 목표는 테스트가 함수를 직접 호출하거나 타이머를 직접 발동해 결정적으로 만든 뒤 목록에서 지우는 것
  * [`SessionCoordinator.flush_pending_selection`](src/gui/controllers/session_controller.py): 선택 저장 디바운스 단발 타이머(`FILTER_PERSIST_DEBOUNCE_MS`)의 timeout 슬롯. 타이머가 만료되기 전에 테스트가 끝나면 실행되지 않음(측정 중 1회 확인)
* **(선택) `6b` 전수 점검 이관 목록(2026-12-03, `docs/plans/done/direct-encoding/REVIEW_6B.md` 7.1.1절)**:
  * **테스트 공백**: `P1-D1`/`P1-D3`(지문, `excluded_dirnames`), `P2-D5`/`P2-D6`(`baseline_cq` 경계, 정책 우선순위), `P3-A-D6`/`P3-A-D7`(취소 중 CPU 재시도 금지, 절전, 메타데이터/색 인자), `P4-B-D1`(SSIM 캐시 복원), `P5-C-D4`(BMP 폴백 반대 순서), `P6-A-D10`(4판 미적중), `P6-B-D8`(도움말/CUI), `X1-a-D2`/`D5`/`D6`, `X1-b-D2`/`D3`/`D5`, `X2-a-D5`/`D7`~`D9`, `X2-b-D7`/`D8`, `X3-a-D3`, `X3-b-D8`, `X4-a-D1`~`D3`/`D7`, `X4-c-D6`
  * **미사용 코드/상수**: `designations_backup.py` 프로덕션 호출처 없음(`X1-b-D4`), `compare_natural_order`/`compare_natural_tokens`(`X1-a-D6`), `on_frame_analysis_selected`/`all` 미사용 콜백(`X2-a-D6`), `CARD_BORDER_PX`(`X2-a-D8`), `btn_clear_col_filters`/`set_column_filter_count`(`X3-a-D8`), 미사용 팔레트 토큰 6개(`X3-b-D2`), 미참조 번들 SVG `search-dark.svg`/`search-light.svg`(`X3-b-D3`), `PendingQueueList._palette`(`X4-b-D13`)
  * **낡은 주석, 중복 정의**: 기준값 이중 정의(`P4-A-D1`), `sample_points.py` 4단계 보정 주석(`P4-A-D2`), `encode_sample_predict.py` 폐기 배수 주석과 단위 상수 중복(`P4-A-D3`), `BEGIN IMMEDIATE` 중복(`X1-b-D6`), `"separate_output"` 리터럴(`X4-b-D6`), 문구 내 상수 직접 기재(`X4-c-D5`), `PreviewKeyRouter` 분기 중복(`X4-c-D7`), `column_sizing.py` 모듈 독스트링 확인(`X4-a-DD2`)
  * **현행 유지 결정**: 명령 기록 표 영상 열 더블클릭은 명령 복사 유지(`X4-b-D11`)
  * **사용자 실기 확인**(2026-12-03, `6b` 보고서 4절에서 모음. 오프스크린 테스트는 한글이 네모로 그려지고 실제 OS, 장치 동작을 못 보므로 사람이 확인. 항목 뒤 괄호는 근거 보고서이며 원문은 브리지 `queue/refs/review-6b/<세션>.md`. 시료는 사본이나 임시 폴더 영상을 쓰고 실제 `data/*`와 원본은 건드리지 않음. 하나라도 어긋나면 어긋난 모습을 적어 `low` 이상으로 새로 등록)
    * **A. 두 테마 가독성**(설정에서 다크, 라이트, 시스템을 차례로 바꿔 각각 확인. 기대: 글자가 배경과 구별되고 잘리거나 겹치지 않음)
      - [ ] 메인 창: 필터 바를 3단계로 접어 보기, 헤더 버튼, 하단 바, 대시보드 카드, 팝업 문구에서 글자 잘림 없음(`X3-a`)
      - [ ] 대비를 올린 8곳(선택 배경, 예외 강조, 오류 배지, 준비 완료 배지, 비트레이트 그래프 선과 해치, 진행 막대 글자 두 영역, 단축키 안내 팝오버 HUD)이 읽힘(`X3-a`, `X3-b-D1`)
      - [ ] 비정상 종료 안내 막대가 줄바꿈되며 읽힘(`X2-a`)
      - [ ] 메뉴 아이콘 색, 체크 표시, 파일 대화상자 글자색, 제목 표시줄이 테마와 맞음(`X2-a`)
      - [ ] 인코딩 창을 연 채 테마를 바꾼 뒤 진행 카드의 일시중지, 중지, 범례 아이콘 색이 맞음. 안 맞으면 `X4-b-D1` 재현(`X4-b`)
      - [ ] 인코딩 창 최소 크기에서 진행 카드와 그래프가 잘리거나 선이 겹치지 않음(`P3-B`)
      - [ ] 도움말 4탭(프로그램 안내, 판정 원리, 고급 활용, 용어 사전)에서 수식과 표 줄바꿈이 깨지지 않고 앵커 이동 위치가 맞음(`P6-B`)
      - [ ] 미리 보기와 비교 단일 창에서 왕복해도 창 순서가 맞고 좁은 폭에서 잘림 없음(`P5-C`)
      - [ ] 잘림 알약, 정보 표시 글자와 미리 보기 설정 팝업이 읽힘(`X4-c`)
    * **B. 화면 배치와 입력**
      - [ ] 150%, 200% 배율에서 비교와 미리 보기 화면이 1:1 물리 픽셀로 보임(`P4-B-D3`)
      - [ ] 모니터 둘 이상에서 단축키 안내 팝오버와 분석 모드 팝업이 창이 있는 모니터 안에 뜸(`X3-a-D4`)
      - [ ] 분석 모드 팝업과 접힌 상단 영역 팝업을 Tab, Enter, Space로 조작할 수 있고 열릴 때 포커스 위치가 자연스러움. 스핀박스는 Tab 한 번에 한 칸씩 이동(`X3-a`)
      - [ ] 단축키 안내를 키보드만으로 열 수 있음. 못 열면 `X3-a` 호버 전용 지적 재현(`X3-a`)
      - [ ] 열 머리글에 마우스를 올리면 필터 버튼이 맞는 위치에 보이고, 재분석 중 블러 표현이 자연스러우며, 확인 아이콘, 여백 확인 경고 아이콘, 구간별 여백 차이 아이콘이 12px에서 겹쳐도 구별됨(`X4-a`)
      - [ ] 메인 창 메뉴, 푸터, 표에서 분류 이동, 복원 요소가 안 보임(`P1`)
      - [ ] 설정 창에 호환성 행이 없음(`E0-B`)
      - [ ] 예외 규칙 창: 자동완성 드롭다운이 입력 칸 옆에 뜨고, 스위치를 Tab과 Space로 켜고 끌 수 있음(`X4-b`, `X4-b-D18` 수정)
      - [ ] 판별 기준 스핀박스에 숫자를 직접 입력하면 입력 중에 값이 반영되고 재평가가 이상하지 않음(`X4-c`)
      - [ ] 여백 미리 보기를 편집하며 창 테두리를 끌어 크기를 바꿔도 손잡이 누름이 가로채이지 않음(`X4-c`)
    * **C. Windows 동작**
      - [ ] 절전 방지가 인코딩 중 켜지고 끝나면 풀림. 완료 후 절전, 종료의 카운트다운에서 취소, 0초 도달, 창 닫기가 각각 맞게 동작(`P3-A`, `X4-b`)
      - [ ] MP4, MOV 결과가 탐색기에서 태그와 별점을 보여주고, 그 영상을 재생 중일 때 배치해도 실패하지 않음(`P3-A`)
      - [ ] 재생 중인 영상의 이름 바꾸기와 삭제가 의도대로 막히거나 처리됨(`X2-a`)
      - [ ] 휴지통 없는 드라이브(USB 또는 네트워크 폴더 사본)에서 임시 파일 옮기기와 정리 창의 휴지통 이동, 영구 삭제 확인이 의도대로 동작. 원본은 보존(`P5-C`, `X2-b`, `X4-b`)
      - [ ] 큰 폴더에서 외부 변경 점검 중 창을 닫아도 충돌 없이 종료됨(`X2-a-D4`)
      - [ ] 복원 판정이 도는 중 다른 작업 폴더로 바꿔도 앞 폴더 결과가 섞이지 않음(`X2-b-D1`)
      - [ ] 교체 재시도 중 앱 종료와 파일 잠금 상황에서 비정상 종료가 없고 다음 실행에서 복구됨(`P3-B`)
      - [ ] FFmpeg가 없을 때 상태 표시와 하드웨어 실패 뒤 CPU 재시도 표시가 맞음(`P3-B`)
      - [ ] 소유 창이 사라진 뒤 미디어 소스 해제와 창 파괴에서 네이티브 크래시가 없음(`X4-c`)
      - [ ] 터미널로 실행했을 때 Qt 경고가 콘솔에 나옴(`X2-a-D3`)
      - [ ] 개발자 모드로 앱 두 개를 동시에 켜도 `dev.log` 순환에서 오류가 없음(`X3-b`)
      - [ ] 내보낸 CSV를 엑셀에서 열 때 한글이 깨지지 않고 `-`, `=`로 시작하는 파일명이 수식으로 읽히지 않음(`X4-b`)
    * **D. 인코더와 영상 처리**(`_ref` 표본 사본 사용)
      - [ ] NVENC로 10분 일시중지한 뒤 재개하면 정상 완료되고 남은 FFmpeg 프로세스가 없음(`P3-A`)
      - [ ] AV1 10비트 출력의 최종 스트림이 10비트이고 재생됨(`P5-B`)
      - [ ] PyAV 경로와 CLI 폴백의 활성 화면 결과가 같음. 회전 표시 휴대폰 영상의 활성 화면이 맞음. 20초 미만 로고 시작 영상이 검은 화면으로 잘못 크롭되지 않음(`P5-A`)
      - [ ] HDR 영상의 톤 매핑 측정이 되거나, `zscale`이 없으면 안내 문구가 나옴(`P5-A`)
      - [ ] libvmaf 없는 FFmpeg 빌드에서 화질 분석이 SSIM 대체로 끝남(`P4-A`)
      - [ ] 복잡한 패턴과 정적 패턴 합성 영상에서 품질값 탐색이 제한 횟수 안에 수렴하고 경과 시간이 합리적(`P6-A`)
      - [ ] 전후 비교에서 두 파일 고배속 재생이 동기화되고, 회전과 폴백 표본이 맞게 그려지며, 시점을 왕복 요청해도 화면 위치와 프레임이 일치하고, 열기 지연이 눈에 띄지 않음(`X4-b`, `X2-b`, `P5-C`)
    * **E. `E2E-1`에서 넘긴 것**
      - [ ] 미리 보기 잠금: 인코딩 중에도 미리 보기가 잠금 상태로 유지됨(`E2E-1`, `preview`)
      - [ ] 내장 창 재생 중 인코딩이 재생을 방해하지 않고 완료됨(`E2E-1`, `manual`)
    * **F. 근거 미확보(추정 금지)**: VR `sv3d` 감지의 실제 입력 표본, Meta Quest 3 디코딩 규격(`P4-A`, 12.17절에서 공식 문서와 합성 입력을 얻지 못함). 표본이나 문서가 생기면 확인

## 8. 메타 문서 자동 최신화

> 문서에 적은 숫자와 목록이 코드와 어긋나는 것을 줄이는 과제입니다. 경로, 링크, 점 경로는 이미 `test_metadata_sync`가 검사하므로 여기서는 나머지를 다룹니다.

* **(예정) 문서 숫자 검사**: 문서에 적은 줄 수나 개수가 실제와 크게 다르면 실패하는 검사를 `test_metadata_sync`에 추가. 숫자를 남기는 곳에만 필요
* **(예정) 규칙 구멍 메우기**: 문서 지도(`AGENTS.md` 0절)에는 TODO.md가 들어갔으므로 남은 것은 `sync` 스킬 문서 목록에 TODO.md를 넣고, AGENTS.md 7절의 "요청하지 않은 TODO.md 수정 금지"에 "관련 모듈을 고칠 때의 동기화는 예외"를 추가하는 일

> 보류: 책임 설명 문장과 완료 여부의 자동 판정은 정확도가 낮아 틀렸을 때 신뢰를 떨어뜨리므로 하지 않음. 큰 구조 변경 뒤 정기 점검으로 대신함

## 9. 계획서 큐 체계 (`docs/plans/`)

> 시간이 날 때 계획서를 하나씩 꺼내 처리하려고 2026-12-09에 만든 폴더 체계입니다(순서와 상태는 `docs/plans/INDEX.md`, 본문은 `docs/plans/<이름>/PLAN.md`). 첫 입주 계획은 `encode-history`이고, 기존 계획서 5개는 같은 날 `direct-encoding`(PLAN, HISTORY, MEASUREMENTS, REVIEW_6B)과 `video-engineering-policy`로 옮김(두 완료 계획은 2026-12-12 `docs/plans/done/`으로 이동)

* **(추후) `next-plan` 스킬 도입 검토** (2026-12-09 사용자 논의): 계획 처리 절차를 세션이 바뀌어도 같은 순서로 하게 하는 스킬. 지금은 만들지 않고 `encode-history` 하나를 폴더와 `INDEX.md`로 두세 번 돌려 본 뒤 그 경험을 옮김
  * 만들지 않는 이유: 스킬이 없어도 같은 일을 말로 지시하면 되므로 못 하는 것은 없음. 점검 항목이 실제로 무엇인지 쓰기 전에 스킬로 굳히면 틀린 절차가 굳음
  * 도입 효과: 세션이 바뀌어도 아래 점검이 빠지지 않게 함. 시안 필요 여부 확인, 모델 등급(Opus 필요, 불필요) 귀띔, 병합 뒤 `PLAN.md` 단계 상태와 `INDEX.md` 갱신
  * 역할 1, `다음 계획`: `INDEX.md`에서 `ready` 중 맨 위 계획을 고름 -> 막힌 이유, 결정 대기 항목, 시안, Opus 조사 필요 여부를 점검하고 필요하면 사용자에게 먼저 알림 -> 다음 단계를 `worker-brief` 스킬로 브리프로 만들어 브리지 큐에 넣음(브리프 본문에 계획 이름과 단계 번호를 적음) -> 병합 뒤 단계 상태와 `INDEX.md` 갱신
  * 역할 2, `계획 추가`: `docs/plans/TEMPLATE.md`를 복사해 `docs/plans/<이름>/PLAN.md`를 만들고 `INDEX.md`에 한 줄 추가, 문자 규칙(한글 외 ASCII 밖 문자 금지) 점검
  * 역할 경계: `docs/plans/`는 기능 단위의 결정과 순서, 브리지 `queue/`는 워커 브리프(단계 하나)를 맡고 두 층을 합치지 않음
  * 도입 조건: `encode-history`를 두세 번 처리해 점검 항목이 안정되었을 때, 또는 두 번째 계획이 `ready`가 되었을 때
  * 도입할 때 같이 할 일: 스킬 원본은 `.agents/skills/next-plan/SKILL.md`에 쓰고 `python scripts/sync_skills.py --write`로 사본 생성, `README.md` 스킬 표와 `ARCHITECTURE.md` 스킬 목록 갱신, `AGENTS.md` 0.1 문서 지도에 `docs/plans/INDEX.md` 추가(이 줄은 스킬 도입과 별개로 첫 커밋 때 넣어도 됨)
* **(선택) `INDEX.md` 정합성 검사**: `docs/plans/` 하위 폴더와 `INDEX.md` 표의 계획 이름이 어긋나거나 표의 링크가 끊기거나, 각 `PLAN.md` 머리말에 규칙 절, 승인 표, 단계표, 진행 기록 위치 줄이 없거나 `TEMPLATE.md` 뼈대 이후 계획의 0~8절 제목이 빠졌거나 적용 범위 경로가 존재하지 않으면 실패하는 검사를 `verify_hygiene.py`나 `test_metadata_sync`에 추가. 계획이 3개 이상 쌓여 표를 손으로 맞추기 번거로워질 때 도입
* **(추후) 계획 규칙 자동 안내 스크립트(`scripts/`에 신설)**: 변경 파일 목록과 `INDEX.md`의 적용 범위를 대조해 `check.ps1` 끝에 "이 변경은 계획 X 범위: 규칙 절 확인" 안내를 출력하고, 검토 담당도 병합 전에 같은 안내를 받게 함. 규칙에 ID와 적용 조건 태그(`gui`, `용어`, `실측`)를 붙이는 방안은 계획 규칙이 둘 이상의 계획에서 쌓인 뒤 검토. 지금은 `PLAN.md` 머리말의 위치 줄, `INDEX.md`의 적용 범위 열, 브리프의 `Plan:` 줄로 시작
* **(선택) 계획서 머리말 "문서 위치" 줄 형식 통일** (2026-12-09 사용자 논의): 지금 `encode-history`는 머리말 표의 한 행, `direct-encoding`과 `video-engineering-policy`는 `>` 인용문이라 형식이 다름. `TEMPLATE.md`에 줄 형식을 하나로 정하고 기존 두 계획도 맞춤. 위 `INDEX.md` 정합성 검사가 이 줄을 읽으려면 형식이 하나여야 하므로 그 검사보다 먼저 함
* **(선택) 단계표 상태 표기 정리** (2026-12-09 사용자 논의): 단계표 상태 값이 `미착수`처럼 백틱으로 감싸여 있어 `grep "| 미착수 |"`로 잡히지 않음. `INDEX.md` 상태 값과 같은 방식이라 일관은 되지만, 검사 스크립트나 자동 안내 스크립트를 만들 때 이 형식을 전제로 쓰거나 백틱을 뺄지 정함
