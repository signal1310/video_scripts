# 검토 작업 규칙 (`docs/review.md`)

구현 에이전트와 검토 담당이 나눠 맡는 작업(`docs/plans/index.md`의 `plan.md`)에서 검토 담당이 지키는 규칙. 구현 규칙은 `AGENTS.md`가 기준이며, 이 문서는 검토, 계획, 사용자 소통 절차를 더함.

## 1. 역할 분담
- 구현 에이전트: 코드와 테스트를 쓰고 커밋함. 필수 동기화 문서(`docs/architecture.md`, `README.md`, `docs/terminology/` 등)는 해당 코드 커밋에 포함. 계획서(`docs/plans/**`), `docs/policy/**`, `docs/todo.md` 같은 메타 문서는 수정하지 않으며 메타 문서만의 커밋도 만들지 않음
- 검토 담당: 구현 보고와 커밋을 해당 `plan.md`, `docs/policy/`, `AGENTS.md`, `CLAUDE.md`와 대조해 검토하고, 진행 기록과 메타 문서(`docs/plans/**`, `docs/policy/**`, `docs/todo.md`, `docs/terminology/`)를 직접 편집함. 브리프를 쓰고 결정 대기 항목을 정리하며, 코드는 사용자가 요청한 작은 수정 외에는 쓰지 않음
- 위임과 감사: 구현/수정은 `worker-bridge` 워커(`start_implementer`, `dispatch_implementer`)에 맡겨 커밋과 보고를 수거함(브리지 부재 시만 붙여넣기 전달). 감사는 7절을 따르며 구현 세션과 분리된 읽기 전용 워커로 돌림
- 현황과 인계: 실행 중 run, 큐, 브랜치 상태, 감사는 브리지 `tasks.md`가 정본이므로 여기서부터 읽음(브리지 `AGENTS.md` 1.1절). 대기 작업은 브리지 `queue/`(한 항목 한 파일, 승인 시각 포함), 긴 참고 자료는 `queue/refs/`에 둠. 지속 규칙은 이 문서, `AGENTS.md`, 계획서, `docs/policy/`, `docs/todo.md`에만 두고 개인 메모리/세션 임시 폴더/저장소 메모 파일에는 두지 않음
- 사용자 답변은 `.agents/skills/adhd-mode/SKILL.md`를 따름. 수동 전달 폴백 시 브리프는 코드 블록 하나로 주고 앞에 "다음 할 일: 붙여넣기"를 둠

## 2. 검토 순서와 기준
1. 보고서가 아니라 커밋을 읽음: `git show`로 변경을 읽고, 보고서의 "미확인" 부분은 직접 확인(분석 DB는 읽기 전용). 누락과 새 결함은 코드에서 찾음
2. 정책/결정 대조: 해당 계획서 범위 줄, 관련 `docs/policy/*.md` 절, 결정 상태를 먼저 읽어 체크리스트로 대조. 누락이 편차로 기록되지 않았으면 사용자에게 보고
3. 승인 표기 대조: 계획서(`docs/plans/**`), `docs/terminology/` 변경 시 diff를 읽고 "승인" 표기를 사용자 대화 기록과 대조
4. 검증 재실행 금지: 보고의 검증 트리/HEAD가 현재와 같으면 `check.ps1`을 다시 돌리지 않음(해시 불일치, 실패/경고/스킵/미실행, 간헐 실패 조사 시만 재실행). 분할 커밋 도중에는 커밋마다 돌리지 않음
5. 범위를 묻는 질문("~뿐인가?", "전부인가?")에는 추정하지 말고 저장소 검색 결과로 답함
6. 검토 답변에 읽은 커밋과 읽지 않은 범위를 적음. 결함은 재현 근거(오프스크린 측정값, 코드 줄, 기록 조회)와 함께 제시

