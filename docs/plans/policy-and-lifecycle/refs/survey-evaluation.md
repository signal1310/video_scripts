## 0. 조사 범위 및 완결성

- **조사 상태**: 지정된 `evaluation` 소유 코드와 완료 계획 전수 확인 완료(미완료 항목 없음, 수정/커밋 없음)
- **조사한 소유 코드**:
  - `src/core/evaluation/`: ``__init__.py``, ``quality_metrics.py``, ``classification_policy.py``, ``evaluator.py``, ``size_estimator.py``, ``downscale_resolver.py``, ``exception_rules.py``, ``sample_tuner.py``
  - `src/core/` 직속: ``smart_action.py``, ``resolution_tiers.py``, ``models.py``
  - 연동 기본값/수식 대조용 참조: ``config.py``, ``codec_groups.py``, ``quality_target.py``, ``precise_tune_policy.py``
- **조사한 완료 계획 및 기록**:
  - ``docs/plans/done/direct-encoding/PLAN.md`` (3절/8절 포함 전문), ``HISTORY.md`` (3절 원문), ``MEASUREMENTS.md`` (12.4~12.6, 12.37~12.40, 12.44절)
  - ``docs/plans/done/video-engineering-policy/PLAN.md`` (2~8절, 특히 `D3`, `E0-B`, `E3-1`~`E3-4`, `E2-3`)
  - ``docs/plans/done/codebase-cleanup/PLAN.md`` 및 ``EVAL_DEPENDENCIES.md`` (`P8`)
  - 관련 상시 문서(``README.md``, ``docs/USER_GUIDE.md``, ``TODO.md``), F1 도움말(``help_concepts_page.py``, ``help_concepts_rules.py``, ``help_concepts_cost.py``), Git 커밋 이력
- **1-2 교차 중복 정리 필요 메모**:
  - ``sample_tuner.py``는 물리적으로 `src/core/evaluation/` 소속이나 정책 주제상 `encoding.md`("품질 제어: 정밀 결정")와 겹칩니다.
  - ``smart_action.py``의 `GatePurpose` 매핑은 `encoding.md`("사후 게이트 목적별 기준")와 겹칩니다.
  - 상수 실측 수치 세부(`ENCODER_SIZE_FACTORS`, `TEN_BIT_OUTPUT_SIZE_FACTORS`, `PROTECT_CQ_ABSOLUTE_MAX` 등)는 `calibration.md`가 단일 근거 표를 맡고 `evaluation.md`는 규칙과 참조만 두도록 `1-2`에서 경계를 정리해야 합니다.

---

## 1. `B_opt` 최적 비트레이트 모델과 화질 등급 경계

### 1.1 현행 동작 및 코드 위치
- **최적 비트레이트 산식**: ``quality_metrics.py``
  - `B_opt = max(round(B_base(Q) * K_area * K_fps * C_codec), 100)` (`MIN_OPTIMAL_BITRATE_KBPS = 100`)
  - `B_base(Q) = base_target_kbps * 2^((22.0 - Q) / (K / scale))` (``quality_target.py``, 기본 `base_target_kbps = 1500`, `REFERENCE_CQ = 22.0`)
  - `K_area = ((max(W*H, 1)) / max(base_w*base_h, 1)) ^ area_scaling_exponent` (기본 `1280x720`, `0.82`)
  - `K_fps = (fps / base_fps) ^ fps_scaling_exponent` 단 `fps > base_fps + 2.0`(`FPS_HYSTERESIS_TOLERANCE = 2.0`)일 때만 적용, 그 외 `1.0` (기본 `30.0`, `0.60`)
  - `C_codec`: ``codec_groups.py`` 및 ``config.py`` - 가변 4그룹(`av1=0.65`, `hevc_vp9=0.80`, `h264=1.00`, `legacy=1.30`), 정적 고가중치(`mpeg2video/mpeg1video/wmv2/wmv1=1.60`, `mjpeg/prores/dnxhd=2.50`), 미등록 기본 `1.00`
- **원본 기준과 목표 기준의 분리**: ``quality_metrics.py`` (`calc_optimal_pair`)
  - `source_kbps`: 원본 코덱 가중치, `BASELINE_CQ_DEFAULT = 22.0` 고정, `encoder=None` -> `r_src = vid_kbps / source_kbps`
  - `target_kbps`: 목표 인코더 코덱 계열 가중치, 사용자 `baseline_cq`, 선택 `encoder`의 `K / scale` 반영 -> `r_out = vid_kbps / target_kbps`
  - 활성 화면(`active_frame`)이 있으면 전체 프레임 대신 활성 화면 `(width, height)`를 판정 입력(`_judged_view`)으로 사용(``evaluator.py``).
- **화질 3구간 판정**: ``quality_metrics.py``, ``models.py``
  1. `r_src < low_bitrate_ratio`(기본 `0.8`) -> `QualityZone.LOW` (원본 저화질 보호 최우선)
  2. 유효 과화질 상한: `effective_over = over_bitrate_ratio`(기본 `1.2`)
     - `source_weight <= target_weight`이면 `+ same_or_better_codec_over_margin`(기본 `+0.15`)
     - `is_10bit and not is_hdr`이면 `+ ten_bit_sdr_over_margin`(기본 `+0.10`)
     - `r_out > effective_over` -> `QualityZone.OVER`, 나머지 `QualityZone.OPTIMAL`

### 1.2 확인된 설계 근거 및 기각 대안
- **`source_kbps`와 `target_kbps` 분리**: `direct-encoding/PLAN.md` 결정 2(`E3-4a` `4e1f8bf`), `video-engineering-policy/PLAN.md` 3.8절, `quality_metrics.py:150-153` - `baseline_cq`나 인코더를 바꿀 때 원본 저화질 보호 경계(`r_src`)가 흔들리고 인코더별 기울기 불일치가 생기던 모순을 해소하기 위해 원본 기준은 `22.0` 객관 기준으로 고정하고 목표 기준만 `baseline_cq`와 인코더를 반영.
- **저화질 보호 우선**: `quality_metrics.py:129` - 원본 코덱 기준으로 이미 저화질인 영상을 목표 코덱 기준 과화질로 오인해 재압축하지 않도록 저화질을 먼저 판정.
- **동급 이상 코덱 여유(`+0.15`) 및 10비트 SDR 여유(`+0.10`)**: `quality_target.py:27-31`, `help_concepts_page.py:452-454` - 실측값이 아닌 정책 기본값이며 동급 이상 코덱은 세대 손실 방어(최소 약 26% 절약부터 과화질), 10비트 SDR은 8비트 출력 시 컬러 밴딩 방어 목적(미실측).
- **비선형 지수 및 FPS 불감대 방향성**: `quality_metrics.py:19-20`, `help_concepts_page.py:389-401` - 픽셀/프레임 중복성으로 선형 비례하지 않음, `29.97/30fps` 미세 오차 방어용 불감대, 초저해상도 비현실적 하한 방어.
- **활성 화면 기준 일원화**: `direct-encoding/PLAN.md` 결정 5/1.2절 F, `HISTORY.md` 결정 20, `MEASUREMENTS.md` 12.4절 - 검은 여백이 전체 면적을 키워 `r_src`가 왜곡되는 문제(4K 세로+여백 표본 `r 0.32 -> 0.82`) 해소.
- **기준 영상 `base_codec` 표시 단위 분리**: `quality_metrics.py:27-34`, `config.py:318-322` - 저장값은 코덱 중립(H.264=1.0) 단위로 유지하고 표시만 선택한 기준 코덱으로 환산.

