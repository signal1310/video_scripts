# 샤나인코더 의존성 폐지와 영상공학 최선 정책 전환 계획서

> 기준일: 2026-11-30 (`main` `ce83dc4` 기준). 코드, `IMPLEMENTATION_MEASUREMENTS.md`, 로컬 FFmpeg 시험으로 확인한 사실과 설계 제약은 2절에 정리함
>
> 전체 작업 순서는 `IMPLEMENTATION_PLAN.md` 13.5절이 단일 기준이고, 이 문서는 선행 작업 `D0`~`D3`과 `E0`~`E5`의 내용만 정함
>
> 표기: **[확인]** 은 코드나 실행으로 직접 본 것, **[가설]** 은 `E1`에서 재야 하는 것. 가설은 실측 없이 제품에 넣지 않음

---

## 0. 지휘 에이전트 사용법

이 문서는 지휘하는 에이전트가 설계를 새로 하지 않고 그대로 실행하도록 씀. 판단이 필요한 곳은 사용자에게 묻거나(6절) 보수적인 쪽이 이미 정해져 있음.

### 0.1 읽는 순서
- 지휘 에이전트는 사용자가 띄운 큐 에이전트 하나이며, 이 문서와 `REVIEW.md`의 "검토 담당"도 같은 에이전트를 가리킴(역할과 모델은 `REVIEW_PLAN_6B.md` 0.1절)
1. `AGENTS.md`, `REVIEW.md` 7절, 브리지 `AGENTS.md`의 1.1, 1.2, 1.7절, `tasks.md`
2. `IMPLEMENTATION_PLAN.md` 13.5절 순서 표에서 지금 순서를 찾음(0.2절)
3. 이 문서의 해당 단계(5절)와 그 작업 카드(7절). 근거가 필요할 때만 2, 3절

### 0.2 지금 단계를 찾는 법
위에서부터 처음으로 "아니오"가 나오는 줄이 지금 할 일. 기록판(8절)과 다르면 이 표의 명령 결과를 믿고 기록판을 고침.

| # | 확인 | 명령 또는 볼 곳 | 아니오일 때 할 일 |
| :---: | :--- | :--- | :--- |
| 1 | 골든 테스트가 있는가 | `ls tests/core/encode/test_golden_args.py` | `D0`(7.1절) |
| 2 | 캐시 서명이 인자 기반인가 | `grep -n "video_identity_args" src/service/sample_tuner_service.py` | `D1`(7.2절) |
| 3 | 적용 최대 비트레이트가 저장되는가 | `grep -n "target_maxrate_kbps" src/core/models.py` | `D3`(7.4절) |
| 4 | `205`가 병합됐는가 | `tasks.md`, `git log --oneline` | 기다림. 이 문서의 일이 아님 |
| 5 | AV1 10비트가 유지되는가 | `grep -n "ten_bit_profile" src/core/encoder_specs.py` | `D2`(7.3절) |
| 6 | 호환성 기준이 사라졌는가 | `grep -rl compat_level src --include=*.py` 0줄(이름이 비슷한 `force_legacy_compat`는 별개) | `E0-B`(7.5절) |
| 7 | `6b`가 끝났는가 | `REVIEW_PLAN_6B.md` 2.6절 6항목 | `6b`를 먼저 끝냄 |
| 8 | 샤나 참조가 없는가 | `grep -rni -e 샤나 -e shana src scripts --include=*.py` 0줄 | `E0-A`(7.6절) |
| 9 | 측정 도구가 있는가 | `ls scripts/measure_policy.py scripts/policy_modes.py` | `E0-C`(7.7절) |
| 10 | `U5`의 답이 있는가 | 6.2절 상태 | 카드대로 묻고 멈춤 |
| 11 | 기준선이 있는가 | `git tag -l pre-encode-policy`, 측정 기록 12.31절 | `B0`(5.2절) |
| 12 | `U3`의 답이 있는가 | 6.2절 상태 | 카드대로 묻고 멈춤 |
| 13 | `E1` 묶음이 모두 끝났는가 | 측정 기록 12.29절 이후, 8절 | 다음 묶음(5.3절) |
| 14 | `G1`의 답이 있는가 | 6.2절 `U2`, `U4`와 채택/유지 표 승인 | 카드대로 묻고 멈춤 |
| 15 | 채택 항목이 모두 병합됐는가 | 8절, `ENCODE_ARGS_REVISION` 값 | `E2`, `E3`(5.4, 5.5절) |
| 16 | 종합 검증을 통과했는가 | 12절 마지막 기록 | `E4`, `E5` |

### 0.3 반드시 멈추는 조건
1. `U2`~`U5`와 `G1`의 질문 시점. 추천안으로 먼저 진행하지 않음(운영 모드 `자동`도 같음)
2. 골든 테스트 차이에 카드가 허용하지 않은 행이 있음
3. 원본 파일의 해시가 바뀌었거나, 결과 파일이 기존 파일을 덮어씀
4. 실제 `data/*`, 원본 미디어, `_ref/`에 쓰려는 명령이 필요해 보임
5. 같은 카드가 이어가기 2회를 넘김(`REVIEW.md` 7.4절 분할), 또는 감사-수정이 `maxIterations`에 닿음
6. 측정값이 2.1절의 **[확인]** 결과와 반대로 나옴(도구 결함일 가능성이 큼)

### 0.4 막혔을 때
1. 심볼이 옮겨졌으면: `grep -rn "<심볼>" src`로 새 위치를 찾고 `Code map`만 고쳐 계속
2. 테스트가 카드와 무관하게 실패하면: 같은 테스트를 `main`에서 돌려 봄. `main`에서도 실패하면 카드와 분리해 별도 수정 항목으로 올림
3. 심볼이나 파일이 없어졌거나 카드의 전제가 거짓이면: 카드를 고쳐 쓰지 말고 그 카드만 보류하고 `add_human_check`(`결정 필요`)에 확인 명령의 출력과 함께 적음. 의존하지 않는 다른 카드는 계속
4. 두 문장이 서로 다르면: `AGENTS.md` 5절 > 사용자 확정(6.1절) > 계획서 13.5절 순서 표 > 이 문서의 카드 > 이 문서의 설명 순으로 따름
5. 어느 쪽인지 정할 수 없으면: 현행을 유지하고, 파일을 덜 지우고, 결과를 덜 버리는 쪽

### 0.5 하지 말 것
- 카드에 없는 상수, 인자, 설정, 문구를 더함
- 실측 전에 **[가설]** 을 코드에 넣음. 실측 뒤에 4.3절 기준을 고침
- `E1` 중 워커, 자동 감사, `check.ps1`, 다른 인코딩을 돌림
- 예상 측정 시간이 20분을 넘는 측정을 워커 브리프에 넣음(검토 담당이 직접 백그라운드로 실행. 20분 이하의 짧은 측정과 `noop`, 병합 전 MD5 확인은 해당 없음)
- 인자와 상수를 다른 병합으로 나눔. `E2` 두 항목을 한 병합에 넣음
- 워커에게 `IMPLEMENTATION_*.md`, `TODO.md`, `scripts/*_exceptions.json`을 고치게 함
- 실측하지 못한 것(`av1_nvenc` 등)을 통과로 적음. "확인 못 함"으로 적음

---

## 1. 목표와 경계

### 1.1 목표
1. 샤나인코더와 결과가 같아야 한다는 제약을 끝내고, 코드, 문구, 문서에서 그 근거를 없앰
2. 인코딩 정책을 같은 화질에서의 용량, 지각 화질, 재생 호환성, 처리 시간의 실측으로 정함
3. 판정, 예상 용량, 실제 인코딩이 같은 상수를 공유하는 상태를 전환 중에도 유지함

### 1.2 바꾸지 않는 것
- `AGENTS.md` 5절 불변식(비파괴 배치, 재처리 방지). 옛 정책으로 인코딩한 결과도 태그와 이력이 있으므로 다시 인코딩하지 않음
- 키프레임 교정 우선(결정 10 개정, 2026-11-20 사용자 결정: "키프레임 1초화가 다른 무엇보다 우선")
- 최소 FFmpeg 5.1(결정 11). 새 옵션은 5.1에 있거나, 능력 시험 뒤 빼고 실행할 수 있어야 함
- 인코딩은 외부 `ffmpeg.exe`(5.7절 역할 분담), 새 파이썬 의존성 없음

### 1.3 폐지하는 것과 남기는 것
샤나에서 온 값이라는 이유만으로 바꾸지 않음. 값이 실측으로 최선이면 근거만 샤나에서 실측으로 바꿈

| 구분 | 항목 |
| :--- | :--- |
| 폐지 | 바이트 일치 수용 기준(6.1절 3단계 행), `l62`의 자동 크기 추종 보정, `DecodeMode.SHANA_DEFAULT` 이름, "샤나인코더" 문구, `measure_encode.py`의 샤나 비교 모드 |
| 실측 뒤 결정 | NVENC/CPU 인코더 인자, 키프레임 간격 선택지, 10비트 승격, 축소 최대 비트레이트, 연속 배율, 스케일러, 디코딩 |
| 유지 | `-fps_mode passthrough`, 색 정보 전달, `hvc1`, 트랙 보존, 1초 키프레임 기본값, 배치와 태그 절차 |

---

## 2. 사전 확인 결과와 설계 제약

### 2.1 코드와 FFmpeg 사전 확인 결과
합성 영상과 `_ref/clips/video7.mp4` 4초 구간(읽기 전용), 2024-12 FFmpeg 빌드로 사전 확인한 결과임. 크기와 패킷 MD5만 쟀고 화질과 시간은 재지 않았으므로 정책 결정의 근거가 아니라 `E1` 설계와 기각 판단의 근거임

| # | 검토한 가정 또는 쟁점 | 확인 결과 | 반영 |
| :---: | :--- | :--- | :--- |
| 1 | `-level:v auto` 제거 또는 `-tier high` 추가로 40Mbps 상한 해제 가능 여부 | **[확인] 풀리지 않음.** `-level` 기본값이 원래 `auto`라 빼도 바이트가 같음. `-tier high`, `-level:v 5.1 -tier high`도 CQ22와 CQ26이 같은 크기. 결정 25에도 "`-tier high`로는 안 풀림"이 이미 있음 | 3.1절 |
| 2 | 해상도별 레벨 매핑을 직접 구현해야 하는지 여부 | **[확인] 필요 없음.** `-maxrate`만 주면 NVENC가 High Tier를 스스로 고름(4K60에 160M -> 5.1 High, 1080p60에 50M -> 4.1 High). 단 1080p60에 160M을 주면 레벨이 5.1로 오르므로 해상도별 값이 필요함. 출력 평균이 지정 값보다 8~13% 넘은 예가 있음(2초 합성) | 3.1절 |
| 3 | 상한을 풀고 현행 방안 B로 용량 급증을 막을 수 있는지 여부 | **[확인] 현재 방안 B로는 못 막음.** 품질값 상승 한도가 `+6.0`인데 `video10`은 `+8.8`이 필요함(12.25절). 식으로 계산하면 33Mbps이던 결과가 약 50Mbps가 됨. 방안 B는 절약 목적에만 돌아 키프레임 교정, 변환, 호환 목적은 대상이 아님 | 3.1절, `U1` |
| 4 | NVENC 품질 옵션 적용 현황과 `-b_ref_mode middle` 효과 | **[확인] 일부 옵션은 이미 적용된 상태이며, `-b_ref_mode middle`은 합성, 실사 모두 바이트가 같아 효과 없음.** | 3.2절 |
| 5 | AQ, 룩어헤드, `p6`으로 10~20% 효율 개선 기대 | **[가설] 사전 근거 없음.** `video7` CQ22에서 `p5`, `p6`, `p7`의 크기 차이는 0.3% 이내. `-spatial-aq 1`은 `+42%`, `-tune uhq`는 `+31%` 커짐. 같은 CQ 비교는 의미가 없고 같은 화질로 맞춰 비교해야 함 | 3.2절, `E1` |
| 6 | 2초 GOP 전환 시 5~15% 용량 절감 기대 | **[확인] 과대 추정.** 12.16절에서 1초 GOP의 비용은 250프레임 GOP 대비 중앙값 5.1%(정적 영상은 최대 26.5%), `video7` 4초에서 2초 GOP 절감은 1.0% | 3.4절 |
| 7 | 2초 GOP를 기본값으로 둘 수 있는지 여부 | **[확인] 불가.** 사용자 결정(키프레임 1초화 최우선)과 어긋남 | 1초 기본 유지(`U2`) |
| 8 | `+accurate_rnd+full_chroma_int`가 무위험이며 10비트에 유리한지 여부 | **[확인] 반대.** `full_chroma_int`는 YUV 축소에서 효과 없음. `accurate_rnd`는 8비트 출력만 바뀌고 10비트는 바이트가 같음. 화질 분석 결과와 캐시에 영향을 주고, PyAV 비교 경로는 보간 이름만 받아 같은 옵션을 줄 수 없음 | `E0` 제외, `E1` 실측 |
| 9 | 축소 시 옛 8규격 상한을 빼면 사용자 설정이 더 잘 반영되는지 여부 | **[확인] 용량 급증 위험.** 기본 설정에서는 전 인코더, 전 규격, 24/30/60fps가 모두 규격 상한에 걸려 일반화 식이 실제로 쓰이지 않음. 상한을 빼면 HEVC NVENC 720p30은 `2800k -> 4700k`, 1080p30은 `5400k -> 9100k`. 결정 6(과투입 억제)의 목적과 반대 | 3.5절 |
| 10 | 연속 배율을 바로 단독 후보로 승격할 수 있는지 여부 | **[확인] 근거 부족.** `fit_tier`는 `r >= r_low`인 첫 규격이라 구조상 연속 배율보다 크지 않으므로 연속 배율은 거의 항상 탈락함. 그러나 12.25절 `video1`은 연속 배율이 크기 `+43%`에 VMAF `+0.30`, `video13`은 `+10%`에 `+0.19`로 실측 비교가 필요함 | 3.5절 |
| 11 | `vmaf_v0.6.1neg`만으로 어두운 영역 밴딩까지 평가 가능한지 여부 | **[확인] 불가.** NEG는 샤프닝 같은 향상 이득만 배제함. 밴딩은 `cambi`로 따로 재야 함. 이 빌드에서 NEG(4K 포함), `cambi`, `xpsnr` 모두 동작 | 4.2절 |
| 12 | AAC 비트레이트 미지정 시 128k 고정 여부와 변환 대상 | **[확인] 스테레오만 128k.** FFmpeg가 채널 수로 늘림(모노 약 69k, 5.1 약 274k). 변환 대상은 WMA만이 아니라 MP4의 DTS, FLAC, Opus, PCM도 포함 | 3.6절 |
| 13 | NVENC 축소의 `-bufsize`, `-b:v 0`이 VBV로 작동하는지 여부 | **[확인] CQ 모드에서 무시됨**(값을 바꾸거나 빼도 바이트가 같음). 실제 VBV는 x264, x265 쪽에만 있음 | 3.5절 |
| 14 | CPU 디코딩이 GPU보다 25~28% 빠른지 여부 | **[확인] 조건이 다름.** 12.9절의 그 값은 전 코덱 GPU 디코딩 구성 기준이고, 제품 구성과 CPU의 속도는 같음. 10비트 바이트 차이는 8비트 변환 시절 값이라 `5d-4` 뒤에는 다시 재야 함 | 3.6절 |