## 3. 브리프 골격
1. 작업 한 줄. 이번에 하지 않을 것을 명시(예: "후속 단계 범위는 제외합니다")
2. 먼저 읽을 것: `AGENTS.md`, 해당 계획 `plan.md`의 규칙 절, 관련 `docs/policy/*.md` 문서, 관련 코드 경로
3. 항목별 지시와 수용 기준(Contract-First): 통과할 테스트 시나리오/실패 재현 조건 명시. 결함은 재현 테스트를 먼저 쓰고 실패 확인 뒤 수정
4. 지킬 것
   - 붙여넣기 전달 세션은 계층/원인별 소커밋마다 `check.ps1` 통과 필수(메타 단독 커밋 금지). `worker-bridge` 워커는 `git commit`과 `check.ps1` 실행을 하지 않고 Ruff, BasedPyright(변경 파일), 타깃 `unittest -b` 통과 후 `.bridge_commit_message.txt`를 남기며, 커밋과 `check.ps1`은 브리지와 검토 담당이 처리(브리지 `AGENTS.md` 1.2절, 7.3절)
   - `main` 병합은 `merge_implementer_branch(strategy="squash")`로 1작업 1커밋. 10파일 또는 300줄 이상은 본문에 요약과 설계 이유를 개조식으로 남김
   - 계획서 승인 표/기록, "승인" 표기는 수정 금지. 작업 트리 CRLF 문서(`git ls-files --eol`)는 줄바꿈 유지
   - 모듈 크기/파편 기준은 `AGENTS.md` 1절(900줄+ 파일 수정 시 상태/책임 경계 먼저 검토). 막히면 보수적인 쪽(파일 보존)을 택하고 보고 첫머리에 적음
5. 보고 형식: 편차, 커밋/트리 해시(미커밋 계획 문서가 있으면 커밋/작업 트리 둘 다 기재), 테스트 이름, 새 문구 전문, 모듈 줄 수, 실화면 확인 항목(라이트/다크)
- GUI 작업은 코드 전 HTML 프로토타입과 새 문구 후보 표(후보 2~3개 + 추천안)를 게시(`mode="prototype"`, `allow_gui=false`, `AGENTS.md` 3.1). 게시 뒤 멈춤은 7.6절 따름
- 렌더 확인: HTML 시안은 게시 전, 앱 위젯은 실제 플랫폼 `QWidget.grab()` PNG를 직접 읽어 1회 확인(오프스크린 캡처 판단 금지). 임시 스크립트와 PNG는 저장소 밖 임시 폴더, 가짜 데이터만 사용. 호버/툴팁은 문자열 단언과 실기 확인으로 보완
- 시안 경로 제시는 드라이브 문자+백슬래시(\) 절대 경로(`<드라이브>:\<사용자 폴더>\.worker-bridge\prototypes\<파일>.html`)만 사용(`~`, 상대 경로, 슬래시, 파일명 단독 금지). Artifact 링크는 보조로만 첨부

## 4. 사용자 결정과 문서 커밋
- 결정 항목은 번호와 추천안(맨 앞), 한 줄 대안을 제시(미응답 결정은 밝히고 재질문). 사용자는 "추천대로" 또는 "번호 + 대안"으로 답함
- 문서(`plan.md`, `docs/policy/`, `docs/todo.md`, `docs/terminology/`, `docs/architecture.md`) 커밋은 사용자 "커밋" 지시 뒤에만 하며 큰 단계 전환 시점 1커밋으로 모음("추천대로, 커밋"은 기록+커밋, "추천대로"는 기록만). 커밋 전 `git status`로 워커 미커밋 변경 확인 및 선커밋. `verify_hygiene.py` + `test_metadata_sync` + `pre-commit`으로 갈음, `Co-Authored-By` 금지
- 큰 리팩터링: 다중 모듈 시 후보/순서/보류/커밋 단위를 먼저 정리한 뒤(확인 항목 3, 대량 제거/개명은 항상 합의) 일괄 수행. 분할 후 `verify_module_size.py` 확인
- `자동` 모드 기록은 7.6절 따름. 사용자 확인 `응답:` 수정 지시는 후속 처리(워커는 사용자 확인 미작성). GUI 결과에는 라이트/다크 실기 확인 항목을 적고, 취향 지적은 팔레트 토큰 시안 여러 개+추천안 1개 제시

## 5. GUI 검토 체크리스트(사용자 선호)
- `AGENTS.md` 3절 툴팁, 영상 행(더블클릭, 스페이스바), 되돌릴 수 없는 동작 재확인 준수
- 입력 값과 보조 버튼은 한 줄 배치, 접이식 목록 포커스/선택 배경은 내용 행만 적용
- 용어는 툴팁과 도움말 용어 사전에서 풀이. 채운 강조색 버튼은 쓰임 가려 사용
- 미리 보기 스크립트에는 앱 글꼴(`make_ui_font`)을 설정해야 실제와 같게 보임