### 1.3 근거 없는 Why (`P5` 후보)
- `base_target_kbps = 1500`(720p 30fps H.264), `area_scaling_exponent = 0.82`, `fps_scaling_exponent = 0.60`, `MIN_OPTIMAL_BITRATE_KBPS = 100`의 **구체 수치 선정 근거**.
- `FPS_HYSTERESIS_TOLERANCE = 2.0`의 수치(`2.0`) 및 저FPS(예: 24fps)에서 `K_fps`를 1.0 미만으로 낮추지 않고 `1.0`으로 고정하는 의도.
- `low_bitrate_ratio = 0.8`, `over_bitrate_ratio = 1.2`, `keyframe_interval_sec = 2.2`(2.0이 아닌 2.2)의 **구체 수치 선정 근거**.
- 코덱 가중치 그룹별 기본 수치(`0.65`, `0.80`, `1.30`, 정적 `1.60`, `2.50`) 및 `INTRA_CODEC_MIN_WEIGHT = 2.0` 경계의 근거.
- `ten_bit_sdr_over_margin = 0.10`이 현재 10비트 SDR 유지 파이프라인(`HEVC`/`AV1` 10비트 출력 유지) 도입 후에도 동일하게 유지되는 의도(주석에는 옛 8비트 출력 컬러 밴딩 사유만 기재됨).

---

## 2. 판정 어휘, 정책 체인 우선순위, 절약 선별 및 저화질 보호

### 2.1 현행 동작 및 코드 위치
- **판정 어휘**: ``smart_action.py``
  - `SmartAction` 17종: 인코딩 7종(`ENCODE_OVER`, `ENCODE_OPT_KF`, `ENCODE_LOW_KF`, `ENCODE_CODEC_UPGRADE`, `ENCODE_COMPAT`, `ENCODE_DOWNSCALE`, `ENCODE_MANUAL`), 보존 9종(`PASS_OPTIMAL`, `PASS_LOW`, `PASS_LOW_SAVED`, `PASS_LOW_PER_MIN`, `PASS_CODEC_SAVED`, `PASS_EXCEPTION`, `PASS_MANUAL_EXCLUDE`, `PASS_HDR`, `PASS_ALREADY_ENCODED`), 재분석 필요 1종(`LEGACY_FORMAT`).
  - `DownscaleReason` 4종(`MANUAL`, `MAX_RESOLUTION`, `FRAME_ANALYSIS`, `BITRATE_FIT`).
  - `ActionBadgeTone` 3종(`STD_ENCODE`, `LOW_KF_ENCODE`, `PASS`).
- **정책 체인 실행 순서**: ``classification_policy.py``, ``evaluator.py``
  0. (선택 선행 주입) `make_legacy_format_policy(names)` -> `LEGACY_FORMAT`
  1. `_policy_exception_rule` -> `PASS_EXCEPTION`
  2. `_policy_manual_exclude`(`manual_target == "exclude"`) -> `PASS_MANUAL_EXCLUDE`
  3. `_policy_already_encoded` -> `has_encoded_evidence`(상세 태그 `has_encode_tag` / 현재 및 이전 태그 이름 키워드 대소문자 무시 일치 / 완료 이력 지문 `encoded_history_filenames` 중 하나라도 일치) 시 `PASS_ALREADY_ENCODED`. 단 아래 3가지 직접 지정 중 하나면 통과: `manual_target == "encode"`, `downscale.reason == MANUAL`, `manual_active_frame is not None`.
  4. `_policy_hdr`(`video.is_hdr`) -> `PASS_HDR`
  5. `_policy_manual_encode` -> `manual_target == "encode"`면 `ENCODE_MANUAL`, `downscale.reason == MANUAL`이면 `ENCODE_DOWNSCALE`(절약 선별 면제), `manual_active_frame`만 있으면 `downscale` 유무에 따라 `ENCODE_DOWNSCALE` 또는 `ENCODE_MANUAL`.
  6. `_policy_downscale` -> 자동 축소 후보(`ctx.downscale is not None`)가 있으면, 키프레임 초과 또는 구형 코덱 호환 대상은 바로 `ENCODE_DOWNSCALE`, 그 외는 축소 기준 절약량/시간으로 절약 선별을 통과하면 `ENCODE_DOWNSCALE`, 미달이면 축소 기준 용량과 함께 `PASS_LOW_SAVED`/`PASS_LOW_PER_MIN` 반환(원본 해상도 재판정 안 함).
  7. `_policy_legacy_compat` -> `force_legacy_compat` 켜짐 & `video.codec in LEGACY_COMPAT_CODECS`(12종)이면 절약 선별 없이 `ENCODE_COMPAT`.
  8. `_policy_intra_codec` -> `source_codec_weight >= 2.0`이면 화질 등급 무관하게(KF 초과 시 선별 면제) 절약 선별 후 `ENCODE_CODEC_UPGRADE` 또는 `PASS_CODEC_SAVED`.
  9. `_policy_over_zone` -> `QualityZone.OVER`에서 KF 초과 시 선별 면제, 아니면 절약 선별 후 `ENCODE_OVER` 또는 `PASS_LOW_SAVED`/`PASS_LOW_PER_MIN`.
  10. `_policy_optimal_zone` -> `QualityZone.OPTIMAL`에서 KF 초과면 `ENCODE_OPT_KF`; 아니면 `source_weight / target_weight >= codec_upgrade_min_gain_ratio - 1e-9`(기본 `1.25`)일 때 절약 선별 후 `ENCODE_CODEC_UPGRADE` 또는 `PASS_CODEC_SAVED`; 그 외 `PASS_OPTIMAL`.
  11. `_policy_low_zone` -> `QualityZone.LOW`에서 KF 초과면 `ENCODE_LOW_KF`, 아니면 `PASS_LOW`.
