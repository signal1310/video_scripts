# 인코딩 정책

FFmpeg 능력 확인, 인코딩 계획, 품질 제어, 사후 검증과 비파괴 배치, 배치 실행, 태그와 이력, 진행/추적 로그, 인코딩 화면 연동을 다룬다.

- 수치는 설정 기본값 또는 코드 상수이며 설정 가능 항목은 `(설정)`으로 표시한다.
- 선정 이유 미확인 항목은 [마지막 절](#선정-이유-미확인-항목)에, 실측 근거와 기각 실험은 [실측 근거](calibration.md)에 둔다.
- 인접 문서: 판정 우선순위, 저화질 보호 상수, 결과 검사 목적 표, 용량 추정, 축소 규격/가드/최대 비트레이트는 [판정 정책](evaluation.md), 화질 분석/전후 비교는 [분석 정책](analysis.md), 설정 승계/데이터 정리는 [앱 데이터와 전역 UX](app-data-and-ux.md), 조작/단축키는 [사용 가이드](../user_guide.md).

## FFmpeg 능력 확인과 인코더 시험

- **현행 규칙**:
  - 최소 버전 `5.1`, 날짜형 빌드 `2023-02` 이후다. 버전 문자열이 없으면 차단하고 해석 불가 시 사유와 함께 허용한다. `libvmaf` 유무를 함께 확인하며 조회 제한은 10초다.
  - 인코더 가용성은 `-encoders` 목록이 아니라 `1280x720` 합성 입력(`lavfi testsrc2`) 1프레임 시험(제한 20초, 종료 코드 0만 통과, 데몬 스레드)으로 확인하고 `(실행 파일, 버전, 인코더)` 키로 캐시한다.
  - 시작 상태 우선순위: `분석 중 차단 -> 인코딩 중(진행 창) -> 대상 없음(기존 배치 시 결과 창) -> FFmpeg 불가 -> 시험 중 -> 인코더 불가 -> 시작 가능`.
  - 설정 인코딩 탭은 최초 표시, FFmpeg 경로 확정, 상태 배지 클릭(강제 재조회) 시 배경 스레드에서 `(프로브, 경로)` 공유 캐시와 세대 번호로 갱신한다(불가 시 고급 설정 펼침). 콤보박스는 시험 실패 인코더를 제외하되 현재 저장 값은 유지하며 시험 중 200ms 간격 재확인한다.
- **설계 근거와 기각 대안**:
  - 최소 `5.1`은 `-fps_mode` 기준이며, 720p 시험은 드라이버/장치에서 열리지 않는 HW 인코더를 거른다. 본 인코딩, 샘플 시험, VMAF, 능력 시험은 HW 옵션 호환, 트랙 보존, `psutil` 일시중지/강제 종료, 크래시 격리와 `libvmaf`(PyAV 휠 미포함) 때문에 외부 `ffmpeg.exe` CLI를 유지한다.
- **기준 코드**: `src/core/encode/`(`ffmpeg_capability.py`, `encoder_trial.py`, `encode_start_state.py`), `src/gui/settings/`(`execution_ffmpeg_probe.py`, `execution_sections.py`, `execution_status.py`)

## 인코딩 계획과 명령 생성

- **현행 규칙**:
  - **인코더 표**: 활성 6종과 보류 2종(`hevc_amf`, `hevc_qsv`)을 단일 표에 둔다. 판정/탐색은 기준(`hevc_nvenc`) 척도를 쓰고 명령 생성 시 `to_encoder_quality`로 매핑하며, 소수 인코더는 소수 그대로, 정수 인코더(`libsvtav1` 등)는 마지막에 반올림한다. 인자 변경 격리용 `ENCODE_ARGS_REVISION`(현재 0)을 기록한다.

| 인코더 | 계열/장치 | 품질 옵션(척도) | 기본 인자 | 10비트 프로필 |
|---|---|---|---|---|
| `hevc_nvenc` (기본) | HEVC/NVIDIA | `-cq:v` (0~51, 소수) | `-preset:v p4 -tune:v hq -rc vbr -profile:v main -level:v auto` | `main10` |
| `libx265` | HEVC/CPU | `-crf:v` (0~51, 소수) | `-preset:v medium` | `main10` |
| `h264_nvenc` | H.264/NVIDIA | `-cq:v` (0~51, 소수) | `-preset:v p4 -tune:v hq -rc vbr -profile:v high -level:v auto` | 8비트 |
| `libx264` | H.264/CPU | `-crf:v` (0~51, 소수) | `-preset:v medium` | 8비트 |
| `av1_nvenc` | AV1/NVIDIA | `-cq:v` (0~63, 소수) | `-preset:v p4 -tune:v hq -rc vbr -profile:v 0 -level:v auto` | `0` |
| `libsvtav1` | AV1/CPU | `-crf` (0~63, 정수) | `-preset:v 4` | 생략 |

  - **컨테이너**: 비트맵 자막이 있으면 설정과 무관하게 `.mkv`를 최우선 선택한다. 그 밖은 `항상 MP4` `(설정)`면 `.mp4`, `원본 형식 유지` `(설정, 기본)`면 표준 컨테이너이자 태그 가능 형식(`mp4`, `mov`, `mkv`)일 때만 유지하고 나머지는 `.mp4`다(HEVC/H.264 세 형식, AV1 `mp4`/`mkv`).
  - **스트림 매핑/제외**: 인코딩 직전 `ffprobe`로 `-map 0:<인덱스>`를 명시한다. 주 영상(커버 제외 첫 영상)만 인코딩하고 추가 영상과 데이터 스트림은 제외한다(주 영상 없음 `실패`, 인터레이스 `tt`/`bb`/`tb`/`bt` `건너뜀`). 커버(`attached_pic = 1`)는 `copy`+`-disposition attached_pic`로 유지하고 영상 옵션에 `:v:<출력 순번>`을 붙인다. 오디오는 `copy` 기본, 비호환만 `aac` 변환(MP4/MOV 허용 `aac`, `mp3`, `ac3`, `eac3`, `alac`, `mp2`; MKV 제외 `wmav1`, `wmav2`, `wmapro`, `wmavoice`). 텍스트 자막은 MKV `copy`/MP4와 MOV `mov_text`(서식 손실 사유), 첨부 파일은 MKV `copy`/MP4 제외. MP4/MOV `-write_tmcd 0`, `-map_metadata 0`, `-map_chapters 0`, 색 정보 4종, 자동 회전, MP4/MOV HEVC `-tag:v hvc1` 적용.
  - **디코딩/CPU 폴백**: `-threads 0 -thread_type frame`, `DecodeMode.AUTO`(HEVC/AV1만 `-hwaccel auto`, 나머지 CPU) 고정. `AUTO`의 HEVC/AV1 본 인코딩이 취소/조기 중단 외 원인으로 실패하면 `CPU_ONLY`로 1회 자동 재시도한다(`decode_retry = True`).
  - **10비트 SDR**: 10비트 SDR 원본은 HEVC/AV1에서 10비트를 유지한다(NVENC `p010le`, CPU `yuv420p10le`). H.264는 8비트(`yuv420p`)로 강등하고 호환 사유를 남긴다. 8비트 SDR 원본은 `10비트 출력` `(설정, 기본 끔)`일 때만 HEVC/AV1 10비트로 승격한다.
  - **키프레임/필터/버퍼**: `-g max(1, round(fps))`, `-fps_mode passthrough`, `-force_key_frames` 미사용. 필터는 `crop` 후 `scale` 순이다. 축소 최대 비트레이트([판정 정책](evaluation.md))는 NVENC `-maxrate` 단독, CPU `-bufsize` 2배 병기. 본 출력은 `-n`, `-f <형식>`으로 `.part`에 쓴다.
- **설계 근거와 기각 대안**:
  - `-level:v auto` 고정은 재생 호환과 4K60 용량 폭증 방지용이며 레벨 호환성 설정은 제거했다. NVENC `-b:v 0`/`-bufsize`는 VBR+CQ에서 무시되므로 생략한다.
  - NVENC/CPU 옵션 변형, 2초 키프레임, 전 코덱 GPU 디코딩, 8비트 원본의 10비트 기본 활성화는 실측/호환 이유로 기각했다([실측 근거](calibration.md)). `hvc1`/색 정보/10비트/타이밍 유지/VR 보호는 VR 기기와 2D->3D 호환 기준이며 `hevc_amf`/`hevc_qsv`는 인자 미확정과 장치 부재로 보류한다.
- **기준 코드**: `src/core/encoder_specs.py`, `src/core/encode/`(`stream_layout.py`, `encode_plan.py`, `ffmpeg_command.py`), `src/service/encode/encode_item_execution.py`

## 품질 제어와 이전 폐기 대조

- **현행 규칙**:
  - **샘플 구간**: 20초 미만 1구간, 20초 이상 10\~90% 균등 구간을 본 인코딩 인자 빌더로 주 영상만 MP4 인코딩한다(`SampleGroupProcess`로 일시중지/우선순위 전파).
  - **키프레임 교정/변환/호환 자동 조정**: `KEYFRAME_FIX`, `TRANSFORM`, `COMPAT` 대상. 영상 스트림에만 키프레임 증가율을 적용한 목표(`V_orig * (1 + r_kf)`)에 맞춰 `[계획값, min(계획값 + 자동 조절 한도(설정, 기본 6.0, 0~15), max(계획값, 40.0))]`에서 5x2초(3워커)를 1\~2차 시험한다. 1차 합이 0이면 계획값 유지, 목표(1.00) 초과 시 0.95 지향(최소 간격 1.5, 기울기 `[4.0, 12.0]` 척도 환산)으로 2차를 계산한다. 본 인코딩 중 `RetryWatch`가 `out_time` 25% 이후 목표 1.10배 초과 및 상향폭 0.4 이상을 감지하면 `.part` 삭제 후 품질값/태그를 갱신해 최대 1회 재시도한다(`out_time` 없는 MKV/커버 MP4 제외).
  - **품질값 정밀 결정**: `SAVING` 전용. 적용 범위 `(설정)`는 `선택 적용`(기본: 축소, 과화질, 경계 +-0.15 이내), `전체 적용`, `사용 안 함`이다. 목표 VMAF 98.0/SSIM 0.996(VMAF 불가 시 SSIM만), 검은 50% 이상/왕복 SSIM 40dB 이상 구간을 뺀 최대 3지점 중앙값을 쓴다. 최저 후보 선행 시험 1회 미통과 시 기준값 복귀, 통과 시 최대 4회(`TUNE_MAX_PROBES`, 선행 시험 포함 5회) 이진 탐색하며 첫 통과 직후 상한 점프로 조기 수렴한다.
    - 제한 시간 `(설정, 기본 120초, 10~600초)`에서 캐시 키 생성/조회 시간을 빼며 초과 또는 남은 시간 < 직전 프로브 소요 시 기존 통과 최고값을 쓴다(앞선 검은 화면 스캔과 뒤의 축소 비교는 이 제한 밖).
    - 자동 축소 후보는 수렴하고 측정 가능할 때만 `[원본(크롭)+보호값]` 대 `[축소+기준값]`을 비교한다(수동 축소 제외). 둘 다 통과 시 축소 비트레이트가 더 작을 때만 축소, 동률이면 원본 유지(크롭 유지, 보호값/원본 규격 상한 적용).
    - `sample_tuner_cache`(v7)는 크기, 지문, 인코더, 기준값, `video_identity_args` 해시, 목표 키, 판 번호로 저장하며 취소/측정 불가/예산 미수렴은 미저장.
  - **절약 사전 예측**: `SAVING` 정밀 결정 뒤 5x2초 시험. 불완전 구간이면 폐기 없이 본 인코딩 진행. 전 구간 성공 시 예측 비트레이트가 보정 목표 1.15배 초과면 추가 시간 0초 품질 상향(0.4 미만 제외, 상한 자동 조절 한도/40.0), 영상 외 합산이 `round(원본 x 사전 폐기 배수)`(설정 기본 1.05, 0.9\~1.5) 이상이면 본 인코딩 전 `결과 폐기`한다.
  - **조기 중단**: `SAVING` 전용, `out_time` 1초 감시 중 진행 10% 이상 및 추정 `원본 x 조기 중단 여유`(설정 기본 1.20, 1.0\~2.0) 이상이면 중단 후 `결과 폐기`(MKV/커버 MP4 제외, CPU 재시도 없음, 종료 코드 0 시 일반 사후 검증).
  - **이전 폐기 대조**: 원본 크기, `mtime_ns`, 인코더, 적용 품질값이 최신 폐기 기록과 모두 같으면 시작 대상 제외(`DISCARDED_BY_USER`, 직접 지정, 키프레임 초과, 원본 조회 실패 예외).
- **설계 근거와 기각 대안**:
  - 절약 목적은 예측/조기 중단으로 폐기 낭비를 줄이고 비절약 목적은 품질 자동 조정으로 원본 목표 근처에 맞춘다. 선행 시험과 직전 소요 중단은 전량 실패 낭비/예산 초과를 막는다. 구간 지표 동시 실행은 단축폭이 작아 기각, `frame` 기반 조기 중단은 MKV 오중단으로 기각했다. 절대 상한 40.0은 초과 구간 화질 저하 실측에 근거한다([실측 근거](calibration.md)).
- **기준 코드**: `src/core/`(`sample_points.py`, `precise_tune_policy.py`, `quality_target.py`, `quality_probe.py`), `src/core/encode/`(`quality_tuning.py`, `encode_progress.py`, `encode_previous_discard.py`), `src/core/evaluation/sample_tuner.py`, `src/service/encode/`(`encode_sample_engine.py`, `encode_quality_tuner.py`, `encode_quality_stage.py`, `encode_precise_tune.py`, `sample_probe_measurement.py`, `sample_tuner_cache.py`, `sample_tuner_service.py`, `encode_sample_predict.py`, `encode_early_stop.py`, `encode_previous_discard.py`), `src/gui/controllers/encode_start_planner.py`

## 사후 검증과 비파괴 배치

- **현행 규칙**:
  - **검증 순서**: 목적([판정 정책](evaluation.md))에 따라 배치 전 `무결성 -> 처리 표식 -> 크기` 순으로 검사한다.
    1. **무결성**: `ffprobe` 데이터 제외 스트림 수 일치, 영상 길이 차 `max(0.5초, 원본 길이 x 0.5%)` 이내(미달 시 `실패`, `.part` 제거).
    2. **처리 표식**: `off`/면제(`moov` 위치 등) 외 `video_scripts_encode` 상세 값(`visible`은 현재 태그 키워드 포함) 필수(누락 시 미배치 `실패`).
    3. **크기**: `SAVING`은 결과 >= 원본 시 `결과 폐기`. `TRANSFORM`/`KEYFRAME_FIX`/`COMPAT`은 원본 > 0이고 `결과 x 100 > 원본 x 130`(1.30배 정수 비교)이면 급증 통과(`PASS_SURGE`)다.
  - **급증 분기**: `PASS_SURGE`에서 `원본 교체`는 `교체 대기` 보류, 원본 보존 정책은 급증 사유와 완료 주의 배지로 배치한다.
  - **결과 처리 3종 `(설정)`**:
    - `archive_original`(기본): 원본을 같은 폴더 `_원본보관`으로 무덮어쓰기 이동 후 `.part` 배치. 실패 시 원본 복귀 시도 후 `교체 대기`.
    - `separate_output`: `_인코딩결과` 아래 상대 경로 유지(`batch_subdir` 켜짐 시 시작 때 하위 폴더 1회 고정).
    - `replace_original`: 같은 경로 `os.replace`, 확장자 변경 시 무덮어쓰기 이동 후 원본 삭제.
  - **이름 충돌 `(설정)`**: `건너뜀`(기본), `번호 붙이기`(1~999), `덮어쓰기`. `덮어쓰기`는 `separate_output` 기존 결과만 허용하며 배치 내 중복/타 정책은 `번호 붙이기`로 물러난다(구 `settings_subdir`은 `번호 붙이기`로 읽음). 보관/출력 폴더(옛 기본 출력 포함)는 탐색/시그니처 제외.
  - **교체 대기와 완료 후속**: `교체 대기`의 재시도, 교체 포기, 그대로 교체, 결과 폐기는 배치 실행 중에도 화면 스레드 밖 별도 결과 워커에서 시작하며 인코딩 워커 슬롯이나 배치 끝을 기다리지 않는다. 같은 행에서 이미 진행 중인 동작이 있거나 배치가 끝을 정리하는 중이면 두 번째 동작을 거부한다. 행 단위 예약을 잡고 최신 상태를 다시 읽어 상태 확인, 파일 이동/삭제와 DB 확정을 한 동작으로 처리하며, 최종 결과, `.part`, 원본과 보관/복원 경로 예약(`ResultPathClaims`)을 배치 실행기와 공유한다. 즉시 중지 외 배치 끝에는 새 사용자 동작 접수를 멈추고 이미 접수한 동작이 끝나기를 기다린 뒤 최신 상태로 `교체 대기` 1회 자동 재시도(급증 보류 제외, 실패 시 급증 접두사 유지)를 실행한다. 재시도 실패는 화면에 보이는 사유를 갱신하고 안내를 띄운다. 그대로 교체는 결과 배치 완료, 행 상태나 경로 예약으로 막힘, 파일 이동 실패와 갱신한 실패 사유를 구분해 돌려주며, 실패 시 `교체 대기`와 사유와 결정 기록을 남기고 실패 문구와 사유를 안내하고 진행 창 행을 다시 읽는다. 사용자가 그대로 교체(완료), 교체 포기(실패), 결과 폐기(폐기)로 끝낸 행은 상태 검사로 건너뛰고, 수동 재시도가 실패해 `교체 대기`로 남은 행은 자동 재시도 대상이다. 현재 영상 후 중지는 자동 재시도를 실행하고 즉시 중지는 건너뛴다. `.part` 부재 재시도는 기록된 `output_size`와 최종 크기 일치 시만 완료 인정. `교체 포기`는 파일 유지 `실패`, `결과 폐기`는 임시 파일 제거 성공 시 `DISCARDED_BY_USER`. 성공 시 원본 `mtime_ns` 동기화, 이력 기록, 캐시 원본 행 삭제, 인코딩 지정(해상도/보간 포함) 자동 해제(`별도 폴더 저장 시 지정 유지` `(설정, 기본 끔)` 예외).
- **설계 근거와 기각 대안**:
  - 표식을 크기보다 먼저 검사해 재처리 방지 누락을 막고, 데이터 스트림 제외는 `-map_chapters 0` MP4 챕터 트랙 재생성 때문이다. 정수 비교는 1.30배 부동소수 오차를 막는다. 비파괴 불변식에 따라 보관 폴더 덮어쓰기를 금지하고 실패 시 원본 복귀와 `교체 대기`로 원본/결과 중 하나 이상을 남긴다.
- **기준 코드**: `src/core/encode/`(`encode_gate.py`, `encode_paths.py`), `src/service/encode/`(`encode_gate_placement.py`, `encode_placement.py`, `encode_replace_pending.py`, `encode_reasons.py`, `encode_service.py`)

## 배치 실행, 제어와 임시 파일 정리

- **현행 규칙**:
  - **동시 실행과 사전 검사**: 동시 수 `(설정, 기본 0 자동, 상한 4)` 자동은 HW `3`/CPU `2`를 논리 코어 수로 제한(최소 1). 시작 시 설정 사본과 작업을 SQLite 고정, 지문 불일치 항목은 캐시 키/위치 삭제 후 `건너뜀`. 항목 전 원본 `stat`, 디스크 1.1배, `ffprobe`/인터레이스, 충돌 `건너뜀`, 보관 존재(`실패`), 미기록 `.part`(`실패`, `output_path`만 기록), 경로 점유(`ResultPathClaims`, `건너뜀`) 검사. 우선순위 `(설정, 5단계, 기본 보통)`는 본 인코딩과 샘플에 전파, 취소 시 강제 종료(대기 10초, `stderr` 끝 40줄).
  - **일시중지/중지/창 닫기**: `psutil`로 자식만 조절해 Windows 중지 누적 방지. 전체 일시중지 중 개별 재개 불가, 전체 재개 시 개별 일시중지도 해제. `PausableClock`으로 일시중지를 빼고 연속 10분 초과 시 장시간 안내(자동 중지 없음). 중지는 현재 영상 후/전체 즉시/개별 중지(대기 복귀, 이번 범위 제외). 실행 중 창 닫기는 계속/즉시 중지/현재 영상 후 중지(일시중지 중 선택 시 전체 재개 후 대기), 종료 예약 중에는 재질문 없이 완료 뒤 닫는다.
  - **이어서 인코딩**: 시작/폴더 전환 시 현재 폴더 안 최신 열린 배치 1건에 폴더당 1회 묻는다(분석 중 1000ms 뒤 같은 폴더 재확인). `이어서 인코딩`(기본)/`나중에`(닫기/`Esc`)/`이어 하지 않음`/`임시 파일 정리` 4선택. 보관 후 중단 `.part`는 `교체 대기` 보호, `ENCODE_ARGS_REVISION` 변경은 기록 `.part` 삭제 후 제외, 원본 변경은 삭제 없이 제외, 진행 중은 대기 복귀. 임시 파일 접미사는 대소문자를 가리지 않아 기록에 없는 `.PART`도 재개 확인의 안내 목록과 정리 버튼 조건에 포함한다.
  - **절전 방지/완료 후 동작**: `절전 방지` `(설정, 기본 켬)`는 배치 중 시스템 절전만 막고 화면 끄기 허용. `완료 후 동작` `(설정, 기본 없음, 절전/시스템 종료/앱 종료)`은 배치 오류/중지/종료 예약 없을 때 30초 카운트다운 뒤 실행(취소/`Esc`/닫기 중단, 개별 항목 전부 실패 시에도 정상 배치 종료면 실행).
  - **임시 파일 정리**: `BLOCKED`(교체 대기/포기, 열린 배치, 최근 10분 수정) 체크 차단, `RECORDED`/`OWN_RESULT`(기본 체크)/`UNKNOWN` 분류. 직전 크기/수정 시각 재확인 후 휴지통 이동, 미지원/미확인 드라이브는 별도 영구 삭제 확인(거절 시 건너뜀). 기록 밖 `.part` 자동 삭제 금지, `이어 하지 않음`은 휴지통 이동 가능 파일만 처리. `.part` 접미사는 대소문자를 가리지 않으며 기록 경로 비교도 대소문자를 무시한다.
- **설계 근거와 기각 대안**:
  - 자동 동시 수 3/2는 NVENC 편차 내, x265 메모리 여유 실측으로 유지했다. 인코딩 워커는 프로세스/임시 파일 정합성 때문에 분석 워커의 강제 스레드 종료를 쓰지 않는다. 기록 밖 `.part` 자동 삭제 금지와 휴지통 기본은 타 프로그램 파일 보호용이며, `이어 하지 않음`의 즉시 닫기는 휴지통 복구 가능성에 근거한다.
- **기준 코드**: `src/core/encode_concurrency.py`, `src/core/encode/`(`encode_process.py`, `encode_close.py`, `encode_leftovers.py`, `power_state.py`), `src/service/encode/`(`encode_batch_control.py`, `encode_item_execution.py`, `encode_path_claims.py`, `encode_result_coordination.py`, `encode_pause.py`, `encode_resume.py`, `encode_leftovers.py`, `encode_history.py`), `src/gui/controllers/`(`encode_coordinator.py`, `encode_run_tracker.py`, `encode_start_planner.py`, `encode_resume_prompt.py`, `encode_window_wiring.py`, `encode_completion.py`, `encode_cleanup.py`)

## 재인코딩 태그와 결과 이력

- **현행 규칙**:
  - **태그 3방식 `(설정)`**: `visible`(기본: 보이는 태그+상세 값), `hidden`(상세 값만), `off`(기록 안 함). 상세 키 `video_scripts_encode`(MKV `VIDEO_SCRIPTS_ENCODE`)는 ASCII `v=1;enc=<인코더>;q=<품질값>;at=<UTC>;app=<앱 버전>` 형식이며 품질 조정 시 `q`를 갱신한다. 보이는 태그 이름 `(설정, 기본 re_encoded)`은 공백 제거 후 빈 값, 세미콜론, 제어 문자, 64자 초과를 거부한다(실패 시 이전 정상 값 유지). 이전 태그 이름 목록을 별도 기록해 대소문자 무시로 함께 대조한다.
  - **컨테이너별 기록과 원본 보존**: MKV는 `KEYWORDS`, MP4/MOV는 `.part` `Xtra` 상자에 원본 키워드와 별점을 병합 보존한다(중복/이전 태그 대소문자 무시 제거). MP4/MOV에서 `moov`가 없거나 파일 끝이 아니면 `Xtra`를 쓰지 않고 미적용 사유와 태그 검사 면제를 적용한다.
  - **결과 이력과 지문**: 태그 방식과 무관하게 완료마다 `encode_output_history` 기록을 시도한다. MP4 계열(첫 상자 `ftyp`)은 `mdat` 크기와 앞뒤 각 1MiB(2MiB 이하 전체, `mdat` 부재 오류), 그 밖은 파일 크기와 앞뒤 각 1MiB를 해시한다. 재처리 방지 판정은 [판정 정책](evaluation.md)을 따른다.
  - **현행 예외 경계**: 지문 계산 실패 시 경고 후 완료를 유지해 이력이 빠질 수 있고, 이력 DB `sqlite3.Error`는 항목 회복 예외 묶음 밖이다. 완료 이력 정리 시 결과 지문과 완료 행은 지우되 과거 보이는 태그 이름과 파일 태그는 유지한다.
- **설계 근거와 기각 대안**:
  - 숨은 메타 전용, Windows 속성 API, 사이드카 파일은 이동/이식성 문제로 기각했다. 보이는 태그에 버전을 빼는 것은 탐색기 태그 열 묶음용이고, `mdat`/1MiB 지문은 이동 추적과 HDD 읽기 비용 절감용이다. MP4/MOV `+use_metadata_tags`가 커버를 버리는 문제로 `Xtra` 직접 병합을 채택했다.
- **기준 코드**: `src/core/`(`encode_tag.py`, `mp4_boxes.py`, `mp4_xtra.py`, `app_version.py`), `src/core/encode/`(`encode_tag_plan.py`, `encode_fingerprint.py`), `src/service/encode/`(`encode_tag_io.py`, `encode_output_history.py`)

## 진행 집계, 완료 시각 예측과 추적 로그

- **현행 규칙**:
  - **작업량 가중 진행률과 남은 시간**: 화면 남은 시간은 `encode_progress_estimate.py`가 계산한다. 작업량은 `길이 x 출력 화소(출력 크기 -> crop -> 원본) x fps`이며 미상 길이/작업량은 알려진 평균으로 보충한다. `DONE`/`REPLACE_PENDING`만 계획 전체를 집계하고 폐기/실패는 도달 위치만 반영하며 건너뜀/개별 중지/무위치 종료는 활성 범위에서 뺀다(단조 위치/진행률 유지).
    - 최근 45초(최대 240표본, 최소 2표본)와 `PausableClock`을 쓰며 진행 3% 또는 첫 진행 뒤 20초 전에는 `계산 중`이다. `MIN_BUSY`(0.5) 미만이면 마지막 추정치를 유지하고 10초 상수로 평활한다. 3초 미만 정밀 결정은 캐시 적중으로 평균에서 빼며 표본 공백 시 3초까지만 잔여 작업을 줄인다.
    - 별도 배치 예측 모듈(`encode_eta_forecast.py`)은 스크립트/테스트 전용이며 화면 연결은 보류 중이다.
  - **비트레이트 그래프와 시계열**: 연속 일시중지를 합치고 이동평균 창을 비우며 미측정 점은 선만 끊는다. Y축은 최소 1000kbps, 여유 1.1배, 500kbps 올림, 기준선 호버 반경 3.0px이며 `PHASE_MAIN` 변경 `maxrate_kbps`를 반영한다. 저장 시계열은 중점 구간 누적으로 최대 120점을 기록하고 원본 길이를 넘는 구간은 마지막 구간에 더하지 않고 건너뛴다. 중지, 건너뜀, 내용 변경으로 끝난 항목의 부분 시계열은 지우고, 읽은 JSON의 깨진 항목, 불리언, 유한하지 않은 값, 실수 범위를 넘는 정수는 누락으로 다룬다.
  - **추적 로그와 결정 기록**: `encode_trace.log`(3MiB x 백업 3개)는 파일명 대신 내용 지문 토큰을 쓰고 진행/남은 시간은 첫 줄 즉시 이후 5초 간격이다. `dev.log`는 논리 이름과 원본 전체 경로를 남긴다. `encode_decision.py`는 단계, 결과, 원인과 스칼라 근거만 JSON 기록한다(깨진 JSON은 빈 목록, 오류 항목 제외).
    - 토큰은 내용 지문 12자리 `f-<12hex>`와 배치 안 중복 접미사(`-2`)를 쓰며, 상태 파일(`encode_trace_tokens.json`)과 배치별 지문 캐시로 재시작이나 다음 배치 시작 뒤에도 같은 논리 이름에 같은 토큰을 되살린다. 새 배치 정리는 현재 배치와 다른 앱이 진행 중일 수 있는 더 새 배치 항목을 남긴다.
    - 보존 핸들러가 없거나 추적 로거가 DEBUG를 받지 않으면 원본 지문을 읽지 않고, 교체 대기 화면처럼 원본을 읽지 않는 경로는 등록된 토큰이나 기억한 지문만 쓴다. 다른 앱과 토큰 상태 파일을 잠금 안에서 병합해 저장하며, 로그와 상태 파일 잠금은 1초만 기다린다. 로그 잠금 실패는 그 줄을 버리고 30초 동안 재시도하지 않으며, 상태 파일 잠금 실패는 30초 동안 파일 접근을 미루되 프로세스 메모리 등록은 계속한다.
    - 영상 이름 표와 지문 캐시는 상한을 넘으면 최근 항목을 유지하고 현재 배치가 아닌 항목부터 버리며, 배치를 지정하지 않은 신원은 다음 배치 항목으로 옮긴다.
    - `at=`는 지역 벽시계에 UTC 오프셋(`+09:00`)을 붙인다.
- **설계 근거와 기각 대안**:
  - 해상도/FPS 혼재 배치의 오차를 줄이려 작업량 가중을 채택했다. 보존 로그 토큰화는 경로 유출을 막고 교차 PC 식별을 지원한다. `encode_eta_forecast.py`는 독립 PC 검증 통과 전까지 화면 연결을 보류했다. 추적 잠금 대기 상한과 실패 뒤 재시도 보류는 멈춘 다른 앱이 화면을 막지 않게 하고, 더 새 배치 토큰 보존은 동시 실행 앱의 배정을 잃지 않게 한다.
- **기준 코드**: `src/core/encode/`(`encode_progress_estimate.py`, `encode_progress_run.py`, `encode_progress_values.py`, `encode_progress_view.py`, `encode_progress_series.py`, `encode_eta_forecast.py`, `encode_decision.py`, `encode_snapshot.py`, `encode_summary.py`), `src/core/diagnostics/`(`encode_trace_log.py`, `encode_trace_tokens.py`, `encode_trace_locks.py`), `src/service/encode/`(`encode_events.py`, `encode_trace.py`), `src/gui/encode/`(`encode_progress_state.py`, `bitrate_graph.py`)

## 인코딩 화면과 표 연동

- **현행 규칙**:
  - **시작 전 대기열/요약/재확인**: 체크 해제 영상은 이번 배치 제외, 변경마다 대상 수/순 절약(절댓값 0.05MB 이하 변화 없음)/교체 경고 수/변환 트리(0개 숨김, 상위 2개 기본 펼침, VR MP4 입체 손실 표시)를 재계산하고 0건 시 시작 차단. `원본 교체`와 `별도 출력 + 덮어쓰기`는 시작 직전 기본 취소 재확인. 재개 배치는 브리핑/경고/태그/트리 생략.
  - **진행 창과 결과 조작**: 비모달, 닫기=숨김. 워커는 큐에만 이벤트를 넣고 화면 스레드가 100ms 배출, 진행 창이 1000ms 갱신. 준비 단계 주황 막대, 정밀 결정 원본 유지 전용 문구, 장시간 일시중지 `현재 영상 후 중지로 전환` 링크. 완료 시 요약 탭 전환, 성적 카드/주의 상자(폐기 -> 실패 -> 교체 대기 최대 3줄) 상단 배치, 브리핑 1회 자동 접기(사용자 펼침 유지). 결과 칩 순서 `교체 대기 -> 실패 -> 결과 폐기 -> 완료 -> 건너뜀`, 폐기 3단계 펼침 유지. 교체 대기 재시도/포기/그대로 교체/폐기는 화면 스레드 밖 결과 워커에서 배치 중에도 시작하며 현재 영상을 중단하지 않는다. 같은 행에 다른 동작이 진행 중이거나 배치가 끝을 정리하는 중이면 중복 안내로 차단(중지/교체 확인 기본 취소). 수동 동작 완료는 영향 행만 갱신해 다른 영상의 개별 일시중지 표시를 유지하고 그대로 교체 성공 시 인코딩 지정을 다시 읽으며, 확인 뒤 자동 재시도와 겹치면 최신 상태를 다시 판정해 실제 결과를 안내한다. 그대로 교체가 파일 이동에 실패하면 실패 문구와 갱신된 사유를 안내하고 행을 다시 읽으며, 중복이나 마무리 중 접수 거부에만 처리 중 안내를 띄운다. 교체 대기 재시도 실패는 화면에 보이는 사유를 갱신하고 실패한 항목 수와 사유를 안내하며, 배치가 끝나면 기록을 다시 읽어 진행 창의 사유를 맞추고 자동 재시도 실패가 남아 있으면 항목 수와 사유를 안내한다. 영상 행은 재생/미리 보기/비교 지원, 결과 행은 임시 파일 위치 우선, 완료 행은 결과 파일 우선 열기.
  - **메인 창/표/임시 배치 보기**: 상태 열 우선순위 `배치 상태 -> 이전 폐기 -> 대상 -> 빈칸`, 정렬 `교체 대기 -> 실패 -> 급증 완료 배지 -> 진행 중 -> 일시중지 -> 대기 -> 완료 -> 폐기 -> 건너뜀 -> 대상 -> 이전 폐기 -> 빈칸`(내림차순도 빈칸 마지막). 진행/일시중지 행만 행 강조와 왼쪽 4px 띠(화질 분석 플래그 배경 우선). `PlannedCommandCache`는 영상별 보간을 반영해 파일명당 1회 외부 도구 없이 예정 명령 계산, 우클릭 복사는 중복 제거(없으면 클립보드 유지). 임시 보기(`BatchViewCoordinator`)는 평소 보기 스냅샷 저장 후 표시/선택/열 되돌리기/행 묶기 저장을 잠그고 배치 경로 범위/인코딩 프리셋/상태 오름차순 전환(폴더 전환 시 폐기). 헤더 버튼은 메뉴와 같은 `StartState`, 진행 중 창 제목 `[N%] `, 하단 칩은 유휴 외 창 열기. `DONE`마다 데몬 스레드가 지정 DB를 재적재(사용자 변경 없을 때만 반영, 변경 시 재읽기), 배치 중 외부 변경 점검 중지 후 종료 시 1회 재실행.
- **설계 근거와 기각 대안**:
  - 닫기=숨김과 큐 배출은 인코딩 중 미리 보기/표 탐색 병행을 보장하고, 임시 보기 저장 잠금은 평소 표 설정 오염을 막는다.
- **기준 코드**: `src/core/encode/`(`encode_batch_book.py`, `encode_discard_detail.py`, `encode_impact.py`), `src/service/encode/encode_preview.py`, `src/gui/controllers/`(`encode_controller.py`, `encode_worker.py`, `encode_item_actions.py`, `encode_result_feed.py`, `manual_target_reload.py`, `batch_view_controller.py`), `src/gui/encode/`(`encode_progress_window.py`, `encode_summary_view.py`, `encode_progress_card.py`, `encode_progress_panels.py`, `encode_pending_list.py`, `encode_cleanup_window.py`, `encode_resume_dialogs.py`), `src/gui/table/`(`table_encode_labels.py`, `planned_commands.py`, `table_context_menu.py`), `src/gui/widgets/`(`header_bar.py`, `header_encode_button.py`, `footer_bar.py`)

## 선정 이유 미확인 항목

아래 항목은 현행 동작만 확인했다. 확인된 근거와 질문은 [선정 이유 확인 목록](reason-review.md) 3절의 같은 이름 행에서 검토한다.

| 확인 목록의 항목 | 이 문서의 절 | 이유를 확인하지 못한 내용 |
|---|---|---|
| FFmpeg 능력 확인/종료 | FFmpeg 능력 확인, 배치 실행 | 날짜 경계 `2023-02`, 조회 10초, 시험 20초, 종료 대기 10초, `stderr` 끝 40줄 |
| 스트림/디코딩 | 인코딩 계획과 명령 생성 | MP4 오디오 복사 6종과 MKV WMA 제외 4종 기준, `-threads 0 -thread_type frame` 유지 비교 근거, CPU 버퍼 배수 2 |
| 사후 검증/배치 | 사후 검증, 배치 실행 | 길이 오차 `max(0.5초, 0.5%)`, 급증 1.30배, 번호 후보 999, 최근 수정 보호 600초, 디스크 여유 1.1배, 동시 상한 4 |
| 샘플/정밀 결정/조기 중단 | 품질 제어와 이전 폐기 대조 | 짧은 영상 20초, 표집 10\~90%, 정밀 3지점, `TUNE_MAX_PROBES` 4, 경계 `+-0.15`, 폐기 배수 1.05, 목표 허용 1.15, 조기 중단 여유 범위 1.0\~2.0, 예산 120초(10\~600초), 기본 예상 45초 |
| 화면 ETA/추적 | 진행 집계, 완료 시각 예측과 추적 로그 | 최근 45초/240표본, 표시 경계 3%/20초, `MIN_BUSY` 0.5, 평활 10초, 캐시/표본 공백 3초, 시계열 120구간 |
| 결과 지문/태그 | 재인코딩 태그와 결과 이력 | 지문 양 끝 1MiB와 태그 이름 상한 64자의 선정 이유 |
| 전원/완료 후 동작 | 배치 실행, 제어와 임시 파일 정리 | 화면 끄기 허용 배경, 카운트다운 30초, 개별 항목 전부 실패 시에도 완료 후 동작을 실행하는 의도 |
| 인코딩 GUI 주기/표시 상수 | FFmpeg 능력 확인, 배치 실행, 인코딩 화면 | 큐 배출 100ms, 재개 재확인 1000ms, 시험 폴링 200ms, 진행 창 갱신 1000ms, 변환 트리 펼침 2개, 그래프 1000kbps/1.1배/500kbps/3.0px, 진행 막대 1000단계, 탭 20자, 카드 제목 28자 |