### 2.2 설계 제약과 필수 선행 조건

| # | 제약 항목 | 설계에 반영하는 이유 |
| :---: | :--- | :--- |
| 1 | 인자와 상수의 원자적 교체 | 인자를 바꾸는 시점과 상수를 고치는 시점을 나누면 그 사이 `main`은 예상 용량, 방안 B, 결정 33, 조기 중단이 모두 틀린 상태가 되어 정상 결과를 버릴 수 있음. `E1-I`에서 새 상수를 먼저 재고 `E2`에서 한 병합에 함께 반영함 |
| 2 | 캐시 무효화 | 정밀 결정 캐시 키(`plan_signature`)에 인코더 인자, GOP, 프로필, 호환성 기준이 없어 인자를 바꿔도 옛 품질값을 재사용함(`D1`로 선행 수정). 화질 분석 버전도 `frame_analysis.py`의 번호 규칙을 따라 올려야 함 |
| 3 | 이어 하기 | 중단된 배치의 `plan_json`은 옛 품질값과 최대 비트레이트를 담고 있어 새 인자와 섞임(`E2-0`의 `ENCODE_ARGS_REVISION`으로 격리) |
| 4 | 표본 분리 | 조정과 검증을 같은 18개로 하면 과적합을 알 수 없음. `_ref/video20`~`video24`도 별도 확인용으로 남아 있음 |
| 5 | 워커 제한 | 브리지 하드 제한은 40분인데 `5d-1` 실측은 약 2시간. 실측(`E1`)은 워커가 아니라 검토 담당이 직접 백그라운드로 실행하므로 40분 제한이 없고, 시간으로 끊지 않음(2026-12-03 사용자 지시, `--max-minutes`는 기본 무제한). 일반 규칙(2026-12-03 사용자 지시): 예상 측정 시간이 20분을 넘는 측정은 이 단계와 무관하게 워커로 돌리지 않고 검토 담당이 직접 실행함 |
| 6 | `av1_nvenc` | 이 PC에서 열리지 않고 `K`, 매핑, 크기 계수가 하나도 없음(항등, 1.0). "보정 완료"로 적을 수 없으며 확인 범위 한계를 명시함 |
| 7 | 1초 문구와 설정 | `1초 키프레임` 문구가 `smart_action.py`, `messages.py`, 용어 사전, F1, 대시보드, CUI, 노트북에 퍼져 있고 설정 키 이름도 `keyframe_1s_increase_rate`. GOP 설정을 넣으면 모두 대상 |
| 8 | 되돌리는 방법과 결정 표 개정 | 기준선 태그(`pre-encode-policy`), 단계별 독립 병합과 `git revert` 롤백, 계획서 결정 5, 6, 7, 14, 22, 25와 4.3절, 6.1절 개정을 계획에 포함함 |

---

## 3. 영역별 방향

### 3.1 레벨과 최대 비트레이트
- 현재: `encoder_specs.py`의 `-level:v auto`, `compat_level.py`와 `encode_compat_level.py`의 `auto`/`l62`
- 방향
  1. **`compat_level` 설정과 `l62` 보정을 제거(`E0-B`, 실측 불필요)**. `l62`는 "자동 크기와 같아야 한다"는 전제에서만 의미가 있고 이득은 같은 크기에서 VMAF `+0.04 ~ +0.44`. 정밀 결정이 고른 품질값을 최대 `+8.8` 덮어쓰는 순서 충돌도 있음. 자동을 쓰는 사용자의 결과는 바이트가 같음
  2. 자동 레벨 상한은 "샤나 동치"가 아니라 **재생 호환과 용량 안전 상한**으로 근거를 다시 적고 유지
  3. 상한을 푸는 안은 `E1-F`에서 `-maxrate`와 방안 B 한도를 함께 바꾸는 조합으로만 비교. 채택 조건은 4.3절
- 함께 바꿀 것: `EncodeSettings.from_json`이 옛 작업 기록의 `compat_level` 키를 무시하고 복원되는 테스트, 설정 개수(README), 용어표, 용어 사전, F1

### 3.2 인코더 인자
- NVENC 후보: `p4`(현행), `p5`~`p7`, `-multipass qres`/`fullres`, `-rc-lookahead`, `-spatial-aq`(강도 포함), `-temporal-aq`, `-tune uhq`, `-tf_level`. `b_ref_mode middle`은 제외(효과 없음 확인)
- 옵션 등급: **5.1에 있는 옵션**은 능력 시험을 통과하면 기본 사용, **이후 추가된 옵션(`uhq`, `tf_level` 등)** 은 시험에 통과할 때만 사용. `encoder_trial.py`가 지금은 인코더 이름만 시험하므로 제품 인자와 픽셀 형식(8비트/10비트)까지 시험하도록 넓히고, 실패하면 인코더를 숨기지 않고 기본 인자로 내려감
- CPU 후보: `libx265`(`medium`/`slow`, `aq-mode=3`, `limit-sao`/`no-sao`), `libx264`(`medium`/`slow`), `libsvtav1`(프리셋 4/6, `tune`). `enable-overlays`는 `E1`에서 단독 효과를 먼저 확인
- 지금 매핑의 알려진 오차: `libx265` q22는 목표 VMAF보다 `-1.21`(12.17절). 전환 때 함께 고침

### 3.3 10비트
- **선행 수정 `D2`(결함)**: AV1은 10비트 SDR 원본을 사유 안내 없이 8비트로 내림(`keeps_ten_bit_output`은 HEVC만, `ten_bit_downgrade_reason`은 H.264만). **[확인]** `libsvtav1`에 `main10` 프로필을 주면 실패하고 빼면 10비트로 인코딩됨
- 8비트 원본의 10비트 승격은 **[가설]**. 12.25절의 이득은 10비트 원본에서 잰 것이라 근거가 되지 않음. 화질 이득이 있어도 VR 기기와 AI 2D->3D 변환 도구가 10비트를 받는지 사용자가 확인하기 전에는 기본값으로 올리지 않음(결정 27)

### 3.4 키프레임 간격
- 기본 **1초 유지**, 선택지로 `2초` 추가는 `E1-D`의 절감이 4.3절 기준을 넘을 때만. 넘지 않으면 설정을 만들지 않음(단순성)
- 설정을 넣으면 `gop_frames`, 크기 증가율, 결정 33 목표, 게이트 목적, 2.2절 7번 문구를 같은 작업에서 바꾸고, `keyframe_interval_sec` 하한(0.5초) 설정에서도 결과가 초과 판정을 받지 않게 함
- 검증: 23.976, 29.97, 59.94fps와 VFR 표본의 결과 키프레임 최대 간격. 2초 GOP는 VFR에서 2.2초를 넘을 수 있음
- 장면 전환 적응 I-프레임: x264, x265는 이미 기본. NVENC는 룩어헤드를 켤 때만 작동하므로 3.2절 후보와 함께 잼

### 3.5 축소와 최대 비트레이트
- 최대 비트레이트: 규격 상한과 일반화 식 중 하나로 정리하는 것이 목표. 후보는 (가) 현행, (나) 규격 상한만, (다) 식만 쓰되 여유 배수를 현행 크기에 맞춰 재보정. 상한만 떼는 안은 후보가 아님
- NVENC의 `-bufsize`와 `-b:v 0`은 효과가 없으므로 제거(바이트 동일 확인 뒤 `E0-A`). x264, x265는 유지
- 연속 배율: 같은 크기 또는 같은 화질에서 `fit_tier`와 비교해 이기지 못하면 **연속 배율 코드를 제거**. 이기면 단독 후보로 승격하되, 규격 상한이 작은 `fit_tier` 것을 쓰는 문제와 `fit_tier`가 없을 때의 동작을 함께 정함
- 스케일러: 기본 `bicubic` 유지 여부와 8비트 `accurate_rnd`를 `E1-G`에서 같이 잼. 바꾸면 화질 분석 임계값(98.0/0.996) 판정이 18개에서 유지되는지 확인하고 분석 버전을 올림

### 3.6 디코딩, 오디오, 컨테이너
- 디코딩: 이름은 `E0-A`에서 `AUTO`로 바꿈. 동작 변경은 `E1-H`(10비트 유지 경로에서 두 디코더의 `framemd5` 일치와 속도)에서 근거가 나올 때만
- 오디오: 변환할 때만 채널 수로 비트레이트를 정하되 원본 비트레이트가 더 낮으면 원본을 따름. 5.1, 7.1의 현행 값(약 274k)이 낮은지는 청취나 지표 근거가 없으므로 우선순위 낮음(`E5`)
- `+faststart`: 쓰기 시간과 `Xtra` 오프셋 보정 위험 대비 로컬 재생에는 이득이 없음. 이번 범위에서 제외하고 `TODO.md` (선택)으로 옮김

### 3.7 탈샤나 정리 범위
- **[확인]** `src` 13줄(8개 파일), `tests` 6줄(명령, 인코더 정의 테스트)과 금지어 검사 3줄(`test_hygiene`, `test_presets_and_notebooks`), `scripts/measure_encode.py` 19줄
- 사용자 노출 문구 2곳과 `TERMINOLOGY.md`는 `205`가 처리하고 나머지는 `E0-A`
- `IMPLEMENTATION_HISTORY.md`, `IMPLEMENTATION_MEASUREMENTS.md`는 과거 기록이므로 고치지 않음. `IMPLEMENTATION_PLAN.md`는 현재 규칙으로 읽히는 문장만 고침
- 완료 조건: `src`와 `scripts`에서 `샤나|shana` 0건, `tests`는 금지어 검사 3곳만. `test_hygiene`에 `src` 재유입 금지 검사를 추가

### 3.8 비트레이트 기준 분리와 화질 기준값 양방향 연동
- **[확인]** 현재 `base_target_kbps`(720p 30fps H.264 `1500 kbps`)가 "원본 저화질 판정 기준(`source_kbps`)"과 "인코더 출력 크기 기준(`target_kbps`)"을 함께 맡아 세 가지 모순이 생김
  1. **이중 눈금**: 화질 등급 판정(`resolve_quality_zone`)은 `ENCODER_SIZE_FACTORS` 없이 `1500 kbps` 기준 `r_out`을 쓰고, 예상 용량(`size_estimator`)은 `ENCODER_SIZE_FACTORS`(예: `hevc_nvenc 2.60`)를 곱해 `1.2 < r_out < ~2.6` 구간 영상이 "과화질이지만 예상 절약 0 MB라 `PASS_LOW_SAVED`"로 탈락함
  2. **원본 저화질 기준 흔들림과 기울기 불일치**: `calc_optimal_pair`가 `source_kbps`에도 `baseline_cq`를 넣고(`K=6.0` 고정), `target_kbps`는 인코더별 `K / scale`을 써서 `baseline_cq`를 바꾸면 원본 저화질 보호 경계가 흔들리고 `libx265`/`libx264`에서 `source`/`target` 비율이 틀어짐
  3. **UI 설명과 이중 조정 함정**: 설정창은 `base_target_kbps`를 "화질 기준값 수준"으로 설명하지만 실제 코드는 `REFERENCE_CQ = 22.0` 고정 원점으로 환산하며, 현재 `baseline_cq`와 인코더 조합의 실제 예상 출력 비트레이트가 보이지 않음
- 방향(`E3-4`, `E1-I` 새 상수와 `E2`/`E3-1`~`E3-3` 반영 뒤 적용)
  1. **기준 분리**: `source_opt_kbps`(원본 저화질 판정 `r_src`)는 `baseline_cq`와 인코더에서 분리해 객관적 기준(`base_target_kbps` 기반)으로 고정하고, `target_output_kbps`(과화질/절약 판정 `r_out`)는 선택된 인코더와 `baseline_cq`, `ENCODER_SIZE_FACTORS`를 모두 반영한 예상 출력 비트레이트로 통일. `size_estimator`는 보정된 `r_out`을 그대로 써 중복 보정을 제거
  2. **양방향 연동 UI**: 설정창 `화질 기준값(baseline_cq)`과 `예상 출력 비트레이트(720p 30fps, 현재 인코더 기준)`를 역변환 수식으로 양방향 실시간 연동(저장 원천은 `baseline_cq` 단일 유지, 인코더 변경 시 비트레이트 표시 자동 갱신)
  3. **고급 기준 분리**: 기존 `base_target_kbps`(원본 저화질 기준 비트레이트)와 `base_width`, `base_height`, `base_fps`는 역할과 설명을 명확히 해 `고급 기준` 영역으로 분리
  4. **기본 `baseline_cq` 유지 여부**: `E1-I`에서 새 인자 기준 `ENCODER_SIZE_FACTORS`가 확정된 뒤 `G1`에서 `22.0` 유지 또는 조정안을 함께 결정

---

## 4. 측정 규칙(`E1`)

### 4.1 표본

`_ref/`는 읽기 전용, 출력은 시스템 임시 폴더. `_ref/clips`에는 하위 폴더도 있으므로 파일만 씀. 배정은 아래로 고정하고 결과를 본 뒤 바꾸지 않음.

| 용도 | 표본 | 쓰는 때 |
| :--- | :--- | :--- |
| 조정용 11개 | `video1`(4K24), `video2`(4K60 VR), `video3`(4K30), `video6`(4K30), `video7`(1080p30), `video9`(1440p60 게임), `video10`(4K60 휴대폰), `video13`(1080p 애니메이션), `video14`(1080p), `video16`(1080p 10비트 SDR), `video17`(640x360) | 후보 고르기, 상수 맞추기 |
| 검증용 6개 | `video4`(4K30), `video5`(4K30 저비트레이트), `video8`(1440p60 화면 녹화), `video11`(4K60 HEVC 휴대폰), `video15`(1080p30), `video18`(640x360) | 후보가 정해진 뒤 1회만 |
| 저해상도 확인 | `_ref/video22`, `_ref/video23`(`_ref` 바로 아래, 320x240과 480x360) | 실행 성공 여부만. 화질 판정에 넣지 않음 |
| 제외 | `video19`(인터레이스), `video12`(HDR), `video20`, `video21`, `video24`(너무 작거나 10fps) | - |