- **후처리 정리**: ``evaluator.py``
  - 판정이 `PASS_EXCEPTION`, `PASS_MANUAL_EXCLUDE`, `PASS_HDR`, `PASS_ALREADY_ENCODED`이면 `downscale`과 `skip_reason`을 `None`으로 지움.
  - 보존 판정은 `expected_after_mb = orig_mb, expected_delta_mb = 0.0`이고 가상 인코딩 값은 `hypothetical_after_mb/delta_mb`에 보관.
  - `downscale is not None`이면 `output_cq = baseline_cq`로 덮어쓰고(덮기 전 값은 `original_output_cq`, `original_target_optimal_kbps`에 보존해 정밀 결정 축소 비교에 사용), 표시용 `display_encode_sec`도 `downscale.encode_sec` 사용.
- **절약 선별**: ``classification_policy.py``, ``classification_policy.py``, ``config.py``
  - 총 절약량 `< min_saved_mb`(기본 `5.0 MB`) -> `PASS_LOW_SAVED`.
  - 분당 절약량 `< min_mb_per_min`(기본 `3.0 MB/분`, `<= 0`이면 비활성) -> `PASS_LOW_PER_MIN`.
  - `selection_basis == "playback"`(기본): 분모 `video.duration`, `exempt_saved_mb > 0 and saved_mb >= exempt_saved_mb`(기본 `50.0 MB`)이면 분당 선별 면제.
  - `selection_basis == "encode"`: 분모 `estimated_encode_sec`(원본 디코딩/저화질 계수 미반영 기준 시간), 대용량 예외 미적용, 시간 `<= 0`이면 선별 생략.
- **저화질 보호 프리셋 조건 및 연속 보호 품질값**: ``classification_policy.py``, ``classification_policy.py``, ``evaluator.py``, ``quality_target.py``
  - 4가지 중 하나라도 해당하면 보호 프리셋: (1) `zone == LOW`, (2) `source_weight >= 1.30 and source_ratio < 0.90`, (3) `source_weight < target_weight and target_ratio < 1.0`, (4) `source_ratio < 0.35`.
  - 출력 품질값: `protect_cq_continuous(baseline_cq, target_ratio, encode_codec)` = `min(baseline_cq + max(K_eff * log2(1 / target_ratio), 0), min(baseline_cq + 6.0, max(baseline_cq, 40.0)))`. 여기서 `target_ratio`는 인코더 크기 보정 미적용 모델 비율.
  - 참고: `evaluator.py:164`는 `protect_cq_continuous`에 `config.execution.protect_cq_delta_max` 대신 기본 상수 `PROTECT_CQ_DELTA_MAX = 6.0`을 쓰는 현행 동작임(인코딩 실행부와의 차이는 확인 사실로 기록).
- **게이트 목적 매핑**: ``smart_action.py``
  - `purpose_for_evaluation`: `keyframe_exceeded`이면 판정과 무관하게 `KEYFRAME_FIX`; 아니면 `ENCODE_OPT_KF`/`ENCODE_LOW_KF` -> `KEYFRAME_FIX`, `ENCODE_COMPAT` -> `COMPAT`, `ENCODE_MANUAL` 또는 (`manual_active_frame_applied and ENCODE_DOWNSCALE`) -> `TRANSFORM`, 그 외 `SAVING`.
- **예상 시간 및 `SummaryReport` 집계**: ``quality_metrics.py``, ``evaluator.py``, ``evaluator.py``, ``models.py``
  - 기준 시간: `duration * ((W*H*fps) / (1920*1080*30)) / max(encode_speed_factor, 0.01)`
  - 표시용 시간: 기준 시간 `* SOURCE_DECODE_COMPLEXITY`(av1 `1.15`, prores/dnxhd `1.10`, hevc_vp9/mjpeg `1.05`, 기타 `1.0`) `* (0.85 if is_low_quality_preset else 1.0)`.
  - 요약 집계: 동시 슬롯(`resolve_concurrency`) 기반 `makespan_sec`으로 `total_estimated_encode_sec` 계산(정밀 결정 대상은 `min(45.0, precise_tune_time_budget_sec)` 가산), `excluded_over_*`는 `QualityZone.OVER`의 절약/분당 미달 영상만 집계, 진행 보고는 `EVALUATION_PROGRESS_CHUNK = 250` 묶음 단위.

### 2.2 확인된 설계 근거 및 기각 대안
- **재처리 방지 3종 근거 및 직접 지정 우회**: `AGENTS.md` 5절, `direct-encoding/HISTORY.md` 결정 9/28 (`04d97ac`), `a2b7712`, `3ebc3dc` - 세대 손실 방지 위해 태그/상세/이력 중 하나라도 일치하면 보존, 사용자가 명시적으로 지정한 경우에만 재처리 허용.
- **인코딩 제외 우선순위**: `6b2f5b1`, `classification_policy.py:209-213` - 영상별 직접 지정 값은 단일 계약값이므로 `exclude` 지정 시 다른 직접 지정과 HDR/축소보다 먼저 보존.
- **HDR 보존**: `direct-encoding/PLAN.md` 2.2절/결정 27, `classification_policy.py:267` - 현재 SDR 파이프라인에서 HDR 색 정보 손실 방어.
- **적정 구간의 코덱 전환 경계 `1.25`**: `classification_policy.py:100-103`, `help_concepts_page.py:461` - 기본 가중치에서 `H.264(1.00) / HEVC(0.80) = 1.25`라 적정 H.264도 의도적으로 코덱 전환 후보에 포함하며, 부동소수점 오차 방어용 `1e-9` 허용.
- **키프레임 초과 영상의 절약 선별 면제 및 `KEYFRAME_FIX` 최우선**: `classification_policy.py:356`, `direct-encoding/HISTORY.md` 결정 10 개정(`ecc047d`) - "키프레임 1초화가 다른 무엇보다 우선" 사용자 결정.
- **연속 보호 품질값과 상한 `40.0` 및 크기 보정 미적용**: `direct-encoding/PLAN.md` 결정 4, `MEASUREMENTS.md` 12.44절 (`cf0b6c2`: 42에서 평균 VMAF 77.7/최악 59.6으로 과도), `evaluator.py:159-162` (`e2f10d9`: 크기 보정을 분모에 넣으면 모든 보호 대상이 상한에 포화).
- **디코딩 부하/저화질 프리셋 계수의 표시 전용 분리**: `evaluator.py:62` - 미실측 추정치이므로 절약 선별 기준에는 섞지 않고 표시용 예상 시간에만 반영.
- **요약 동시 실행/정밀 측정 시간 반영 및 진행 보고 묶음**: `a0dcd08`, `evaluator.py:60-61`.
- **기각/변경 이력**: 초기 누적 소형 영상 정책(`ACCUMULATE`/`IGNORE_SMALL`, `cd63187`)은 `6b09b32`에서 총 절약량 + 분당 절약 효율 선별 체계로 대체됨.