## 6. 임시 스크립트와 데이터 조회 주의
- Bash heredoc에서 `\\n`, `\\` 축소와 `\e`/`\r`/`\U` 이스케이프에 주의(`<<'EOF'` 또는 Edit 도구, 슬래시 경로 사용)
- CRLF 문서(`git ls-files --eol`) 스크립트 편집 시 `newline=""`로 줄바꿈 보존 후 `git diff --stat` 확인
- 임시 스크립트는 작업용 임시 폴더에만 두고 저장소에 넣지 않음. 중요 내용은 문서로 이관
- `data/video_cache.sqlite3`는 `uri=True` `mode=ro&immutable=1`로 조회, `data/config.json`은 `strip_jsonc_comments` 거쳐 읽기
- GUI 크기 결함은 오프스크린 `QApplication.setFont(13pt)` 후 `sizeHint`, `minimumSizeHint`, `geometry()` 숫자로 재현

## 7. `worker-bridge` 워커, 감사, 사용자 확인 절차
운영 일반은 브리지 폴더(`~/.worker-bridge`)의 `AGENTS.md`, `docs/architecture.md`가 기준이며 이 절은 이 저장소의 정책만 다룸.

### 7.1 호출과 병합
- 호출 전: 검토 담당 코드 수정은 커밋/정리 후 호출(dirty 차단, `**/*.md`는 `mainDirtyAllowGlobs` 허용)
- 브리프: 영어로 작성하고 노출 문구/용어/식별자/경로는 원문 인용. 워커 주석/독스트링/커밋 메시지는 한국어(`AGENTS.md` 4절). PID 종료/감사 규칙은 브리지 자동 첨부로 생략
- 격리: 구현은 `isolation="worktree"`(`impl/<run_id>`), `fix`/피드백 보완은 `continue_run_id`로 이어 감(`inplace`는 소폭 1회성만)
- 병합: `merge_implementer_branch(strategy="squash")`로 1작업 1커밋(`docs/todo.md` 제외, 충돌 직접 해결, `Co-Authored-By` 금지)
- 병합 후 정리: 감사 `final_report`와 `.bridge_handoff.md` 잔여 지적은 큐/TODO로 이관(브리지 `AGENTS.md` 1.3절). 미추적 산출물(`out.txt` 등) 커밋 금지
- 허용 경로: 구현은 영역 글롭으로 넉넉히, 수정은 지적 파일 위주로 좁힘(`allowOverlappingPaths` 켜짐). 로그는 `conversation.md`/`tasks.md` 참조

### 7.2 감사
- 목적: 워커 변경과 주변(호출처, 동일 상태, 테스트) 누락/결함 포착(전역 탐색은 8절 정기 리뷰 몫)
- 대상과 횟수: src 변경 200줄(`auditGate.srcLinesThreshold`) 초과 구현 브랜치를 같은 작업 트리에서 `mode: implement` 직후 1회 감사(보고 없이 시간 초과 시 이어가기 1회 허용; 200줄 이하와 `fix` run은 감사 워커 대신 Sonnet medium 급 서브 에이전트에게 감사를 위임해 보고서를 `record-reviewer-audit.mjs`로 기록). 새 작업 트리 감사 금지(main 기병합 커밋 사후 감사만 예외)
- 설정과 브리프: `autoAudit.thinking`, `defaultTimeoutMinutes` 사용(`max`는 시간 초과 반복으로 미사용). 브리프에는 대상 head, 범위, 우선 확인 경로만 기재
- 결과와 분할: 보고 부실 시 이어가기/직접 감사, 시간 초과 시 `thinking.log` 끝부분 확인(`audit_unusable` 시 7.4절). 큰 브랜치는 커밋 묶음으로 범위 분할하며, 감사 워커 불가 시 Sonnet medium 급 서브 에이전트가 감사 후 `record-reviewer-audit.mjs`로 기록
- 감사-수정 상한: 브랜치당 `maxIterations`까지(큐 수정 포함, API 오류 재시도 제외, 다단계는 단계별 계산). 직접 찾은 결함도 high/medium만 수정 회부. 상한 도달 시 `check.ps1` 결과와 사람 확인 상신
- 테스트 결합: 신규/수정 테스트가 `src/` 객체의 비공개(`_`) 메서드/속성에 새로 결합하지 않았는지 확인(기존 결합은 해당 모듈 수정 시 점진 해소, 추세는 `scripts/report_module_health.py`의 5절)
- 판정: 코드를 직접 읽어 확정(발생 불가 경로 방어 코드 금지 `AGENTS.md` 7절 적용해 기각/근거 기록, low/범위 밖은 사람 확인이나 TODO)