- 기존 `K`, 매핑, 크기 계수는 18개 모두로 맞춘 값이므로 검증용은 **`E1`의 후보 선택에 대해서만** 독립임. 이 한계를 기록에 적음
- CPU 인코더(`E1-C`)의 조정용은 1080p 이하와 1440p만: `video7`, `video9`, `video13`, `video14`, `video17`. 검증용은 `video8`, `video15`, `video18`
- 10비트 SDR 표본 `video16`은 8비트 원본에서 만든 합성 표본이고 실제 10비트 원본은 구할 수 없음(사용자 확인, 2026-12-02). 10비트 원본의 결론은 명령 동작과 10비트 유지 확인에 한정하고, 예상 용량과 품질값 매핑은 현행 값을 유지하며, 기록에 "합성 10비트 표본 기준, 실제 10비트 원본 미검증"이라고 적음(`U5` 답에 따름)
- 구간은 10초 지점 6초(`SEGMENT_START_SEC`, `SEGMENT_SEC`). 원본이 16초보다 짧으면 `min(10, 길이 - 6)`, 6초보다 짧으면 전체
- 제품 인자는 `build_encode_plan`과 `build_sample_ffmpeg_args`로만 만들고, 변형은 그 목록을 고쳐 만듦

### 4.2 지표와 명령
- 품질값은 18, 22, 26, 30의 4점. 유효점(4.3절)이 4개가 안 되면 34, 38을 차례로 더하고, 그래도 모자라면 그 표본은 "측정 불가"
- 같은 CQ끼리 크기만 비교하지 않음. 비교는 항상 BD-Rate(같은 화질에서의 크기 차)
- 먼저 패킷 MD5로 **효과 없는 옵션을 걸러낸 뒤** 남은 것만 화질을 잼
- 지표는 주 지표 **VMAF-NEG 평균**, 보조 지표 VMAF 평균, XPSNR(Y), SSIM, CAMBI 평균, VMAF 하위 5% 프레임 평균, 인코딩 시간
- AQ는 VMAF가 나빠지고 체감이 좋아질 수 있으므로 지표가 갈리면(4.3절 `SPLIT`) 같은 크기 비교 화면을 사용자에게 보여 주고 정함
- 시간 측정은 워커 0개, 테스트 0개에서 순차 3회의 중앙값. 동시 실행 2/3 처리량은 채택 후보가 정해진 뒤 1회

실행해 확인한 명령(작업 폴더에서 실행, 로그 경로는 상대 경로):

```
# VMAF + NEG + CAMBI + SSIM을 한 번에. 0번이 결과, 1번이 기준 구간
ffmpeg -hide_banner -nostdin -i dist.mp4 -i ref.mkv -lavfi "[0:v]settb=AVTB,setpts=PTS-STARTPTS[d];[1:v]settb=AVTB,setpts=PTS-STARTPTS[r];[d][r]libvmaf=model='version=vmaf_v0.6.1\:name=vmaf|version=vmaf_v0.6.1neg\:name=neg':feature='name=cambi|name=float_ssim':log_fmt=json:log_path=m.json:n_threads=8" -f null -
# XPSNR. stderr의 "XPSNR y: .. u: .. v: .." 줄을 읽음
ffmpeg -hide_banner -nostdin -i dist.mp4 -i ref.mkv -lavfi "[0:v]settb=AVTB,setpts=PTS-STARTPTS[d];[1:v]settb=AVTB,setpts=PTS-STARTPTS[r];[d][r]xpsnr" -f null -
# 패킷 MD5(옵션 효과 유무). 컨테이너 시각 정보에 흔들리지 않음
ffmpeg -v error -i out.mp4 -map 0:v:0 -c copy -f md5 -
# 디코더 일치: 두 줄의 MD5 비교
ffmpeg -v error -hwaccel auto -i in.mp4 -map 0:v:0 -pix_fmt yuv420p10le -f md5 -
ffmpeg -v error -i in.mp4 -map 0:v:0 -pix_fmt yuv420p10le -f md5 -
```

- 값 읽기: `pooled_metrics.vmaf.mean`, `.neg.mean`, `.cambi.mean`, `.float_ssim.mean`. 하위 5%는 `frames[].metrics.vmaf`를 오름차순 정렬해 앞쪽 `max(1, 프레임 수 x 0.05)`개의 평균
- 4K(긴 변 3840 이상)는 `vmaf_4k_v0.6.1`과 `vmaf_4k_v0.6.1neg`. 모델 선택은 `quality_probe.vmaf_model_for`를 따름
- 8비트와 10비트를 비교할 때는 양쪽에 `format=yuv420p10le`를 `setpts` 앞에 붙임
- 크기는 파일 크기가 아니라 주 영상 패킷 합(`ffprobe -select_streams v:0 -show_entries packet=size`)이고, kbps = 합 x 8 / 1000 / 실제 길이(초)

### 4.3 채택 기준과 판정식

| 변화 | 조정용 중앙값 | 검증용 | 시간 |
| :--- | :--- | :--- | :--- |
| 인코더 인자 | BD-Rate `-3%` 이상 | 나빠진 표본(`+2%` 초과) 1개 이하 | `+30%` 이내. `-8%` 이상이면 `+100%`까지 사용자 선택 |
| 10비트 승격 | BD-Rate `-3%` 이상 또는 CAMBI 개선 | 같음 | `+25%` 이내와 사용자 기기 확인 |
| 2초 선택지 | 크기 `-4%` 이상 | 간격 초과 0건 | - |
| 레벨 상한 해제 | 같은 크기에서 VMAF `+0.5` 이상 | 현행 대비 크기 `+10%` 초과 0건 | - |
| 연속 배율 | `fit_tier` 대비 BD-Rate `-2%` 이상 | 같음 | - |

- 위 수치는 착수용 초기값이며 `E1` 시작 전 `U3`에서 확정하고, 결과를 본 뒤에는 바꾸지 않음
- 기준에 못 미치면 **현행 유지가 결론**이며, 근거 문장만 샤나에서 실측으로 바꿈. 바꾸기 위해 바꾸지 않음

**BD-Rate 계산**: 표본 하나의 현행 곡선과 후보 곡선에서 (kbps, VMAF-NEG) 점을 화질 순으로 놓고, 두 축이 모두 증가하지 않는 점을 버림(VMAF가 100 근처에서 눌린 점 제거). 남은 점이 양쪽 다 4개 이상이면 `log10(kbps)`를 화질 축에서 PCHIP로 보간하고, 겹치는 화질 구간에서 후보와 현행의 차를 적분해 평균 `m`을 구함. BD-Rate = `(10^m - 1) x 100`. 겹침이 짧은 쪽 곡선 범위의 50% 미만이면 측정 불가. 음수가 이득

**판정 순서**(위에서부터 처음 맞는 줄, `policy_bdrate.judge`가 구현):

| # | 조건 | 판정 |
| :---: | :--- | :--- |
| 1 | 측정된 조정용 표본이 배정의 70% 미만 | `KEEP`(사유: 표본 부족) |
| 2 | 조정용 BD-Rate 중앙값이 `-3.0%`보다 큼(이득이 작음) | `KEEP` |
| 3 | 검증용에서 BD-Rate `+2.0%` 초과가 2개 이상 | `KEEP` |
| 4 | 시간 비율(조정용 합계, 후보 / 현행)이 `2.00` 초과 | `KEEP` |
| 5 | 시간 비율이 `1.30` 초과이고 중앙값이 `-8.0%`보다 큼 | `KEEP` |
| 6 | 시간 비율이 `1.30` 초과이고 중앙값이 `-8.0%` 이하 | `SPLIT`(사용자 선택) |
| 7 | 보조 지표 중 하나라도 반대(조정용 중앙값이 XPSNR 또는 SSIM BD-Rate `+2.0%` 초과, 또는 CAMBI가 같은 화질에서 `+0.5` 초과 증가, 또는 하위 5% VMAF가 `-0.5` 초과 감소) | `SPLIT`(비교 화면을 만들어 사용자에게) |
| 8 | 그 밖 | `ADOPT` |

- 경계값은 "이상/이하"에 포함. 예: 중앙값 `-3.0%`는 2번에 걸리지 않음. 시간 `1.30`은 5번에 걸리지 않음
- CAMBI와 하위 5%의 같은 화질 비교: 현행 22의 VMAF-NEG와 같은 점에서 후보 값을 선형 보간해 뺌
- `U3`에서 다른 선택지를 고르면 2, 4, 5번의 세 숫자만 바꿈. B(속도 우선)는 `1.10`과 `2번 -3.0%`, 6번 없음. C(용량 우선)는 5번 없이 `2.00`까지 `ADOPT`
- 10비트 승격: 2번을 "중앙값 `-3.0%` 이하 **또는** CAMBI 중앙값 `-0.5` 이하"로, 시간 상한을 `1.25`로 바꿔 같은 순서로 판정하고 `ADOPT`여도 `U4` 기기 확인 전에는 켜지 않음
- 여러 후보가 `ADOPT`면 조정용 중앙값이 가장 낮은 하나. 차이가 `0.5%p` 이내면 더 빠른 쪽, 그것도 같으면 옵션이 적은 쪽

### 4.4 측정 도구 명령 명세(`scripts/measure_policy.py`)

공통 인자: `--clips-dir`, `--out-dir`(임시 폴더, 필수), `--set tune|holdout`(4.1절 표를 코드 상수로 둠), `--clips`(쉼표, 접두사), `--encoder`, `--max-minutes`(기본 없음=제한 없이 끝까지, 지정하면 그 시간 안에서만 시작). 종료 코드 `0` 완료, `3` 시간 때문에 남음(같은 명령을 다시 실행하면 이어짐), `1` 실패. 변형은 `--variant 이름=옵션=값,옵션=값`으로 여러 번 받고 `이름=`은 현행.

| 명령 | 하는 일 | 결과 행의 키 |
| :--- | :--- | :--- |
| `noop` | 변형마다 22와 30에서 패킷 MD5를 현행과 비교 | `clip, encoder, variant, quality, md5, same_as_base, exit_code, stderr_tail` |
| `curve` | 변형 x 품질값 격자의 크기, 지표, 시간 | `clip, encoder, variant, quality, kbps, vmaf, neg, vmaf_low5, xpsnr_y, ssim, cambi, encode_sec` |
| `summary` | `curve` 행에서 표본별 BD-Rate, 중앙값, 시간 비율, 판정 | `variant, per_clip, median_bd_rate, worst, time_ratio, verdict, reason` |
| `gop` | `-g`를 `round(fps)`와 `round(fps x 2)`로 바꾼 크기와 최대 키프레임 간격 | `clip, gop_sec, kbps, neg, max_keyframe_gap_sec` |
| `tenbit` | 8비트 원본을 8비트/10비트로 인코딩(비교는 10비트로 맞춤) | `curve`의 키 + `pix_fmt` |
| `level` | 4K60 표본의 현행, `-maxrate` 60M/80M/120M | `curve`의 키 + `maxrate_kbps, level, tier, avg_over_maxrate` |
| `scale` | 스케일러, `accurate_rnd`, 연속 배율 대 `fit_tier`, 최대 비트레이트 3안 | `curve`의 키 + `output_size, scaler, maxrate_rule` |
| `decode` | 디코더 MD5 일치와 디코딩 시간 | `clip, hw_md5, sw_md5, equal, hw_sec, sw_sec` |
| `constants` | 채택 인자로 `K`, 매핑, 크기 계수, 키프레임 증가율 계산 | `encoder, k, mapping, size_factor, keyframe_increase, clips, residuals` |
| `baseline` | 현행 인자의 전 표본 곡선과 예상 용량 오차 | `curve`의 키 + `expected_mb, actual_mb, ratio` |

---

## 5. 실행 단계

### 5.1 선행 작업(`6b`와 병행)

- **`D0` 골든 인자 테스트**: 활성 인코더 6종(`hevc_qsv`, `hevc_amf`는 인자 미확정이라 제외) x (원본 크기, 크롭, 축소, 10비트) x (MP4, MKV)의 명령 인자를 호환성 기준 `auto`로만 고정하고, `l62` 인자는 기존 `test_encoder_specs.py`에 맡김. `D2`, `E0-A`, `E0-B`, `E2`의 변경 범위를 이 테스트의 차이로 확인하므로 가장 먼저 병합
- `D1`~`D3`은 코드로 확인된 기존 결함이며 정책 전환과 무관하게 고침

| ID | 심각도 | 결함 | 수정과 수용 기준 |
| :---: | :---: | :--- | :--- |
| `D1` | medium | `sample_tuner_service.py`의 `plan_signature`가 크롭, 축소, 크기, `maxrate`, 픽셀 형식만 봄. 호환성 기준을 바꿔도 옛 정밀 결정 결과를 씀 | 품질값과 경로를 뺀 실제 영상 인자 목록으로 서명을 만듦. 인자, GOP, 프로필, 레벨이 바뀌면 키가 달라지는 테스트. 이후 인자 변경은 자동 무효화 |
| `D2` | medium | AV1이 10비트 SDR을 안내 없이 8비트로 내림 | 인코더 정의에 10비트 프로필을 두고(HEVC `main10`, `av1_nvenc` `0`, `libsvtav1` 없음) AV1도 10비트 유지. `video16`에서 SVT-AV1 8비트/10비트 크기와 VMAF를 기록. `av1_nvenc`는 인자 테스트까지만이라고 보고에 적음 |
| `D3` | low | `messages.py`의 `format_maxrate_detail`, `models.py`의 `maxrate_headroom`이 실제 적용 값이 아니라 규격 상한을 표시 | 적용 값은 `general_maxrate_kbps` 결과를 씀. 기준 비트레이트를 낮춘 설정에서 문구와 명령의 값이 같은 테스트 |

### 5.2 `E0` 결과가 변하지 않는 정리
- **`E0-A` 탈샤나**: 이름, 주석, 문구를 정리(3.7절). 무효 인자 제거는 별도 병합으로 하고 골든 차이와 바이트 동일 확인을 같이 남김. 카드 7.6절
- **`E0-B` 호환성 기준 제거**: 3.1절. `U1` 확정됨(2026-11-30), `205` 병합 뒤 착수. `l62` 테스트는 여기서 지우고, 완료 조건은 자동 설정의 `D0` 골든 인자 무변화. 계획서 결정 25와 27의 호환성 기준 문장 개정, 용어표, README, F1의 해당 항목도 같은 묶음에서 갱신(`setting` 스킬 절차). 카드 7.5절
- **`E0-C` 측정 도구**: `scripts/measure_policy.py`(옵션 걸러내기, 곡선, BD-Rate, 캐시 이어 쓰기)와 순수 파이썬 BD-Rate 함수, 합성 곡선 단위 테스트. 기존 `measure_5d_*` 함수를 재사용하고 복제하지 않음. 명세 4.4절, 카드 7.7절
- **기준선 `B0`**: 아래 절차. **재기 전에 `U5`, 잰 뒤 `E1` 전에 `U3`를 물음**(6.4절 카드)
  1. 작업 트리가 깨끗하고 워커 0개, 자동 감사 꺼짐을 확인(꺼짐은 큐 담당에게 요청). `ffmpeg -version` 첫 줄을 기록
  2. `baseline`을 활성 인코더마다 `--set tune`, `--set holdout`으로 실행(`av1_nvenc`는 열리지 않으면 "확인 못 함"). 종료 코드 3이 나오면(`--max-minutes`를 지정했을 때만) 같은 명령을 반복
  3. 같은 명령의 캐시를 지우고 조정용 3개(`video7`, `video9`, `video10`)를 다시 재 크기가 바이트까지 같고 VMAF-NEG 차이가 `0.01` 이하인지 확인. 다르면 0.3절 6번
  4. 12.31절에 표로 적음: 인코더별 BD 곡선 4점, 예상 용량 오차(`actual / expected`)의 중앙값, 10/90 백분위, 최댓값, 표본당 시간. 장치 이름과 홈 경로는 적지 않음
  5. `E4`에서 같은 조건으로 견줄 실행 기준(절약 목적 폐기 건수, 조기 중단 건수)을 전 표본 1회 `EncodeRunner` 실행으로 같이 기록
  6. `git tag pre-encode-policy`(로컬만, 푸시하지 않음)