### 2.3 근거 없는 Why (`P5` 후보)
- `LEGACY_COMPAT_CODECS` 12종 목록 선정 기준 - 특히 `codec_groups.py`의 `legacy` 그룹에 있는 `mpeg4` 및 정적 `mpeg2video`가 빠지고 `vp8`이 포함된 이유.
- 절약 선별 기본값(`min_saved_mb = 5.0`, `min_mb_per_min = 3.0`, `exempt_saved_mb = 50.0`)의 선정 근거, 그리고 `selection_basis == "encode"`에서 `exempt_saved_mb` 대용량 예외를 적용하지 않는 이유.
- `should_use_low_quality_preset`의 구체 임계값(`LEGACY_BLOCK_NOISE_MIN_WEIGHT = 1.30`, `LEGACY_BLOCK_NOISE_MAX_RATIO = 0.90`, `STATIC_SCREEN_RATIO_THRESHOLD = 0.35`) 선정 근거.
- `_policy_downscale`에서 자동 축소 후보가 절약 선별에 탈락할 때 원본 해상도 기준 재판정(과화질/코덱 전환 등)으로 넘기지 않고 축소 기준 절약값으로 즉시 보존 종료하는 이유.
- `_policy_downscale`이 `_policy_legacy_compat`보다 먼저 실행되어 구형 코덱 호환 대상이면서 자동 축소 후보가 있는 영상이 `ENCODE_DOWNSCALE`(절약 선별은 면제되지만 `GatePurpose`는 `COMPAT`이 아닌 `SAVING`으로 매핑)이 되는 우선순위 의도.
- `LOW_QUALITY_PRESET_SPEED_MULTIPLIER = 0.85`와 `SOURCE_DECODE_COMPLEXITY`(`1.15`/`1.10`/`1.05`)의 구체 계수 출처.

---

## 3. 용량 추정 모델과 보정 규칙

### 3.1 현행 동작 및 코드 위치
- **스트림 분리 및 기본 식**: ``size_estimator.py``
  - `stream_mb = min(orig_mb, vid_kbps * 1000 * duration / 8 / 1048576)` (`duration <= 0`이면 `orig_mb`), `other_mb = orig_mb - stream_mb`.
  - `stream_after_mb = stream_mb * bitrate_factor * keyframe_factor * quality_factor * ten_bit_factor`
  - **비트레이트 배수(`calc_stream_bitrate_factor`)**: `E = encoder_size_factor(encoder)` (`hevc_nvenc=3.25`, `h264_nvenc=2.41`, `libx265=2.56`, `libx264=2.32`, `libsvtav1=4.305`, 미등록/None `1.0`).
    - `codec_weight_ratio > 1.0 and output_ratio < 1.0`(코덱 역전): `min(E / r_out, codec_weight_ratio * E)`
    - 그 외: `min(E, E / r_out, codec_weight_ratio * E)` (`r_out <= 0`이면 `inv_output = E`)
  - **키프레임 증가율(`calc_keyframe_increase_ratio`)**:
    - `clamped = clamp(kf if kf is not None else 5.0, 1.0, 10.0)`
    - `base_inc = increase_rate * (1 - 1 / clamped)` (기본 `increase_rate = 0.06`, `<= 0`이면 `0.0`)
    - `fps_factor = clamp((base_fps / fps)^0.5, 0.5, 1.5)` (`fps > 0 and base_fps > 0`, 아니면 `1.0`)
    - `static_factor = 0.35 / max(source_ratio, 0.15)` (`source_ratio < 0.35`, 아니면 `1.0`)
    - `keyframe_factor = 1.0 + base_inc * fps_factor * static_factor`
  - **품질값 차이 계수**: `quality_size_factor(output_delta_cq, encoder)` = `2^(-delta_cq / (K / scale))` (``quality_target.py``).
  - **10비트 출력 계수**: `ten_bit_output_size_factor_for(encoder, is_10bit, is_hdr, ten_bit_output)` - 8비트 비-HDR 원본에 `ten_bit_output=True`이고 HEVC/AV1 계열일 때만 적용(`hevc_nvenc=0.945`, `libx265=0.902`, `libsvtav1=0.953`, 기타 `1.0`, ``quality_target.py``, ``quality_target.py``).
- **상한 클램핑**: ``size_estimator.py``, ``evaluator.py``, ``downscale_resolver.py``
  - 비트레이트 상한(`max_video_kbps`): 일반 경로는 NVENC 자동 레벨 상한(`resolve_level_cap_kbps`), 축소 경로는 `min(general_maxrate_kbps, resolve_level_cap_kbps)`를 영상 스트림에 적용(증가율/품질/10비트 계수 반영 후 적용).
  - 원본 용량 상한(`cap_at_original`): `QualityZone.OVER` 및 축소 경로는 `min(after_mb, orig_mb)` 적용, 적정/저화질 원본 해상도 경로는 미적용.
  - 키프레임 초과 목표 상한: `is_keyframe_exceeded`이면 `min(encoded_after_mb, orig_mb + stream_mb * kf_inc_ratio)`로 한 번 더 캡핑.

### 3.2 확인된 설계 근거 및 기각 대안
- **비영상 스트림 분리**: `size_estimator.py:3-4` - 오디오/컨테이너는 복사되므로 영상 스트림만 조정.
- **품질값 차이 계수, 인코더 크기 보정 계수, 10비트 크기 계수, 레벨/최대 비트레이트 상한**: `direct-encoding/PLAN.md` 결정 3/6/25, `MEASUREMENTS.md` 12.35/12.38/12.39/12.40절 (`b1ad05f`, `73168d5`, `46ec229`) - `hevc_nvenc`는 `min()`과 레벨 상한이 섞인 제품 모델 기준 재탐색으로 `3.25` 확정; `av1_nvenc`는 장치 미열림으로 실측 없음(`1.0`).
- **키프레임 초과 목표 상한**: `evaluator.py:195-207`, `direct-encoding/HISTORY.md` 결정 33 - 키프레임 교정 자동 품질 조정이 목표 크기(`S_other + V_orig * (1 + r_kf)`)에 맞추므로 판정 예상도 그 목표를 넘지 않게 제한.
- **기각/보류 대안**: `E3-4a` 카드 3번(`size_estimator`의 `encoder_size_factor` 중복 곱셈 제거)은 수치가 동일하고 구조 변경 위험이 있어 보류(`video-engineering-policy/PLAN.md` 8절, `codebase-cleanup/PLAN.md` D1, `TODO.md` 2절). `keyframe_1s_increase_rate = 0.06`은 12.34/12.38절에서 2초 대 1초 실측(2.9~4.8%) 대비 약간 크나 사용자 설정 기본값이라 유지.

