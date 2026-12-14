---

`survey-*.md` 7개와 `review-*.md` 2개를 직접 대조했습니다. **P5에서 사용자에게 물을 것은 답에 따라 영구 정책이 달라지는 항목입니다.** 수치의 유래를 찾지 못한 경우에는 현행 값과 확인 한계를 기록할 수 있습니다. 근거 없이 “실측값”, “경험값”, “초기값”으로 분류할 필요는 없습니다.

### 1. 이미 근거가 있는 항목

| 항목 | 기록할 수 있는 근거와 한계 |
|---|---|
| 화질 기준값과 인코더 보정 | 기본 품질값 22, 설정 상한 36, 보호 상한 40, 측정한 인코더별 품질/용량 보정에는 표본과 결과가 있습니다. 36은 인접 값 측정으로 정한 상한이며, 36 자체와 하한 16의 직접 실측까지 입증되지는 않습니다. `docs/plans/policy-and-lifecycle/refs/survey-initial.md` |
| 판정과 탐색의 원리 | 픽셀 수에 단순 비례하지 않는 이유, FPS 미세 오차를 흡수하는 이유, 정밀 결정에서 이진 탐색과 축소 비교를 쓰는 이유는 기록돼 있습니다. 이 근거가 면적 지수 `0.82`, 불감대 `2fps`, 최대 시험 `4회`까지 설명하지는 않습니다. `docs/plans/policy-and-lifecycle/refs/survey-evaluation.md` |
| 복원/재점검/보존 | 분석하지 않은 하위 폴더의 자동 분석 방지, 인코딩 종료 뒤 한 차례 재점검, 최근 배치만 이어 하기, 다른 프로그램도 쓰는 `.part`의 자동 삭제 방지에는 명시적 근거가 있습니다. 배치 실패 시 원본과 결과를 보존하고 같은 DB의 사용자 기록을 보호하는 원칙도 이미 있습니다. 복구를 어느 연결이 맡을지는 후속 구현 사항입니다. `docs/plans/policy-and-lifecycle/refs/survey-followup.md`, `docs/plans/policy-and-lifecycle/refs/review-data-preservation.md` |

### 2. 현행 값/동작만 기록할 수 있는 항목

| 묶음 | 중복을 합친 미확인 범위 |
|---|---|
| 판정/용량/축소 | 기준 비트레이트와 면적/FPS 지수, 화질/키프레임/절약 경계, 코덱 가중치와 호환 목록, 저화질 보호, 시간/크기 보정, 해상도 규격별 상한, 4px 정렬과 95% 가드, 예외식의 연산/자원 상한입니다. 예를 들어 95% 가드의 실측 차단 0건은 관찰 결과이며 95%를 선택한 이유는 아닙니다. `docs/plans/policy-and-lifecycle/refs/survey-evaluation.md`, `docs/plans/policy-and-lifecycle/refs/survey-initial.md` |
| 분석/비교 | 탐색 확장자, 분석 지문 구간, 장치별 병렬도, 프로브 구간/시간 제한, 캐시/이력 한도, 장치 배속 계수, 여백/화질/HDR 임계값, 비교 버퍼/동기화/크롭 편집 수치, 미리 보기 최종 대체값 30fps입니다. 수동 지정 영상에 자동 여백 감지를 적용하는 이유도 미확인입니다. `docs/plans/policy-and-lifecycle/refs/survey-initial.md`, `docs/plans/policy-and-lifecycle/refs/survey-unread.md` |
| 인코딩/진행 표시 | FFmpeg 버전/시간 제한, 스트림 허용 목록/디코딩 인자, 길이/용량 게이트, 동시 작업/디스크 여유/임시 파일 시간 기준, 샘플/조기 중단/정밀 결정/ETA 계수, 결과 지문 구간 1MiB와 64자 기준, 카운트다운 30초입니다. 분석용 지문과 결과 이력용 지문은 용도가 달라 수치를 합치지 않았습니다. `docs/plans/policy-and-lifecycle/refs/survey-initial.md`, `docs/plans/policy-and-lifecycle/refs/survey-remaining.md` |
| 저장/진단/UX | SQLite 대기/재시도/재구축 여유, 최근 폴더/로그/보고서/명령 기록의 보존 한도, 멈춤 감시/종료 대기, 되돌리기 50단계/병합 800ms, 외부 변경 점검 간격, 탐색기 창 5개 등입니다. 외부 변경 점검 2초는 기록상 **초기값**, 탐색기 창 5개는 **추천값**까지 확인됩니다. 둘 다 최적값이라는 근거는 없습니다. `docs/plans/policy-and-lifecycle/refs/survey-app-data.md`, `docs/plans/policy-and-lifecycle/refs/survey-followup.md` |