### 5.3 `E1` 실측(제품 코드 무변경)
- 워커가 아니라 검토 담당이 백그라운드로 실행. `--max-minutes`는 쓰지 않고 끝까지 실행함. 중간에 멈추면 같은 명령을 다시 실행해 캐시로 이어 감
- 모든 묶음의 절차는 같음: (1) 조정용 측정 -> (2) `summary`로 판정 -> (3) `ADOPT`, `SPLIT` 후보만 검증용 측정 -> (4) `summary` 최종 판정 -> (5) 12절에 명령, 표, 판정, 실패한 조합을 적음. 검증용을 본 뒤에 후보를 더하거나 값을 바꾸지 않음
- 품질 변형은 항상 **하나씩** 잰 뒤 `ADOPT`끼리만 조합. 조합은 단독 최선보다 BD-Rate가 `1.0%p` 이상 좋을 때만 채택

| 묶음 | 내용 | 선행 |
| :---: | :--- | :--- |
| `E1-A` | NVENC 옵션 효과 유무 걸러내기(패킷 MD5) | `B0` |
| `E1-B` | 남은 NVENC 옵션 BD-Rate, 하나씩 -> 좋은 것끼리 조합 | A |
| `E1-C` | CPU 인코더 인자(1080p 이하 표본) | `B0` |
| `E1-D` | GOP 1초/2초, NVENC 장면 전환, 최대 간격 | B |
| `E1-E` | 8비트 원본의 10비트 출력, CAMBI | B |
| `E1-F` | 4K60 상한: 현행 / `-maxrate` / `-maxrate` + 방안 B 한도 확대 | B |
| `E1-G` | 스케일러, `accurate_rnd`, 연속 배율 대 `fit_tier`, 최대 비트레이트 (가)(나)(다) | B |
| `E1-H` | 디코더 `framemd5`와 속도 | `B0` |
| `E1-I` | **채택 후보 인자로 `K`, 매핑, 크기 계수, 키프레임 증가율 측정**(`E2` 원자적 교체를 위해 실측 단계에서 선행 확보) | B~H |

묶음별 격자(이 밖의 조합은 재지 않음):

| 묶음 | 변형 | 표본 | 판정에서 특히 볼 것 |
| :---: | :--- | :--- | :--- |
| `E1-A` | `hevc_nvenc`, `h264_nvenc` 각각: `-preset p5`/`p6`/`p7`, `-multipass qres`/`fullres`, `-rc-lookahead 16`/`32`, `-spatial-aq 1`(강도 4/8/12), `-temporal-aq 1`, `-tune uhq`(HEVC만), `-lookahead_level 1` + `-rc-lookahead 16`(HEVC만), `-tf_level 4` + `-bf 4`(HEVC만) | `video7`, `video9`, `video10` | MD5가 같으면 제외. 종료 코드가 0이 아니면 "이 장치에서 안 됨"으로 적고 제외 |
| `E1-B` | A에서 남은 것 하나씩, 이어서 조합 | 조정용 전체 | `-spatial-aq`는 4.3절 7번(지표 갈림)에 걸리기 쉬움 |
| `E1-C` | `libx265`: `-preset slow`, `aq-mode=3`, `no-sao=1`, `limit-sao=1`. `libx264`: `-preset slow`, `-aq-mode 3`. `libsvtav1`: `-preset 6`, `tune=0`(svtav1-params), 현행의 `enable-overlays`를 뺀 것 | CPU 표본(4.1절) | `x265`, `svtav1` 옵션은 `-x265-params`, `-svtav1-params`에 **기존 값과 합쳐** 넣음 |
| `E1-D` | `gop` 1초/2초. B에서 룩어헤드가 채택되면 `-no-scenecut 1` 유무 | 조정용 전체 + 합성 VFR 1개(23.976 -> 59.94 혼합) | 2초의 최대 간격 `<= 2.2초`, 1초의 최대 간격 `<= 1.1초` |
| `E1-E` | `tenbit`: `hevc_nvenc`, `libx265`, `libsvtav1` | 조정용 중 8비트 원본 | 끝나면 곧바로 `U4` 시험 파일 3개를 만들어 전달 |
| `E1-F` | `level`: 현행, 60M, 80M, 120M. 80M 이상은 방안 B 한도 `+6.0`과 `+10.0`을 **계산으로** 비교(제품 코드를 고치지 않음) | `video2`, `video10`, 검증용 `video11` | 현행 대비 크기 `+10%` 초과가 하나라도 있으면 `KEEP` |
| `E1-G` | 스케일러 `bicubic`/`lanczos`/`spline`, `accurate_rnd` 유무(8비트), 연속 배율 대 `fit_tier`, 최대 비트레이트 (가)(나)(다) | 축소되는 조정용(4K, 1440p) -> 1080p, 720p | 축소 비교는 원본 크기로 되돌린 화면끼리(`bicubic`) |
| `E1-H` | `decode` | HEVC, AV1, 10비트 표본 | 하나라도 MD5가 다르면 현행 유지로 적고 원인 조사는 별도 |
| `E1-I` | `constants`: B~G에서 `ADOPT`인 인자로 다시 측정 | 조정용으로 맞추고 검증용으로 오차 확인 | 검증용 예상 용량 오차 중앙값이 `B0`보다 나쁘면 그 인자를 `KEEP`으로 되돌림 |

- 옵션 표기: NVENC AQ는 하이픈(`-spatial-aq`)으로 씀(`av1_nvenc`는 밑줄 이름이 없음). `h264_nvenc`는 `-tune uhq`를 받지 않고 `-lookahead_level`은 열기에 실패함(2026-11-30 확인). `hevc_nvenc`의 `-tf_level 4`는 단독이면 `invalid param`으로 실패해 `-bf 4`와 함께 한 번만 시도
- 5.1 옵션 구분 **[가설]**: `preset`, `multipass`, `rc-lookahead`, `spatial-aq`, `temporal-aq`, `aq-strength`, `b_ref_mode`, `tune hq`는 5.1에 있고 `tune uhq`, `tf_level`, `lookahead_level`은 이후 추가. 채택 전에 5.1 빌드의 `ffmpeg -h encoder=hevc_nvenc` 출력으로 확인하고, 빌드를 구하지 못하면 이후 추가된 것으로 다룸(5.4.1절 대체 필요)
- 산출물: 12.29절부터 묶음마다 한 절, 채택/유지 표(아래 열), 검증용 결과. 여기서 **사용자 결정 게이트 `G1`**(`U2`, `U4`와 채택/유지 표, 6.4절 카드)
- 채택/유지 표의 열: `항목 ID | 인코더 | 현행 인자 | 후보 인자 | 조정용 중앙값 | 검증용 최악 | 시간 비율 | 보조 지표 | 판정 | 바뀌는 상수(옛 값 -> 새 값) | 5.1 여부`. 모든 칸이 차야 `G1`에 올림

### 5.4 `E2` 인자와 상수의 원자적 교체
- 한 병합에 인자, 상수(`E1-I`), 능력 시험, 캐시 버전, 예상 용량, 테스트를 함께 넣음. 인자만 바꾼 커밋을 `main`에 두지 않음
- 순서(각각 독립 병합): `E2-0` 인자 판 번호(7.8절, 하나라도 채택되면 먼저) -> `E2-1` NVENC -> `E2-2` CPU 인코더 -> `E2-3` 10비트(`U4` 답 필요) -> `E2-4` GOP(`U2` 답 필요). `E1`에서 유지로 결론 난 항목은 건너뜀. 모두 유지면 `E2-0`도 하지 않음
- 카드는 7.9절 틀을 `G1` 표의 값으로 채움
- 공통 수용 기준(검토 담당이 병합 전에 확인)
  1. 골든 인자의 차이가 승인 항목뿐
  2. 검증용 표본에서 예상 용량 오차의 중앙값과 최댓값이 `B0`보다 나빠지지 않음(`baseline --set holdout`을 브랜치에서 다시 실행)
  3. 절약 목적 폐기 건수와 조기 중단 오중단이 `B0`보다 늘지 않음
  4. 옵션을 못 쓰는 장치를 흉내 낸 시험에서 기본 인자로 내려가 인코딩이 끝남(5.4.1절이 적용될 때)
  5. 옛 `plan_json` 배치는 이어 하지 않고 `인코딩 방식이 바뀌어 재개 제외`로 건너뛰며 원본과 교체 대기 결과는 그대로 남음(`E2-0`)
- 화질 분석 값에 영향을 주는 항목(`E3`의 스케일러, `accurate_rnd`)만 `frame_analysis.py`의 방식 버전을 올림. 인코더 인자만 바뀌는 `E2`는 화질 분석 버전을 올리지 않음

#### 5.4.1 옵션 대체(채택 옵션이 5.1 이후이거나 장치에 따라 다를 때만)
1. `EncoderSpec`에 `fallback_args: tuple[str, ...] | None`을 둠. 권장 인자는 `base_args`, 대체 인자는 **현행 `NVENC_BASE_ARGS` 그대로**
2. `encoder_trial.py`의 시험 명령은 권장 인자와 픽셀 형식(8비트, 10비트 유지 인코더는 10비트도)까지 넣음. 권장이 실패하면 대체 인자로 한 번 더 시험하고 결과를 `recommended`, `fallback`, `unusable` 중 하나로 저장. 캐시 키에 인자 목록을 더함
3. 배치를 시작할 때 결과를 `EncodeSettings.args_variant`(기본 `recommended`)로 고정해 이어 하기에서도 같은 값을 씀. 시험 결과가 아직 없으면 `fallback`으로 시작(느려지지 않고 안전)
4. `fallback`이어도 인코더를 선택지에서 숨기지 않음. 숨기는 것은 `unusable`뿐
5. 상수는 변형별로 두지 않음. 대체 인자의 크기가 권장 상수의 예상과 `+-10%`를 넘게 다르면(`E1-I`에서 확인) 그 옵션은 채택하지 않음
6. 정밀 결정 캐시는 `D1`의 서명이 인자를 담으므로 변형이 바뀌면 자동으로 다른 키가 됨. 별도 처리 금지

### 5.5 `E3` 축소 및 비트레이트 기준 모델 정책
- `E1-G` 결론에 따라 최대 비트레이트 규칙 통일, 연속 배율 승격 또는 제거, 스케일러를 반영하고, 이어서 3.8절의 비트레이트 기준 분리와 설정창 양방향 연동(`E3-4`)을 적용. 결정 2, 3, 5, 6 개정 표를 먼저 승인
- 수용 기준: 축소 표본의 크기가 `B0`보다 커지면 같은 화질 기준으로 정당화되어야 하며, `E3-4` 반영 뒤 `과화질` 판정과 예상 용량 절약이 같은 눈금으로 일치해야 함
- 진행(항목마다 독립 병합, `E3-1`~`E3-3`이 `KEEP`이면 코드 변경 없이 근거 문장만)
  1. `E3-1` 최대 비트레이트: 판정(`downscale_resolver.py`), 명령(`encode_job.py`), 정밀 결정(`precise_tune_policy.py`), F1 예시(`help_concepts_page.py`)의 네 곳이 같은 함수를 쓰는지 `grep -rn general_maxrate_kbps src`로 확인한 뒤 함수 하나만 바꿈
  2. `E3-2` 연속 배율: 제거면 `DownscaleEstimate.continuous`와 그 분기, 문구, 테스트, F1을 같이 지움. 승격이면 `fit_tier`가 없을 때의 동작과 규격 상한을 `G1` 표에 먼저 적어 승인
  3. `E3-3` 스케일러, `accurate_rnd`: 바꾸면 화질 분석 임계값(98.0/0.996) 판정이 18개에서 같은지 확인하고 방식 버전을 올림. 버전 규칙은 `frame_analysis.py`의 버전 상수 주석(보간 오프셋이 옛 값과 겹치지 않고 `CROP_SCAN_VERSION`과도 겹치지 않아야 함). 판정이 1개라도 바뀌면 사용자에게 물음
  4. `E3-4` 비트레이트 기준 분리와 양방향 연동 UI(7.10절, 코어와 UI 2건 분리):
     - `E3-4a`(코어): `calc_optimal_pair`에서 `source_opt_kbps`를 `baseline_cq`에서 분리하고 `target_output_kbps`에 `ENCODER_SIZE_FACTORS`를 통합, `size_estimator` 중복 보정 제거, `quality_target.py`에 `baseline_cq <-> 720p 30fps 예상 출력 비트레이트` 역변환 순수 함수 추가
     - `E3-4b`(UI): 설정창 `화질 기준값` <-> `예상 출력 비트레이트(720p 30fps)` 양방향 실시간 연동(저장값은 `baseline_cq` 단일 유지), `base_target_kbps`(원본 저화질 기준)와 `base_width`/`base_height`/`base_fps`를 `고급 기준`으로 분리. UI 문구는 `TERMINOLOGY.md`와 `IMPLEMENTATION_PLAN.md` 0.2절, 11절 절차를 따름
- 설정 왕복이 바뀌면 `setting` 스킬, 문구가 바뀌면 `TERMINOLOGY.md`를 먼저 고침

### 5.6 `E4` 종합 검증
- 전 표본을 실제 `EncodeRunner`로 인코딩해 예측/실제, 폐기, 조기 중단, 처리 시간, 트랙 보존, `E3-4` 기준 분리 뒤 과화질/저화질 판정 정합성을 `B0`와 대조. 상수가 빗나가면 해당 `E2`/`E3` 항목을 되돌림
- 실기: 이 PC 재생, 사용자의 VR 기기와 AI 변환 도구, 구형 재생기
- 순서
  1. `REVIEW_PLAN_6B.md`의 `E2E-1`을 다시 실행해 모두 통과
  2. `baseline`을 전 표본에 다시 실행해 12절에 `B0`와 나란히 적음
  3. 합격: 인코더별 예상 용량 오차 중앙값의 1에서 벗어난 정도가 `B0` 이하, 최댓값 `B0 x 1.05` 이하, 폐기와 조기 중단 건수 `B0` 이하, 트랙 수 불일치 0건, 처리 시간이 `U3`에서 허용한 비율 이하
  4. 하나라도 어긋나면 마지막에 병합한 `E2`/`E3`부터 하나씩 `git revert`하고 2번을 다시 함. 되돌린 뒤 `ENCODE_ARGS_REVISION`은 **내리지 않고 하나 더 올림**
  5. 실기 확인 항목을 사람 확인으로 올리고 답을 기다림