### 3.3 근거 없는 Why (`P5` 후보)
- `KF_CLAMP_MIN_SEC = 1.0`, `KF_CLAMP_MAX_SEC = 10.0`, `DEFAULT_UNKNOWN_KF_SEC = 5.0`의 구체 수치 근거.
- 키프레임 증가율 보정의 미실측 상수(`FPS_KF_CORRECTION_EXPONENT = 0.5`, `FPS_KF_FACTOR_MIN = 0.5`, `FPS_KF_FACTOR_MAX = 1.5`, `STATIC_SCREEN_RATIO_THRESHOLD = 0.35`, `STATIC_SCREEN_RATIO_FLOOR = 0.15`) 선정 근거(`size_estimator.py:19`에 미실측 추정치로만 기재).

---

## 4. 해상도 규격, 축소 판정 및 미세 축소 가드

### 4.1 현행 동작 및 코드 위치
- **8개 해상도 규격 및 정렬/경계**: ``resolution_tiers.py``, ``resolution_tiers.py``
  - 8규격: `360p(640x360, 900k)`, `480p(854x480, 1500k)`, `540p(960x540, 1800k)`, `720p(1280x720, 2800k)`, `900p(1600x900, 4000k)`, `1080p(1920x1080, 5400k)`, `1440p(2560x1440, 8600k)`, `2160p/4K(3840x2160, 16600k)`.
  - 방향: `width >= height`면 가로형(`long_side x short_side`), 아니면 세로형(`short_side x long_side`).
  - 출력 크기 정렬: 확대 금지(`scale <= 1`), `Fraction` 계산 후 `OUTPUT_DIM_ALIGN = 4` 배수 내림. FFmpeg 식은 `trunc(... + 0.000001) * 4`(`FFMPEG_TRUNC_EPSILON`).
  - VBV 버퍼 배수 `BUFSIZE_MULTIPLIER = 2`, 최대 비트레이트 근접 경고 기준 `MAXRATE_HEADROOM_WARN_RATIO = 1.5`(``models.py``).
- **최대 해상도 3가지 비교 기준**: ``resolution_tiers.py``, ``resolution_tiers.py``
  - `short_side`(기본): `min(w, h) > tier.short_side`이면 `scale = tier.short_side / short`.
  - `pixel_area`: `w*h > tier.short_side * tier.long_side`이면 `scale = Fraction(sqrt(cap / pixels)).limit_denominator(10_000)`.
  - `box`: `w > box_w or h > box_h`이면 16:9 박스 내접(`calc_scaled_dimensions`와 동일).
  - 정렬 내림만으로 줄어드는 원본은 상한 초과로 보지 않음.
- **비트레이트 맞춤 및 연속 배율**: ``downscale_resolver.py``, ``downscale_resolver.py``, ``resolution_tiers.py``
  - 저화질 원본(`original_ratio < low_bitrate_ratio`)에 대해 원본 규격(`find_source_tier`)보다 낮은 규격을 높은 순으로 탐색해 `r_tier >= low_bitrate_ratio`인 첫 규격(`fit_tier`) 선택(4K 초과 원본은 4K부터, 360p까지 미달이면 `None`).
  - 연속 배율: `s = (r_src / r_low)^(1 / (2 * area_scaling_exponent))`, `s < 1.0`이고 4배수 내림 후 `>= 4x4`이며 미세 축소 가드 통과 시 `fit_tier` 고정 규격 후보와 함께 후보 목록에 추가(`continuous=True`).
  - 직접 지정 `bitrate_fit`: 전역 스위치(`auto_downscale_by_bitrate`)와 무관하게 같은 후보 중 최소 화소 크기를 `DownscaleReason.MANUAL`로 반환(후보 없으면 자동 판정으로 fallback).
- **축소 후보 선택 및 겹침 우선순위**: ``downscale_resolver.py``, ``downscale_resolver.py``
  1. `manual_target`이 `keep`, `encode`, `exclude`면 `None`.
  2. `manual_target`이 규격 키면 해당 규격 `MANUAL` 단독 반환.
  3. `manual_target == "bitrate_fit"`이면 `_manual_bitrate_fit_candidate` 반환(없으면 자동 후보로 진행).
  4. 자동 후보 수집: 최대 해상도 초과(`MAX_RESOLUTION`), 화질 분석 축소 후보(`FRAME_ANALYSIS`, `auto_apply_frame_target` 켜짐 + `is_meaningful_downscale`), 비트레이트 맞춤(`BITRATE_FIT`, 고정 규격 + 연속 배율).
  5. 복수 후보 시 출력 화소 수(`w * h`) 최소 채택; 동률이면 `MAX_RESOLUTION > FRAME_ANALYSIS > BITRATE_FIT`.
- **미세 축소 가드 및 축소 후 저화질 보호 기각**: ``resolution_tiers.py``, ``resolution_tiers.py``, ``downscale_resolver.py``, ``models.py``
  - 미세 축소 가드: 출력 화소 수 `> 95%` (`MIN_DOWNSCALE_AREA_RATIO = Fraction(95, 100)`)이면 후보 폐기. 이때 `_exceeds_tier_box(vid, tier)`가 참이면 `DownscaleSkipReason.NEAR_SAME_SIZE`, 아니면 `None`.
  - 축소 후 출력 크기 기준 `resolve_quality_zone` + `should_use_low_quality_preset`가 참이면 후보 폐기하고 `DownscaleSkipReason.LOW_QUALITY_AFTER_DOWNSCALE` 반환(원본 해상도 판정으로 복귀).
  - 통과 시 축소 최대 비트레이트 `general_maxrate_kbps(corrected_target_kbps, tier.max_bitrate_kbps)`(보정 목표 x 1.5, 100k 올림과 규격 상한 중 작은 값)와 `output_delta_cq = 0.0`으로 `DownscaleEstimate` 생성.
- **보간 방식**: ``resolution_tiers.py`` - FFmpeg swscale 11종 정의, 기본 `bicubic`, 미지원 값은 `bicubic`으로 정규화.