### 3. 영구 정책으로 확정하려면 사용자 결정이 필요한 항목

1. **설정 호환과 손상 보존 범위.** 남은 구 설정 키를 언제까지 승계할지, `config.json`과 분석 폴더 기록을 각각 보존 대상으로 삼을지 정해야 합니다. 파싱 실패와 일시적 읽기 실패도 구분해야 합니다. 설정은 읽기 실패 순간에는 남지만 이후 정상 저장 때 교체될 수 있습니다. `docs/plans/policy-and-lifecycle/refs/survey-app-data.md`, `docs/plans/policy-and-lifecycle/refs/review-data-preservation.md`
2. **명시적 정리의 범위와 확인 수준.** 사용자가 정리를 눌렀을 때 출처 불명 `.part`까지 후보로 삼을지, 보호 기록이 사라진 경우 어떤 증거로 정리를 허용할지 정해야 합니다. 여백 제외/사용자 지정 활성 화면/수동 VR 보호 지정 삭제에 필요한 확인 수준과 전체 초기화에 포함할 영상별 지정 범위도 사용자 선택입니다. 과거의 `.part` 결정은 자동 삭제에 한정됩니다. `docs/plans/policy-and-lifecycle/refs/review-data-preservation.md`, `docs/plans/policy-and-lifecycle/refs/review-reset-and-persistence.md`
3. **재인코딩 이력의 예외.** 지문 없는 완료를 허용하려면 “이력에 항상 기록” 원칙의 예외 승인이 필요합니다. 완료 이력 비우기를 막았던 과거 결정과 현재 통합 정리 기능 중 어느 쪽을 영구 방침으로 삼을지도 남습니다. 현재는 이력을 지워도 파일의 유효한 표식이 계속 재처리를 막을 수 있습니다. `docs/plans/policy-and-lifecycle/refs/survey-app-data.md`, `docs/plans/policy-and-lifecycle/refs/review-data-preservation.md`
4. **판정이 갈리는 경계.** 10비트 SDR 유지 도입 후에도 과화질 여유 `+0.10`을 유지할지, 자동 축소가 절약 기준에 미달하면 원본 해상도로 다시 판정할지, 구형 코덱에서 축소와 호환 중 어느 목적을 우선할지가 핵심입니다. 대용량 예외의 적용 범위, 축소 기준별 `NEAR_SAME_SIZE` 사유, 예외식 평가 오류를 조용히 `False`로 처리하는 동작도 현행 분기를 영구 보장하려는 경우에만 확인하면 됩니다. `docs/plans/policy-and-lifecycle/refs/survey-evaluation.md`
5. **완료 후 전원 동작의 성공 조건.** 개별 항목이 모두 실패해도 배치 자체가 오류/중지 없이 끝나면 완료 후 동작을 실행할 수 있습니다. 이를 허용할지는 사용자 정책입니다. 카운트다운을 **왜 30초로 정했는지**와는 별개입니다. `docs/plans/policy-and-lifecycle/refs/survey-remaining.md`

**후속 결함으로 분리한 사항**은 분석 중 초기화의 파일/세션 불일치, 지정 DB 저장 실패를 성공처럼 기억하는 경로, 정리 미리보기 실패의 0건 표시, 결과 배치 뒤 이력 쓰기 실패, 새 배치와 기존 카운트다운의 충돌 가능성, 부정확한 안내 문구입니다. 특히 일반적인 지정 DB 오류에서는 같은 값의 다음 저장이 생략되며, 카운트다운 뒤에서 새 배치를 실제로 시작할 수 있는지는 미확인입니다. 이번 작업은 문서 열람만 수행했고 파일 수정/실행/위임은 없었습니다. `docs/plans/policy-and-lifecycle/refs/review-reset-and-persistence.md`, `docs/plans/policy-and-lifecycle/refs/review-data-preservation.md`