### 5.7 `E5` 마감
- F1 네 탭, `TERMINOLOGY.md`, `README.md`, `ARCHITECTURE.md`, 결정 2, 3, 5, 6, 7, 14, 22, 25 개정, 4.3절 인코더 표, 6.1절 수용 기준, `TODO.md` 동기화
- 계획서 본문의 샤나 근거는 역사 문서로 옮기고 정기 통합 리뷰 1회
- 담당 나누기: F1, README, ARCHITECTURE, TERMINOLOGY는 워커(`help-sync-after-policy`, `allow_gui: true`, 파일 8개 이하로 나눔). 계획서, 역사 문서, 측정 기록, `TODO.md`는 검토 담당
- 완료 확인: `grep -rniE "샤나|shana" src scripts README.md ARCHITECTURE.md TERMINOLOGY.md` 0줄, F1 수식 예시가 새 상수로 계산됨(`test_help_sync`), `check.ps1` 통과와 트리 해시 기록

### 5.8 되돌리기
- 단계마다 독립 병합이라 병합 커밋 `git revert`로 되돌림(히스토리 덮어쓰기 금지). 캐시는 `D1` 이후 인자 서명으로 구분되어 되돌려도 섞이지 않음
- 결과 파일은 되돌릴 수 없으므로 `E4` 통과 전에는 사용자 실자료에 `결과 정책: 원본 교체`를 쓰지 않도록 안내

---

## 6. 사용자 결정

계획서 8절의 결정 1~34와 헷갈리지 않게 `U` 번호를 씀.

### 6.1 확정(2026-11-30 사용자 답변)

| # | 결정 | 확정 내용 | 적용 |
| :---: | :--- | :--- | :--- |
| `U1` | `호환성 기준` 설정 | 설정과 `l62` 보정을 제거. 자동 레벨 상한은 재생 호환과 용량 안전 근거로 유지 | 순서 4 `E0-B`. 계획서 결정 25, 27 개정 문구도 그때 작성 |
| `U6` | 밀린 정기 리뷰(`eccf941` 이후) | `6b` 전수 대조(`REVIEW_PLAN_6B.md`)로 갈음 | 전 세션이 끝난 뒤 계획서 13.5절에 기준 커밋을 기록 |

### 6.2 미결정 목록과 묻는 시점
사용자가 실제로 정해야 할 때 정하겠다고 지정한 항목임(2026-11-30). **운영 모드가 `자동`이어도 추천안으로 진행하지 않고 멈춰 물음**(`REVIEW.md` 7.6절 게이트 8의 사용자 개별 지정 항목). 순서 번호는 계획서 13.5절 표.

| # | 정할 것 | 묻는 시점 | 답이 없으면 멈추는 작업 | 상태 |
| :---: | :--- | :--- | :--- | :---: |
| `U5` | 10비트 SDR 추가 표본 | 순서 7 시작, 기준선 `B0`를 재기 전 | `B0`와 그 뒤 전부(`E0-A`, `E0-C`는 진행 가능) | 답변(2026-12-02): 실제 10비트 표본 제공 불가. `video16`은 8비트 합성이므로 10비트 결론은 명령 동작과 10비트 유지 확인에 한정하고 예상 용량과 매핑은 현행 값 유지, 기록에 "합성 10비트 표본 기준, 실제 10비트 원본 미검증"을 적음 |
| `U3` | 속도 예산과 채택 기준 | 순서 7 끝, `B0` 뒤 `E1` 시작 전 | `E1` 전부 | 사전 답변(2026-12-03): 6.5절 |
| `U2` | 키프레임 간격 선택지 | 순서 8 끝, `G1` | `E2-4` | 사전 답변(2026-12-03): 6.5절 |
| `U4` | 8비트 원본의 10비트 출력 | 순서 8 끝, `G1`(기기 시험 파일은 `E1-E` 직후 먼저 전달) | `E2-3`(이 항목만 보류하고 나머지는 계속) | 사전 답변(2026-12-03): 6.5절 |

### 6.3 묻는 절차
1. 그 시점의 담당 에이전트가 아래 카드의 **준비 자료를 먼저 모두 만들고** 묻음. 자료 없이 추천안만 묻지 않음
2. 질문은 `human-check` 스킬 양식(배경, 경과, 사용자 관점의 문제, 선택지, 답이 없으면, 답하는 법)으로 쓰고 카드의 빈칸을 실측값으로 채움. 채팅 질문과 브리지 사람 확인 항목(`결정 필요`)을 함께 남김
3. 카드의 추천은 2026-11-30 기준이므로 실측이 다르면 추천을 바꾸고 그 이유를 적음
4. 답을 받으면 6.2절 상태와 6.1절 표에 날짜와 함께 옮기고, 영향받는 절과 계획서 8절 결정의 개정 필요 여부를 확인함
5. 한 시점에 묻는 것은 그 시점의 항목만. `G1`에서는 `U2`, `U4`, `E1` 채택/유지 표와 함께 `E1-I` 새 크기 계수 기준 기본 `baseline_cq`(22.0 유지 또는 조정) 방향을 한 번에 물음

### 6.4 결정 카드

#### `U5` 10비트 SDR 추가 표본
- **왜 필요한가**: 10비트 출력 정책을 재려면 원본이 10비트인 SDR 영상이 필요한데 현재 `video16` 하나뿐임. 하나로 정하면 그 영상에만 맞는 값이 될 수 있음
- **준비 자료**: 10비트 SDR인지 확인하는 방법(앱의 상세 정보에 보이는 픽셀 형식, 또는 `ffprobe`의 `pix_fmt`가 `yuv420p10le`이고 `color_transfer`가 `smpte2084`, `arib-std-b67`이 아님), 원하는 종류(실사 1개, 애니메이션 1개, 1분 이상), `_ref/`에 넣는 방법
- **선택지**
  - A(추천): 2개 이상 제공. 10비트 상수를 여러 영상으로 확인
  - B: `video16`만 사용. 결론을 "표본 1개 기준"으로 적고, 10비트 원본의 예상 용량과 매핑은 현행 값을 유지
  - C: 담당이 8비트 표본으로 10비트 합성 원본을 만듦. 명령 동작 확인에만 쓰고 화질 근거로는 쓰지 않음
- **되돌리기**: 나중에 표본을 더해 해당 항목만 다시 잴 수 있음

#### `U3` 속도 예산과 채택 기준
- **왜 필요한가**: 화질 옵션은 대부분 인코딩 시간과 맞바꿈. 얼마까지 느려져도 되는지는 실측이 아니라 사용자 선호이고, 결과를 본 뒤 정하면 기준이 결과에 맞춰지므로 먼저 정함
- **준비 자료**: `B0`에서 잰 현행 처리 시간(1080p30 1시간, 4K60 10분 영상의 예상 소요), `+10%`, `+30%`, `+100%`일 때의 실제 시간, 현행 결과 크기에서 3%와 8%가 몇 MB인지
- **선택지**(절감은 같은 화질에서의 크기)
  - A(추천): 3% 이상 절감이면 `+30%`까지, 8% 이상이면 `+100%`까지(4.3절 표)
  - B 속도 우선: 3% 이상 절감이고 `+10%` 이내만
  - C 화질, 용량 우선: 3% 이상 절감이면 `+100%`까지
- **함께 정할 것**: CPU 인코더(`libx265`, `libx264`, `libsvtav1`)에 같은 기준을 쓸지 따로 둘지. 4.3절의 나머지 수치(검증용 허용 퇴행, 레벨 상한, 연속 배율)를 그대로 쓸지
- **되돌리기**: `E1` 시작 전에는 자유롭게 바꿈. 시작 뒤 바꾸면 이미 잰 곡선은 재사용하고 채택 판정만 다시 함

#### `U2` 키프레임 간격 선택지
- **왜 필요한가**: 간격이 길면 용량이 줄지만 탐색(재생 위치 이동)이 거칠어지고, "키프레임 1초화가 다른 무엇보다 우선"이라는 기존 결정과 부딪힘. 설정을 만들면 "1초 키프레임" 문구와 판정 여러 곳이 함께 바뀜
- **준비 자료**: `E1-D`의 1초/2초 크기 차(중앙값, 최댓값, 정적 영상과 실사 분리), 결과 키프레임 최대 간격(VFR 포함), 탐색 체감을 비교할 같은 영상의 1초/2초 파일 한 쌍, 바뀌는 파일과 문구 수
- **지금 아는 값**: 1초 GOP의 비용은 250프레임 GOP 대비 중앙값 5.1%, 정적 영상 최대 26.5%(12.16절). 2초와의 차이는 `video7` 4초 구간에서 1.0%뿐
- **선택지**
  - A(추천): 1초 기본 유지, 2초 선택지는 중앙값 4% 이상 줄 때만 추가
  - B: 1초 고정, 설정을 만들지 않음(가장 단순)
  - C: 절감과 무관하게 2초 선택지를 추가(기본 1초)
- **되돌리기**: 설정을 나중에 더하는 것은 쉬움. 2초로 인코딩한 결과는 재처리 방지 때문에 자동으로 다시 1초가 되지 않음

#### `U4` 8비트 원본의 10비트 출력
- **왜 필요한가**: 8비트 영상도 10비트로 인코딩하면 하늘, 어두운 장면의 띠(밴딩)가 줄고 용량이 줄 가능성이 있음. 대신 VR 기기나 AI 2D->3D 변환 도구, 옛 재생기가 10비트를 못 받으면 결과를 쓸 수 없음. H.264 출력은 8비트를 유지하므로 대상이 아님
- **준비 자료**: `E1-E`의 크기, VMAF, CAMBI, 시간 비교, 어두운 장면 비교 화면, **시험 파일 3개**(1080p HEVC 10비트, 4K60 HEVC 10비트, AV1 10비트. 각 30초)를 사용자가 정한 폴더에 전달
- **사용자가 확인할 것**: VR 기기에서 끊김 없이 재생되는지, AI 2D->3D 변환 도구가 입력으로 받고 색이 그대로인지, 평소 쓰는 재생기에서 열리는지. 결과를 `됨/안 됨/확인 못 함`으로 답함
- **선택지**
  - A(추천): 세 항목이 모두 `됨`이고 4.3절 기준을 넘을 때만 기본으로 켬. 하나라도 `안 됨`이나 `확인 못 함`이면 끔
  - B: 끄고 항목을 닫음(8비트 원본은 8비트 출력 유지)
  - C: 실측 기준만으로 정함(기기 확인 생략)
- **되돌리기**: 설정값이나 인자를 되돌리면 이후 인코딩은 8비트로 돌아가지만, 이미 만든 10비트 결과는 그대로 남음
- **관련 없음**: 10비트 원본을 10비트로 유지하는 것(`D2` 포함)은 기존 결정 27이라 이 결정과 무관하게 진행

### 6.5 사전 답변(2026-12-03 사용자)

사용자가 `E1` 전에 미리 정한 답임. 6.3절 1번(준비 자료를 먼저 만듦)은 이 답이 정한 조건의 근거로 쓰고, 조건 밖의 값이 나오면 6.4절 카드대로 묻고 멈춤. 추천안으로 먼저 진행하는 것이 아니라 사용자의 답을 따르는 것임

| # | 사전 답변 |
| :---: | :--- |
| `U3` | 가안 `A`: 3% 이상 절감이면 `+30%`까지, 8% 이상이면 `+100%`까지. CPU 인코더도 같은 기준이고 4.3절의 나머지 수치도 계획서 값 그대로. 설정창의 단계 선택지(표준/고화질)는 `E4` 통과 뒤 별도 항목으로 검토하고, `E1`은 모든 후보의 절감률과 시간 비율을 빠짐없이 기록함 |
| `U2` | 1초 기본 유지. `E1-D`에서 2초가 크기를 중앙값 4% 이상 줄일 때만 2초 선택지를 추가함. 자유 `n`초 설정과 영상별 자동 선택은 하지 않음(`keyframe_interval_sec` 임계값 연동, `E1-D` 검증 범위 때문) |
| `U4` | `A`. `E1-E` 직후 시험 파일 3개를 만들어 브리지 사람 확인에 파일 위치와 확인 방법을 상세히 적고, 답을 기다리지 않고 작업을 계속함. 세 항목이 모두 `됨`이고 4.3절 기준을 넘을 때만 켜며, 답이 없거나 하나라도 `안 됨`, `확인 못 함`이면 끔. `E2-3`만 보류하고 `E2-1`, `E2-2`, `E2-4`, `E3`, `E4`는 진행함. 답이 `됨`으로 늦게 오면 `E2-3`을 따로 추가하고 `baseline --set holdout`을 다시 실행해 확인함 |
| `G1` 채택/유지 표 | 규칙으로 자동 확정함. 4.3절 기준과 `U3`에 맞는 항목만 채택하고, 지표가 갈리거나 기준에 애매한 항목은 유지(0.4절 5번). 표는 사람 확인에 상세히 남기고 작업은 멈추지 않음 |
| `G1` 기본 `baseline_cq` | 실측에 맞게 조정함. 가안 규칙: `E1-I`에서 새 인자로 조정용 `VMAF-NEG` 중앙값이 `B0`의 `baseline_cq` 22.0과 같아지는 값을 0.5 단위로 반올림해 정하고, 바뀐 값과 영향을 사람 확인에 적음 |
| `E3` 승인 | 결정 2, 3, 5, 6 개정 표와 `TERMINOLOGY.md` 신규 용어는 담당이 자연스러운 한국어 추천안으로 진행하고 사람 확인에 남김. `E3-3`에서 화질 판정 18개 중 하나라도 바뀌면 그 항목만 보류하고 나머지는 계속함 |
| `E4` | 합격 기준이 어긋나면 마지막 `E2`/`E3`부터 자동으로 하나씩 `git revert`하고 다시 잼(5.6절 4번). VR 기기, AI 변환 도구, 옛 재생기 실기 확인은 사람 확인으로 남기고 답을 기다리지 않음 |
| `B0` 재현 실패 | 같은 명령을 1회 더 재고, 그래도 다르면 차이를 12.31절에 기록함. 크기 차 0.5% 이하이고 VMAF-NEG 차 0.05 이하면 그 오차를 이후 판정 여유에 더해 계속하고, 더 크면 멈춤 |
| 반대 결과, 원인 불명 이상치 | 해당 묶음만 판정에서 빼고 보류하며 도구 결함 조사는 검토 담당이 함. 다른 묶음은 계속하고 사람 확인에 상세히 기록 |
| 카드 실패(허용 밖 골든 차이, 이어가기 2회 초과, 감사-수정 한도) | 그 카드만 보류하고 사람 확인에 기록. 의존하지 않는 카드는 계속하고, 보류된 카드에 의존하는 `E4`는 그 카드 없이 진행 |
| `E3-2` 연속 배율 | 레벨 상한 등 `U3` 기준을 넘는 이득이 있으면 승격, 이득이 없거나 애매하면 유지(현행). 제거는 이득이 명확히 없고 코드가 단순해질 때만 |
| 병합 위임 | 큐 에이전트가 돌지 않는 동안 정책 계획의 코드 병합(`E2`, `E3`, `E5` 워커 브랜치)과 그 카드의 큐 등록, 워커 스폰과 시작, 감사, 실패 재시도, 사람 확인 기록 등 워커 전체 관리는 검토 담당이 직접 함(2026-12-03). 병합 전 조건: 골든 인자 차이가 승인 항목의 행뿐이고 카드 항목 1과 일치, 브랜치에서 `baseline --set holdout`을 다시 실행해 예상 용량 오차의 중앙값과 최댓값, 절약 목적 폐기 건수, 조기 중단 오중단이 `B0`보다 나빠지지 않음, `check.ps1` 통과와 트리 해시 기록. 하나라도 어긋나면 병합하지 않고 그 카드만 보류. 로컬 `main`에만 병합하고 푸시하지 않음. `E3-4b` 같은 화면 변경은 병합하되 실화면 확인을 사람 확인으로 남김 |
| 커밋 위임 | 측정 기록(12절), 8절 진행 기록판, `E5` 문서 동기화(5.7절의 F1, `TERMINOLOGY.md`, `README.md`, `ARCHITECTURE.md`, 결정 개정, 4.3절 인코더 표, 6.1절 수용 기준, `TODO.md`, 샤나 근거를 역사 문서로 옮기기)의 문서 커밋은 검토 담당이 사용자에게 알리고 직접 함(2026-12-03). 코드 병합과 그 밖의 문서 커밋은 이전처럼 사용자의 "커밋"을 받음 |