### 4.2 확인된 설계 근거 및 기각 대안
- **규격별 최대 비트레이트 산식**: `resolution_tiers.py:51-52`, `direct-encoding/PLAN.md` 결정 6, `MEASUREMENTS.md` 12.37절 (`E1-G`) - 기본 HEVC 60fps 최적값 x 1.5를 100k 올림한 규격 상한과 일반화 식 중 작은 값 유지. 기각 대안: 규격 상한 제거(일반화 식만 쓰면 기본 설정에서 실질 제한 미작동, 용량 급증 위험 - `video-engineering-policy/PLAN.md` 2.1절 9번).
- **최대 해상도 기본 `short_side` 및 3기준 제공**: `direct-encoding/PLAN.md` 1.2절 C/결정 5 - 초광각(`2560x1080`)이 16:9 박스 기준에서 `1920x808`로 과축소되는 문제 완화.
- **연속 배율의 현행 위치(비트레이트 맞춤 후보 유지)**: `direct-encoding/PLAN.md` 결정 5, `video-engineering-policy/PLAN.md` 2.1절 10번/3.5절/6.5절 `E3-2`, `MEASUREMENTS.md` 12.37절 - 적용 표본이 2개뿐이고 1점 비교라 승격 기준(`fit_tier` 대비 BD-Rate -2% 이상)을 입증하지 못해 단독 승격 기각 및 현행 유지.
- **겹침 우선순위**: `direct-encoding/PLAN.md` 결정 5 승인 조건(직접 지정 최우선 -> 자동 후보 중 최소 화소 수 -> 동률 시 최대 해상도 > 화질 분석 > 비트레이트 맞춤).
- **기본 스케일러 `bicubic` 유지**: `direct-encoding/PLAN.md` 결정 5, `MEASUREMENTS.md` 12.25/12.37/12.41절 - 기각 대안: `spline`(`KEEP`), `lanczos`(`SPLIT`, VMAF-NEG/XPSNR 이득이나 SSIM 반대 및 단일 표본 의존), 8비트 `accurate_rnd`(효과 0).
- **4배수 내림의 박스 안 오탐 방지**: `resolution_tiers.py:241-259`, `679d8a3` - `tier_box_constrains`로 박스 안 원본이 4배수 정렬 손실만으로 축소 판정되는 것 방지.
- **`Fraction` 및 `PIXEL_AREA_SCALE_DENOMINATOR = 10_000` / `FFMPEG_TRUNC_EPSILON = 0.000001`**: `resolution_tiers.py:15-16, 148, 350` - 부동소수 오차로 4배수가 한 단계 내려가는 현상 방지 및 결정적 계산 보장.
- **`bitrate_fit` 직접 지정 및 `bitrate_fit_available` 캐싱**: `be9cb22`, `downscale_resolver.py:166-173` - GUI 메뉴 활성 판단이 임계값을 중복 계산하지 않도록 단일 함수 공유.

### 4.3 근거 없는 Why (`P5` 후보)
- **8개 규격 목록 구성 근거**(360p/480p/540p/720p/900p/1080p/1440p/4K 선택, 540p/900p 포함 기준).
- **`OUTPUT_DIM_ALIGN = 4` 근거**: 4:2:0 크로마 서브샘플링은 2의 배수로 가능하고 크롭은 2px 정렬을 쓰는데 축소 출력은 4의 배수로 고정한 이유.
- **`MIN_DOWNSCALE_AREA_RATIO = Fraction(95, 100)`(95%) 수치 근거**: `direct-encoding/PLAN.md` 결정 5에 "95% 유지, 4단계 실측 후 변경 여부 결정"만 있고 95% 자체의 선정 근거 및 실측 재검토 기록 없음.
- **`resolve_downscale`의 `NEAR_SAME_SIZE` 사유 판정에서 `_exceeds_tier_box` 사용**: `max_resolution_basis`가 `short_side`나 `pixel_area`인 경우에도 사유 표기 여부는 16:9 박스 초과(`_exceeds_tier_box`) 기준으로 판정하는데, 의도적 설계인지 `box` 시절 잔재인지 미확인.

---

## 5. 예외 규칙 문법 및 AST 화이트리스트 보안 경계

### 5.1 현행 동작 및 코드 위치
- **토큰 관리**: ``exception_rules.py`` - `;`와 `,` 구분, 공백 제거, 병합/제거 시 대소문자 무시 중복 제거.
- **토큰 유형 판별**: ``exception_rules.py``, ``exception_rules.py``
  1. `lambda ` / `lambda:` / `lambda` 시작 -> `ast.parse(..., mode="eval")`, `ast.Lambda` 단일 위치 인자(기본값, 위치/키워드 전용, `*args`, `**kwargs` 모두 금지).
  2. `_ATTR_EXPR_PATTERN` (`(?<![\w.])v(?:\.[A-Za-z_]|\`)`) 일치 -> `param_name="v"` 조건식(최상위 `ast.Lambda` 거부).
  3. 그 외 -> 대소문자 무시 파일명 부분 일치(`kw in v.filename.lower()`).