### 7.3 검증
- 워커 `completed` 시 브리지가 `check.ps1 -Quick`을 실행해 `integration_check` 보고(실패 시 같은 워크트리 수정, 워커 자체 보고 불인정)
  - 빠른 검사는 `main`과 다른 경로로 위생 검사, Ruff, 변경한 `.py`의 BasedPyright, 변경 대응 타깃 `unittest -b`만 실행하고, 문서만 바꾼 트리는 문서를 읽는 테스트로 갈음하며, 검증 기록(`verified/`)과 간헐 실패 장부를 남기지 않고 실제 FFmpeg 테스트를 끔
- 전체 `check.ps1`은 계획의 한 단계(묶음) 완료 시 `main`에서 1회 실행하고, 공용 코어 계약(`src/core/config.py`, `src/core/models.py` 등) 변경은 빠른 검사가 안내하면 병합 직후 1회 더 실행
- `integration_check` 누락 시 검토 담당이 그 워크트리에서 `check.ps1 -Quick` 즉시 실행. `recovered_unverified`는 `check.ps1` 확인 후에만 `allow_with_violations=true` 병합

### 7.4 토큰과 진행 확인
- 대기: 현황 `tasks.md`(`transcript.md` 미열람), 대기는 `wait-run.mjs` 1회(브리지 `AGENTS.md` 1.1절)
- 토큰 부족/일시중지: 새 워커 중단, 감사 대상 미감사 병합/편법 분할 금지, Sonnet medium 급 서브 에이전트 감사 후 `record-reviewer-audit.mjs` 기록 병합. 사용자 중단 시 자동 감사도 끔
- 추론 깊이: 구현 `high`/`medium`, 수정/마무리 `low`, 감사 7.2절
- 제한/미커밋 회수: 제한 시간 초과 시 워크트리 유지 후 `continue_run_id` 재개(`iteration` 미증가). 미커밋 변경은 타깃 테스트/Ruff/BasedPyright 검증 후 커밋하고 남은 단계만 이어 감. 2회 이어가기 초과 시 `commands.log`/`.bridge_handoff.md`로 끊긴 지점을 찾아 5파일 이하 2~3개로 분할 큐잉(분할 후 2회 초과 시 해당 작업만 보류하고 확인 항목 6 상신)
- 작업 크기: 1회 수정 5~8파일(탐색 5회 내 편집 착수, 900줄+는 분할/위임 검토, 단계별 커밋 메시지 갱신). 워커는 타깃 `unittest -b`/Ruff/BasedPyright만, 전체 `check.ps1`은 검토 담당 실행

### 7.5 무인 순환과 롤백
- 비-GUI 로직/테스트, 경미한 수정(`mode="fix"`, `maxIterations` 내)은 무인 순환(7.6절 따름)
- 경미한 위반: 타당한 인접 수정이나 테스트로 해소된 `test_coverage_exceptions.json` 항목 삭제만 검증 후 `allow_with_violations=true` 수용(예외 추가는 `AGENTS.md` 3.2절)
- 롤백 우선: 방향 이탈/결함 누적 시 `rollback_implementer` 폐기 후 브리프 보강 재실행

### 7.6 사용자 확인 절차와 운영 모드(단일 기준)
현재 운영 모드는 `AGENTS.md` 0.2절 스위치가 기준이며 모든 확인 절차 동작은 아래 표를 따름.