- 위 답은 0.3절 1번(질문 시점)과 2, 5, 6번의 멈춤을 "그 항목만 보류"로 바꿈. 0.3절 3, 4번(원본 해시 변경이나 기존 파일 덮어씀, `data/*`, 원본 미디어, `_ref/`에 쓰기)은 사전 답변과 상관없이 그대로 멈춤

---

## 7. 작업 카드(붙여 넣을 브리프)

### 7.0 카드 쓰는 법
1. 카드 하나가 큐 항목 하나. 순서는 `D0` -> `D1`, `D3` -> `D2` -> `E0-B1` -> `E0-B2` -> (`6b` 마감 뒤) `E0-A1` -> `E0-A2` -> `E0-C1` -> `E0-C2`
2. 머리말의 `cwd`는 저장소 절대 경로로 채움(이 문서에는 적지 않음). `after`에 적힌 `task_slug`가 실제 병합된 이름과 같은지 `tasks.md`로 확인
3. 넣기 직전에 카드의 **확인 명령**을 돌려 `Code map`의 줄 번호와 개수를 지금 `main` 값으로 고침. 줄 번호가 다르면 심볼 이름이 우선. 심볼 자체가 없으면 카드를 넣지 말고 0.4절 3번
4. 본문은 고치지 않고 그대로 씀. 더하고 싶은 요구가 생기면 카드를 늘리지 말고 별도 항목으로 만듦
5. 병합 전에는 카드의 **검토 담당 확인**을 한 줄씩 직접 봄. 워커 보고만으로 통과시키지 않음

### 7.1 `D0` 골든 인자 테스트

확인 명령: `grep -n "def build_ffmpeg_args" src/core/encode/ffmpeg_command.py` 1줄, `ls tests/core/encode/test_golden_args.py` 없음

```
task_slug: encode-golden-args
mode: implement
allowed_paths: tests/core/encode/test_golden_args.py
timeout_minutes: 25

Read AGENTS.md first. Add one test module that freezes the full FFmpeg argument list the product builds today.
Do not change anything under src/. If a value looks wrong, freeze it as it is and mention it in the report.
1. Create tests/core/encode/test_golden_args.py. Build plans only through build_encode_plan(...) and
   build_ffmpeg_args(plan). Matrix: encoders hevc_nvenc, libx265, h264_nvenc, libx264, av1_nvenc, libsvtav1;
   cases "source" (no filter), "crop" (crop_filter only), "downscale" (scale_filter, output_size and
   maxrate_kbps=8000), "ten_bit_sdr" (pix_fmt yuv420p10le, no HDR transfer); containers mp4 and mkv
   (source_ext .mp4 / .mkv, container_policy "keep"). 6 x 4 x 2 = 48 rows. Use fps 29.97, quality 23.9,
   one HEVC video stream plus one AAC audio stream, a fixed tag time, compat_level left at its default.
   Acceptance: every row compares the whole list with assertEqual against a literal tuple stored in the module
   (no file on disk, no regeneration helper), inside subTest(encoder=..., case=..., container=...).
2. Add one test that asserts the set of golden keys equals the full 48-key product, so a missing row fails.
   Acceptance: removing any literal makes this test fail.
3. Add one sample row per encoder for build_sample_ffmpeg_args (start_sec=10.0, duration_sec=6.0, quality=22.0).
   Acceptance: 6 more literals compared the same way.
Keep the module under 1000 lines: share the common head and tail of the argument lists as named constants, but
keep the video argument part of each row as a readable literal.
Commit after each numbered step with a Korean `test:` subject.
Run `python -m unittest -b tests.core.encode.test_golden_args`, Ruff and BasedPyright on the touched file.

Code map (main ce83dc4, reviewer-read):
- src/core/encode/encode_plan.py:226 build_encode_plan: the only plan builder.
- src/core/encode/ffmpeg_command.py:132 build_ffmpeg_args; _video_encode_args holds the frozen part.
- src/core/encode/ffmpeg_command.py build_sample_ffmpeg_args: reuses the same builder with container mp4.
- tests/core/encode/test_encode_command.py:37-56 _layout and _plan: copy the shape, do not import private helpers.
- src/core/encoder_specs.py:69 ENCODER_SPECS: hevc_qsv and hevc_amf are excluded on purpose (not available).
```

검토 담당 확인
1. `git show --stat`에 `tests/core/encode/test_golden_args.py` 하나뿐
2. `ten_bit_sdr`의 `hevc_nvenc`는 `p010le`와 `main10`, `av1_nvenc`와 `libsvtav1`은 **8비트**로 고정되어 있음(`D2`가 바꿀 행)
3. 작업 트리에서 `ffmpeg_command.py`의 `"-fps_mode"`를 일시적으로 바꾸면 48행이 모두 실패하는지 본 뒤 되돌림

### 7.2 `D1` 정밀 결정 캐시 서명

확인 명령: `grep -n "plan_signature" -r src tests`(정의 1곳, 호출 2곳, 테스트 2곳)

```
task_slug: precise-cache-args-signature
mode: fix
after: encode-golden-args
allowed_paths: src/core/encode/ffmpeg_command.py, src/service/sample_tuner_service.py, tests/core/encode/test_encode_command.py, tests/service/test_sample_tuner_service.py, ARCHITECTURE.md
timeout_minutes: 25

Read AGENTS.md first. The precise-decision cache key ignores encoder arguments, GOP, profile and level, so a
changed setting reuses an old quality value. Derive the signature from the real video arguments.
Do not change the cache table, SAMPLE_TUNER_VERSION, the probing order or any encoder argument.
1. Write the failing tests first in tests/service/test_sample_tuner_service.py. plan_signature must be equal for
   two plans that differ only in source_path, part_path, output_path, quality, tag fields or container, and must
   differ when any one of these differs: encoder, compat_level, pixel_format, profile, fps (GOP), crop_filter,
   scale_filter, output_size, maxrate_kbps, color, source_codec (decode arguments), and when an entry of
   ENCODER_QUALITY_MAPPINGS is patched. Acceptance: the compat_level, profile and fps cases fail on current main.
2. Add a public pure function video_identity_args(plan) -> tuple[str, ...] to ffmpeg_command.py. It returns
   _decode_args(plan) plus _video_encode_args(replace(plan, container=CONTAINER_MP4, quality=q), 0) for q in
   the named constant IDENTITY_QUALITIES = (22.0, 30.0), concatenated. Two fixed qualities keep the real quality
   out of the key while a changed scale mapping still changes it. Acceptance: unit test in test_encode_command.py.
3. Make plan_signature hash video_identity_args(plan) plus output_size, keeping PLAN_HASH_HEX_DIGITS.
   Acceptance: all tests of step 1 pass and existing cache tests pass unchanged.
Commit after each numbered step with a Korean `fix:` subject.
Run the two touched test modules with `unittest -b`, plus tests.core.encode.test_golden_args, Ruff and BasedPyright.

Code map (main ce83dc4, reviewer-read):
- src/service/sample_tuner_service.py:100-111 plan_signature: crop, scale, size, maxrate, pixel format only.
- src/service/sample_tuner_service.py:523 and 641: the two callers (comparison plan hash, main key).
- tests/service/test_sample_tuner_service.py:733 and 993: tests that read the hash.
- src/core/encode/ffmpeg_command.py:43 _decode_args, :69 _video_encode_args.
- Reference only: src/core/evaluation/sample_tuner.py:22 SAMPLE_TUNER_VERSION (stays 4; a new hash misses the
  old rows, so no version bump is needed).
```

검토 담당 확인
1. `_video_encode_args` 본문이 바뀌지 않았고 골든 테스트 무변화
2. 옛 행을 지우는 코드가 없음(읽히지 않을 뿐이며 `캐시 비우기`가 정리)
3. `src/core`가 `src/service`를 import하지 않음

### 7.3 `D2` AV1 10비트 SDR 유지

확인 명령: `grep -n "keeps_ten_bit_output\|TEN_BIT_PROFILE" -r src tests`. `205`가 `encode_plan.py`, `encode_impact_tree.py`를 고치므로 반드시 병합 뒤에 넣음

```
task_slug: av1-ten-bit-keep
mode: fix
after: encode-golden-args, encode-settings-plain-language
allowed_paths: src/core/encoder_specs.py, src/core/encode/encode_plan.py, src/core/encode/encode_impact.py, src/gui/dialogs/encode_impact_tree.py, tests/core/test_encoder_specs.py, tests/core/encode/test_encode_plan.py, tests/core/encode/test_encode_impact.py, tests/core/encode/test_golden_args.py, tests/gui/dialogs/test_encode_impact_tree.py
allow_gui: true
timeout_minutes: 30

Read AGENTS.md first. AV1 silently turns 10-bit SDR sources into 8-bit. Keep 10-bit for AV1 as HEVC already does.
H.264 stays 8-bit with its reason. HDR sources stay excluded. Do not change 8-bit sources, quality mappings, K,
size factors or the encoder trial.
1. Add a field ten_bit_profile: str | None to EncoderSpec: hevc_nvenc and libx265 "main10", av1_nvenc
   AV1_NVENC_MAIN_PROFILE, libsvtav1 None, every other encoder None. Remove TEN_BIT_PROFILE from encode_plan.py
   if nothing else needs it. resolve_profile returns spec.ten_bit_profile for the two ten-bit pixel formats.
   libsvtav1 must get no -profile option at all: passing main10 makes the encoder fail.
2. keeps_ten_bit_output returns True for HEVC and AV1 (10-bit, not HDR). Pixel formats stay p010le for NVENC and
   yuv420p10le for CPU. Acceptance: test_encode_plan.py covers hevc_nvenc, libx265, av1_nvenc, libsvtav1 x
   {10-bit SDR, 8-bit, HDR} and h264_nvenc, libx264 keep their 8-bit result and reason; retarget_encoder from
   hevc_nvenc to each AV1 encoder gives the same values as building the plan directly.
3. Update test_golden_args.py: only the ten_bit_sdr rows of av1_nvenc and libsvtav1 may change (4 rows).
4. encode_impact: a 10-bit SDR video with an AV1 target is no longer in the ten-bit-to-eight bucket.
   In encode_impact_tree.py change only the phrase "HEVC로 인코딩하면" to "HEVC나 AV1로 인코딩하면" in the
   IMPACT_TEN_BIT_TO_EIGHT text, and fix docstrings that say only HEVC keeps 10-bit.
   Acceptance: tests for the bucket and for the text.
Commit after each numbered step with a Korean `fix:` subject.
Run the touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- src/core/encoder_specs.py:24 AV1_NVENC_MAIN_PROFILE, :52 EncoderSpec, :69 ENCODER_SPECS, :165 keeps_ten_bit_output.
- src/core/encode/encode_plan.py:39 TEN_BIT_PROFILE, :115 resolve_pixel_format, :126 ten_bit_downgrade_reason,
  :136 resolve_profile, :207 retarget_encoder.
- src/core/encode/encode_impact.py:277-283: bucket condition and reason.
- src/gui/dialogs/encode_impact_tree.py:122-126: user text.
- tests/core/encode/test_encode_plan.py:113-150, 193-220: existing ten-bit and retarget tests.
```

검토 담당 확인
1. 골든 차이가 정확히 4행. 다른 행이 바뀌었으면 반려
2. `python -I -X utf8`로 `video16`을 `libsvtav1` 8비트(병합 전 인자)와 10비트로 6초(10초 지점) 인코딩해 크기와 VMAF(`format=yuv420p10le`, 4.2절)를 보고에 적음. 출력은 임시 폴더
3. `av1_nvenc`는 이 PC에서 열리지 않으므로 "인자 테스트까지만 확인"이라고 병합 메시지와 사람 확인 항목에 적음

### 7.4 `D3` 최대 비트레이트 표시

확인 명령: `grep -n "maxrate_headroom\|format_maxrate_detail\|general_maxrate_kbps" -r src`

```
task_slug: applied-maxrate-display
mode: fix
after: encode-golden-args
allowed_paths: src/core/models.py, src/core/messages.py, src/core/evaluation/classification_policy.py, src/core/evaluation/downscale_resolver.py, src/core/evaluation/evaluator.py, src/service/encode/encode_job.py, tests/core/test_models.py, tests/core/test_messages.py, tests/core/evaluation/**, tests/service/encode/test_encode_job.py
timeout_minutes: 25

Read AGENTS.md first. The maximum-bitrate notice and headroom use the tier limit instead of the value that is
really passed to -maxrate. Show the applied value. Do not change what is encoded, any expected size, or texts.
1. Write the failing test first: with base_target_kbps lowered so the generalized value is below the tier limit,
   the number printed by format_maxrate_detail must equal the EncodeJob.maxrate_kbps built for the same video.
2. Add target_maxrate_kbps: int = 0 to DownscaleEstimate and VideoEvaluation. downscale_resolver computes
   general_maxrate_kbps(...) once, uses it for max_video_kbps as today and stores it. evaluator copies it when the
   downscale result is applied. A VideoEvaluation without downscale keeps 0.
3. maxrate_headroom divides target_maxrate_kbps by target_optimal_kbps (None when either is 0 or there is no target
   tier); format_maxrate_detail prints target_maxrate_kbps. encode_job.py uses the stored value instead of
   computing it again and falls back to the existing call only when the stored value is 0.
   Acceptance: the step 1 test passes; tests/core/evaluation/test_evaluator.py test_maxrate_headroom_warns_* pass
   unchanged because the default settings always hit the tier limit.
Commit after each numbered step with a Korean `fix:` subject.
Run the touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- src/core/evaluation/classification_policy.py:32 DownscaleEstimate.
- src/core/evaluation/downscale_resolver.py:255-280: the value is computed here and dropped.
- src/core/evaluation/evaluator.py:241-261: downscale result is copied into the evaluation.
- src/core/models.py:133 VideoEvaluation, :209 maxrate_headroom; src/core/messages.py:344 format_maxrate_detail.
- src/service/encode/encode_job.py:287-296: second computation of the same value.
- Reference only (consumers): src/cui/cui_printer.py:132, src/gui/table/table_column_formats.py:192,
  src/gui/table/table_tooltips.py:94-99.
```