- **AST 화이트리스트 및 직접 해석기(`eval`/`compile` 미사용)**: [`exception_rules.py``, ``exception_rules.py``
  - **허용 `VideoProps` 속성(12종)**: `filename`, `width`, `height`, `rotate_type`, `fps`, `vid_kbps`, `aud_kbps`, `vid_size_MB`, `duration`, `codec`, `keyframe_interval`, `aspect_ratio`.
  - **허용 내장 함수(5종)**: `abs`, `min`, `max`, `round`, `len`.
  - **허용 문자열 메서드(9종)**: `lower`, `upper`, `strip`, `lstrip`, `rstrip`, `startswith`, `endswith`, `isdigit`, `isnumeric`.
  - **허용 AST 노드**: `Constant`(`None`/`int`/`float`/`str`/`bool`), `Name`(매개변수명 1개), `Attribute`(`_` 시작 차단; 정적 검증은 `param_name`에 12속성, 그 외에 9문자열 메서드 허용; 런타임 속성 읽기는 `VideoProps` 12속성만 허용), `Call`(키워드/전개 인자 차단; 5함수 또는 `str` 수신자의 9메서드만 허용), `Subscript`/`Slice`(런타임 `str`/`list`/`tuple`/`dict`만 허용), `BoolOp`(`and`/`or` 단락 평가), `UnaryOp`(`+`, `-`, `not`, `~`), `BinOp`(`+`, `-`, `*`, `/`, `//`, `%`, `**`), `Compare`(`==`, `!=`, `<`, `<=`, `>`, `>=`, `is`, `is not`, `in`, `not in`), `IfExp`, `Tuple`, `List`, `Set`.
  - **자원 고갈(DoS) 상한(정적 + 런타임 이중 가드)**:
    - AST 중첩 깊이: `_MAX_EXPR_AST_DEPTH = 32`
    - 거듭제곱: `abs(base) <= 10_000_000`, `abs(exp) <= 20`, 숫자 피연산자만 허용
    - 시퀀스 반복(`*`): 반복 횟수 `<= 1_000` 및 런타임 결과 길이 `len(seq) * max(repeat, 0) <= 1_000`
  - **런타임 오류 격리**: 평가 중 `TypeError`, `ValueError`, `ZeroDivisionError`, `KeyError`, `IndexError`, `AttributeError` 발생 시 예외를 삼키고 `False` 반환.

### 5.2 확인된 설계 근거 및 기각 대안
- **`eval`/`compile` 배제 및 AST 화이트리스트 직접 해석**: `a09a98e`, `exception_rules.py:1, 349` - 사용자 입력 조건식의 임의 코드 실행 차단.
- **`_ATTR_EXPR_PATTERN` 단어 경계 매칭**: `exception_rules.py:19-20` - `dev.mp4`, `final_v.2` 같은 파일명 키워드가 `v.*` 조건식으로 오인되는 문제 방지.
- **향후 확장 방향(참고, 미구현)**: `TODO.md` 1.2절 - AST 보안 경계를 유지한 채 `is_hdr`/`is_10bit`/`has_encode_tag`/`encode_keywords`, `any`/`all`/컴프리헨션/안전 정규식 확장 예정.

### 5.3 근거 없는 Why (`P5` 후보)
- DoS 방지 상한 수치(`_MAX_EXPR_AST_DEPTH = 32`, `_MAX_POW_BASE = 10_000_000`, `_MAX_POW_EXPONENT = 20`, `_MAX_SEQ_REPEAT = 1_000`)의 선정 근거.
- 허용 연산자/타입의 세부 경계: 단항 `ast.Invert`(`~`)는 허용하면서 비트 이항 연산자(`&`, `|`, `^`, `<<`, `>>`)는 차단한 이유, `ast.Dict` 리터럴은 차단하면서 런타임 `Subscript` 허용 타입에 `dict`가 들어 있는 이유.
- 런타임 평가 오류(`_SAFE_PREDICATE_ERRORS`)를 경고 없이 `False`로 처리하는 정책의 의도(예: `keyframe_interval is None` 비교 실패를 안전하게 미일치로 처리하려는 의도인지 확인 필요).

---

## 6. 품질값 정밀 결정 이진 탐색 및 축소 비교 순수 규칙 (`sample_tuner.py`)

> `src/core/evaluation/sample_tuner.py`가 지정 소유 패키지 안에 있어 전수 조사에 포함했습니다. `1-2` 작성 시 `docs/policy/encoding.md`와의 중복 배치를 조정해야 합니다.

### 6.1 현행 동작 및 코드 위치
- **버전 및 탐색 상한**: ``sample_tuner.py``
  - `SAMPLE_TUNER_VERSION = 7`, `TUNE_MAX_PROBES = 4`, `TUNE_PROGRESS_TOTAL = 5`(게이트 1회 + 이진 탐색 최대 4회).
  - 눈금 간격(`quality_granularity`): 소수 척도 `0.1`, 정수 척도 `1.0 / encoder_quality_scale(encoder)`.
  - 탐색 구간(`tune_bounds`): `[baseline_quality, protect_cq_upper_bound(baseline_quality, delta_max=6.0)]`(절대 상한 `40.0`).
- **목표 판정 및 이진 탐색**: ``sample_tuner.py``
  - `probe_passes`: `measurable`(VMAF 또는 SSIM 중 1개 이상 존재) 필수, SSIM 있으면 `>= 0.996` 필수, VMAF 있으면 `>= 98.0` 필수(VMAF 없으면 SSIM만으로 판정).
  - 선행 게이트 프로브: 모든 프로브가 실패할 때 이진 탐색이 도달하는 최저 후보(`gate_quality`)를 먼저 1회 측정. 미통과 시 추가 탐색 없이 `low_bound`로 복귀(`fallback_baseline` 또는 `unmeasurable`).
  - 게이트 통과 후 중간점부터 이진 탐색(이미 잰 게이트 값은 재측정 생략). 상한이 미시험 상태에서 첫 통과 직후 상한으로 점프(`jump_to_ceiling`)해 구간 전체 통과 시 조기 수렴.
  - 시간 예산(`max_elapsed_sec`, 기본 `120.0`초): 경과 시간 초과 또는 남은 시간 `< 직전 프로브 소요 시간`이면 새 프로브를 시작하지 않고 기존 통과 최고값(`best_pass`) 유지.
- **원본 대 축소 비교(`compare_downscale`)**: ``sample_tuner.py``
  - 둘 중 하나라도 측정 불가면 원본 유지(`unmeasurable`), 후보 미통과면 원본 유지(`candidate_failed`), 후보만 통과면 축소(`candidate_only_pass`), 둘 다 통과면 `candidate_kbps < original_kbps`일 때만 축소(`candidate_smaller`, 같거나 크면 `original_not_larger`로 원본 유지).

### 6.2 확인된 설계 근거 및 기각 대안
- **이진 탐색 상한 3~4회, VMAF 우선/SSIM 대체, 원본 vs 축소 비교**: `direct-encoding/HISTORY.md` 결정 18, `direct-encoding/PLAN.md` 5.6절, `7248e2d`, `86930bf`, `9d87a60`.
- **게이트 프로브 선행 및 직전 프로브 시간 기반 중단**: `653a917`, `sample_tuner.py:192-196, 256-261` - 모든 값이 실패하는 영상에서 4회를 낭비하지 않고 1회로 종결, 끝내지 못할 프로브 시작 방지. 기각 대안: 구간 지표 동시 실행(3영상 동시 조건 실측 8.8% 단축으로 복잡도 대비 이득 작아 미채택).
- **절대 상한 `40.0` 연동**: `cf0b6c2`, `MEASUREMENTS.md` 12.44절.

### 6.3 근거 없는 Why (`P5` 후보)
- `TUNE_MAX_PROBES = 4`의 구체 횟수(3~4회) 외 별도 누락 근거 없음(대부분 결정 18과 `653a917`/`86930bf`에 근거 기록됨).

---

## 7. 완료 계획(`docs/plans/done/`) 졸업 분류 요약 (`evaluation` 축)

| 완료 계획 | `evaluation.md` 이관 대상 | 타 문서/삭제 대상 |
|---|---|---|
| `direct-encoding/PLAN.md` 및 `HISTORY.md` | 결정 2(기준 품질과 원본/목표 분리), 결정 3(품질/크기/10비트/레벨 상한 반영 용량 추정), 결정 4(연속 저화질 보호와 상한 40, 소수 적용), 결정 5(8규격/최대 해상도 3기준/연속 배율 유지/겹침 우선순위/미세 축소 가드/기본 `bicubic`), 결정 6(축소 `maxrate` 일반화 식과 규격 상한), 결정 10 개정(`GatePurpose` 키프레임 우선), 결정 18(정밀 결정 이진 탐색/축소 비교, `encoding.md`와 경계 조정), 결정 19/20(활성 화면/축소 후보 판정 반영), 결정 25(NVENC 레벨 상한 용량 반영), 결정 27(HDR 보존), 결정 28(재처리 방지 3종 근거 판정), 결정 30(`LEGACY_FORMAT` 선행 정책), 결정 33(키프레임 목표 용량 상한) | `MEASUREMENTS.md` 12.15~12.44 실측 수치 -> `calibration.md`; 결정 1/7~17/22~24/29/31~32/34 -> 타 도메인; 단계표/완료 커밋/샤나 레퍼런스 -> 삭제 |
| `video-engineering-policy/PLAN.md` | 3.1/3.5/3.8절 및 8절 결과(`E0-B` 호환성 기준 제거 후 `-level:v auto` 고정, `E3-1`~`E3-3` 최대 비트레이트/연속 배율/스케일러 현행 유지, `E3-4a` 원본 기준 분리, `E2-3` 10비트 예상 용량 반영) | 4절 표본/BD-Rate 판정 규칙 및 `E1` 실측 표 -> `calibration.md`; 5~7절 실행 카드 -> 삭제 |
| `codebase-cleanup/PLAN.md` 및 `EVAL_DEPENDENCIES.md` (`P8`) | `evaluation` 동작 불변 확인(정책 변경 없음). `D1`의 `size_estimator` 중복 곱셈 정리 제외 결정은 현행 구조 보류 배경으로 `TODO.md`에 이미 존재. `reanalysis_display.py` 흡수로 `src/core/evaluation/` 모듈 목록 최신화 | `EVAL_DEPENDENCIES.md`의 표 계층 평가 행 의존성 경계 -> `encode-history` 후속 참고(정책 문서 입주 대상 아님); 0~4단계 리팩터링 기록 -> 삭제 |

---

## 8. 근거 없는 Why (`P5` 확인 목록) 종합

코드 주석, 기존 문서, 완료 계획, Git 커밋 이력 어디에서도 설계 의도/선정 근거가 확인되지 않아 `P5` 사용자 확인이 필요한 항목입니다.

| 번호 | 항목 | 코드 위치 | 확인 필요한 질문 (Why) |
|---|---|---|---|
| **E-P5-1** | `B_opt` 초기 기본 상수 (`1500 kbps`, `0.82`, `0.60`, 하한 `100 kbps`) | ``config.py:324-347``, ``quality_metrics.py:18`` | 720p 30fps H.264 `1500 kbps`, 면적 지수 `0.82`, FPS 지수 `0.60`, 하한 `100 kbps`를 채택한 경험적/이론적 배경 |
| **E-P5-2** | FPS 불감대 `+2.0` 및 저FPS 비감소 | ``quality_metrics.py:20, 50-55`` | 왜 불감대 폭이 `2.0 fps`이고, 24fps 등 기준 미만 FPS에서 `K_fps`를 1.0 미만으로 낮추지 않는지 |
| **E-P5-3** | 화질 등급 및 키프레임 기본 경계 (`0.8`, `1.2`, `2.2초`) | ``config.py:112-123`` | 저화질 `0.8`, 과화질 `1.2`, 허용 키프레임 상한 `2.2초`(2.0초가 아닌 이유)의 선정 근거 |
| **E-P5-4** | 10비트 SDR 과화질 여유 `+0.10`의 현행 유지 의도 | ``quality_target.py:30-31``, ``quality_metrics.py:140-141`` | HEVC/AV1 10비트 SDR 유지 도입 이후에도 H.264 강등 대비 또는 보수적 보호 의도로 `+0.10`을 유지하는 것인지 |
| **E-P5-5** | 코덱 가중치 기본 수치와 인트라 경계(`2.0`) | ``config.py:279-294``, ``codec_groups.py:32-40``, ``classification_policy.py:99`` | `0.65`/`0.80`/`1.30`/`1.60`/`2.50` 수치 및 인트라 전용 경계 `2.0`의 선정 배경 |
| **E-P5-6** | `LEGACY_COMPAT_CODECS` 12종 구성 | ``classification_policy.py:17-30`` | `mpeg4`, `mpeg2video` 제외 및 `vp8` 포함 기준(특정 하드웨어 디코더 기준인지) |
| **E-P5-7** | 절약 선별 기본값과 `encode` 기준 대용량 예외 미적용 | ``config.py:177-192``, ``classification_policy.py:113-132`` | `5.0 MB` / `3.0 MB/분` / `50.0 MB` 근거와 `encode` 기준에서 대용량 예외를 적용하지 않는 이유 |
| **E-P5-8** | 저화질 보호 프리셋 세부 임계값 (`1.30`, `0.90`, `0.35`) | ``classification_policy.py:97-98, 135-152`` | 구형 블록 노이즈(`>= 1.30`, `< 0.90`)와 정적 화면(`< 0.35`) 임계값 선정 근거 |
| **E-P5-9** | 자동 축소 절약 미달 시 비폴백 및 구형 코덱 호환 우선순위 | ``classification_policy.py:314-331, 396-397`` | (1) 자동 축소가 절약 미달일 때 원본 해상도 재판정으로 넘기지 않는 의도, (2) `_policy_downscale`이 `_policy_legacy_compat` 앞이라 구형 코덱 축소 영상이 `ENCODE_DOWNSCALE`(`GatePurpose.SAVING`)이 되는 의도 |
| **E-P5-10** | 표시용 예상 시간 미실측 계수 (`0.85`, `1.15`/`1.10`/`1.05`) | ``evaluator.py:59-69`` | 저화질 프리셋 배수 `0.85`와 코덱별 디코딩 부하 계수(`1.15`/`1.10`/`1.05`)의 추정 기준 |
| **E-P5-11** | 키프레임 증가율 클램핑 및 미실측 보정 상수 | ``size_estimator.py:15-24`` | 간격 `1~10초`, 미측정 `5초`, FPS 지수 `0.5`(범위 `0.5~1.5`), 정적 임계/하한 `0.35`/`0.15`의 선정 근거 |
| **E-P5-12** | 해상도 8규격, 4px 정렬, 미세 축소 가드 `95%`, `NEAR_SAME_SIZE` 박스 기준 | ``resolution_tiers.py:9-10, 53-62``, ``downscale_resolver.py:259-264`` | 8규격 구성, 크롭(2px)과 다른 축소 `4px` 정렬 이유, `95%` 가드 수치 근거, `short_side`/`pixel_area` 기준에서도 `NEAR_SAME_SIZE` 사유에 `_exceeds_tier_box`를 쓰는 의도 |
| **E-P5-13** | 예외 규칙 AST DoS 상한 및 연산자/오류 처리 세부 경계 | ``exception_rules.py:21-24, 59-72, 376, 426-443`` | 상한(`깊이 32`, `밑 1e7`, `지수 20`, `반복 1000`) 선정 기준, `~` 허용 대비 비트 이항 연산자 차단, `dict` 런타임 인덱싱 허용, 평가 예외 시 조용한 `False` 반환 의도 |
