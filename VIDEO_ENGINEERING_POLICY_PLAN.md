# 영상공학 최선 정책 전환 분석 및 수정 계획서

> 기준선: `main` `7d10142` (2026-11-30) | 전제: 샤나인코더 바이트 동치/호환 제약을 종료하고 **BD-Rate(동일 지각 화질 대비 최소 용량), 시각적 무결성(밴딩/경계 보존), 표준 재생 호환성**만 기준으로 인코딩 정책을 재정립함. `AGENTS.md` 5절 도메인 불변식(비파괴 `.part` 배치, 재처리 방지)은 그대로 유지함.

---

## 1. 전환 배경과 새 기준

### 1.1 왜 지금 전환이 필요한가
3단계에서는 직접 인코딩의 신뢰성을 증명하기 위해 "샤나인코더 7.4와 영상 패킷 바이트 일치"를 목표로 잡았습니다. 그러나 4 ~ 6단계를 거치며 실측 보정, 화질 분석, 자동 크롭, 10비트 SDR, AV1, 정밀 결정이 모두 독자적으로 구축된 지금, **코드 곳곳에 남은 샤나 동치 유산이 오히려 영상공학적 효율과 일관성을 가로막고 있습니다.**

대표적인 왜곡 4가지:
1. **화질 기준값 무력화**: `-level:v auto`(샤나 동치) 때문에 4K 60fps에서 레벨 5.1 Main(40Mbps) 천장에 걸려 CQ22와 CQ26이 똑같은 결과로 눌림([`IMPLEMENTATION_MEASUREMENTS.md`](IMPLEMENTATION_MEASUREMENTS.md#L905-L909)). 심지어 `5d-6` 레벨 6.2 보정은 이 우연한 샤나 자동 크기에 맞추려고 품질값을 최대 `+8.8`까지 인위적으로 올림.
2. **인코더 잠재력 미활용**: NVENC의 `spatial-aq`, `temporal-aq`, `rc-lookahead`, `multipass`, `b_ref_mode`, 상위 프리셋(`p6`/`p7`)이 바이트 일치를 위해 전부 꺼져 있어, 같은 화질 대비 10 ~ 20%의 압축 효율과 어두운 장면 밴딩 억제력을 포기 중.
3. **고정 1초 GOP와 비적응형 키프레임**: 샤나 `-shanakeyframe 1` 동치로 `-g round(fps)`(1초)를 강제하고 NVENC 장면 전환 I-프레임을 쓰지 않아 압축 효율을 5 ~ 15% 손해 봄.
4. **연속 축소 사문화 및 옛 상한 잔존**: 결정 5 연속 배율이 고정 규격(`fit_tier`)에 밀려 실측 18개 중 0회 채택([`IMPLEMENTATION_MEASUREMENTS.md`](IMPLEMENTATION_MEASUREMENTS.md#L802-L805))되며, 일반화 `maxrate`도 옛 샤나 8규격 고정 상한에 캡핑됨.

### 1.2 새 수용 기준 (샤나 바이트 일치 대체)
| 항목 | 기존(3단계 샤나 동치) | 신규(영상공학 최선 기준) |
| :--- | :--- | :--- |
| 화질/용량 효율 | 샤나 결과와 패킷 MD5 100% 일치 | **BD-Rate 개선**(동일 VMAF에서 크기 감소 또는 동일 크기에서 VMAF/SSIM 상승) |
| 지각 화질 | 수치 비교 위주 | `vmaf_v0.6.1neg`(어두운 영역/샤프닝 왜곡 배제), 저엔트로피 구간 밴딩, 피사체 경계 선명도(결정 27 AI 2D->3D 입력 품질) |
| 용량 제어 | 레벨 5.1 우연한 상한 + 옛 8규격 VBV | 판정 모델 + 방안 B(샘플 예측 품질 조정) + 6a 정밀 결정으로 일원화 |
| 재생 호환성 | 샤나 기본 출력 추종 | 표준 프로파일/레벨/색정보/`hvc1`/10비트 표준 준수(실제 하드웨어 디코더 규격 기준) |
| 처리 속도 | 샤나 대비 120% 이내 | 실측 기준선 대비 허용 속도 예산(예: NVENC `p6`/`aq` 도입 시 속도 저하 대비 BD-Rate 이득 수치로 결정) |

---

## 2. 영역별 상세 분석 및 수정 명세 (9개 영역)

영향도가 큰 순서대로 정리했습니다.

### 영역 1. NVENC 레벨 정책 및 `compat_level` 구조 개편 (최우선)
- **현재 코드**:
  - [`encoder_specs.py`](src/core/encoder_specs.py#L18): `NVENC_BASE_ARGS`에 `"-level:v", "auto"` 포함.
  - [`encoder_specs.py`](src/core/encoder_specs.py#L30-L48), [`encoder_specs.py`](src/core/encoder_specs.py#L224-L263): `HEVC_LEVEL_LIMITS`, `H264_LEVEL_LIMITS`, `resolve_level_cap_kbps`, `resolve_expected_size_cap_kbps`.
  - [`compat_level.py`](src/core/compat_level.py#L1-L109), [`encode_compat_level.py`](src/service/encode/encode_compat_level.py#L88-L184): `auto` / `l62` 2모드와 "자동 크기에 2% 이내로 맞추는 2 ~ 5회 샘플 보정".
- **영상공학적 문제점**:
  - `-level:v auto`는 NVENC에서 Main Tier 상한(HEVC 5.1 = 40Mbps)을 강제 VBV처럼 적용해 4K 60fps 고복잡도 영상에서 CQ 설정을 무력화함.
  - 반대로 `-level:v 6.2`를 고정하면 1080p 영상에도 컨테이너 레벨 6.2가 찍혀 일반 TV/모바일 하드웨어 디코더 호환성이 깨짐([`IMPLEMENTATION_MEASUREMENTS.md`](IMPLEMENTATION_MEASUREMENTS.md#L910)).
  - `l62`가 "자동(샤나) 크기"에 맞추려고 샘플 2 ~ 5회를 추가 인코딩해 품질값을 올리는 것은 **샤나 크기와 같아야 한다**는 전제에서만 의미가 있으며, 이미 존재하는 `방안 B(샘플 예측 품질 조정)`와 역할이 중복됨.
- **영상공학적 최선안 (TO-BE)**:
  1. **HEVC High Tier + 적정 레벨 자동 결정 실측**: NVENC HEVC에서 `-level:v auto`를 제거(또는 `-tier high`와 해상도/fps별 최소 적정 레벨 매핑)했을 때, (a) 1080p는 레벨 4.0/4.1, 4K60은 레벨 5.1 High Tier(160Mbps)로 컨테이너 호환성을 유지하면서, (b) CQ22/CQ26이 정상 분화되는지 FFmpeg 실측으로 확인.
  2. **용량 급증 방어는 레벨 클램프가 아니라 `방안 B` + `사후 게이트`로 단일화**: 4K 60fps에서 CQ22가 원본보다 커지는 문제(12.5절 `84Mbps > 원본 72Mbps`)는 레벨 상한으로 억누를 일이 아니라 `방안 B(목표 비트레이트 초과 시 품질값 자동 상향)`와 `절약 게이트`가 일관되게 처리해야 함.
  3. **설정 단순화**: `compat_level` 설정과 `encode_compat_level.py`의 "자동 크기 추종 탐색"을 제거하고 단일 최적 정책으로 통합(또는 사용자가 구형 TV 호환을 원할 때만 켜는 "표준 레벨 제한(Main Tier)" 단순 토글로 축소).
- **수정 대상**: [`encoder_specs.py`](src/core/encoder_specs.py), [`compat_level.py`](src/core/compat_level.py), [`encode_compat_level.py`](src/service/encode/encode_compat_level.py), [`encode_plan.py`](src/core/encode/encode_plan.py), [`encode_service.py`](src/service/encode/encode_service.py), [`config.py`](src/core/config.py), [`execution_sections.py`](src/gui/settings/execution_sections.py), [`execution_texts.py`](src/gui/settings/execution_texts.py).

---

### 영역 2. 인코더별 화질 최적화 인자 개편 (BD-Rate 극대화)
- **현재 코드**:
  - [`encoder_specs.py`](src/core/encoder_specs.py#L18-L24):
    - `NVENC_BASE_ARGS = ("-preset:v", "p4", "-tune:v", "hq", "-rc", "vbr", "-level:v", "auto")`
    - `X265_BASE_ARGS = ("-preset:v", "medium")`
    - `X264_BASE_ARGS = ("-preset:v", "medium")`
    - `SVT_AV1_BASE_ARGS = ("-preset:v", "4")`
- **영상공학적 문제점**:
  - **NVENC (`hevc_nvenc`, `h264_nvenc`, `av1_nvenc`)**:
    - `p4`는 중속 기본값이며, `spatial-aq`, `temporal-aq`, `rc-lookahead`, `multipass`, `b_ref_mode`가 모두 비활성(또는 드라이버 기본).
    - 특히 **적응형 양자화(`-spatial-aq 1`, `-aq-strength 8`, `-temporal-aq 1`)**와 **룩어헤드(`-rc-lookahead 32`)**, **2패스 내부 분석(`-multipass fullres` 또는 `qres`)**, **B-프레임 피라미드 참조(`-b_ref_mode middle`)**를 켜면 평탄 영역 밴딩과 블록 노이즈가 크게 줄고 BD-Rate가 10 ~ 20% 개선됨.
    - 주의: `-temporal-aq 1`은 GPU 세대/B-프레임 설정에 따라 `hevc_nvenc`/`av1_nvenc` 지원 여부가 다르고, `-rc-lookahead`는 `-bf`(B-프레임 수) 및 GOP와 상호작용하므로 반드시 실측과 능력 시험(`encoder_trial.py`)으로 호환성 확인 필요.
  - **CPU `libx265`**:
    - 기본 `medium`은 `sao=1`(Sample Adaptive Offset)이 강하게 걸려 미세 텍스처와 피사체 경계가 뭉개지는(blur) 특성이 있음(결정 27 AI 2D->3D 입력 품질에 불리).
    - `aq-mode=3`(어두운 영역 비트 배분 강화)과 `no-sao`(또는 `limit-sao`), `preset slow` 조합의 BD-Rate 및 VMAF-neg 비교 실측 필요.
  - **CPU `libx264`**:
    - `medium` 대신 `slow` + `aq-mode=3` 실측 검토.
  - **CPU `libsvtav1`**:
    - `preset 4`에 `-svtav1-params tune=0:enable-overlays=1`(주관 화질 VQ 튜닝 + 오버레이 프레임) 적용 시 텍스처 보존과 BD-Rate 개선 효과 실측 검토.
- **수정 대상**: [`encoder_specs.py`](src/core/encoder_specs.py), [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py), [`encoder_trial.py`](src/core/encode/encoder_trial.py)(옵션 조합 포함 시험).

---

### 영역 3. 10-bit 파이프라인 확장 (AV1 누락 수정 + 8-bit 원본 승격 검토)
- **현재 코드**:
  - [`encoder_specs.py`](src/core/encoder_specs.py#L165-L171): `keeps_ten_bit_output`가 `family == FAMILY_HEVC and is_10bit and not is_hdr`만 참으로 반환.
  - [`encode_plan.py`](src/core/encode/encode_plan.py#L35-L41), [`encode_plan.py`](src/core/encode/encode_plan.py#L115-L144): `resolve_pixel_format`, `resolve_profile`이 10비트 시 무조건 `TEN_BIT_PROFILE = "main10"` 반환.
- **영상공학적 문제점**:
  1. **AV1 10-bit 누락 (즉시 수정 대상)**: AV1 Main 프로파일은 스펙상 8비트와 10비트를 모두 포함하며 모든 AV1 하드웨어 디코더가 10비트를 필수 지원합니다. 그런데 현재 `keeps_ten_bit_output`가 `FAMILY_HEVC`만 허용해 **10비트 SDR 원본을 `libsvtav1`이나 `av1_nvenc`로 인코딩하면 8비트(`yuv420p`)로 강등**됩니다. 게다가 `resolve_profile`이 10비트일 때 무조건 `"main10"`을 돌려주어, `av1_nvenc`(`-profile:v 0`)이나 `libsvtav1`(프로파일 불필요)에 그대로 열면 인자 오류가 납니다.
  2. **8-bit SDR 원본 -> 10-bit HEVC/AV1 출력 승격 (실측 검토 대상)**:
     - 영상공학적으로 8비트 원본이라도 HEVC Main 10 / AV1 10-bit로 인코딩하면 내부 예측/변환 정밀도가 2비트 높아져 양자화 오차와 그라데이션 밴딩이 현저히 줄고, 같은 VMAF에서 파일 크기가 3 ~ 8% 작아집니다(12.25절에서 이미 10비트 SDR의 4 ~ 12% 크기 감소 + VMAF +0.65 ~ +1.11 이득을 확인).
     - 현대 재생기(Windows 10/11, iOS/macOS, Android, Meta Quest 3, Apple Vision Pro, 최근 8년 내 GPU)는 모두 HEVC Main 10과 AV1 10-bit 하드웨어 디코딩을 지원합니다.
- **영상공학적 최선안 (TO-BE)**:
  1. **필수(E0)**: `keeps_ten_bit_output`를 `family in (FAMILY_HEVC, FAMILY_AV1)`로 확장하고, `resolve_profile`이 `EncoderSpec.ten_bit_profile`(HEVC: `"main10"`, `av1_nvenc`: `"0"`, `libsvtav1`: `None`)을 참조하도록 구조화.
  2. **실측 후 채택(E1 -> E2)**: 8-bit SDR 원본에서 `8-bit 출력` vs `10-bit 출력(HEVC/AV1)`의 크기, VMAF-neg, 밴딩, 인코딩 속도(NVENC는 속도 차 거의 0%, x265는 약 +15 ~ 25% 느림)를 `_ref/clips`로 실측해, HEVC NVENC와 AV1에서는 **모든 SDR 출력을 기본 10-bit**로 올릴지 결정(H.264는 재생 호환성 때문에 8-bit 유지).
- **수정 대상**: [`encoder_specs.py`](src/core/encoder_specs.py), [`encode_plan.py`](src/core/encode/encode_plan.py), [`encode_impact.py`](src/core/encode/encode_impact.py), [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py).

---

### 영역 4. 키프레임 간격(`-g`)과 장면 전환(Scenecut) 적응형 GOP
- **현재 코드**:
  - [`encode_plan.py`](src/core/encode/encode_plan.py#L110-L112): `gop_frames = max(1, round(self.fps))` (항상 1초 고정).
  - [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py#L98): `-g <gop_frames>`.
- **영상공학적 문제점**:
  - 1초 고정 GOP는 I-프레임(전체 프레임 용량의 5 ~ 15배)이 매초 강제 삽입되어 압축 효율이 크게 떨어집니다.
  - 특히 이 프로그램의 키프레임 허용 상한(`thresholds.keyframe_interval_sec`)은 기본 **2.2초**인데, 인코딩할 때 굳이 1초로 쪼개서 용량을 손해 보고 있습니다.
  - NVENC는 `-rc-lookahead` 없이는 장면 전환을 고려하지 않고 기계적으로 `round(fps)`마다 I-프레임을 박아, 컷 전환 직전에 I-프레임을 낭비하고 컷 전환 직후에는 P-프레임으로 뭉개지는 비효율이 발생합니다.
- **영상공학적 최선안 (TO-BE)**:
  1. **목표 GOP 설정 제공 (1초 선택 보장)**: 사용자가 구간 이동 최우선(`1초`)과 용량 절약 균형(`2초`, 허용 상한 `2.2초` 미만 안전 여유 `gop_frames = max(1, int(fps * min(target_sec, keyframe_interval_sec * 0.9)))`) 중 직접 고를 수 있도록 인코딩 설정(`execution.target_keyframe_sec` 등)을 제공함. 기본값은 E1 실측의 용량 절감률과 구간 이동 체감을 보고 결정하되, **1초 선택지를 항상 유지**함.
  2. **적응형 장면 전환 I-프레임 활성화**: 1초와 2초 어느 쪽을 고르든 NVENC에 `-rc-lookahead 32` + `-no-scenecut 0`(기본 활성, lookahead와 결합 시 작동)을 적용해 장면 전환 시점에 I-프레임이 배치되게 함.
  3. **재판정 안전성 검증**: `gop = 2.0초` 선택 시 소수 fps(23.976, 29.97, 59.94)와 VFR 표본에서 `keyframe_interval_sec(2.2초)`을 넘어 다시 KF 초과 판정을 받지 않는지 `measure_keyframe_interval`로 실측 검증.
- **수정 대상**: [`config.py`](src/core/config.py), [`encode_plan.py`](src/core/encode/encode_plan.py), [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py), [`size_estimator.py`](src/core/evaluation/size_estimator.py)(`keyframe_1s_increase_rate`를 선택 목표 GOP 기준으로 일반화), [`encode_service.py`](src/service/encode/encode_service.py), [`execution_sections.py`](src/gui/settings/execution_sections.py).

---

### 영역 5. 축소(다운스케일), 스케일러 정밀 플래그, VBV `-maxrate` 정책 정비
- **현재 코드**:
  - [`resolution_tiers.py`](src/core/resolution_tiers.py#L53-L62): 옛 샤나 프리셋 8규격 `max_bitrate_kbps`(`900` ~ `16600`).
  - [`resolution_tiers.py`](src/core/resolution_tiers.py#L300-L305): `scale_filter`가 `scale=w:h:flags=<algo>`만 생성(`accurate_rnd`, `full_chroma_int` 미지정).
  - [`quality_target.py`](src/core/quality_target.py#L149-L163): `general_maxrate_kbps`가 `min(tier_max_kbps, rounded)`로 옛 고정 상한에 캡핑.
  - [`downscale_resolver.py`](src/core/evaluation/downscale_resolver.py): 저화질 비트레이트 맞춤에서 `fit_tier`(고정 8규격)와 `continuous_dimensions`(연속 배율)를 경쟁시켜 작은 쪽을 선택 -> 항상 `fit_tier`가 이겨 연속 배율이 무력화됨.
  - [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py#L87-L95): 축소 시 `-b:v 0 -maxrate -bufsize` 강제.
- **영상공학적 문제점**:
  1. **스케일러 반올림/색차 손실**: FFmpeg `swscale`은 기본값으로 빠른 근사 반올림과 저정밀 색차 보간을 씁니다. `+accurate_rnd+full_chroma_int`를 붙이면 속도 비용은 거의 없으면서 색 경계 번짐과 계조 손실(특히 10비트 파이프라인과 텍스트/애니메이션)이 줄어듭니다.
  2. **연속 배율 축소 사문화**: 고정 8규격 계단 축소(`fit_tier`)와 연속 배율(`continuous_dimensions`)을 동시에 후보로 넣고 "더 작은 크기"를 고르면, 2160p -> 3120x1752로 충분한 영상이 무조건 1440p(2560x1440)로 과도하게 깎여 결정 5의 원래 목적(문제 C 계단 손실 제거)이 달성되지 않습니다.
  3. **옛 샤나 규격 상한 캡핑**: 사용자가 고화질(`baseline_cq = 18`, 높은 `base_target_kbps`)을 원해도 옛 720p `2800k` / 1080p `5400k`에 강제로 눌립니다. 또한 `x265`에 VBV를 걸면 비결정성과 장면 품질 요동이 생깁니다.
- **영상공학적 최선안 (TO-BE)**:
  1. **정밀 스케일링 플래그 기본 적용(E0)**: `scale_filter`를 `scale=w:h:flags=<algo>+accurate_rnd+full_chroma_int`로 통일(인코딩, 화질 분석, 화질 비교 모두 동일 적용).
  2. **연속 배율 축소 실효화(E3)**: `auto_downscale_by_bitrate` 경로에서는 계단식 `fit_tier`를 빼고 **결정 5 연속 배율(`continuous_dimensions`)을 단일 후보**로 사용(화질 분석 `축소 후보`나 `최대 해상도 상한`과 겹칠 때만 가장 작은 출력 크기 선택).
  3. **고정 규격 `maxrate` 캡핑 제거 및 VBV 재검토(E3)**: `general_maxrate_kbps`에서 옛 `tier_max_kbps` 캡핑을 제거하고 순수하게 사용자 설정 연동 `corrected_target_kbps x headroom`만 쓰거나, `방안 B(샘플 예측 품질 상향)`만으로 평균 비트레이트를 제어하고 불필요한 VBV 클램프를 제거할지 E1 실측으로 비교.
  4. **기본 스케일러 재평가**: 12.25절에서 `lanczos`가 1080p->720p 및 휴대폰 4K 축소에서 VMAF `+0.30 ~ +0.58` 우세했으므로, `spline` / `lanczos` / `bicubic`에 `+accurate_rnd+full_chroma_int`를 붙인 조건으로 링잉 육안 확인 후 기본값 확정.
- **수정 대상**: [`resolution_tiers.py`](src/core/resolution_tiers.py), [`downscale_resolver.py`](src/core/evaluation/downscale_resolver.py), [`quality_target.py`](src/core/quality_target.py), [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py).

---

### 영역 6. 디코딩 정책 개편 (`DecodeMode.SHANA_DEFAULT` 제거)
- **현재 코드**:
  - [`encode_plan.py`](src/core/encode/encode_plan.py#L51-L55): `DecodeMode.SHANA_DEFAULT`, `DecodeMode.CPU_ONLY`.
  - [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py#L29-L48): `HW_DECODE_SOURCE_CODECS = frozenset({"hevc", "av1"})`.
- **영상공학적 문제점**:
  - 12.9절 실측에 따르면 CPU 디코딩이 1080p 축소에서 GPU 디코딩보다 오히려 25 ~ 28% 빨랐고, `SHANA_DEFAULT`를 유지한 핵심 이유는 "10-bit HEVC 원본의 바이트가 샤나와 달라졌기 때문"이었습니다.
  - 하드웨어 디코더(`-hwaccel auto`)는 CPU 필터(`crop`, `scale`)와 결합할 때 GPU -> RAM 다운로드 복사가 발생하며, 드물게 10-bit/색범위(full/limited)/특이 프로파일에서 드라이버별 미세 오차나 크래시를 유발할 수 있습니다.
- **영상공학적 최선안 (TO-BE)**:
  1. 열거형 개명: `DecodeMode.SHANA_DEFAULT` -> `DecodeMode.AUTO`(또는 `HW_SELECTIVE` / `CPU_ONLY`).
  2. E1 실측에서 (a) 10-bit SDR 필터 체인, (b) 4K 크롭/축소, (c) 4K 원본 크기 인코딩에 대해 `CPU 디코딩` vs `HEVC/AV1 HW 디코딩`의 속도 및 10-bit 정밀도를 비교해, **속도 이득이 유의미할 때만 HW 디코딩을 쓰고 필터/10-bit 정밀도가 중요한 경우 CPU 디코딩을 우선**하는 순수 공학 규칙으로 재정립.
- **수정 대상**: [`encode_plan.py`](src/core/encode/encode_plan.py), [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py), [`encode_service.py`](src/service/encode/encode_service.py), [`test_encode_command.py`](tests/core/encode/test_encode_command.py).

---

### 영역 7. 오디오 트랜스코딩 품질, `+faststart`, 색/메타데이터 보강
- **현재 코드**:
  - [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py#L159-L161): 비호환 오디오(WMA 등) 변환 시 `-c:a:<out> aac`만 지정(비트레이트 미지정 -> FFmpeg 기본 128kbps).
  - [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py#L114): MP4/MOV에서 `+faststart` 미사용(`moov` 파일 끝).
  - [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py#L39): `hvc1` 주석에 `"샤나 동치 기준"` 오기.
- **영상공학적 최선안 (TO-BE)**:
  1. **오디오 채널별 적정 AAC 비트레이트 명시(E0)**: 원본 오디오 채널 수(`StreamInfo`에 `channels` 추가 또는 조회)에 따라 모노 `96k`, 스테레오 `192k`, 5.1ch `384k` 등을 명시해 다채널/고음질 WMA 등의 음질 열화 방지.
  2. **`hvc1` 주석 정정(E0)**: "Apple/VR 등 표준 재생기 호환성을 위해 MP4/MOV HEVC에 `hvc1` 태그 사용(결정 27)"으로 바로잡음.
  3. **`+faststart` + `Xtra` 병행 지원(E5 선택 트랙)**: `mp4_xtra.py`가 `moov`가 파일 앞쪽에 있는 경우에도 `stco`/`co64` 청크 오프셋을 보정하며 `Xtra`를 쓸 수 있도록 확장하거나, `Xtra`를 파일 끝 `moov`에 먼저 쓴 뒤 무손실 선두 재배치(오프셋 보정)를 수행하면 **스트리밍 즉시 재생(`faststart`)과 Windows 탐색기 태그 보존**을 동시에 달성 가능(구현 검증 비용이 크므로 E5 선택 트랙으로 분리).
- **수정 대상**: [`stream_layout.py`](src/core/encode/stream_layout.py), [`encode_plan.py`](src/core/encode/encode_plan.py), [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py), (선택) [`mp4_boxes.py`](src/core/mp4_boxes.py), [`mp4_xtra.py`](src/core/mp4_xtra.py).

---

### 영역 8. 판정 모델 상수 일괄 재보정 (인자 변경의 필수 후속)
- **현재 코드**:
  - [`quality_target.py`](src/core/quality_target.py#L20-L42): `ENCODER_QUALITY_BITRATE_K`, `ENCODER_SIZE_FACTORS`, `ENCODER_QUALITY_MAPPINGS`.
  - [`size_estimator.py`](src/core/evaluation/size_estimator.py): `keyframe_1s_increase_rate` 기반 증가율 추정.
- **영상공학적 이유**:
  - 영역 1, 2, 3, 4(NVENC AQ/Multipass/p6, 10비트 확장, 2초 적응형 GOP, 레벨 상한 해제)가 적용되면 **인코더별 출력 크기와 `K`(품질-비트레이트 기울기), VMAF 등가 매핑이 모두 달라집니다.**
  - 기존 상수를 그대로 두면 메인 표의 `예상 용량`/`예상 절약`, `방안 B`의 품질값 자동 상향량, `6a` 정밀 결정의 초기 탐색점, `조기 중단` 추정치가 어긋납니다.
- **최선안 (TO-BE)**:
  - E2 변경 직후 `_ref/clips` 18개 표본으로 `measure_model_calibration.py` / `measure_5d_av1.py`를 단독 실행해, (1) 새 인자 기준 `K`, (2) `hevc_nvenc` 기준 동일 VMAF 매핑(`libx265`, `h264_nvenc`, `libx264`, `libsvtav1`, `av1_nvenc`), (3) `ENCODER_SIZE_FACTORS`, (4) 목표 GOP(1초/2초) 기준 키프레임 증가율을 재확정하고 [`IMPLEMENTATION_MEASUREMENTS.md`](IMPLEMENTATION_MEASUREMENTS.md)에 새 절로 기록함.
  - 기준 품질값 `BASELINE_CQ_DEFAULT = 22.0`도 새 인자에서 VMAF 중앙값이 목표 화질(예: VMAF 95 ~ 97)에 맞는지 검증하고 필요 시 기본값 재조정.

---

### 영역 9. UI 문구, 용어, 개발 스크립트, 문서 정리
- **UI 문구 및 용어**:
  - [`execution_texts.py`](src/gui/settings/execution_texts.py#L48), [`glossary_data.py`](src/gui/help/glossary_data.py#L741), [`TERMINOLOGY.md`](TERMINOLOGY.md#L232): "샤나인코더와 같은 결과" 문구 완전 제거.
  - [`quality_target.py`](src/core/quality_target.py#L14), [`encode_concurrency.py`](src/core/encode/encode_concurrency.py#L4): 샤나 동치 근거 주석을 실측 근거 주석으로 교체.
- **개발 스크립트**:
  - [`measure_encode.py`](scripts/measure_encode.py): 샤나 바이트 비교(`bytes`) 대신 **이전 정책 vs 신규 정책의 BD-Rate / VMAF-neg / SSIM / 속도 비교 모드**로 재편하거나 별도 벤치마크 스크립트 추가.
- **문서**:
  - [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md), [`TODO.md`](TODO.md), F1 도움말(`src/gui/help/`): 3단계 샤나 동치 기준을 완료 역사로 마감하고 새 영상공학 정책과 수식을 동기화.

---

## 3. 수정 대상 파일 총괄 맵

| 계층 | 파일 | 주요 변경 내용 | 단계 |
| :--- | :--- | :--- | :---: |
| `core` | [`encoder_specs.py`](src/core/encoder_specs.py) | `ten_bit_profile` 추가, `keeps_ten_bit_output` AV1 확장, 최적화 `BASE_ARGS`(NVENC AQ/Multipass/Lookahead, x265, SVT-AV1), 레벨 정책 정리 | E0, E2 |
| `core` | [`compat_level.py`](src/core/compat_level.py) | 샤나 자동 크기 추종 로직 축소/제거 또는 표준 호환 토글로 단순화 | E2 |
| `core` | [`quality_target.py`](src/core/quality_target.py) | 옛 `tier_max_kbps` 캡핑 제거, 새 인자 기준 `K`/매핑/`ENCODER_SIZE_FACTORS` 재보정, 주석 정리 | E3, E4 |
| `core` | [`resolution_tiers.py`](src/core/resolution_tiers.py) | `scale_filter`에 `+accurate_rnd+full_chroma_int` 추가, 스케일러 기본값 재평가, 옛 고정 `max_bitrate_kbps` 역할 정리 | E0, E3 |
| `core` | [`config.py`](src/core/config.py) | `compat_level` 정리 및 목표 키프레임 간격 설정(`1초`/`2초`) 추가(`setting` 스킬 절차) | E2 |
| `core/encode` | [`encode_plan.py`](src/core/encode/encode_plan.py) | `DecodeMode.SHANA_DEFAULT` 개명, 10비트 AV1/SDR 정책 반영, `gop_frames` 목표 초 연동, 오디오 채널별 비트레이트 | E0, E2 |
| `core/encode` | [`ffmpeg_command.py`](src/core/encode/ffmpeg_command.py) | `hvc1` 주석 정정, 오디오 `-b:a` 명시, 적응형 GOP/디코딩/VBV 인자 반영 | E0, E2, E3 |
| `core/encode` | [`stream_layout.py`](src/core/encode/stream_layout.py) | 오디오 `channels` 필드 파싱 추가 | E0 |
| `core/encode` | [`encoder_trial.py`](src/core/encode/encoder_trial.py) | 새 NVENC/AV1 옵션 조합(AQ/Multipass 등)을 1프레임 시험 인코딩으로 검증 | E2 |
| `core/encode` | [`encode_concurrency.py`](src/core/encode/encode_concurrency.py) | 주석 정리, 새 프리셋(예: `p6`+`multipass`)에서 동시 2 vs 3 처리량 재확인 | E1, E2 |
| `core/evaluation` | [`downscale_resolver.py`](src/core/evaluation/downscale_resolver.py) | 비트레이트 맞춤 경로에서 계단식 `fit_tier` 대신 연속 배율(`continuous_dimensions`) 단독 채택 | E3 |
| `core/evaluation` | [`size_estimator.py`](src/core/evaluation/size_estimator.py) | 목표 GOP(1초/2초) 기준 키프레임 증가율 모델 갱신 | E4 |
| `service/encode` | [`encode_compat_level.py`](src/service/encode/encode_compat_level.py), [`encode_service.py`](src/service/encode/encode_service.py) | 자동 크기 추종 샘플 탐색 제거/단순화, 개명된 `DecodeMode` 반영 | E0, E2 |
| `gui` | [`execution_texts.py`](src/gui/settings/execution_texts.py), [`execution_sections.py`](src/gui/settings/execution_sections.py), [`glossary_data.py`](src/gui/help/glossary_data.py), `src/gui/help/` | "샤나인코더" 문구 제거, 키프레임 간격 설정 UI, 바뀐 정책/수식 F1 도움말 및 동기화 테스트 갱신 | E0, E2, E5 |

---

## 4. 단계별 전환 실행 로드맵 (`E0` ~ `E5`) 및 `6b` 연계 순서

### 4.1 브리지 큐, `6b` 점검, 본 계획의 전체 실행 순서 (2026-11-30 기준)
| 순서 | 시점 | 담당 및 작업 내용 |
| :---: | :--- | :--- |
| 1 | 잔여 브리지 큐 소화 중 | 브리지가 `193` -> `194` -> `205`(병렬 `202`, `compare-playback`)을 소화하는 동안, 검토 에이전트는 [`REVIEW_PLAN_6B.md`](REVIEW_PLAN_6B.md) 트랙 A(`P1` ~ `P6-A`, 코어/서비스) 읽기 전용 대조 선행 |
| 2 | 큐 완료(`205` 병합) 직후 | 검토 에이전트 트랙 B(`P3-B` ~ `P6-B`) 완료 -> 브리지 `139-6b-final-check`(F1 도움말 최신화, `help_concepts_page.py` 분리) 및 `6b` 결함 수정 -> 1 ~ 6단계 마감 메타 문서 커밋 |
| 3 | `6b` 마감 직후 (단독 측정 창) | 본 계획 `E0` -> `E1`(워커 0개 단독 BD-Rate 실측) -> `E2` -> `E3` -> `E4`(판정 상수 재보정) -> `E5`(문서/도움말 최종 동기화) 순차 실행 |
| 4 | 실측(`E1`, `E4`) 외 독립 구간 | 별도 재생 성능 트랙 `197`(화질 비교 60fps/5x 재생) 배치 |

원칙: `IMPLEMENTATION_PLAN.md` 2.4절("한 번에 한 가지 변화")과 실측 우선 원칙을 그대로 지켜, **감(추측)으로 인코더 옵션을 바꾸지 않고 E1 실측 데이터로 BD-Rate 이득을 증명한 항목만 E2 ~ E4에 반영**합니다.

```mermaid
flowchart LR
    E0["E0: 무위험 즉시 정비 (AV1 10비트, 정밀 스케일, 오디오 BR, 문구 정리)"] --> E1["E1: 단독 실측 실험 (NVENC AQ/p6, 1초 vs 2초 GOP, 8->10비트, 레벨/Tier)"]
    E1 --> E2["E2: 인코더/레벨/GOP/디코딩 본 반영"]
    E2 --> E3["E3: 축소/VBV 개편 (연속 배율 단독화, 고정 캡핑 제거)"]
    E3 --> E4["E4: 판정 모델 상수 재보정 (K, 매핑, 크기 계수)"]
    E4 --> E5["E5: 선택 심화 및 문서 마감 (faststart+Xtra, F1/문서 동기화)"]
```

### Phase `E0`: 무위험 즉시 정비 (실측 불필요, 명확한 공학적 결함/이름 정리)
1. **AV1 10-bit SDR 유지 추가**: `keeps_ten_bit_output`에 `FAMILY_AV1` 포함, `EncoderSpec.ten_bit_profile` 분리.
2. **스케일 정밀 플래그 추가**: `scale_filter`에 `+accurate_rnd+full_chroma_int` 적용.
3. **오디오 트랜스코딩 비트레이트 명시**: 채널 수 기반 AAC 비트레이트(1ch `96k`, 2ch `192k`, 6ch `384k` 등).
4. **식별자/주석/문구 탈샤나화**: `DecodeMode.SHANA_DEFAULT` 개명, `ffmpeg_command.py:39` `hvc1` 주석 정정, `execution_texts.py`와 `glossary_data.py`의 "샤나인코더" 문구 제거.

### Phase `E1`: `_ref/clips` 단독 BD-Rate 실측 실험 (제품 코드 무변경, 워커 단독 실행)
임시 폴더에서만 출력하고 `_ref/clips` 18개(4K 60fps, 1080p 실사/애니메이션, 10-bit SDR 포함)로 아래 5개 축을 순차 측정하여 [`IMPLEMENTATION_MEASUREMENTS.md`](IMPLEMENTATION_MEASUREMENTS.md) 12.28절에 기록:
1. **NVENC 인자 격자**: 현행(`p4`) vs `p6` vs `p7` x (`spatial-aq + temporal-aq + rc-lookahead 32 + multipass fullres + b_ref_mode middle`) -> BD-Rate, VMAF-neg, SSIM, 6초 구간 인코딩 소요, 동시 2/3 처리량.
2. **CPU 인코더 인자**: `libx265` (`medium` vs `slow`, `aq-mode=3`, `no-sao` vs `limit-sao`), `libsvtav1` (`preset 4` 기본 vs `tune=0:enable-overlays=1`, 8-bit vs 10-bit).
3. **GOP 길이**: `-g round(fps)` (1초) vs `2초 + scenecut` vs `3초 + scenecut` -> 크기 절감률, 실측 최대 키프레임 간격(소수 fps/VFR에서 2.2초 초과 여부 확인).
4. **8-bit 원본 -> 10-bit 출력 승격**: 8-bit 표본 4종에서 `hevc_nvenc` / `libsvtav1`의 8-bit vs 10-bit 크기, VMAF-neg, 저엔트로피 밴딩 PNG 비교, 소요 시간.
5. **레벨/Tier & 디코딩**: `-level:v auto` 제거 vs `-tier high` 조합에서 1080p/4K60 출력 레벨 표기(ffprobe)와 CQ22/CQ26 분화 확인; CPU 디코딩 vs HW 디코딩 속도/10비트 정밀도 재비교.

### Phase `E2`: 인코더, 레벨, GOP, 디코딩 본 반영
- E1 실측에서 BD-Rate와 속도 균형이 입증된 인자 조합을 `encoder_specs.py`, `encode_plan.py`, `ffmpeg_command.py`에 반영.
- 목표 키프레임 간격 설정(`1초` 선택 가능 유지) 추가 및 `compat_level` 자동 크기 추종 로직 정리(아래 5절 결정 1번 결과 따름).
- `encoder_trial.py`가 새 NVENC 옵션(예: `b_ref_mode`, `multipass`, `temporal-aq`)의 GPU 세대 호환성까지 시험하고, 미지원 구형 GPU에서는 안전 폴백(옵션 축소)하도록 단위/실기 테스트 고정.

### Phase `E3`: 축소 및 VBV 정책 개편
- `downscale_resolver.py`의 비트레이트 맞춤 경로에서 계단식 `fit_tier`를 빼고 결정 5 연속 배율을 실제 채택 경로로 승격(단, 화질 분석 축소 후보 및 최대 해상도 상한과의 겹침 규칙 유지).
- `quality_target.py`의 `general_maxrate_kbps`에서 옛 샤나 8규격 고정 `tier_max_kbps` 캡핑을 제거(E1 결과에 따라 축소 경로 VBV 자체를 `방안 B`로 대체할지 여부 확정).

### Phase `E4`: 판정 모델 상수 일괄 재보정
- E2/E3가 반영된 최종 제품 인자로 `_ref/clips` 18개 표본을 다시 측정해 `ENCODER_QUALITY_BITRATE_K`, `ENCODER_QUALITY_MAPPINGS`, `ENCODER_SIZE_FACTORS`, 목표 GOP 기준 키프레임 증가율을 갱신.
- `tests/core/test_quality_target.py`, `tests/core/evaluation/test_evaluator.py`, `tests/gui/help/test_help_sync.py` 기대값 동기화.

### Phase `E5`: 선택 심화 트랙 및 문서/도움말 마감
- (선택) MP4 `+faststart` + `Xtra` 공존 구현(`mp4_boxes.py`, `mp4_xtra.py`의 `stco`/`co64` 오프셋 보정).
- F1 도움말 4개 탭, `TERMINOLOGY.md`, `IMPLEMENTATION_PLAN.md`, `TODO.md` 최종 동기화 및 `check.ps1` 전체 통과.

---

## 5. 착수 전 의사결정이 필요한 트레이드오프 5건

실제 작업(`E0` ~ `E5`)을 큐나 `TODO.md`에 올리기 전에 방향을 정해 두면 좋은 5가지 기준입니다.

1. **`호환성 기준`(`compat_level`) 설정 처리 방향**
   - **(추천)** `l62`의 "샤나 자동 크기 추종 샘플 보정"을 폐기하고, NVENC 레벨 상한 클램프를 푼 단일 정책(용량 제어는 `방안 B` + `게이트` 일원화)으로 단순화. 단, 출력 레벨은 해상도/fps에 맞는 최소 레벨(High Tier 허용)이 기록되게 해 일반 재생기 호환성 유지.
   - 대안: "표준 재생 호환(Main Tier 제한)" / "화질 우선(레벨 제한 해제)" 2개 선택지를 남기되, 샤나 크기 추종 보정은 제거.
2. **인코더 속도 대 압축 효율(BD-Rate) 예산**
   - **(추천)** NVENC는 처리 시간이 현행(`p4`) 대비 +30 ~ 50% 이내이면서 BD-Rate 이득이 8% 이상이면 `p6` + `AQ` + `Lookahead` + `Multipass` 채택(CPU 인코더도 동일 기준).
   - 대안: 속도 최우선(`p4` 유지, 속도 저하가 거의 없는 `spatial-aq`와 2초 GOP만 채택).
3. **목표 키프레임 간격(GOP) 기본값 (사용자 1초 선택 가능 확정)**
   - 설정 선택지로 `1초 (구간 이동 최우선)`과 `2초 (용량 절약 균형)`을 모두 제공하되, 어느 쪽을 기본값으로 둘지 결정:
   - **(추천)** 기본값 `2초` + `1초` 선택 가능(두 옵션 모두 장면 전환 적응형 I-프레임 적용).
   - 대안: 기본값 `1초` 유지 + `2초` 선택 가능.
4. **8-bit SDR 원본의 10-bit HEVC/AV1 승격 여부**
   - **(추천)** E1 실측에서 10-bit 출력이 8-bit 대비 동화질 크기 감소(3% 이상) 또는 밴딩 개선을 보이고 속도 저하가 경미하면, HEVC/AV1 출력은 8-bit 원본도 기본 10-bit로 통일(H.264만 8-bit 유지).
   - 대안: 10-bit 원본만 10-bit 유지(AV1 10-bit 누락만 수정), 8-bit 원본은 8-bit 유지(최대 구형 기기 호환).
5. **실행 시점 (현재 `6b`와의 순서)**
   - **(추천)** 현재 진행 중인 `6b` 최종 점검/검토(1 ~ 6단계 마감)를 먼저 마무리해 안정 기준선을 찍고, 이 계획(`E0` ~ `E5`)을 **`7단계(영상공학 고도화 트랙)` 또는 `TODO.md` 2절 최우선 과제**로 분리 착수(단, `E0`의 AV1 10-bit 누락 버그는 즉시 수정 큐 후보로 분리 가능).
   - 대안: `6b` F1 도움말 최신화 전에 `E0` ~ `E4`를 먼저 적용해 도움말을 한 번만 고침.