검토 담당 확인: `VideoEvaluation`을 만드는 다른 곳(`grep -rn "VideoEvaluation(" src`)에서 새 필드를 빠뜨려 0이 된 축소 영상이 없는지, 직접 지정 해상도 경로도 같은 값을 쓰는지

### 7.5 `E0-B` 호환성 기준 제거(같은 브랜치 2회)

- 시작 조건: `D0`~`D3`과 `205` 병합, `U1` 확정(완료)
- **함정**: `force_legacy_compat`(구형 코덱 호환), `GatePurpose.COMPAT`, `SmartAction.ENCODE_COMPAT`는 이름만 비슷한 다른 기능이므로 건드리지 않음
- `E0-B1`이 끝나도 병합하지 않음. `E0-B2`를 `continue_run_id`로 이어 붙이고 감사는 `E0-B2` 뒤 브랜치 전체를 한 번 봄(`E0-B1` 뒤 자동 감사가 시작되면 취소)
- 확인 명령: `grep -rl --include=*.py -e compat_level -e compat_tune -e '호환성 기준' src tests`(2026-11-30 기준 22개 파일 안팎. `205` 병합 뒤 다시 셈). 실제 `data/config.json`에 옛 키가 남아 있어도 고치지 않음(읽을 때 무시됨)

```
task_slug: remove-compat-level
mode: implement
after: encode-golden-args, precise-cache-args-signature, av1-ten-bit-keep, applied-maxrate-display, encode-settings-plain-language
allowed_paths: src/core/config.py, src/core/evaluation/evaluator.py, src/core/evaluation/downscale_resolver.py, src/service/encode/encode_job.py, src/gui/settings/**, src/gui/help/**, tests/core/test_config.py, tests/core/evaluation/**, tests/service/encode/test_encode_job.py, tests/gui/settings/**, tests/gui/help/**, README.md, TERMINOLOGY.md, ARCHITECTURE.md
allow_gui: true
timeout_minutes: 35

Read AGENTS.md and .agents/skills/setting/SKILL.md first. Part 1 of 2: remove the user setting `compat_level`
("호환성 기준"). The automatic level behavior must stay byte-identical. Part 2 (same branch) removes the engine.
Never touch force_legacy_compat, GatePurpose.COMPAT or SmartAction.ENCODE_COMPAT: they are unrelated.
1. config.py: drop the field, its bounds, validation and serialization. Old config files that still contain
   analysis.encode.compat_level must load without error and be saved without the key. Acceptance: test for both.
2. encode_job.py: EncodeSettings.from_config no longer reads the config field (leave the dataclass default for
   part 2). evaluator.py and downscale_resolver.py stop passing config.encode.compat_level.
   Acceptance: expected sizes of the existing evaluator tests are unchanged.
3. Settings dialog: remove the row, tooltip and tests. Glossary and help pages: remove the entry and every mention
   of "호환성 기준" and "레벨 6.2". README setting count and table, TERMINOLOGY.md rows of this setting.
   Acceptance: tests.gui.settings, tests.gui.help and tests.tools.test_metadata_sync pass.
Commit after each numbered step with a Korean `feat:` subject.
Run the touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- src/core/config.py:10, 192, 631-632. src/service/encode/encode_job.py:14, 59, 86, 112.
- src/core/evaluation/evaluator.py:176, src/core/evaluation/downscale_resolver.py:260.
- src/gui/settings/execution_sections.py:26, 119, 237, 511, 569; execution_texts.py TOOLTIP_COMPAT_LEVEL.
- src/gui/help/glossary_data.py:741; README.md:34; TERMINOLOGY.md:231-234; ARCHITECTURE.md:87, 242.
- tests/core/test_config.py:144-153; tests/gui/settings/test_execution_sections.py, test_gui_settings_dialog.py.
```

```
task_slug: remove-compat-level-engine
mode: implement
continue_run_id: <last run id of remove-compat-level>
allowed_paths: src/core/compat_level.py, src/core/encoder_specs.py, src/core/encode/**, src/core/evaluation/evaluator.py, src/core/evaluation/downscale_resolver.py, src/service/encode/**, tests/core/**, tests/service/**, ARCHITECTURE.md, pyproject.toml, .vscode/settings.json
timeout_minutes: 40

Read AGENTS.md first. Part 2 of 2: remove the compat level engine. The automatic result must stay byte-identical.
1. Delete src/core/compat_level.py, src/service/encode/encode_compat_level.py and their two test modules. If
   EXPLICIT_LEVEL_FAMILIES is still needed by the automatic level cap, move it to encoder_specs.py; otherwise drop it.
2. encoder_specs.py: remove encoder_base_args, resolve_expected_size_cap_kbps and supports_explicit_level; remove
   the compat_level argument of resolve_level_cap_kbps. Callers use spec.base_args and resolve_level_cap_kbps.
3. Remove the field from EncodePlan, EncodeSettings, encode_preview.py, encode_tag_io.py, COMPAT_TUNE_FAILED_REASON
   and the compatible_quality / compatible_reason path in encode_service.py. EncodeSettings.from_json must ignore a
   compat_level key of an old job record, including "l62". Acceptance: a test restores such a record and the plan
   built from it equals the plan of a record without the key.
4. Acceptance for the whole run: tests.core.encode.test_golden_args passes WITHOUT any edit to that file, and
   `grep -rn --include=*.py -e compat_level -e compat_tune -e l62 src tests` finds only the old-config and
   old-record tests. Drop the compat_level case from tests/service/test_sample_tuner_service.py.
Commit after each numbered step with a Korean `feat:` subject.
Run the touched test modules and tests.tools.test_metadata_sync with `unittest -b`, Ruff and BasedPyright.

Code map (main ce83dc4, reviewer-read):
- src/core/compat_level.py (whole file), src/service/encode/encode_compat_level.py (whole file).
- src/core/encoder_specs.py encoder_base_args, resolve_expected_size_cap_kbps, supports_explicit_level,
  resolve_level_cap_kbps. src/core/encode/ffmpeg_command.py:73 encoder_base_args caller.
- src/core/encode/encode_plan.py:10, 101, 242, 280. src/service/encode/encode_preview.py:116, encode_tag_io.py:160,
  encode_reasons.py:35, encode_service.py:23, 54, 315-316, 342-369, 415-429.
- tests/core/test_encoder_specs.py:141-194, tests/service/encode/test_encode_service.py (compat cases).
```

검토 담당 확인
1. `git diff main...<브랜치> -- tests/core/encode/test_golden_args.py`가 비어 있음
2. 브랜치 전체에서 `force_legacy_compat`, `GatePurpose.COMPAT` 줄이 바뀌지 않음(`git diff main...<브랜치> | grep -n "force_legacy_compat\|GatePurpose.COMPAT"` 0줄)
3. 계획서 결정 25, 27의 개정 문구는 워커가 아니라 검토 담당이 쓰고 사용자 "커밋" 뒤 반영(8절 승인 표는 고치지 않음)
4. 실제 앱 설정 창에서 행이 사라지고 빈 구역이 남지 않았는지 사람 확인 항목으로 남김

### 7.6 `E0-A` 탈샤나(2건)

- 시작 조건: 순서 6(`6b` 마감) 완료, `E0-B2` 병합
- 확인 명령: `grep -rniE "샤나|shana" src scripts --include=*.py`. 2026-11-30 기준 `src` 13줄(그중 `205`가 2줄, `E0-B`가 1줄을 없앰), `scripts/measure_encode.py` 19줄

```
task_slug: drop-shana-naming
mode: implement
after: remove-compat-level
allowed_paths: src/core/encode/**, src/core/quality_target.py, src/service/encode/encode_service.py, src/gui/help/**, src/gui/settings/execution_texts.py, scripts/measure_encode.py, tests/core/**, tests/service/encode/**, tests/tools/test_hygiene.py
allow_gui: true
timeout_minutes: 30

Read AGENTS.md first. Remove every reference to the third-party encoder named 샤나/shana from src and scripts.
No FFmpeg argument may change. Do not edit IMPLEMENTATION_*.md.
1. Rename DecodeMode.SHANA_DEFAULT to DecodeMode.AUTO (value "auto") everywhere. decode_mode is never stored in a
   job record, so no compatibility code. Comments keep the reason ("HEVC and AV1 decode in hardware, others on the
   CPU, measured in 12.9") without the product name.
2. Rewrite the remaining comments and docstrings the grep finds so they state the measured reason only.
3. scripts/measure_encode.py: delete the `bytes` subcommand with cmd_bytes, --shana, SHANA_EXTENSION and
   SHANA_X265_CLIPS; rename DECODE_SHANA to DECODE_AUTO (value "auto"). Keep prepare, run, gate and simulate.
4. tests/tools/test_hygiene.py: add a test that fails when a .py file under src or scripts contains 샤나 or shana
   (case-insensitive). Build the forbidden words from parts so the test file does not trip itself.
   Acceptance: `grep -rniE "샤나|shana" src scripts --include=*.py` prints nothing; golden test unchanged.
Commit after each numbered step with a Korean `refactor:` subject.
Run the touched test modules and tests.core.encode.test_golden_args with `unittest -b`, Ruff and BasedPyright.

Code map (main ce83dc4, reviewer-read):
- src/core/encode/encode_plan.py:4, 52, 54, 271; ffmpeg_command.py:39, 44, 46; encode_concurrency.py:4;
  src/core/quality_target.py:14; src/service/encode/encode_service.py:510.
- tests/core/encode/test_encode_command.py:204-209; tests/core/test_encoder_specs.py:55-59.
- Reference only: tests/tools/test_hygiene.py:44, 75 and test_presets_and_notebooks.py:13 (forbidden-word checks stay).
```

```
task_slug: drop-inert-nvenc-maxrate-args
mode: implement
after: drop-shana-naming
allowed_paths: src/core/encode/ffmpeg_command.py, tests/core/encode/test_encode_command.py, tests/core/encode/test_golden_args.py
timeout_minutes: 20

Read AGENTS.md first. With -rc vbr and -cq, NVENC ignores -b:v 0 and -bufsize. Stop emitting both for NVENC
encoders. libx264, libx265 and libsvtav1 keep exactly what they emit today.
1. _video_encode_args: for spec.is_nvenc with maxrate, emit only -maxrate. Update the existing maxrate test.
2. Update test_golden_args.py. Acceptance: only the downscale rows of hevc_nvenc, h264_nvenc and av1_nvenc change,
   and each changed row loses exactly the two options and their values.
Commit after each numbered step with a Korean `refactor:` subject.
Run both touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- src/core/encode/ffmpeg_command.py:87-96 maxrate block; tests/core/encode/test_encode_command.py:195-203.
```

검토 담당 확인(`drop-inert-nvenc-maxrate-args`): 병합 전에 `video6`과 `video9` 10초 지점 6초를 병합 전후 인자로 인코딩해 4.2절의 패킷 MD5가 같은지 확인하고 값을 병합 메시지에 적음. 다르면 병합하지 않고 이 항목을 닫음(현행 유지)

### 7.7 `E0-C` 측정 도구(2건)

```
task_slug: measure-policy-core
mode: implement
after: drop-inert-nvenc-maxrate-args
allowed_paths: scripts/measure_policy.py, scripts/policy_bdrate.py, tests/tools/test_policy_bdrate.py, tests/tools/test_measure_policy.py
timeout_minutes: 40

Read AGENTS.md and sections 4 and 5.3 of VIDEO_ENGINEERING_POLICY_PLAN.md first. Build the measurement tool.
No new dependency (no numpy). Do not edit src/ or the existing measure_* scripts; import from them.
1. scripts/policy_bdrate.py, pure functions: bd_rate(reference, candidate) where each side is a list of
   (kbps, metric) points. Sort by metric, drop points that do not strictly increase in both axes, require 4 points
   left, interpolate log10(kbps) over the metric with PCHIP (Fritsch-Carlson), integrate the difference over the
   overlapping metric range with at least 200 trapezoids, return (10 ** mean_diff - 1) * 100. Return None when fewer
   than 4 points remain or the overlap is under 50% of the shorter range. Acceptance (tests): identical curves give
   0.0 within 1e-6; a curve with 10% less bitrate at every point gives -10.0 within 0.01; non-overlapping curves and
   3-point curves give None; swapping the sides of a -10% pair gives +11.11 within 0.02.
2. Same file: judge(rows_tune, rows_holdout, time_ratio, criteria) returning ADOPT, KEEP or SPLIT exactly as section
   4.3 of the plan defines. Acceptance: one test per row of the 4.3 decision list, including the boundary values.
3. scripts/measure_policy.py with the subcommands `noop`, `curve` and `summary` as specified in section 4.4.
   Reuse Env, Cache and ClipFacts from scripts/frame_analysis_common.py, and set_video_option, drop_overwrite_flags
   and cached_row from scripts/measure_5d_quality.py. Product arguments come only from build_encode_plan and
   build_sample_ffmpeg_args; a variant edits that list. The cache key holds clip name, clip size, start, duration,
   encoder, the sorted variant options, quality and the ffmpeg version line. --max-minutes stops before starting the
   next encode and exits with code 3 so the caller can rerun and continue.
   Acceptance: tests with a fake runner prove the cache key changes with every listed part, a second run starts no
   process, and --max-minutes 0 starts none. No test starts ffmpeg.
Commit after each numbered step with a Korean `feat:` subject.
Run the two new test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- scripts/frame_analysis_common.py:101 Cache, :124 Env, :149 plan, :176 encode_segment, :206 reference_segment.
- scripts/measure_5d_quality.py:172 set_video_option, :248 drop_overwrite_flags, :359 cached_row; 76-77 segment.
- src/core/quality_probe.py vmaf_model_for and METRIC_INPUT_LABELS.
```