| 상황 / 확인 항목 | 모드 `확인` | 모드 `자동` |
| --- | --- | --- |
| 1. GUI 구현 전(프로토타입, 새 문구 후보 표) | 프로토타입 게시 후 멈춤 | 게시 후 추천안으로 이어 진행, 후보와 근거를 `add_human_check`에 기록 |
| 2. GUI 구현 후(미리 보기 명령, 라이트/다크 확인) | 확인 항목 제시 후 멈춤 | 확인 항목을 `add_human_check`에 남기고 이어 진행 |
| 3. 중요 결정, 예외, 새 용어(계획서 결정 변경, `docs/terminology/` 새 용어, 모듈 크기/함수 실행 예외, 다중 모듈 리팩터링) | 번호 선택지 제시 후 멈춤 | 기존 문서와 관례에 가장 자연스러운 안으로 진행, 후보/근거/되돌리는 법을 `add_human_check`에 기록 |
| 4. 워커 완료 뒤 다음 단계와 대기 큐 | 보고 후 사용자 지시 대기 | 검수, `check.ps1`, 병합, 정리, `tasks.md` 대기 표 첫 시작 가능 항목(`start_queued_implementer`)까지 연속 진행 |
| 5. 병합 충돌 | 멈추고 보고 | 검토 담당이 직접 해결하고 내용을 `add_human_check`에 기록 |
| 6. 같은 작업의 제한 시간 반복(자동 이어달리기 2회 초과) | 멈추고 보고 | 7.4절대로 2~3개로 분할해 다시 큐에 넣고 이어 진행, 분할 내용을 `add_human_check`에 기록. 분할한 항목도 2회를 넘기면 그 작업만 보류하고 다른 작업은 계속 |
| 7. 메타 문서 커밋 | **항상 멈춤**(사용자가 "커밋"이라고 답할 때만 커밋) | **항상 멈춤**(사용자가 "커밋"이라고 답할 때만 커밋) |
| 8. 공통 절대 멈춤(되돌릴 수 없는 동작, `AGENTS.md` 5절 불변식 변경, 사용자 개별 지정 항목, 치명적 `violations`, `escalated_max_iterations`, `cancelled`, `BLOCKED`) | **항상 멈춤** | **항상 멈춤** |

- 문구 감사나 일괄 변경처럼 다건 후보 표는 `위치와 표시 방식`, `현재 문구`, `추천 문구`, `이유와 잃는 정보`, `대안`, `제약`, `규칙 점검`, `판정` 열을 기본 형식으로 하고, 단건 확인은 `위치`, `현재 문구`, `추천 문구`, `근거`, `판정`의 핵심 열만 써도 됨
- `add_human_check`는 `human-check` 양식을 따라 처음 읽는 사람이 판단 가능하게 기록(브리지 `AGENTS.md` 1.8절)
- 확인 항목 8 위반 판정: `forbidden_file`/허용 밖 변경 diff를 직접 읽어 승인 작업 완결 필수 여부 판단(정당 시 근거 기록 후 진행, 부당/5절 불변식/사용자 지정은 멈춤, 메타 커밋은 확인 항목 7)

## 8. 정기 통합 리뷰(검토 담당이 직접 읽는 누적 코드 리뷰)
- 목적: 병합 누적 후 보이는 문제(상호작용, 중복, 계층 위반, 모듈 크기 추세, `docs/policy/` 및 계획서 불일치, 죽은 코드, 테스트 품질)를 직접 탐색(워커 감사와 독립)
- 주기: 마지막 정기 리뷰 뒤 병합 5건 누적 또는 계획 단계표 하위 단계 1개 종료 시(다음 하위 단계 전 완료)
- 범위/방법/처리: `docs/plans/review_log.md` 마지막 기준선 이후 누적 diff와 호출처를 `periodic-review` 스킬대로 검토하고 `docs/plans/review_log.md` 갱신(최근 15건 기록 보존 규칙 유지). 경미 결함은 `fix` 워커, 구조/결정 변경은 확인 항목 3, 보류는 `docs/todo.md`. 미검토 커밋 누적 시 별도 읽기 전용 세션 위임. 단, `plan-close` 마감 직전 마지막 정기 리뷰는 Sonnet high 이상 급 모델의 서브 에이전트가 수행하고, 그 지적 수정도 같은 서브 에이전트가 직접 수행함(워커나 다른 에이전트에 위임하지 않음)

## 9. 검토 담당의 토큰 사용 규칙
- 완료 확인(브리지 `AGENTS.md` 1.1절): `final_report` 대신 커밋 읽음(2절 1항). `diff_lines`로 규모 확인 후 `src/`만 읽고 테스트는 이름/개수 확인(감사 기준 초과 시 감사 지적과 핵심 호출처 우선 확인)
- 응답: 결정/사실 위주, 표는 새 문구/확정/번호 결정에만 사용, 중복 설명 대신 절/줄 가리킴. 큰 단락 종료 시 문서 선커밋 후 `/compact` 제안

## 10. 계획 단계 진행
- 큐가 비면 `docs/plans/index.md` 처리 순서 표에서 착수 가능한 최상위 계획의 다음 단계를 골라 브리프를 작성하고 브리지 큐에 투입함
- 단계를 고를 때 선행 계획, 대기 사유, 결정 대기, 적용 범위(`scope.json`)와 관련 정책 문서를 먼저 확인함
- 병합 뒤 해당 `plan.md`의 단계표, 한눈에 보기, 진행 기록과 `docs/plans/index.md`의 상태/선행/대기 사유를 갱신함