```
task_slug: measure-policy-modes
mode: implement
after: measure-policy-core
allowed_paths: scripts/measure_policy.py, scripts/policy_modes.py, tests/tools/test_measure_policy.py, tests/tools/test_policy_modes.py
timeout_minutes: 40

Read AGENTS.md and section 4.4 of VIDEO_ENGINEERING_POLICY_PLAN.md first. Add the remaining subcommands:
`gop`, `tenbit`, `level`, `scale`, `decode`, `constants` and `baseline`, one function each in
scripts/policy_modes.py, sharing the cache and the metric command of measure-policy-core. Do not edit src/.
Acceptance: for every subcommand a test with a fake runner checks the exact FFmpeg variant options and the keys of
the JSON row listed in section 4.4; `constants` uses fit_quality_slope_k and median_size_ratio from
src/core/quality_probe.py and never reimplements them.
Commit after each subcommand with a Korean `feat:` subject.
Run both test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- scripts/measure_model_calibration.py:232 override_gop, :464 run_ratio_mode (expected versus actual size).
- scripts/measure_5d_level.py, measure_5d_tenbit.py: earlier versions of `level` and `tenbit`; read, do not copy.
- src/core/quality_probe.py:272 fit_quality_slope_k, :294 median_size_ratio.
```

검토 담당 확인: 병합 뒤 `noop` 한 번을 `video7`로 돌려 2.1절 4번(`b_ref_mode middle`은 같은 MD5)과 같은 결과가 나오는지 봄. 다르면 도구 결함이므로 `B0`를 시작하지 않음

### 7.8 `E2-0` 인자 판 번호와 이어 하기(첫 `E2` 병합 전 1회)

`E2`에서 하나라도 채택되면 먼저 병합함. 이 병합만으로는 동작이 바뀌지 않음. **확정 설계**: 옛 인자로 시작한 배치의 남은 항목은 이어 하지 않고 건너뛰며, 사용자가 새 판정으로 다시 시작함(옛 품질값과 새 인자를 섞지 않는 가장 보수적인 방법. `RESUME_SOURCE_CHANGED`와 같은 구조)

```
task_slug: encode-args-revision
mode: implement
after: measure-policy-modes
allowed_paths: src/core/encoder_specs.py, src/service/encode/encode_job.py, src/service/encode/encode_resume.py, src/service/encode/encode_reasons.py, src/gui/controllers/encode_coordinator.py, src/gui/dialogs/encode_resume*.py, tests/core/test_encoder_specs.py, tests/service/encode/**, tests/gui/controllers/test_encode_coordinator.py, tests/gui/dialogs/**, TERMINOLOGY.md, ARCHITECTURE.md
allow_gui: true
timeout_minutes: 30

Read AGENTS.md first. Prepare for changing encoder arguments: a batch started with older arguments must not be
resumed with newer ones. Nothing changes for users while the revision stays 0.
1. Add ENCODE_ARGS_REVISION: int = 0 to encoder_specs.py and args_revision: int = 0 to EncodeSettings. from_config
   stores the constant; from_json reads the key with default 0.
2. prepare_resume and count_resume take the batch's args_revision. When it differs from ENCODE_ARGS_REVISION, a
   PENDING item becomes SKIPPED with the new reason RESUME_ARGS_CHANGED = "인코딩 방식이 바뀌어 재개 제외", is counted
   as excluded, and its recorded .part file (only the recorded path) is removed. Items interrupted after the original
   was archived stay REPLACE_PENDING exactly as today; DONE, FAILED and REPLACE_PENDING rows are untouched.
3. The coordinator passes the revision of the restored settings. If nothing is resumable, the resume dialog behaves
   as it already does for the all-excluded case.
   Acceptance (tests, patching the constant to 1): old record -> all pending skipped, source files untouched, recorded
   .part removed, unrecorded .part kept; interrupted-after-archive -> REPLACE_PENDING and result kept; same revision
   -> current behavior; a skipped item can be started again in a new batch.
Commit after each numbered step with a Korean `feat:` subject.
Run the touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- src/service/encode/encode_job.py:41 EncodeSettings, from_config, from_json.
- src/service/encode/encode_resume.py:36 count_resume, :69 prepare_resume, :106 _interrupted_after_archive.
- src/service/encode/encode_reasons.py:31 RESUME_SOURCE_CHANGED (wording precedent).
- src/gui/controllers/encode_coordinator.py:491 _resume_batch.
```

### 7.9 `E2-1`~`E2-4` 카드 틀

값은 `G1`의 채택/유지 표에서만 가져옴. 표에 없는 값을 카드에 적지 않음. `<>`를 모두 채우지 못하면 넣지 않음

```
task_slug: encode-policy-<nvenc|cpu|tenbit|gop>
mode: implement
after: encode-args-revision<, previous E2 task_slug>
allowed_paths: src/core/encoder_specs.py, src/core/quality_target.py, src/core/encode/**, src/service/encode/**, tests/core/**, tests/service/encode/**, ARCHITECTURE.md<, plus the files the adopted item needs>
timeout_minutes: 40

Read AGENTS.md and sections 5.4 and 12.<n> of the plan documents first. Apply the adopted policy item <ID>.
Change arguments and constants in the same branch. Nothing outside the list below may change.
1. Arguments: <encoder> base_args from <old tuple> to <new tuple>.
2. Constants measured with the new arguments (E1-I, 12.<n>): ENCODER_QUALITY_BITRATE_K[<enc>] = <v>,
   ENCODER_QUALITY_MAPPINGS[<enc>] = (<a>, <b>), ENCODER_SIZE_FACTORS[<enc>] = <v><, others>.
3. ENCODE_ARGS_REVISION += 1.
4. <only if an adopted option needs a newer ffmpeg or device> Fallback: see section 5.4.1.
5. Update test_golden_args.py. Acceptance: only rows of <encoder> change, and each change is exactly item 1.
6. Update tests that pin the old constants, citing section 12.<n> in the comment.
Commit after each numbered step with a Korean `feat:` subject.
Run the touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main <hash>, reviewer-read): <fill from grep just before queueing>
```

### 7.10 `E3-4` 비트레이트 기준 분리와 양방향 연동 UI 카드 개요(2건)

- 시작 조건: `E2`와 `E3-1`~`E3-3` 병합 완료, `G1`에서 기본 `baseline_cq` 방향 확정
- 상세 `Code map`과 줄 번호는 `E3-3` 병합 뒤 `grep`으로 채워 큐에 넣음

1. `E3-4a` (`task_slug: bitrate-basis-split`, `mode: implement`)
   - 대상: `src/core/quality_target.py`, `src/core/evaluation/quality_metrics.py`, `src/core/evaluation/size_estimator.py`, `src/core/evaluation/evaluator.py`, `src/core/evaluation/downscale_resolver.py`, `src/service/encode/encode_job.py`, 대응 테스트
   - 핵심 변경:
     - `calc_optimal_pair`에서 `source_opt_kbps`는 `baseline_cq` 인자를 쓰지 않고 객관적 원본 기준(`base_target_kbps`)으로 고정
     - `target_output_kbps`는 선택 인코더의 `baseline_cq` 환산과 `ENCODER_SIZE_FACTORS`를 포함한 실측 보정 출력 비트레이트로 통일
     - `size_estimator.calc_stream_bitrate_factor`에서 `encoder_size_factor` 중복 곱셈을 제거하고 보정된 `r_out` 단일 기준으로 계산
     - `quality_target.py`에 720p 30fps 기준 `baseline_cq <-> expected_output_kbps` 양방향 변환 순수 함수(`expected_output_kbps_for_quality`, `quality_for_expected_output_kbps`)와 단위 테스트 추가
   - 수용 기준: `baseline_cq` 변경 시 `source_opt_kbps`와 `r_src`가 불변, `r_out > over_bitrate_ratio` 영상에서 `size_estimator`가 0 MB 절약으로 모순 탈락하지 않음, 역변환 왕복 오차 `<= 0.1 CQ`, 골든 FFmpeg 인자 불변(기본 `baseline_cq` 유지 시)
2. `E3-4b` (`task_slug: bitrate-quality-sync-ui`, `mode: implement`, `after: bitrate-basis-split`, `allow_gui: true`)
   - 대상: `src/gui/settings/settings_advanced_cards.py`, `src/gui/settings/criteria_tuner_panel.py`, `src/gui/settings/settings_dialog.py`, `src/gui/settings/execution_sections.py`, `TERMINOLOGY.md`, 대응 GUI 테스트
   - 핵심 변경:
     - 설정창 `화질 기준값` 행과 연동되는 `예상 출력 비트레이트 (720p 30fps)` 스핀박스를 두고 양방향 실시간 동기화(순환 시그널 차단, 저장 키는 `analysis.encode.baseline_cq` 단일 유지)
     - 인코더 선택 변경 시 `baseline_cq`는 유지하고 `예상 출력 비트레이트` 표시를 새 인코더 기준으로 즉시 갱신
     - `base_target_kbps`(원본 저화질 기준 비트레이트)와 `base_width`, `base_height`, `base_fps`를 `고급 기준` 영역으로 분리하고 설명을 실제 동작에 맞게 정비
   - 수용 기준: `화질 기준값 -> 비트레이트`, `비트레이트 -> 화질 기준값`, `인코더 변경 -> 비트레이트 갱신` GUI 테스트 통과, 새 설정 키 추가 없음(`config.json` 호환 유지), 실제 화면 확인을 사람 확인 항목으로 남김

---

## 8. 진행 기록판

상태를 바꾸는 것은 검토 담당만. 커밋은 사용자의 "커밋" 뒤에 모아서 함. 그 전의 진행 상황은 브리지 `tasks.md`와 `queue/refs/policy/progress.md`에 적음

| 항목 | task_slug | 상태 | 병합 커밋 | 비고 |
| :---: | :--- | :---: | :---: | :--- |
| `D0` | `encode-golden-args` | 병합 | `4fb16b3` | 가장 먼저 |
| `D1` | `precise-cache-args-signature` | 병합 | `5bea50f` | |
| `D2` | `av1-ten-bit-keep` | 병합 | `3c95d28` | `205` 뒤 |
| `D3` | `applied-maxrate-display` | 병합 | `6f54aee` | |
| `E0-B` | `remove-compat-level`, `remove-compat-level-engine` | 병합 | `6f5a30e` | `D0`~`D3`, `205` 뒤. 설정 제거와 엔진 제거를 한 커밋으로 확인, 엔진 단독 커밋은 찾지 못함 |
| `E0-A` | `drop-shana-naming`, `drop-inert-nvenc-maxrate-args` | 병합 | `ebb2a28`, `815ca1f` | |
| `E0-C` | `measure-policy-core`, `measure-policy-modes` | 병합 | `5ee564e`, `999c512` | |
| `U5` | - | 답변 | - | 2026-12-02, 6.2절 |
| `B0` | - | 측정 완료(2026-12-03), 재현 통과 | - | 12.31절. `EncodeRunner` 기준 실행은 `E4` 직전 |
| `U3` | - | 사전 답변 | - | 6.5절 |
| `E1-A`, `E1-B` | - | 완료(2026-12-04): NVENC 채택 후보 없음 | - | 12.32절 |
| `E1-C`, `E1-H` | - | 완료(2026-12-04): CPU 채택 후보 없음, 디코더 MD5 일치 | - | 12.33절 |
| `E1-D` | - | 완료(2026-12-04): 2초 선택지 추가 안 함, VFR 간격 이상 기록 | - | 12.34절 |
| `E1-E` | - | 완료(2026-12-04): `hevc_nvenc` 10비트 `ADOPT`(`U4` 대기), `libx265` `SPLIT`, `libsvtav1` `KEEP` | - | 12.35절. 시험 파일은 사람 확인으로 전달 |
| `E1-F`, `E1-G` | - | 완료(2026-12-04): 4K 상한, 스케일러, 연속 배율 모두 현행 유지 | - | 12.36절, 12.37절 |
| `E1-I` | - | 완료(2026-12-04): 크기 계수 4종 갱신 후보 | - | 12.38절 |
| `G1`(`U2`, `U4`, 기본 `baseline_cq`) | - | 완료(2026-12-04): 표는 사람 확인으로 기록, `baseline_cq` 22.0 유지, `U2` 1초 유지 | - | 6.5절 |
| `E2-0`~`E2-4` | `encode-args-revision`, `encode-policy-*` | `E2-0` 병합 | `b113a30` | `E2-1`, `E2-2`, `E2-4`는 채택 없어 건너뜀. `E2-3`(10비트)은 `U4` 답 대기(후보는 `hevc_nvenc`, 시간 3회 재측정으로 `libx265`도 1.227배로 후보가 됨, 12.42절). 크기 계수 갱신 `E2-S`는 병합(2026-12-04, `73168d5`, 트리 `9c0d997ef0`, 홀드아웃 예상 용량 오차 `B0` 이하) |
| `E3-1`~`E3-3` | `encode-policy-downscale-*` | `KEEP` | - | 코드 변경 없음, 근거 문장은 `E5`에서 반영. 스케일러는 축소 영상만 4점 곡선으로 재측정(12.41절): `lanczos` `SPLIT`(SSIM 반대, `hevc_nvenc` 조정용 중앙값 -3.76%가 `video2` 한 표본에 기대 -1.95%까지 내려감), `spline` `KEEP`, 기본 `bicubic` 유지 |
| `E3-4` | `bitrate-basis-split`, `bitrate-quality-sync-ui` | `E3-4a` 병합(2026-12-04, `4e1f8bf`, 트리 `2fbdfda0e2`), `E3-4b` 병합(2026-12-04, `6673072`, 트리 `26432d166b`, 실화면 확인과 새 용어 3개는 사람 확인으로 남김) | `6673072` | 원본 기준을 화질 기준값에서 분리하고 양방향 환산 함수와 설정창 연동 UI 추가. hevc_nvenc 크기 계수는 12.39절 재탐색값 3.25로 갱신(`46ec229`, 트리 `ab41a1a4e6`). 카드 3번(크기 계수 중복 곱셈 제거)은 수치가 같아 구조만 바뀌는 위험한 작업이라 보류(미완 패치는 보관만 함, 필요하면 `E5` 뒤 별도 카드) |
| `E4` | - | 합격(2026-12-04, 12.40절, `E2E-1`, `baseline` 재실행, `EncodeRunner` 전후 비교 모두 기준 만족, 되돌림 없음. 실기 확인은 사람 확인으로 올림) | `0589ce6` | 종합 검증 |
| `E5` | `help-sync-after-policy` | 완료(2026-12-05): 계획서 결정 개정과 샤나 근거 이동(`8d9529e`), F1, README, TERMINOLOGY 동기화 병합(`4431618`). `E3-4b` 병합 테스트가 옛 `hevc_nvenc` 계수 2.75 값을 박아 `main`에서 4건 실패하던 것을 수정 병합(`4bab556`). `main` `check.ps1` 통과, 트리 `7a720b7bf9` | `4431618` | 마감. 시간 3회 재측정(12.42절)과 스케일러 4점 재측정(12.41절)도 반영 |
