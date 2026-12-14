# 대청소 리팩터링

> **상태 `done`** | 규칙/게이트와 메타 문서 건강화, CUI/노트북 폐지 및 순수 3계층 전환, 도메인 패키지 재편, 대형 클래스 OOP 재편과 미세 파편 통폐합, 구조 위생 일괄 정리 | v1.7 (2026-12-14)

| 항목 | 내용 |
|---|---|
| 위치 | `docs/plans/done/codebase-cleanup/PLAN.md` (관련 계획: `docs/plans/module-health-and-extensibility/PLAN.md`, `docs/plans/encode-history/PLAN.md`, `TODO.md` 6~9절) |
| 문서 위치(`TEMPLATE.md` 뼈대) | 규칙 절 0절, 승인 표 2.1절, 단계표 6.1절, 진행 기록 8절. 3절 실측은 `MEASUREMENTS.md` |
| 표기 | 확인은 `698b79e` 기준 코드와 AST/스크립트 실측 사실. 이 계획서는 진행 중에도 상시 개정과 개선을 전제로 함 |
| 개정 | 판 변경 내용은 문서 끝 "부록. 개정 이력" |

---

## 한눈에 보기

> 규칙/게이트가 만든 미세 파편화, 잡동사니 패키지 비대화, 990줄대 God Object 포화, 545KB에 달하는 비대 메타 문서를 규칙과 문서 정비부터 CUI/노트북 폐지, 도메인 패키지 재편, OOP 구조 개선까지 일관된 단일 계획으로 해소하는 전면 리팩터링.

| | |
|---|---|
| **무엇을** | 검증 게이트 잠금 해제, CUI/노트북 폐지, 메타 문서 최종 구조화와 자동 게이트 구축(0단계), 순수 3계층(`core/service/gui`) x 도메인 패키지 재편(1단계), 기능 계획을 막는 900줄 이상 9개 파일의 OOP 재편과 단일 호출자 미세 파편 통폐합(2~3단계), 역참조/죽은 코드/설정 경고 청소(4단계). 나머지 900줄 이상 9개는 해당 파일을 고칠 때 분할 |
| **왜** | `src/` 384개 모듈(116,244줄) 중 900줄 이상 18개(990줄+ 9개)가 한계에 닿아 `encode-history` 1~2단계가 막혀 있고, 100줄 미만 조각 80개(21.0%)와 `gui/dialogs`(40개), `gui/table`(48개), `service/` 직속(22개) 과밀 및 God Object(`MainWindow` 79메서드/42임포트 등)가 누적됨. 동시에 `ARCHITECTURE.md`(133KB), `TERMINOLOGY.md`(138KB), `README.md`(52KB, 5절 누락/6.4KB 1줄 문단) 등 메타 문서 비대와 1:1 테스트 파일 강제가 리팩터링 자체를 가로막고 있음 |
| **지금 어디** | 완료(2026-12-15 사용자 승인으로 마감) |
| **다음 한 걸음** | 없음(후속 `policy-and-lifecycle`) |

**단계 로드맵**

| 묶음 | 단계 번호 | 얻는 효과 | 조건 |
|---|---|---|---|
| **0단계: 게이트 완화, CUI/노트북 폐지, 메타 문서와 규칙 정립** | `0-0`~`0-4b` | 밀린 리뷰 결함 정리, 게이트 잠금 해제, CUI/노트북 폐지 후 3계층 전환, `ARCHITECTURE.md` 20KB 지도화와 `docs/terminology/`/`README`/`TODO` 경량화, 파편/정합성/크기 자동 게이트 확립 | 바로 착수 가능. `0-3b`는 뒤 단계를 막지 않음 |
| **1단계: 패키지 경계 재편** | `1-1`~`1-4` | `gui/encode`, `gui/compare`, `service/frame_analysis` 신설과 오배치 이동으로 폴더 정체성 회복(순수 이동, 동작 불변, `gui/controllers/` 유지) | 0단계 병합 |
| **2단계: 인코딩 영역 재편** | `2-1a`~`2-2` | 인코딩 창과 서비스의 한계 해소와 OOP 재편 -> `encode-history` 1단계 착수 길 확보(동작 불변) | 1단계 병합 |
| **1차 체크포인트** | 6.2절 | `encode-history` 1단계와 대청소 3단계의 착수 순서 결정 | `2-1a`, `2-1b`, `2-2` 모두 병합 |
| **3단계: 표/뷰/메인 창/세션 재편 (2차 체크포인트)** | `3-1a`~`3-3` | `gui/table` 책임별 재편과 974~1000줄 한계 해소 -> `encode-history` 2-0 조사와 2단계 착수 길 확보(동작 불변) | 1차 체크포인트의 착수 결정 |
| **4단계: 구조 위생** | `4-4a`~`4-5d` | 역참조/중복/죽은 코드/`6b` 잔여/`config.py` 경고 종료(`4-4a`~`4-4b`), 모듈 크기/건강 게이트 보강(`4-5a`~`4-5d`, 동작 불변). 보류 해제한 `4-1a`~`4-3b`는 병행 진행 | 1단계 병합 |

**결정 대기**: 없음(D1~D6 확정, 2.1절 승인 표 반영). `TODO.md` 6.5절 인메모리 캐시 개편은 D5에 따라 별도 후속 계획으로 분리.

---

## 0. 작업 규칙

전역 규칙(`AGENTS.md`, `REVIEW.md`) 위에 이 계획에 적용되는 규칙을 둔다. `0-4a`에서 전역 규칙으로 승격한 항목은 포인터로 둔다.

1. **동작 불변 경계 (1단계~`4-4b`, 결정 R5, D5)**:
   - `0-2a`~`0-2c`에서 CUI와 Jupyter 노트북 계약을 먼저 폐지한 뒤, 1단계부터 `4-4b`까지는 PyQt6 데스크톱 앱의 외부 동작, UI 배치, 설정 형식(구 `"cui"` 섹션이 남은 기존 `data/config.json` 무오류 로드 포함), SQLite 스키마를 바꾸지 않는다.
   - 동작이나 수명이 바뀌는 대형 개편(`TODO.md` 6.5절 인메모리 캐시, 추후 다국어 카탈로그)은 별도 계획으로 분리한다.
2. **OOP 구조 분리와 코드 품질 기준 (결정 R2, R3, R8)**:
   - 900줄 이상 파일의 분할 참고 목표는 **750~800줄 안팎**(200줄 안팎의 여유)이며 통과 조건이 아니다(`REVIEW.md` 3절: 줄 수를 하드 조건으로 쓰지 않음). 900줄 이상 선제 검토와 얇은 위임 모듈/절차적 추출 금지는 `AGENTS.md` 1절을 따른다.
   - 대형 클래스는 **자기 상태와 불변식을 캡슐화한 협력 객체**(Composition)로 분리해 부모의 메서드 수, `__init__` 필드 수, `src` 임포트 수(Fan-Out)를 실제로 줄인다(무상태 순수 계산만 순수 함수 모듈로 구분).
   - 파편 판정 기준(80줄 미만과 단일 호출자/미참조 검토, 통합/유지 판단)은 `AGENTS.md` 1절을 따른다.
   - Qt 위젯/모델(`EncodeProgressWindow`, `VideoTableModel`, `VideoTableView`)의 상태 전이와 집계는 **Qt 비의존 상태/프레젠터 객체**로 분리하고, 거대 허브(`MainWindow`, `EncodeRunner`)는 **조립(Composition Root)과 런타임 제어**를 분리하며 협력자에게는 좁은 `Protocol`(ISP)만 넘긴다.
   - **필수와 권장 구분(결정 D9)**: 필수는 상태와 책임의 분리, 동작 유지다. 인자 8개 이상/데이터 뭉치의 불변 `dataclass`화, 100줄 초과 로직 함수와 5단계 초과 중첩의 분해, `self.a.b.c.d` 체인 해소는 새로 분리하는 코드에 적용하고, 옮기지 않는 기존 코드까지 넓히지 않는다.
   - 거대 허브 분리 직전 경계 조건 단언(assert)이 얇은 구간은 **특성화 테스트를 먼저 고정**하고, 새 협력 객체는 전역 싱글턴(`CacheRegistry`, `SHARED_ENCODER_TRIAL_CACHE`, `command_history`)을 직접 참조하지 않고 **생성자 주입**(DI)받는다(기본값 연결은 조립 경계에만 둠).
   - **i18n-ready 경계 유지(결정 R8)**: 2~4단계에서 새로 분리하는 `core`/`service` 모듈에는 한국어 UI 문장을 직접 하드코딩하지 않고 Enum/코드와 파라미터 반환을 우선한다.
3. **PyQt6 관용구와 파이썬 핫 패스 성능 가드 (결정 R6, R7)**:
   - 하위 위젯/패널은 상위 창 참조나 거대 콜백 묶음 대신 **`pyqtSignal` 방출**을 우선하고 상위 조율자가 슬롯으로 연결한다.
   - `QObject`/타이머/미디어 핸들을 품은 협력 객체는 Qt **`parent` 소유권과 `closeEvent`/`call_later`/`release_media_sources` 정리 수명**을 명시적으로 묶고, 코드 기반 위젯의 `__init__`은 조립/시그널 연결/상태 바인딩 단계 메서드로 분리한다.
   - **`VideoTableModel.data()`/`SortFilterProxyModel`/`delegates.paint()`** 핫 패스에서는 셀 단위 임시 `dataclass` 할당을 금지한다. 기존 캐시의 직접 조회와 조회 시점에 현재 설정으로 계산하는 경로를 각각 보존한다. **`frame_analysis`/`frame_scan`/`frame_margins`** 픽셀/프레임 내부 루프 안에는 새 함수 호출이나 임시 객체 할당을 넣지 않는다.
   - 신설 패키지 `__init__.py` 무재수출은 `AGENTS.md` 1절을 따르고, Parameter Object는 `slots=True`, `Protocol`은 정적 전용(`@runtime_checkable` 미부착)을 기본으로 쓴다.
4. **작업 단위, 주체 분리, 이동/수정 분리, 예외 동시 해소**:
   - **패키지 이동(1단계)과 내부 로직 재편(2~4단계)은 같은 커밋에 섞지 않는다.** 이동 커밋은 `git mv`, import/테스트 경로 갱신, 아래의 문서 동기화만 담고 로직은 바꾸지 않는다.
   - 브리지 워커 1회 작업은 `REVIEW.md` 7.4절 기준(영역 1개, 핵심 수정 5~8파일 수준)에 맞춰 잘게 자른 소단계(`3-1a`, `4-4a` 등) 단위로 실행하고 각 소단계마다 `check.ps1` 통과 후 병합한다. 수정/통폐합하는 모듈에 남은 `test_coverage_exceptions.json` 항목은 같은 병합에서 해소한다.
   - **편집 주체**: 규칙과 문서 구조를 새로 쓰는 작업(`0-3a`~`0-4a`)은 검토 담당이 직접 하고, 코드/스크립트/테스트(`src/**`, `tests/**`, `scripts/**`, `requirements.txt`, `pyproject.toml`)는 브리지 워커에 맡긴다.
   - **코드에 딸린 문서 동기화**: 파일을 옮기거나 지우는 단계(`0-2b`, `0-2c`, `1-1`~`1-4`)는 `ARCHITECTURE.md`(패키지 목록, 모듈 경로), `docs/terminology/`, `README.md`의 해당 항목을 워커가 같은 작업에서 고치고 브리프 `allowed_paths`에 넣는다. 유령 경로와 패키지 목록 검사가 `check.ps1`에 있어 빠지면 실패한다.
   - **브리지 금지 파일**(`TODO.md`, `docs/plans/**`, `scripts/test_coverage_exceptions.json`, `scripts/module_size_exceptions.json`): 워커의 수정은 커밋에 들어가지 않는다. 예외 파일 갱신(`0-1` 기준선 재산정, `0-2b`와 `3-3`의 항목 삭제 등)은 검토 담당이 같은 작업 브랜치에서 커밋한 뒤 `check.ps1`을 실행한다. `TODO.md`는 브랜치 병합에서 빼므로, 옮기거나 지울 파일을 가리키는 경로와 링크는 착수 전에 파일 이름만 남긴다(v1.4에서 1단계와 `0-2b` 대상 처리 완료).
   - **규칙 선행 수정**: `AGENTS.md`의 낡은 지시가 워커를 막지 않도록, 3.2절 1:1 테스트 파일 문구는 `0-1` 착수 전에, 5절 노트북 계약과 1절의 `src/cui` 계층 문구는 `0-2b` 착수 전에 검토 담당이 고친다(커밋은 사용자 지시).
5. **동작 유지 확인(결정 D8)**: `check.ps1`에 더해 아래를 확인한다. 전 상태 기록은 워커를 시작하기 전에 검토 담당이 남기고, 후 비교도 검토 담당이 한다(워커 명령은 30초 제한).
   - `2-2`: `scripts/measure_encode_scenarios.py`로 전후 각각 새 빈 임시 `--work` 폴더에서 `make`로 합성 입력을 만든 뒤 `tracks`, `tags`, `pause`, `failures`, `preview`를 같은 FFmpeg, 인코더, 설정으로 실행한다. 두 실행의 보고서를 따로 보관하고 4.3절의 상태와 파일 보존 조건을 각각 판정한다.
   - GUI 단계(`2-1a`, `2-1b`, `3-1a`~`3-3`): 같은 가짜 데이터로 실제 플랫폼에서 `QWidget.grab()` 화면을 다크와 라이트로 전후 저장해 비교한다(`render-preview` 스킬).
   - `3-1a`~`3-1c`: 같은 합성 행과 설정으로 표 조회, 정렬, 그룹 시간을 전후 측정한다(`perf` 스킬). `3-1a`에서는 설정 변경 직후 같은 행의 표시값과 정렬 키, 그 키로 정렬했을 때의 순서를 확인한다. 기존 모델의 표시 갱신 경로와 전체 행 `dataChanged`를 피하는 동작도 확인한다.
6. **비공개 이름에 결합한 테스트(결정 D8)**: 재편이 옮기거나 없앨 비공개 이름에 기대는 테스트는 재편 전에 공개 동작 기준으로 바꿔 먼저 병합한다. 재편 작업에서는 테스트의 단언을 바꾸지 않고 임포트와 접근 경로만 바꾼다. 공개 경로가 없어 단언을 바꿔야 하면 완료 보고에 항목별로 적는다(결합 규모는 `MEASUREMENTS.md` 3.7).
7. **살아있는 계획서와 적용 범위**:
   - 소단계 완료나 착수 전 실측에서 더 나은 경계가 드러나면 4절과 6절을 개정하고 부록에 기록한다(2.1절 승인 표는 사용자 승인 없이 수정 금지).
   - 적용 범위: `AGENTS.md`, `REVIEW.md`, `ARCHITECTURE.md`, `README.md`, `TODO.md`, `docs/**`, `pyproject.toml`, `requirements.txt`, `scripts/verify_*.py`, `scripts/check_meta_reminders.py`, `scripts/check_runner.py`, `scripts/check*.ps1`, `tests/tools/test_*.py`, `src/**`, `tests/**`.

---

## 1. 배경과 목표

### 1.1 출발점

2026-12-13 기준(`698b79e`) 전수조사에서 다섯 가지 구조적 문제가 맞물려 있음이 확인되었다.

1. **핵심 화면/서비스의 1000줄 포화와 God Object**: `encode-history` 1~2단계가 고칠 `encode_progress_window.py`(999), `video_table_view.py`(1000), `main_window.py`(999), `session_controller.py`(995), `table_model.py`(987) 등 **18개 파일이 900줄 이상**(990줄+ 9개)이며, 핵심 클래스들이 50~90개 메서드, 25~42개 필드, 27~42개 임포트를 한 몸에 쥔 상태다. `scripts/check_runner.py`도 정확히 **1000줄**로 하드 상한에 닿아 있다.
2. **과다 분리와 패키지 과밀의 공존**: 1000줄 상한 회피용 단일 호출자 18~80줄 조각이 쌓여 `src/` 384개 중 **100줄 미만이 80개**(21.0%)에 이르고(`gui/table/` 48개), 반대로 도메인 패키지가 부족해 `gui/dialogs/`(40개, 15,823줄), `service/` 직속(22개, 11,335줄), `gui/widgets/`(23개), `gui/controllers/`(33개)에 이질적 영역이 혼재되어 있다.
3. **규칙과 자동 게이트의 역효과**: `ARCHITECTURE.md`(133KB) 전 모듈/심볼 수동 동기화 강제와 `verify_test_coverage.py`의 1:1 `test_<모듈>.py` 강제가 구조 재편의 마찰을 키웠고, 이미 비어 있는 `frozen` 규칙이 문서에 남아 있다.
4. **불필요한 다중 진입 계약**: 사용하지 않을 CUI(`src/cui/`)와 Jupyter 노트북(`src/classifier.py`, `from src import *`, `CuiConfig`, `requirements.txt`의 `tabulate`)이 공개 계약, 설정 UI(`build_console_card`), 테스트 14개+, 예외 12건을 붙잡고 있다.
5. **메타 문서 비대화와 노후화**: 전체 메타 문서가 **545.6KB**에 이르며, `ARCHITECTURE.md`(133KB, 3절이 116KB, 2/4절 구성도는 옛 구조), `TERMINOLOGY.md`(138KB, 6.6~6.24절 날짜 일지 누적 + 8절 62행 폐기어 표), `README.md`(52KB, H1 6개/5절 누락/6.4KB 1줄 문단), `TODO.md`(50KB, 실기 체크리스트 혼재)가 모두 1회 읽기 한도(46KB)를 넘겨 탐색성과 최신성이 떨어졌다.

### 1.2 목표

1. **게이트 완화, 순수 3계층 전환, 메타 문서 건강화(0단계)**: 문서/테스트 게이트 마찰을 먼저 풀고 CUI/노트북을 폐지해 순수 PyQt6 데스크톱 앱 3계층(`core`, `service`, `gui`)으로 전환한다. 그 확정 구조 위에 `ARCHITECTURE.md`를 20KB 지도로 재구성하고 `docs/terminology/`와 `README`/`TODO`를 경량화한 뒤, 파편/정합성/문서 크기 자동 게이트를 구축한다.
2. **일관된 도메인 패키지 구조(1단계)**: 바깥 3계층 x 안쪽 1단계 도메인 원칙으로 `gui/encode`, `gui/compare`, `service/frame_analysis`를 신설하고 오배치 파일을 제자리로 옮긴다(`gui/controllers/`는 순환 방지상 유지).
3. **기능 계획을 막는 God Object 해소, 파편 감축(2~3단계)**: 2~3단계 대상 9개 파일을 응집된 협력 객체로 재편해 후속 기능을 덧댈 여유를 만들면서(800줄 안팎 참고) 미세 파편을 흡수하고, 매개변수/긴 메서드/디미터 체인 결함을 함께 정리하되 핫 패스 성능을 보존한다. 남은 900줄 이상 9개는 해당 파일을 고칠 때 분할한다.
4. **구조 위생 완료(4단계)**: 역참조, 중복 상수, 죽은 코드, `6b` 이관 잔여, `config.py` 화이트리스트 경고를 종료한다(`4-4a`~`4-4b`).

### 1.3 이 문서의 용어

- **미세 파편**: 같은 책임을 가진 호출부에서 상한 회피 등을 위해 떼어낸 소형 파일. 80줄 미만과 단일 호출자는 탐색 기준이며, 파편 판정에는 0절의 상태 소유권과 변경 경계를 적용한다.
- **선제 검토**: 900줄 이상 파일을 수정할 때 브리프에서 상태와 책임의 경계를 확인하고 분할 여부를 먼저 결정하는 절차.

---

## 2. 결정

### 2.1 확정한 결정 (승인 표)

| 번호 | 결정 | 승인일 |
|---|---|---|
| **R0** | 이번 대청소는 임시 땜질이 아니라 메타 문서, 검증 게이트, 패키지 구조, 대형 파일, 미세 파편, 구조 위생을 모두 건강하게 고치는 전면 리팩터링으로 계획하고, 진행 중에도 계획서를 상시 개정한다 | 2026-12-13 |
| **R1** | `scripts/verify_module_size.py`에 도구 차원의 미세 파편 소프트 경고(`80줄 미만`이면서 `src/` 내 호출자 `1곳 이하`인 비진입 모듈, 및 호출자 `0곳`인 미참조 모듈 보고)를 도입한다 | 2026-12-13 |
| **R2** | 2~4단계 대형 클래스 재편에 OOP 4대 원칙(상태+행동 캡슐화 협력 객체 분리, Qt 뷰/모델과 비-Qt 상태 객체 분리, 조립과 런타임 제어 분리 + 좁은 `Protocol`, 메서드 수/상태 필드 수/Fan-Out 전후 비교 수용 기준)을 적용한다 | 2026-12-13 |
| **R3** | 세부 리팩터링 5원칙(Parameter Object 도입, 긴 메서드와 깊은 중첩 분해, 디미터 법칙, 특성화 테스트 선행, 전역 싱글턴 의존성 주입)을 0절 작업 규칙과 4절/7절에 반영한다 | 2026-12-13 |
| **R4** | 디렉터리 구조는 "바깥 1단 계층 x 안쪽 2단 도메인(1단계 깊이 기본)"을 유지한다. `service/`는 `frame_override_rows` 순환을 피해 도메인 분리하며, 2단계 서브폴더는 부품 종류(`widgets/helpers`)가 아니라 파편 정리 후에도 25개 이상 남는 대형 GUI 도메인에 한해 하위 기능(Sub-domain) 단위로만 추후 조건부 허용한다(`cui/` 항목은 R5로 대체) | 2026-12-13 |
| **R5** | CUI(`src/cui/`)와 Jupyter 노트북(`src/classifier.py`, `from src import *` 재수출, 노트북 템플릿, `CuiConfig`, `tabulate`)을 폐지해 순수 PyQt6 데스크톱 앱 3계층(`core`, `service`, `gui`)으로 단순화하고, 1단계 이동 전 `0-2a`~`0-2c`에서 먼저 제거한다 | 2026-12-13 |
| **R6** | GUI 재편 시 PyQt6 관용구 3가지(하위 위젯 `pyqtSignal` 우선, `QObject`/타이머/미디어 협력 객체의 `parent`와 정리 수명 명시, 위젯 `__init__`의 조립/연결/바인딩 단계 분리)를 적용한다 | 2026-12-13 |
| **R7** | 파이썬 핫 패스 성능 가드(`data()`/`paint()` 무할당 1홉 조회, 픽셀/프레임 내부 루프 분리 금지, 신설 `__init__.py` 빈 파일 유지, `slots=True`와 정적 `Protocol` 기본)를 0절 작업 규칙에 적용한다 | 2026-12-13 |
| **R8** | 메타 문서 전면 건강화와 최신화 강제 체계를 0단계에 포함한다: `ARCHITECTURE.md` 6절 20KB 지도 재구성(`0-3a`), `INDEX-PLAN` 일치/`REVIEW_LOG` 주기 알림/크기 및 벽돌 줄 경고 도입(`0-4b`, 자동 생성기는 D2에 따라 보류), `TERMINOLOGY.md` -> `docs/terminology/` 도메인 분리 + 폐기어 2단 분리(문맥어는 각 도메인 `쓰지 않음` 열, 기계 금지어는 테스트 단일 관리) + `README.md`/`docs/USER_GUIDE.md` 분리 + `TODO.md` 실기 체크리스트 `docs/QA_CHECKLIST.md` 분리(`0-3a`~`0-3b`). 코드 연계 JSON 카탈로그와 다국어(`i18n`)는 대청소 후 별도 계획으로 분리하되 2~4단계에서 i18n-ready 경계를 지킨다 | 2026-12-13 |
| **D1** | **착수 순서와 체크포인트**: `encode-history` 0단계 직후 본 계획 0~2단계를 먼저 완료해 1차 체크포인트를 두고, `encode-history` 1단계 착수 또는 3단계 계속 여부를 결정한다. 4단계는 구조 위생(`4-4a`~`4-4b`)만 진행하고, 큰 파일 분할(`4-1a`~`4-3b`)은 보류해 해당 파일을 고칠 때 진행한다. `size_estimator` 중복 곱셈 정리는 본 계획에서 제외한다 | 2026-12-13 |
| **D2** | **`ARCHITECTURE.md` 동기화와 0단계 순서**: 6절 20KB 청사진으로 재구성하고 384개 개별 모듈/심볼 수동 강제(`test_metadata_sync.py`)를 해제한다. 재작업을 피하기 위해 게이트 완화(`0-1`) -> CUI/노트북 폐지(`0-2a`~`0-2c`) -> 문서 최종 구조화(`0-3a`) -> 규칙/자동 게이트(`0-4a`~`0-4b`) 순으로 실행한다. 용어 문서 분리(`0-3b`)는 `0-3a` 뒤 아무 때나 진행하며 뒤 단계를 막지 않는다. `sync_docs.py` 자동 생성기는 기존 `test_metadata_sync.py` 검증으로 충분한 동안 보류하고 수동 동기화 마찰이 커질 때 선택 도입한다 | 2026-12-13 |
| **D3** | **`verify_test_coverage.py` 1:1 파일 강제 폐지**: 전 함수 실행 커버리지 검사(`unexecuted_functions`)는 유지하되 `modules_without_test`(1:1 `test_<모듈>.py` 강제)를 폐지한다. `test_coverage_exceptions.json`의 `baseline_total`을 함수/불안정 기준선으로 재산정하고 `AGENTS.md` 3.2절을 함께 갱신한다 | 2026-12-13 |
| **D4** | **1단계 패키지 범위**: `src/gui/encode/`, `src/gui/compare/`, `src/service/frame_analysis/` 3개 신설과 오배치 이동만 수행한다. `gui/controllers/`는 `encode_coordinator`/`frame_compare_controller` 이동 시 패키지 순환이 발생하므로 1단계에서 이동하지 않고 유지한다 | 2026-12-13 |
| **D5** | **`TODO.md` 6.5절(인메모리 캐시 개편) 분리**: 동작 변경과 범위 과다를 막기 위해 본 계획에서 제외하고 대청소 완료 뒤 별도 계획으로 착수한다 | 2026-12-13 |
| **D6** | **`scripts/` 정리 보류**: `scripts/` 하위 폴더 정리는 이번 계획 범위 밖으로 보류한다. 단 `scripts/check_runner.py`가 이미 1000줄 하드 상한이므로 `0-4b`의 알림/검사는 `test_metadata_sync.py`와 별도 소형 스크립트(`check.ps1` 호출)로 분리해 `check_runner.py`를 늘리지 않는다 | 2026-12-13 |
| **D7** | **선행 정기 리뷰**: `0-1` 전에 `d0730ce` 이후의 미리뷰 구간을 정기 통합 리뷰(`0-0`)로 먼저 읽고, high/medium 결함은 수정 병합한 뒤 착수한다 | 2026-12-13 |
| **D8** | **동작 유지 확인과 테스트 결합**: 0절 규칙 5, 6을 적용한다 | 2026-12-13 |
| **D9** | **수치와 원칙의 적용 범위**: 줄 수와 파일 수는 참고 목표로 두고 통과 조건에서 뺀다. R3의 세부 원칙은 새로 분리하는 코드에 적용한다 | 2026-12-13 |
| **D10** | **모듈 줄 수 측정 기준 유지**: 모듈 줄 수는 현행 물리 줄 수(`len(splitlines())`)를 유지하고 주석, 독스트링, 빈 줄을 제외하지 않는다 | 2026-12-14 |
| **D11** | **파편 경고 기준 유지 및 정밀화**: 파편 기준 `80줄 미만 / 호출자 1곳 이하`를 유지하고 `200줄/1곳`, `200줄/3곳` 강화는 기각한다. `scripts/verify_module_size.py`의 `__init__.py` 본문/실행문 호출 누락과 계층 교차 단일 호출자 오탐만 보정하고 `AGENTS.md` 1절 문장을 동기화한다 | 2026-12-14 |
| **D12** | **모듈 건강 게이트 도입 및 보류 범위**: `check_meta_reminders.py` 변경 파일 증분 알림(종료 코드 0), Ruff `C901` `max-complexity = 18` 도입, `tests/tools/test_architecture.py`의 `service/` 하위 패키지 무순환 검사를 `4-5a`~`4-5d`로 추가한다. OOP 결합도 지표, Git 핫스팟 리포트 스크립트, `tests/` 비공개 접근 감시는 보류한다 | 2026-12-14 |

R5, R8, D1은 2026-12-13 착수 전 검토 승인에 따라 갱신(v1.4). D2 갱신과 D7~D9 추가는 2026-12-13 2차 검토 승인(v1.5).

R7의 1홉 조회 기준은 이미 직접 조회하는 캐시 경로에 적용하고, 조회 시 계산하는 경로의 동작은 0절의 전후 비교로 확인한다(2026-12-13 검토 승인, v1.6).

D10~D12 추가와 `4-5a`~`4-5d` 편성은 2026-12-14 모듈 크기 및 모듈 건강 정책 검토 결과를 반영해 확정(v1.7).

### 2.2 결정 상태 및 대기 항목

없음(D1~D12 모두 확정, 2.1절 승인 표 반영).

---

## 3. 현재 상태

실측 본문은 [`MEASUREMENTS.md`](MEASUREMENTS.md)에 있음(3.1~3.11, 절 번호 유지). 요약:

- `src/` 모듈 384개, 900줄 이상 18개, 100줄 미만 80개(3.1~3.4)
- 2~3단계 대상 거대 클래스의 메서드, 필드, 임포트 지표(3.5)
- 마지막 정기 리뷰(`d0730ce`) 뒤 `src` 커밋 101개가 미리뷰(3.6)
- 테스트가 대상 클래스의 비공개 이름에 결합(3.7), `gui/table` 파편의 실제 호출자(3.8)
- `2-2` 합성 인코딩 시나리오의 현재 코드 결과(3.9)

---

## 4. 설계

### 4.1 0단계: 게이트 잠금 해제 -> CUI/노트북 폐지 -> 메타 문서 구조화 -> 규칙/자동 게이트 (`0-1`~`0-4b`)

문서 삼중 재작업을 피하기 위해 **게이트 완화 -> 3계층 코드 확정 -> 최종 문서 재편 -> 규칙/게이트 고정** 순으로 진행하고, 코드 워커 작업과 검토 담당 문서 작업을 분리한다(결정 D2, D3, D6, R1, R5, R8).

0. **밀린 정기 통합 리뷰 (`0-0`, 검토 담당, D7)**:
   - 범위는 `d0730ce..HEAD`의 `src`와 호출처. `periodic-review` 스킬을 따르고, 규모가 크므로 영역별로 읽거나 읽기 전용 세션에 범위를 나눠 맡긴다.
   - high/medium 결함은 `0-1` 전에 수정 병합하고 나머지는 `TODO.md`에 올린 뒤 `REVIEW_LOG.md`를 갱신한다.
1. **게이트 잠금 해제 (`0-1`, 워커, D2, D3)**:
   - `tests/tools/test_metadata_sync.py`: `ARCHITECTURE.md`의 384개 개별 `.py`/전 심볼 수동 강제(`test_src_modules_documented_in_architecture_and_readme`의 전 파일 강제와 `test_architecture_module_symbols_exist_in_source`)를 해제하되 **문서 유령 경로 방지**와 **패키지 목록 일치**(`test_architecture.py`)는 유지한다.
   - `scripts/verify_test_coverage.py` 및 `scripts/test_coverage_exceptions.json`: **전 함수 실행 커버리지 검사(`unexecuted_functions`)는 유지**하되 `modules_without_test`(1:1 `test_<모듈>.py` 강제)를 폐지해 형식 부채 43건을 제거한다. `baseline_total`을 함수/불안정 기준선(122건 = 120 + 2)으로 재산정하고, `tests/tools/test_verify_test_coverage.py`와 `test_architecture.py::test_tests_mirror_source_packages`를 갱신한다. 예외 파일은 검토 담당이 갱신한다(0절 규칙 4).
2. **비-CUI 테스트/스크립트의 `ClassifierSession` 이관 (`0-2a`, 워커, 결정 R5)**:
   - `tests/_gui_window_base.py`, GUI/표/컨트롤러 테스트 14개+, `tests/core/test_config.py`, `scripts/measure_threshold_change.py`의 `VideoClassifier(...)` 호출을 `ClassifierSession(...)`으로 교체한다. `VideoClassifier`는 설정 파일, 분석 저장소, 직접 지정 맵을 스스로 불러오므로 단순 치환하지 말고 같은 조립을 하는 테스트 도우미 하나를 두어 호출부를 바꾼다.
   - `tests/cui/test_e2e_classifier.py`의 세션/캐시/키프레임 재로드 E2E 검증을 `tests/service/test_e2e_session.py`로 이관해 CUI 삭제 시 회귀 테스트 유실을 방지한다.
3. **CUI와 Jupyter 노트북 본체 삭제, 순수 3계층 전환 (`0-2b`, 워커 + 검토 담당, 결정 R5)**:
   - 제거: `src/cui/**`, `tests/cui/**`, `src/classifier.py`, `src/__init__.py` 재수출, `src/core/__init__.py`의 노트북 재수출, `app_state.py` 노트북 템플릿 생성, 노트북 템플릿 검사(`test_presets_and_notebooks.py`, `test_metadata_sync.py`, `test_app_state.py`), `tests/_sandbox.py`와 `test_sandbox_guard.py`의 `NOTEBOOK_FILENAME` 가드, `requirements.txt`의 `tabulate==0.9.0`, `pyproject.toml` 4줄 `(CUI/GUI)` 표기.
   - 진입점과 검증: `src/__main__.py` GUI 단일 진입점화, `tests/tools/test_architecture.py`를 순수 3계층(`core`, `service`, `gui`) 기준으로 단순화(**`core`/`service`의 PyQt6 비의존 단방향 경계는 유지**).
   - 문서: `ARCHITECTURE.md`, `TERMINOLOGY.md`, `README.md`의 CUI/노트북 항목 제거는 워커, `TODO.md` 4절 삭제와 예외 12건 삭제는 검토 담당.
4. **`CuiConfig`와 설정 UI 정리 (`0-2c`, 워커, 결정 R5)**:
   - `CuiConfig`(`config.py`, `state_codec.py`, `core/__init__.py`), `build_console_card`(`settings_advanced_cards.py`, `settings_sections.py`, `test_settings_advanced_cards.py`), `settings_field_bindings.py` `"cui"` 항목, `data_cleanup_controller.py` `state.cui` 비교/초기화, `DisplayConfig` `(CUI)` 메타데이터 문구, `test_config.py`, `test_gui_settings_dialog.py`를 정리한다.
   - `CORE_SETTING_COUNT`에서 CUI를 빼고 `README.md`와 `ARCHITECTURE.md`의 개수 표기를 함께 고친다.
   - **기존 사용자 `data/config.json`의 구 `"cui"` 섹션은 오류 없이 무시하고 로드**되도록 회귀 테스트로 고정한다.
5. **핵심 메타 문서 최종 구조화 (`0-3a`, 검토 담당, D2, 결정 R8)**:
   - **`ARCHITECTURE.md` 6절 20KB 청사진 재구성**(순수 3계층 확정 기준 1회 작성):
     - `1절` 핵심 설계 원칙(순수 3계층 단방향, 1단계 도메인 기준, 4대 불변식)
     - `2절` 전체 시스템 구성도(현행 GUI/Service/Core/외부 경계 Mermaid 1장)
     - `3절` 계층별 도메인 패키지 지도(패키지 단위 표: 책임, 대표 진입점, 의존 방향, `test_architecture.py`와 1:1 일치)
     - `4절` 3대 핵심 실행 흐름 Mermaid(프로빙/평가/재평가, 화질 분석/전후 비교, 직접 인코딩/정밀 결정/사후 게이트/이력)
     - `5절` 데이터 저장소(`config.json`, `video_cache.sqlite3`, `analyzed_dirs.json`, `logs/`)와 UI 상태 저장 요약
     - `6절` 검증 게이트와 개발 도구(1~2줄 요약, 상세는 각 스크립트 독스트링에 위임)
   - **`README.md`(50.9KB) 경량화**: H1 1개 + H2/H3 계층 정상화(누락된 5절 정리), 6.4KB 벽돌 불릿 해소, 상세 GUI 사용 가이드는 `docs/USER_GUIDE.md`로 분리해 `README.md`를 10~15KB로 정돈(`test_metadata_sync.py`가 검사하는 확장자/단축키/예외 AST 문구 위치도 함께 맞춤).
   - **새 `docs/` 문서 검사**: `docs/USER_GUIDE.md`, `docs/QA_CHECKLIST.md`를 `test_metadata_sync.py`의 유령 경로, 링크, 폐기 용어 검사 대상에 넣는다(테스트 수정은 워커).
   - **`TODO.md`(48.8KB) 경량화**: 7절의 `6b` 사용자 실기 확인 체크리스트(47줄)를 `docs/QA_CHECKLIST.md`로 분리하고 `TODO.md`에는 링크 1줄만 남김.
6. **용어 문서 도메인 분리 (`0-3b`, 검토 담당 + 테스트 경로 갱신, 결정 R8. 뒤 단계를 막지 않음, D2)**:
   - **`TERMINOLOGY.md`(134.4KB) -> `docs/terminology/` 도메인별 5개 파일 분리**: `README.md`(원칙, 폭 표기, 코드 식별자, 색인), `common.md`, `encode.md`, `frame_analysis.md`, `settings_dialogs.md`(각 10~25KB)로 재편하고 6.6~6.24절 날짜별 일지 문장을 현행 표로 통합.
   - **폐기어 2단 분리**: 문맥성 대체어(`가로/세로`, `띠`, `탐색` 등)는 각 도메인 표의 `쓰지 않음` 열로 흡수하고, 회귀 위험이 큰 명확한 복합 금지어(~25개)만 `test_metadata_sync.py` 단일 목록으로 관리.
   - **전후 대조**: 분리 전후의 용어 표 행(현재 `|`로 시작하는 줄 675개)과 승인 표기를 대조해 빠진 승인 용어가 0건임을 확인한다. 새 파일은 `test_metadata_sync.py` 검사 대상에 넣고, `AGENTS.md` 문서 지도의 경로도 이 단계에서 바꾼다.
   - 참조처 갱신: `test_metadata_sync.py`, `gui-design/SKILL.md`, `AGENTS.md` 문서 지도, `REVIEW.md`, `docs/plans/encode-history/PLAN.md` 및 `src/` 주석의 `TERMINOLOGY.md` 경로 갱신.
7. **전역 규칙과 스킬 정립 (`0-4a`, 검토 담당, D3, 결정 R1, R4, R8)**:
   - `AGENTS.md` / `REVIEW.md` / `sync` 스킬: 순수 3계층 반영, 문서 지도에 `CLAUDE.md`/`docs/plans/REVIEW_LOG.md`/`docs/USER_GUIDE.md` 추가(용어 문서 경로는 `0-3b`가 갱신), 1:1 테스트 파일 강제 문구 제거(함수 실행 커버리지 중심으로 갱신), 죽은 `frozen` 제거, 900줄 선제 검토와 0절의 파편 판정 기준 명시, 패키지 신설/공용 폴더 순수성/조건부 2단계 하위 기능 깊이 기준 명시, "사용자 승인으로만" 표현을 0.2절 운영 모드로 통일, `TODO.md` 8절 구멍(`sync` 스킬 목록에 `TODO.md` 추가, `AGENTS.md` 7절 관련 모듈 동기화 예외) 해소, 변동 수치는 상시 문서에 적지 않는 규율 명시.
   - `.agents/skills/refactor/SKILL.md`: `frozen` 기반 후보 선정과 분할 후 상한 갱신 절차를 걷어내고, 900줄 이상 수정 대상의 책임과 상태 경계를 먼저 검토하는 절차로 맞춘다. 스킬 원본을 갱신한 뒤 `python scripts/sync_skills.py --write`로 사본을 재생성한다.
8. **파편 감시와 문서 정합성 자동 게이트 구축 (`0-4b`, 워커, D2, D6, 결정 R1, R8)**:
   - `scripts/verify_module_size.py`: AST로 `src/` 내부 절대/상대 호출자를 집계해 비진입 모듈 중 **80줄 미만 & 호출자 1곳 이하**와 **`호출자 0곳`**(예외 목록 제외)을 각각 미세 파편 후보와 미참조 모듈 소프트 경고(WARN)로 보고. 최초 결과를 `MEASUREMENTS.md`에 검토 기준선으로 기록하고 이후 추가된 항목은 7절에 따라 판정한다.
   - `tests/tools/test_metadata_sync.py` 확장:
     1. `INDEX.md` <-> `PLAN.md` 정합성 검사(`TODO.md` 9절): 폴더와 표 목록 일치, `INDEX.md` `상태` <-> `PLAN.md` 머리말 상태 일치, 적용 범위 경로 실존 확인.
     2. 상시 메타 문서 크기 예산(`AGENTS.md` <=20KB, `ARCHITECTURE.md` <=30KB, `README.md` <=20KB, `docs/terminology/*.md` 각 <=30KB)과 1줄 벽돌 문단(>1,500B)/다중 H1 헤딩 검사(초과 시 경고 또는 `verify_hygiene.py` 소프트 경고).
   - `scripts/check_meta_reminders.py` 신설 + `scripts/check.ps1` 끝 호출(1000줄 상한인 `check_runner.py`는 수정하지 않음): 마지막 `REVIEW_LOG.md` 리뷰 커밋 이후 `main` 병합이 5건 이상 쌓였거나 변경 파일이 `INDEX.md` 적용 범위에 걸리면 안내 1줄 출력(종료 코드 무영향).
   - `sync_docs.py` 자동 생성기는 D2에 따라 이 단계에서 도입하지 않고 기존 `test_metadata_sync.py` 검증으로 운용하며, 추후 수동 동기화 마찰이 실측될 때 선택 도입한다.

### 4.2 1단계: 순수 3계층 x 도메인 패키지 경계 재편 (`1-1`~`1-4`, 순수 이동)

목표 디렉터리 구조(결정 R4, R5, R7, D4: 신설 `__init__.py` 빈 파일 유지, `gui/controllers/` 유지, AST 순환 0건 실측):

```text
src/
|-- core/         (공용 어휘 직속 + analysis, diagnostics, encode[+encode_fingerprint], evaluation, settings)
|-- service/      (세션/분류/분석 저장소/정리/frame_override_rows 직속 + encode[+sample_tuner_*], frame_analysis[신설])
\-- gui/          (MainWindow/조립/테마/공용 상수 직속 + encode[신설], compare[신설], preview[+전용 위젯 3],
                   table, settings, help, menus, styles, dialogs[공용 11개], widgets[+flow_layout], controllers[유지])
```

**이동 방법**: import 경로가 바뀌는 파일이 많으므로(1단계 전체를 임시 사본에서 옮긴 재현에서 모듈 43개, 수정 파일 약 120개) 손으로 고치지 않고 저장소 밖 일괄 변환 스크립트를 쓴다. 점 경로 문자열(패치 대상 포함)과 `from <패키지> import <모듈>` 형식, 문서의 경로와 `ARCHITECTURE.md` 패키지 목록을 모두 바꾼다. 재현에서 패키지 순환은 없었고 `ARCHITECTURE.md` 패키지 목록 검사만 실패했다.

1. **`src/gui/encode/` 신설 (`1-1`)**: `encode_flow_layout.py` -> `src/gui/widgets/flow_layout.py`, `frame_compare_shortcuts.py::compare_shortcut_pressed` -> `gui/` 공용 단축키 헬퍼로 선행 분리해 교차 의존을 끊는다. 이어서 `gui/dialogs/encode_*.py` 16개와 `gui/widgets/`의 `bitrate_graph.py`, `batch_view_banner.py` 및 대응 테스트를 `gui/encode/`로 이동한다.
2. **`src/gui/compare/` 신설과 `src/gui/preview/` 정리 (`1-2`)**: `gui/dialogs/frame_compare_*.py` 12개 -> `src/gui/compare/` 이동(`gui/dialogs/`는 예외 규칙 5, 로그/내보내기 4, 데이터 정리 2 총 11개만 유지, `preview -> dialogs` 의존 0건). `gui/widgets/`의 `preview` 전용 3개(`choice_menu`, `shortcut_guide_popover`, `track_slider`) -> `src/gui/preview/` 이동. `preview -> compare` 단방향 무순환 확인.
3. **`src/service/encode/`와 `src/core/encode/` 오배치 정리 (`1-3`)**: `service/sample_tuner_service.py`, `sample_tuner_cache.py` -> `src/service/encode/`, `core/encode_fingerprint.py` -> `src/core/encode/`.
4. **`src/service/frame_analysis/` 신설 (`1-4`)**: `frame_analysis_record`, `frame_analysis_schema`, `frame_analysis_service`, `frame_analysis_store`, `frame_compare_decoder`, `frame_compare_service` 6개 이동. `frame_override_rows.py`는 `analysis_work_records -> frame_override_rows`와 `frame_analysis_store -> analysis_store` 순환 방지를 위해 `service/` 직속 공용 계약으로 유지한다. `gui/controllers/`는 D4에 따라 이동하지 않는다.

### 4.3 2~4단계: 900줄+ 파일 OOP 재편, 파편 통폐합, 구조 위생 (`2-1a`~`4-4b`)

모든 소단계에 0절의 **R2(OOP 4원칙), R3(세부 5원칙), R6(PyQt6 관용구), R7(핫 패스 가드), R8(i18n-ready)** 원칙을 적용하고, 워커 1회 범위를 영역 1개 단위로 제한한다.

- **2단계: 인코딩 영역 (`encode-history` 1단계 길 확보, 1차 체크포인트)**
  - `2-1a` (`src/gui/encode/`): `encode_progress_window.py`(999줄, 63메서드, 42필드)에서 진행 집계/상태 전이를 Qt 비의존 프레젠터/상태 객체로 분리하고 `encode_progress_banner.py`(50줄) 등 주변 모듈의 응집도를 0절 기준으로 검토한다.
  - `2-1b` (`src/gui/encode/`): `encode_summary_view.py`(954줄)의 결과/폐기 카드 구성을 협력 객체로 분리.
  - `2-2` (`src/service/encode/`): `encode_service.py`(969줄, 50메서드, 26필드, 37임포트)의 조립과 배치/단건 실행을 분리한다. 브리프에 배치 제어, 단건 실행, 사후 검사와 배치의 호출 순서 및 상태 소유자를 적는다. `ResultPathClaims`는 실행기 단위로 공유되는 예약과 잠금을 소유하고, `EarlyStopWatch`는 영상별로 생성되어 중단 요청 수락 여부를 소유한다. `place_result()`의 배치와 복구는 메모리 상태 없는 파일 연산 경계로 유지한다. 같은 결과 경로의 동시 예약, 실패나 취소 뒤 예약 해제, 영상 간 중단 상태 격리, 배치 실패 뒤 재시도를 검증한다.
    - 합성 시나리오 판정: `tracks`의 스트림 보존과 표시 크기 검사가 통과하고, `tags`가 모드별 표식과 사용자 메타데이터 계약을 지킨다. `pause_resume`은 실제 FFmpeg가 일시중지된 뒤 `done`으로 끝나고 보관 원본이 일치해야 한다. `immediate_stop`은 `pending`으로 돌아가고 FFmpeg와 `.part`가 남지 않으며 원본을 보존해야 한다. `preview`는 `replace_pending`에서 원본과 `.part`를 보존하고, 잠금 해제 후 `done`으로 배치하며 보관 원본이 일치해야 한다.
    - `failures`에서 `broken_input`, `fail_tag`, `fail_integrity`는 각각 입력 실패, 태그 누락, 무결성 실패를 실제로 거쳐 `failed`가 되고, 원본 해시와 `.part` 정리를 확인한다. `long_audio_gate`는 오디오 길이 차이만으로 실패하지 않고 `done`으로 끝나야 한다. `discard_larger`는 별도 표본을 쓰므로 합성 실행에서는 제외를 기록하고, 같은 목적의 `test_larger_result_is_discarded_and_original_kept` 통과를 확인한다. `manual`은 조작이 필요한 별도 확인이다. 필수 항목의 누락, `missing`, `skipped_missing_sample`, 기대와 다른 실패 사유는 전후 결과가 일치해도 통과로 처리하지 않는다.
- **3단계: 표/뷰/메인 창/세션 (`encode-history` 2단계 길 확보, 2차 체크포인트)**
  - `3-1a` (`src/gui/table/`, 모델): `table_model.py`(987줄, 78메서드, 26필드)를 OOP 재편한다(800줄 안팎 참고). 전용 모듈 7개(`table_encode_changes`, `table_sort_keys`, `planned_commands`, `table_cell_fonts`, `table_display_values`, `table_value_collection`, `table_encode_labels`)의 데이터 소유자와 갱신 조건을 설계 메모에 적는다. 글꼴 캐시, 예정 명령 캐시, 인코딩 표시 상태는 갱신 조건을 각각 확인하고, 같은 상태를 여러 곳에서 갱신하거나 변경이 반복해서 함께 일어나는 모듈만 통합 후보로 삼는다. `data()`의 캐시 직접 조회와 조회 시 계산 경로는 0절 규칙 3, 5를 적용한다.
    - 재편 전에 정렬, 그룹, 필터, 열 배치 저장, 미리 보기가 `VideoEvaluation`의 어떤 필드와 식별자에 의존하는지 확인한다. 평가 행에 종속된 계산과 다른 행에도 적용할 수 있는 동작의 경계를 설계 메모에 남겨 `3-1b`, `3-1c`와 `encode-history` `2-0`에서 사용한다. 기록 표 구현과 최종 재사용 범위 결정은 `encode-history`에 둔다.
  - `3-1b` (`src/gui/table/`, 뷰): `video_table_view.py`(1000줄, 90메서드, 31필드)를 OOP 재편(`paint()` 핫 패스의 셀 단위 임시 할당 방지, 800줄 안팎 참고)하고 `table_drag`, `table_overlay_layout`의 상태와 변경 경계를 검토한다.
  - `3-1c` (`src/gui/table/`, 그룹 프록시): `table_grouping.py`(980줄)를 OOP 재편(800줄 안팎 참고)한다. `group_collapse_state`와 `table_grouping_coordinator`의 갱신 책임을 대조해 통합 여부를 정하고, `gui/table/`에 남은 경고 후보의 독립 책임을 확인한다.
  - `3-2a` (`src/gui/`): `main_window.py`(999줄, 79메서드, 30필드, 42임포트, 체인 9건)에서 조립(Composition Root)과 런타임 창 동작을 분리하고 좁은 `Protocol`과 `pyqtSignal` 적용, `window_layout.py::build_menu_callbacks`(31인자)를 묶음 객체로 정리, `main_window_menu_wiring`(18), `chip_filter_sync`(41), `log_file`(27) 흡수.
  - `3-2b` (`src/gui/widgets/`): `filter_bar.py`(974줄, `__init__` 199줄)를 단계 메서드와 필터 상태 객체로 분리.
  - `3-3` (`src/gui/controllers/`): `session_controller.py`(995줄, 51메서드, 29임포트, 체인 4건)에서 로드/복원, 재평가, 상태 영속화를 협력 객체로 분리하며 `reevaluation_progress`(66), `view_persistence`(75) 통합, 미실행 예외 4건과 유일하게 남은 불안정 함수 `SessionCoordinator.flush_pending_selection`(`nondeterministic_functions` 1건)을 결정적 테스트로 해소.
- **4단계: 구조 위생 (`4-4a`~`4-4b`). `4-1a`~`4-3b`는 보류하며, 해당 파일을 고치게 될 때 아래 설계를 그 작업 앞 단계로 실행**
  - `4-1a` (`src/gui/preview/`): `video_preview_window.py`(999줄, `__init__` 171줄/25인자 -> Parameter Object와 단계 분리), `preview_modes.__init__`(18인자) 정리, `preview_keys.py::_run`(중첩 14단계) 분해.
  - `4-1b` (`src/gui/settings/`): `settings_dialog.py`(997줄, 체인 5건) OOP 재편 및 `settings_form_fields.py`(17줄) 흡수.
  - `4-1c` (`src/gui/controllers/`): `frame_analysis_controller.py`(994줄, 47메서드, 25필드, 체인 9건, `frame_review_flags` 53줄 흡수)와 `data_cleanup_controller.py`(694줄, 디미터 체인 10건 1위 -> 화면 조립과 서비스 위임 분리) 재편.
  - `4-2a` (`src/service/`): `analysis_store.py`(981줄, 39메서드)와 `frame_analysis_store.py`(998줄, 33메서드)를 **SQLite 연결/트랜잭션 소유자 + 도메인별 Repository 조합**으로 분리(특성화 테스트 선행 고정).
  - `4-2b` (`src/service/encode/`): `sample_tuner_service.py`(995줄, 15~18인자 4개 -> 요청/옵션 `dataclass` 도입) OOP 재편.
  - `4-3a` (`src/gui/compare/`, `src/gui/dialogs/`): `frame_compare_canvas.py`(986줄)와 `exception_rules_dialog.py`(978줄) 재편.
  - `4-3b` (`src/core/analysis/`, `src/core/evaluation/`): `frame_analysis.py`(962줄, 픽셀/프레임 내부 루프 성능 가드 유지)와 `frame_analysis_runner.py::analyze_frames`(247줄/22인자) 분해 및 `reanalysis_display.py`(12줄) 흡수.
  - `4-4a` (역참조/설정/주석/상수 정리, 동작 불변): `exception_rule_row.py::_schedule_focus`의 `QTimer.singleShot` -> `call_later` 정리, `core/messages.py -> core/analysis/storage_probe.py` 역참조 해소, `core/config.py`(화이트리스트 경고) 해소, `REFERENCE_OUTPUT_TARGET_KBPS`(1500) 중복 단일화, `TODO.md` 7절 `6b` 낡은 주석/중복 정의 8건(`P4-A-D1`~`D3`, `X1-b-D6`, `X4-b-D6`, `X4-c-D5`, `X4-c-D7`, `X4-a-DD2`) 정리.
  - `4-4b` (죽은 코드/미사용 자산 제거, 동작 불변): `TODO.md` 6.4절/7절 미사용 메서드(`get_rotate_type`, `register_numeric_bucket_builder`, `log_history`, `effective_headers`, `SummaryReport.unmeasured_keyframe_count`, `VideoClassifierService.registry`/`invalidate_cache` 점검), `6b` 미사용 코드/자산(`compare_natural_order`/`compare_natural_tokens`, `on_frame_analysis_selected`/`all`, `CARD_BORDER_PX`, `btn_clear_col_filters`/`set_column_filter_count`, 미사용 팔레트 토큰 6종, 미참조 SVG, `PendingQueueList._palette`) 일괄 정리.

### 4.4 대청소 마무리: 모듈 크기, 건강 게이트 보강 (`4-5a`~`4-5d`, 결정 D10~D12)

대청소 마무리 단계에서 현행 기준의 실측 근거를 반영해 게이트의 오탐, 비가시성, 복잡도 및 패키지 순환 사각지대를 보완한다.

- **기준 유지 근거(결정 D10, D11, 실측은 `MEASUREMENTS.md` 3.11)**:
  - **물리 줄 수 유지**: `#` 전용 주석을 빼도 500줄, 1000줄 경계의 판정이 바뀌지 않고, 독스트링과 빈 줄까지 빼면 1000줄 상한이 크게 풀려 책임 비대화를 막기 어렵다.
  - **파편 기준 `80줄 미만 / 호출자 1곳 이하` 유지(`200/1`, `200/3` 기각)**: 기준을 강화하면 늘어나는 경고가 표본에서 대부분 오탐이었다. 현행 기준을 유지하되 명백한 도구/계층 오탐 4건(`main_window.py`, `encode_fingerprint.py`, `encode_progress_run.py`, `encode_previous_discard.py`)만 제거한다.

1. **`scripts/verify_module_size.py` 파편 판정 보정 (`4-5a`, 워커 + 검토 담당 `AGENTS.md`, Sonnet, D11)**:
   - 적용 파일: `scripts/verify_module_size.py`, `tests/tools/test_module_size.py`, `AGENTS.md` 1절(검토 담당 편집).
   - 변경 내용:
     - `collect_src_importers`가 `__init__.py`를 무조건 건너뛰지 않도록 고쳐, 단순 최상위 재수출이 아닌 **함수/클래스 본문과 실행 문장 안의 사용**(예: `src/gui/__init__.py::run_gui`의 `MainWindow`, `resolve_developer_mode` 등)은 호출자로 집계한다.
     - `find_fragment_warnings`에서 `callers == 1`일 때 호출자와 대상의 최상위 계층(`src/<계층>`)이 다르면 3계층 단방향 분리 경계이므로 미세 파편 경고에서 제외한다.
     - `AGENTS.md` 1절 파편 판정 문장을 `80줄 미만이면서 같은 계층 내 호출자 1곳 이하` 기준으로 동기화한다.
     - `tests/tools/test_module_size.py`에 `__init__.py` 본문/실행문 호출 집계와 계층 교차 단일 호출자 제외 테스트를 추가한다.
   - 통과 기준: `src/gui/main_window.py` 호출자 0곳 오탐과 계층 교차 단일 호출자 3건 오탐(`encode_fingerprint.py`, `encode_progress_run.py`, `encode_previous_discard.py`)이 경고에서 사라지고(15건 -> 11건), 신규 단위 테스트와 기존 모듈 크기 검사가 통과한다.
   - 순서: `4-4b` 이후 진행 가능하며 `4-5b`보다 먼저 끝낸다(`4-5b`가 보정된 파편 집계를 재사용).

2. **`scripts/check_meta_reminders.py` 모듈 크기 증분 알림 (`4-5b`, 워커, Sonnet, D6, D12)**:
   - 적용 파일: `scripts/check_meta_reminders.py`, `tests/tools/test_check_meta_reminders.py` (`scripts/check_runner.py` 1000줄 상한은 건드리지 않음).
   - 변경 내용: `check.ps1`은 `test_module_size.py`에서 `failures == []`(1000줄 하드 상한)만 검사해 500줄/파편/화이트리스트 +20% 경고를 출력하지 않는다. `collect_findings`에 작업 트리 변경 파일(`git status`) 기준 증분 알림(종료 코드 0 유지)을 추가한다: (가) 900줄 이상 신규 진입 또는 기존 900줄+ 파일의 20줄 이상 증가(소폭 수정 오탐 방지), (나) 변경/추가된 `src/` 파일의 신규 파편/미참조 경고 해당, (다) `exempt` 항목의 기록 줄 수 대비 +20% 초과.
   - 통과 기준: 기존 78건 전체 경고를 매번 출력하지 않고 변경 파일에만 1줄씩 안내하며, 어떤 실패에서도 종료 코드 0을 유지하고 `tests/tools/test_check_meta_reminders.py` 단위 테스트가 통과한다.
   - 순서: `4-5a` 완료 후 진행(`4-1a`~`4-3b`와 독립).

3. **Ruff `C901` 순환 복잡도 상한(`max-complexity = 18`) 도입 (`4-5c`, 워커, Sonnet, D12)**:
   - 적용 파일: `pyproject.toml`, 위반 5건 파일(`scripts/check_runner.py`, `src/core/encode/encode_eta_forecast.py`, `src/core/evaluation/exception_rules.py`, `src/service/classifier_service.py`), 필요 시 `.vscode/settings.json`(`AGENTS.md` 2절 동기화 확인).
   - 변경 내용: `[tool.ruff.lint]` `select`에 `"C901"`을 추가하고 `[tool.ruff.lint.mccabe]`에 `max-complexity = 18`을 설정한다(`PLR0913`, `PLR0915`는 오탐이 많아 미도입). `ruff check --no-fix --select C901 --config "lint.mccabe.max-complexity=18" src scripts` 직접 확인 결과 위반 5건(`_run_checks` 27, `_validate_expr_ast` 24, `_eval_expr_ast` 24, `forecast_finish` 23, `_resolve_frame_cache_for` 23; 참고로 15 기준은 현재 10건)을 각각 분해하거나 정당한 다분기 파서/디스패처(`_validate_expr_ast`, `_eval_expr_ast` 등)에는 `# noqa: C901`과 한국어 사유 주석을 붙인다(`scripts/check_runner.py`는 1000줄 상한이므로 줄 수를 넘기지 않게 분해하거나 같은 줄에 예외를 둔다).
   - 통과 기준: `ruff check`가 `C901` 포함 `0 errors`로 통과하고, 리팩터링한 함수들의 기존 테스트와 동작 불변이 유지된다.
   - 순서: `4-4b` 이후 진행하되 `encode_eta_forecast.py`를 건드리므로 `encode-eta-accuracy`와 충돌이 없는 시점 및 진행 중인 `4-1a`~`4-3b` 브랜치 정리 뒤(또는 단일 작업에서 `pyproject.toml`과 5건 정리를 함께 병합)에 실행한다.

4. **`tests/tools/test_architecture.py` `service/` 하위 패키지 무순환 검사 (`4-5d`, 워커, Sonnet, D12)**:
   - 적용 파일: `tests/tools/test_architecture.py`.
   - 변경 내용: `TestPackageLayout`에 `test_service_packages_have_no_import_cycles`를 추가해 `service/` 하위 패키지(`encode`, `frame_analysis` 등) 간 임포트 순환을 `_find_cycle`로 검사한다(현재 코드 실측 순환 0건).
   - 통과 기준: `tests/tools/test_architecture.py`가 통과하고 인위적 순환 테스트 케이스 또는 실제 패키지 그래프에서 순환 0건을 확인한다.
   - 순서: `1-4` 완료 이후(`4-4b` 뒤) 독립 실행 가능하며 `4-2a`/`4-2b`와 병렬 또는 선행 적용 가능하다.

---

## 5. 범위 밖과 리스크

### 5.1 하지 않을 것 (범위 밖과 후속 트랙)

- **`size_estimator` 크기 보정 계수 중복 곱셈 정리(`E3-4a` 카드 3번)**: 수치가 같고 구조만 바뀌는 작업이라 `video-engineering-policy`에서 보류한 항목이다. 현재 `calc_stream_bitrate_factor`는 계수를 항마다 한 번만 곱하며 보관한 패치는 현재 코드에 적용되지 않는다. 동작 결함이 아니므로 제외하고 `TODO.md`에 선택 항목으로 둔다.
- **`service/designations_backup.py` 삭제**: 화면에 연결하지 않은 영상별 지정 백업/복원 기능이다. 화면 연결 또는 폐기는 `TODO.md`에서 따로 결정한다.
- **남은 900줄 이상 9개의 일괄 분할(`4-1a`~`4-3b`)**: 지금 막는 기능이 없어 보류하고 해당 파일을 고칠 때 진행한다.
- **UI 기능 추가, 문구 개편, 디자인 변경**: `encode-history` 등 기능 계획의 몫이다.
- **`TODO.md` 6.5절 인메모리 캐시 개편 (결정 D5)**: 전역 `CacheRegistry` 제거, 단일 폴더 통합 스냅샷 전환, 0-I/O 재평가는 본 대청소 완료 후 별도 계획으로 분리한다.
- **`gui/controllers/`의 도메인 폴더 이동 (결정 D4)**: `encode_coordinator`와 `frame_compare_controller`가 `gui/controllers`/`gui/preview`와 순환을 만들므로 1단계에서 이동하지 않는다.
- **최상위(바깥 1단) 도메인 전환 및 풀 헥사고날(`adapters/inbound`, `adapters/outbound`) 개편**: 순수 3계층(`core`/`service`/`gui`)을 유지하고 외부 I/O와 거대 UI 경계에만 `Protocol`/DI를 선별 적용한다(결정 R4, R5).
- **부품 종류별 2단계 서브폴더(`widgets/`, `helpers/`, `models/` 등)**: 도메인 안 역할 논쟁 재발 방지를 위해 금지한다(결정 R4).
- **코드 연계 용어 카탈로그와 다국어 지원(후속 계획 `terminology-i18n-catalog`)**: 대청소 완료 후 별도 계획으로 분리하되 2~4단계에서 i18n-ready 경계를 지킨다(결정 R8, `TODO.md` 5절).
- **간헐 실패 청소(`flaky-sweep`)와 무관 모듈 커버리지 소탕**, **`encode_eta_forecast.py`(687줄) 삭제**(`encode-eta-accuracy` 연결 대기), **`scripts/` 하위 폴더 재편**(결정 D6), **`sync_docs.py` 자동 생성기**(결정 D2, 필요 시 추후 선택 도입).
- **모듈 건강 보류 항목 (결정 D12, 2026-12-14)**: OOP 결합도 지표 감시(메서드 수, `__init__` 필드 수, `src` Fan-Out, 디미터 체인), Git 핫스팟 리포트 스크립트(`report_module_health.py` 등), `tests/`의 비공개(`_`) 접근 감시는 이번 대청소에서 도입하지 않고 후속 계획 [`module-health-and-extensibility`](../../module-health-and-extensibility/PLAN.md)로 이관한다(잔여 `EncodeCoordinator` 분리, `C901` 심화, TODO 확장 축 OCP 경계 정비 포함).

### 5.2 리스크와 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| `scripts/check_runner.py` 1000줄 포화 | `0-4b` 1줄 추가 시 `test_module_size` 실패 | `check_runner.py`는 건드리지 않고 `test_metadata_sync.py`와 별도 `check_meta_reminders.py`(`check.ps1` 호출)로 분리(D6) |
| `0-2b` CUI/노트북 삭제 시 테스트/설정 누락 | GUI 테스트 14개+ 실패 또는 E2E 커버리지 유실 | `0-2a`에서 `VideoClassifier -> ClassifierSession` 이관과 `test_e2e_classifier.py` 이관을 먼저 분리해 검증 |
| `0-2c` `CuiConfig` 제거 시 기존 `data/config.json` 오류 | 업그레이드 시 설정 손상 오탐 | `state_codec.py`에서 구 `"cui"` 섹션 무시 회귀 테스트 고정 |
| `0-3b` `TERMINOLOGY.md` 이동 시 참조 누락 | `test_metadata_sync`/스킬 검사 실패 | 테스트, 스킬, `AGENTS.md`/`REVIEW.md`/계획서, `src/` 주석 참조를 같은 단계에서 갱신 |
| `0-3b` 용어 통합 중 승인 용어 유실 | 승인 기록과 화면 문구 불일치 | 분리 전후 표 행과 승인 표기 대조 |
| 재편과 함께 테스트를 고쳐 회귀를 놓침 | 동작 변화가 게이트를 통과 | 0절 규칙 5, 6(전후 실동작 비교, 테스트 선행 전환, 단언 유지) |
| 브리지 금지 파일(`TODO.md`, 예외 JSON) 수정이 커밋에서 빠짐 | 워커 작업의 `check.ps1` 실패 | 예외 파일은 검토 담당이 작업 브랜치에서 커밋, `TODO.md` 경로는 착수 전에 정리(0절 규칙 4) |
| 파일 이동/삭제 뒤 문서의 옛 경로와 패키지 목록 | `test_metadata_sync`, `test_architecture` 실패 | 해당 워커가 `ARCHITECTURE.md`, `docs/terminology/`, `README.md`를 같은 작업에서 갱신(0절 규칙 4) |
| 1단계 대량 이동과 `encode-history` 브랜치 충돌 | 병합 충돌 | `encode-history` 0단계 병합 직후(진행 브랜치 없는 시점) 1단계를 연속 완료 |
| `gui/encode`, `gui/compare` 신설 시 패키지 순환 | `test_architecture` 실패 | `1-1`에서 `flow_layout`과 `compare_shortcut_pressed` 선행 분리, `gui/controllers/` 미이동(D4) |
| `service/frame_analysis` 신설 시 저장소 순환 | 패키지 간 순환 | `frame_override_rows.py`를 `service/` 직속 공용 계약으로 유지 |
| 이동과 로직 분리를 한 커밋에 섞음 | 감사/회귀 추적 난항 | 0절 규칙 4로 1단계(순수 이동)와 2~4단계(내부 재편)를 엄격히 분리 |
| 핫 패스(`data()`, 픽셀 루프) 과도한 객체 래핑이나 캐시 갱신 누락 | 스크롤/분석 성능 저하, 설정 변경 뒤 표시와 정렬 불일치 | 0절 규칙 3, 5의 조회 경로 보존, 설정 변경 직후 표시와 정렬 확인, `perf` 전후 비교 |

---

## 6. 단계

### 6.1 단계표

| 단계 | 내용 | 주체 | 상태 | 선행 | 근거 | 모델 | 기대 효과 |
|---|---|---|---|---|---|---|---|
| `0-0` | 밀린 정기 통합 리뷰(`d0730ce..HEAD`)와 high/medium 수정 병합 | 검토 + 워커(수정) | `완료` | - | 4.1절 0항, D7 | Opus | 리팩터링 전 결함 정리와 기준선 확보 |
| `0-1` | `test_metadata_sync.py` 전 파일/심볼 수동 강제 해제 + `verify_test_coverage.py` 1:1 파일 강제 폐지 및 `baseline_total` 재산정 | 워커 + 검토(예외 파일) | `완료` | `0-0`, `AGENTS.md` 3.2절 수정 | 4.1절 1항, D2, D3 | Sonnet | 이동/재편 마찰 해소, `modules_without_test` 43건 형식 부채 제거 |
| `0-2a` | 비-CUI 테스트 14개+와 `measure_threshold_change.py`의 `VideoClassifier -> ClassifierSession` 이관 + `test_e2e_classifier.py` -> `tests/service/` 이관 | 워커 | `완료` | `0-1` | 4.1절 2항, R5 | Sonnet | CUI 삭제 전 E2E/GUI 테스트 안전 분리 |
| `0-2b` | CUI(`src/cui/**`, `tests/cui/**`)와 Jupyter 노트북(`classifier.py`, `from src import *`, 템플릿, `tabulate`, `_sandbox` 가드) 본체 삭제, 순수 3계층 `test_architecture.py` 전환, 관련 문서 갱신 | 워커 + 검토(`TODO`, 예외 파일) | `완료` | `0-2a`, `AGENTS.md` 1, 5절 수정 | 4.1절 3항, R5 | Sonnet | 노트북 족쇄 제거, 예외 9건 소멸, 순수 3계층 확정 |
| `0-2c` | `CuiConfig`, `build_console_card`, `data_cleanup_controller` `state.cui` 정리와 구 `config.json` `"cui"` 무시 테스트 | 워커 | `완료` | `0-2b` | 4.1절 4항, R5 | Sonnet | CUI 설정 흔적 제거 |
| `0-3a` | `ARCHITECTURE.md` 6절 20KB 청사진 재구성 + `README.md`/`docs/USER_GUIDE.md` 분리 + `TODO.md` `6b` 체크리스트 -> `docs/QA_CHECKLIST.md` 분리 | 검토 + 워커(테스트) | `완료` | `0-2c` | 4.1절 5항, D2, R8 | Neon high | 3계층 확정 구조 기준 1회 작성, 상시 문서 20KB 이하 경량화 |
| `0-3b` | `TERMINOLOGY.md` -> `docs/terminology/` 5개 도메인 분리 + 폐기어 2단 분리 + 참조처(`test_metadata_sync`, 스킬, 문서, 주석) 갱신 | 검토 + 워커(테스트) | `완료` | `0-3a` | 4.1절 6항, R8 | Sonnet | 134KB 용어집 5개 도메인 1회 읽기 확보, 폐기어 관리 단순화 |
| `0-4a` | `AGENTS.md`/`REVIEW.md`/`sync` 및 `refactor` 스킬 규칙 정립과 사본 동기화(3계층, 1:1 규칙과 `frozen` 제거, 900줄 선제 검토, 파편 판정, `TODO` 동기화) | 검토 | `완료` | `0-3a` | 4.1절 7항, R1, R4 | Opus | 전역 규칙과 스킬의 후보 선정 일치 |
| `0-4b` | `verify_module_size.py` 파편/미참조 소프트 경고 + `test_metadata_sync.py` `INDEX-PLAN` 일치/문서 크기/벽돌 줄 검사 + `check_meta_reminders.py`(`check.ps1` 호출, `check_runner.py` 비수정) 구축 | 워커 | `완료` | `0-4a` | 4.1절 8항, R1, R8, D2, D6 | Sonnet | 파편/문서 노후화 자동 감지 체계 확립(1000줄 상한 준수) |
| `1-1` | `src/gui/encode/` 신설 (`encode_*` 16개 + `widgets` 2개 이동, `flow_layout`과 `compare_shortcut_pressed` 공용 분리) | 워커 | `완료` | `0-4b` | 4.2절 1항, D4, R7 | Sonnet | 인코딩 GUI 영역 독립, `gui/dialogs/` 1차 경량화 |
| `1-2` | `src/gui/compare/` 신설 (`frame_compare_*` 12개 이동) 및 `gui/widgets/`의 `preview` 전용 3개 -> `gui/preview/` 이동 | 워커 | `완료` | `1-1` | 4.2절 2항, D4, R7 | Sonnet | `gui/dialogs/` 11개로 정체성 회복, `preview -> dialogs` 의존 0건 |
| `1-3` | `service/sample_tuner_*` 2개 -> `service/encode/`, `core/encode_fingerprint` -> `core/encode/` 이동 | 워커 | `완료` | `0-4b` | 4.2절 3항 | Sonnet | 인코딩 서비스/코어 오배치 해소 |
| `1-4` | `src/service/frame_analysis/` 신설 (`frame_*` 6개 이동, `frame_override_rows.py` 직속 유지, `gui/controllers/` 미이동) | 워커 | `완료` | `1-3` | 4.2절 4항, D4, R4, R7 | Sonnet | `service/` 직속 22개 -> 14개 경량화, 순환 0건 |
| `2-1a` | `encode_progress_window.py`(999) OOP 재편 및 `encode_progress_banner` 등 조각 검토 | 워커 | `완료` | `1-1`~`1-4` | 4.3절, R2, R3, R6 | Sonnet | 진행 창 여유 확보 |
| `2-1b` | `encode_summary_view.py`(954) OOP 재편 | 워커 | `완료` | `2-1a`, `encode-history` `1-2` 시안 확정 | 4.3절, R2, R3, R6 | Sonnet | `encode-history` 1단계 착수 길 확보 |
| `2-2` | `encode_service.py`(969) OOP 재편, 공유 경로 예약/영상별 중단 감시/파일 배치와 복구 경계 확인 | 워커 | `완료` | `1-1`~`1-4` | 4.3절, R2, R3 | Sonnet | 인코딩 서비스 여유 확보와 실행 상태 수명 보존 |
| 1차 체크포인트 | `encode-history` 1단계와 대청소 3단계 착수 순서 기록 | 검토 | `완료` | `2-1a`, `2-1b`, `2-2` 모두 병합 | 6.2절, D1 | - | 다음 착수 조건 확정 |
| `3-1a` | `table_model.py`(987) OOP 재편, 전용 모듈의 갱신 조건과 `VideoEvaluation` 의존성 설계 검토 | 워커 | `완료` | 1차 체크포인트에서 3단계 착수 결정 | 4.3절, R2, R3, R7 | Opus 설계 + Sonnet | 갱신 경계와 표 재사용 범위의 근거 확보 |
| `3-1b` | `video_table_view.py`(1000) OOP 재편, `table_drag`와 `table_overlay_layout` 경계 검토 | 워커 | `완료` | `3-1a` | 4.3절, R2, R3, R6, R7 | Opus 설계 + Sonnet | 뷰 한계 해소와 전용 모듈 응집도 확인 |
| `3-1c` | `table_grouping.py`(980) OOP 재편, 그룹 접힘 상태와 조율자의 갱신 책임 검토 | 워커 | `완료` | `3-1b` | 4.3절, R2, R3, R7 | Sonnet | 그룹 프록시 한계 해소와 남은 후보 판정 |
| `3-2a` | `main_window.py`(999) OOP 재편, `build_menu_callbacks`(31인자) 정리 및 배선 파편 3개 흡수 | 워커 | `완료` | `1-1`, `3-1c` | 4.3절, R2, R3, R6 | Sonnet | 메인 창 여유 확보와 Fan-Out 감축 |
| `3-2b` | `filter_bar.py`(974) 단계 메서드와 필터 상태 객체 분리 | 워커 | `완료` | `3-2a` | 4.3절, R2, R3, R6 | Sonnet | 필터 바 여유 확보 |
| `3-3` | `session_controller.py`(995) OOP 재편, `reevaluation_progress`/`view_persistence` 통합, 미실행 예외 4건 + `flush_pending_selection` 해소 | 워커 | `완료` | `1-4`, `3-2b` | 4.3절, R2, R3 | Sonnet | `encode-history` 2-0/2단계 길 확보, `nondeterministic_functions` 0건 (2차 체크포인트) |
| `4-1a` | `video_preview_window.py`(999, 25인자), `preview_modes.__init__`(18인자), `preview_keys._run`(중첩 14단계) OOP 재편 | 워커 | `완료` | `1-2` | 4.3절, R2, R3, R6 | Sonnet | 미리 보기 창 한계/인자/중첩 해소 |
| `4-1b` | `settings_dialog.py`(997, 체인 5건) OOP 재편 및 `settings_form_fields`(17줄) 흡수 | 워커 | `완료` | `1-2` | 4.3절, R2, R3, R6 | Sonnet | 설정 대화상자 한계 해소 |
| `4-1c` | `frame_analysis_controller.py`(994, `frame_review_flags` 흡수) 및 `data_cleanup_controller.py`(694, 체인 10건) OOP 재편 | 워커 | `완료` | `1-4` | 4.3절, R2, R3, R6 | Sonnet | 화질 분석/데이터 정리 컨트롤러 한계와 디미터 체인 해소 |
| `4-2a` | `analysis_store.py`(981), `frame_analysis_store.py`(998) 연결/트랜잭션 + 도메인 Repository 조합 재편 | 워커 | `완료` | `1-4` | 4.3절, R2, R3 | Opus 설계 + Sonnet | 서비스 SQLite 저장소 2개 한계 해소 |
| `4-2b` | `sample_tuner_service.py`(995, 15~18인자 4개) Parameter Object 도입 및 OOP 재편 | 워커 | `완료` | `1-3` | 4.3절, R2, R3 | Sonnet | 튜너 서비스 한계와 과다 인자 해소 |
| `4-3a` | `frame_compare_canvas.py`(986), `exception_rules_dialog.py`(978) 재편 | 워커 | `완료` | `1-2` | 4.3절, R2, R3, R6 | Sonnet | 비교 캔버스/예외 규칙 창 한계 해소 |
| `4-3b` | `frame_analysis.py`(962, 픽셀 루프 가드 유지), `frame_analysis_runner.analyze_frames`(247줄/22인자) 분해 및 `reanalysis_display` 흡수 | 워커 | `완료` | `1-4` | 4.3절, R2, R3, R7 | Sonnet | 화질 분석 규칙 한계 해소 |
| `4-4a` | `core/messages.py` 역참조 해소, `core/config.py` 경고 해소, `REFERENCE_OUTPUT_TARGET_KBPS` 단일화, `exception_rule_row` `call_later`, `6b` 낡은 주석/중복 정의 8건 정리 | 워커 | `완료` | `1-4`, `0-2c` | 4.3절 | Sonnet | 역참조/설정 경고/중복 정의 일괄 종료 |
| `4-4b` | `TODO.md` 6.4/7절 미사용 메서드, `6b` 미사용 코드/팔레트/SVG 일괄 제거 | 워커 | `완료` | `4-4a` | 4.3절 | Sonnet | 죽은 코드와 미사용 자산 일괄 종료 |
| `4-5a` | `verify_module_size.py` `__init__.py` 본문/실행문 호출 집계 및 계층 교차 단일 호출자 제외, `AGENTS.md` 1절 동기화, 테스트 추가 | 워커 + 검토(`AGENTS.md`) | `완료` | `4-4b` | 4.4절 1항, D10, D11 | Sonnet | 파편/미참조 오탐 4건 해소 |
| `4-5b` | `check_meta_reminders.py` 변경 파일 기준 모듈 크기/파편 증분 알림(종료 코드 0) 및 테스트 추가 | 워커 | `완료` | `4-5a` | 4.4절 2항, D6, D12 | Sonnet | `check.ps1`에서 신규 비대화/파편 가시화 |
| `4-5c` | Ruff `C901` `max-complexity = 18` 도입(`pyproject.toml`) 및 위반 5건 분해 또는 `# noqa: C901` 사유 주석 정리 | 워커 | `완료` | `4-4b` | 4.4절 3항, D12 | Sonnet | 줄 수 외 단일 함수 복잡도 상한 확보 |
| `4-5d` | `tests/tools/test_architecture.py`에 `service/` 하위 패키지 무순환 검사(`test_service_packages_have_no_import_cycles`) 추가 | 워커 | `완료` | `1-4` | 4.4절 4항, D12 | Sonnet | `service/` 패키지 경계 순환 예방 |

### 6.2 다음 순서

1. `0-0` -> `0-1` -> `0-2a` -> `0-2b` -> `0-2c` -> `0-3a` -> `0-4a` -> `0-4b` 순으로 진행. `0-3b`는 `0-3a` 뒤 아무 때나.
2. `1-1`~`1-4` 순수 패키지 이동을 연속 병합.
3. `2-1a`, `2-1b`, `2-2` 모두 병합한 뒤 **1차 체크포인트**를 진행한다(D1). `encode-history` 1단계 구현과 대청소 3단계 중 먼저 착수할 쪽을 8절에 기록한다. 각 계획의 첫 구현은 해당 작업의 착수 결정이 기록된 뒤 시작한다. `encode-history` `1-2` 시안은 `2-1b`의 선행 작업으로 먼저 확정한다.
4. `3-1a`~`3-3` 완료 시점(**2차 체크포인트**): `encode-history` 2-0 조사 잠금 해제.
5. `4-4a`~`4-4b` 완료 후 보류 해제된 `4-1a`~`4-3b`와 마무리 `4-5a`~`4-5d`를 진행한다. `4-5a` -> `4-5b` 순서와 `4-5d`는 `4-1a`~`4-3b`와 독립 진행 가능하며, `4-5c`는 진행 중인 `4-1a`~`4-3b` 및 `encode-eta-accuracy` 충돌이 없는 시점에 `pyproject.toml` 변경과 5건 정리를 같은 작업에서 일괄 병합한다. 모든 마무리 완료 후 정기 통합 리뷰(`REVIEW.md` 8절) 1회로 전체 구조 건전성을 검증해 `done/`으로 마감한 뒤 후속 계획 [`module-health-and-extensibility`](../../module-health-and-extensibility/PLAN.md)를 착수한다.

### 6.3 소단계 브리프 작성 지침

- GUI와 `2-2` 브리프를 보내기 전에 0절 규칙 5의 전 상태 기록과 규칙 6의 테스트 선행 전환이 필요한지 먼저 확인한다.
- 각 소단계 착수 직전, 대상 파일의 최신 줄 수, 호출 그래프, OOP 지표(메서드/필드/임포트 수)를 다시 실측해 분리 경계와 주변 모듈의 유지 또는 통합 근거를 브리프에 적는다.
- `3-1a`/`3-1b`(`gui/table/`)와 `4-2a`(`analysis_store`, `frame_analysis_store`)처럼 참조처가 10곳 이상인 허브는 구현 전에 특성화 테스트 고정과 인터페이스 설계 메모를 먼저 확인한다.

---

## 7. 수용 기준

### 전 단계 공통 조건

1. `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1` 오류와 필수 검사 스킵 없이 통과한다. 허용하는 소프트 경고는 모듈 크기, 미세 파편 후보, 미참조 모듈, 문서 크기, 긴 문단, 다중 H1이다. 기존 경고는 기준선과 대조하고, 새 경고는 원인을 확인해 정리하거나 독립 책임, 진입 경로 등 유지 근거를 완료 보고에 적은 뒤 병합을 판단한다. 그 밖의 경고는 해소한다.
2. `tests/tools/test_architecture.py`와 `tests/tools/test_metadata_sync.py` 통과(순수 3계층 방향, 1단계 깊이, `core` 영역 간 비임포트, `gui` 패키지 무순환, 문서 유령 경로 0건, `INDEX-PLAN` 일치).
3. 1단계~`4-4b`에서는 PyQt6 데스크톱 앱의 외부 동작, 설정 JSONC 직렬화(구 `"cui"` 섹션 포함 기존 `data/config.json` 무오류 로드), SQLite 스키마 불변 유지.
4. 2~4단계에서 새로 만들거나 통합한 모듈의 책임과 상태 수명을 확인한다. 80줄 미만과 단일 호출자는 0절의 검토 기준으로 사용한다.
5. **OOP 지표 개선 확인 (결정 R2)**: 2~4단계 완료 보고에 대상 거대 클래스(`MEASUREMENTS.md` 3.5 기준)의 **메서드 수, `__init__` 필드 수, `src` 임포트 수(Fan-Out) 전후 비교**를 기록해 상태와 책임의 실질 이관을 확인한다.
6. **세부 원칙, PyQt6 관용구, 핫 패스 가드, i18n-ready 준수 (결정 R3, R6, R7, R8)**: 인자 8개 이상 Parameter Object(`slots=True`), 100줄 초과 로직 메서드/깊은 중첩/`self.a.b.c.d` 체인 해소는 새로 분리한 코드에서 확인하고(D9), 허브 분리 전 특성화 테스트 고정, 전역 싱글턴 DI, GUI `pyqtSignal` 우선과 Qt 수명 정리, 0절의 조회 경로와 픽셀 내부 루프 보존, 신설 `__init__.py` 빈 파일 유지, 새 `core`/`service` 모듈 한국어 직결 지양을 확인한다.
7. **동작 유지 (결정 D8)**: 0절 규칙 5의 전후 비교 결과를 완료 보고에 적고, 규칙 6에 따라 바꾼 단언이 있으면 항목별로 적는다.

### 단계별 통과 조건

- **0단계 완료**(`0-3b` 제외): `0-0` 리뷰 기록과 high/medium 수정 병합, `test_metadata_sync.py` 수동 심볼 강제 해제, `verify_test_coverage.py` 전 함수 커버리지 유지 + `modules_without_test` 폐지 + `baseline_total` 재산정, CUI/노트북(`src/cui/`, `src/classifier.py`, `CuiConfig`, `build_console_card`, 노트북 템플릿, `requirements.txt` `tabulate`) 제거 및 GUI 테스트 `ClassifierSession` 이관/`test_e2e_session.py` 이관/구 `"cui"` 무시 회귀 테스트와 순수 3계층 `test_architecture.py` 통과, `ARCHITECTURE.md` 6절 30KB 이하 지도화, `README.md` 20KB 이하 + `docs/QA_CHECKLIST.md` 분리 완료, `AGENTS.md`/`REVIEW.md` 갱신, `verify_module_size.py` 파편/미참조 경고 + `INDEX-PLAN` 일치 + 문서 크기/벽돌 줄 경고 + `check_meta_reminders.py` 작동(`check_runner.py` 1000줄 상한 유지).
- **`0-3b` 완료**: `docs/terminology/` 도메인 분리, 승인 용어 유실 0건, 새 경로가 검사 대상에 포함.
- **1차 체크포인트 선결정(2026-12-14 사용자)**: `2-1a`, `2-1b` 병합 뒤 `encode-history` 1단계보다 대청소 3단계를 먼저 착수함
- **`2-1a` 완료(2026-12-14)**: 테스트 결합 해소 `b966a79`, 분리 `d4898f5`, 남은 정리 `12abeb8`. 진행 집계와 배치 플래그를 `EncodeProgressState`로 옮김. 분리 전후 진행 창 화면 차이 없음. 감사 지적은 낮음만 있었고 `Mapping` 속성이 내부 dict를 그대로 돌려주는 1건은 호출처가 읽기만 해 두었음
- **`2-1b` 완료(2026-12-14)**: `c14ae4c`. 브리핑 카드와 성적 카드를 협력 위젯으로 분리, 분리 전후 16장 화면 차이 없음, 감사 지적 없음
- **2단계 검증 중 간헐 실패(2026-12-14)**: `main` 검증에서 테스트 2건 실패와 `test_menu_encode`의 `test_window_shortcut_opens_the_window_while_running` 네이티브 접근 위반이 한 번 났고 재실행에서 통과함. 두 테스트는 간헐 실패 장부에 기록됨. 접근 위반은 장부에 없으므로 다시 나면 조사함
- **`3-1a` 착수(2026-12-14)**: 설계는 Neon high. 네 단계(테스트 결합 해소, 행 저장소 `TableRowStore` 분리와 `table_sort_keys` 흡수, 셀 표현 `TableCellVisuals` 분리와 `table_cell_fonts` 흡수, `table_encode_changes` 병합). `planned_commands`는 무효화 수명이 달라 유지. 1단계 병합 `3d99319`
- **`3-1a` 완료(2026-12-14)**: `3d99319`, `4cbd777`, `7c98ecd`, `acafe0d`. `VideoTableModel`은 987줄에서 786줄, 메서드 78개에서 63개, `__init__` 필드 26개에서 10개, `src` 임포트 모듈 27개에서 21개. 설계 예상(메서드 55개, 임포트 13개 안팎)에는 못 미침. 합성 5,000행의 조회, 정렬, 설정 변경, 묶기, 검색, 배치 갱신 출력 14종이 전후 동일하고 시간 차이는 7% 이내. 다크와 라이트 표 화면 14장이 픽셀 단위로 동일. 의존성과 유지/통합 근거는 `EVAL_DEPENDENCIES.md`
- **네이티브 접근 위반 재발(2026-12-14)**: `3-1a` 마지막 병합의 `main` 검증에서 `test_crop_overlay`의 `CropButtonTests.setUp`(`processEvents`)이 샤드를 종료시켰고 재실행은 통과. 앞서 `test_menu_encode`에서 난 것과 같은 종류라 원인을 조사함
- **접근 위반 원인 확인(2026-12-14)**: 테스트 전용. `unittest.TestCase` 기반 테스트가 부모 없는 `VideoTableView`를 닫기만 해 순환 참조로 남고, 이후 다른 테스트의 작업 스레드에서 GC가 돌면 Qt 객체가 반쯤 해제되어 다음 `processEvents`에서 종료됨. 앱의 표 뷰는 메인 창이 소유해 해당 없음. 해당 테스트를 `GuiTestCase` 기반으로 옮김
- **`3-1b` 착수(2026-12-14)**: 설계는 Neon high(원문은 브리지 `queue/refs/3-1b-design.md`). 다섯 단계(테스트 결합 해소, 오버레이/끌기/경로 조회 협력 객체, 데이터 정리 컨트롤러의 비공개 접근 해소, 열 폭 컨트롤러 `table_column_widths` 분리, 선택 이력 `SelectionHistory` 분리). 1단계 병합 `8bfefe0`
- **`3-1b` 완료(2026-12-14)**: `8bfefe0`, `4d72524`, `ae0c977`, `cca20a5`, `3602582`, `5cc9c2f`. `VideoTableView`는 1,000줄에서 786줄, `__init__` 필드 34개에서 20개, 메서드 90개에서 87개(설계 예상 83개 안팎에는 못 미침). `table_drag`, `table_overlay_layout`의 파편 경고 해소. 합성 5,000행의 적재, 크기 변경, 열 숨김, 선택 이력, 스크롤, 정렬/묶기/검색, 경로 조회, 다시 그리기 출력이 전후 동일하고 시간 차이는 오차 범위. 다크와 라이트 표 화면 14장 동일. 감사 지적 중 낮음 4건(열 폭 컨트롤러의 초기화 창, 모듈 상수 직접 참조, 공개 메서드를 거치지 않는 내부 호출, 형식 전용 실행 임포트)은 현재 호출자에게 영향이 없어 두었음
- **`3-1b` 정기 리뷰(2026-12-14)**: 선택 복원 중 파일명 조회가 누적되는 성능 회귀(복원 행 수의 제곱)와 끌기 순서 차이를 확인해 `5cc9c2f`로 수정. 단계별 감사와 전체 검증은 둘 다 잡지 못했고 전후 시간 측정이 끝나지 않아 드러남
- **`3-1c` 완료(2026-12-14)**: 설계는 Astra high(원문은 브리지 `queue/refs/3-1c-design.md`). `6eba09f`, `0cf688b`, `8bca705`, `10b4c94`. `table_grouping`은 980줄에서 757줄. 그룹 행 상태는 Qt 비의존 `group_row_state`로, 머리글 델리게이트는 `group_header_delegate`로 분리하고, `group_collapse_state`는 `table_grouping_coordinator`에 합침. 다크와 라이트 묶기 화면 14장 동일. 합성 5,000행의 묶기, 정렬, 검색, 접기, 다시 적재 출력 14종이 전후 동일하고 시간 차이는 6% 이내. 검증 중 테스트 전용 네이티브 종료를 하나 더 확인함(부모 없는 `FilterTuningBar`를 남기는 `unittest.TestCase`, 앱은 해당 없음)
- **`3-2a` 완료(2026-12-14)**: 설계는 Astra high(원문은 브리지 `queue/refs/3-2a-design.md`). `6c1d273`, `bb78572`, `4fb258d`, `a6d14b8`, `2075ed3`, `ed86647`, `77fbc3a`. 앞의 두 커밋은 동작을 고정하는 테스트. `main_window.py`는 1,000줄에서 923줄, 메서드 79개에서 74개, `__init__` 필드 32개에서 30개, `src` 임포트 42줄에서 36줄. 설계 예상(760~830줄, 29필드)에는 못 미침. 조립은 `window_composition`(513줄, 소프트 경고), 외부 연결의 등록과 해제는 그 안의 `WindowBindings`가 담당. 메뉴 조립 인자 32개는 4개, 배선 파편 3개(`main_window_menu_wiring`, `chip_filter_sync`, `log_file`) 삭제. 다크와 라이트 메인 창, 메뉴, 설정 화면 20장이 픽셀 단위로 동일하고 창 생성과 종료 시간 차이는 측정 편차 범위. 설계와 다른 점: `MainWindowCallbacks`를 직접 만들지 않고 `WindowCallbackBindings`로 받음(직접 만들면 창의 임포트가 다시 늘어남), 시작 지연 호출 네 건은 창에 남김
- **`3-2b` 완료(2026-12-14)**: 설계는 Astra high(원문은 브리지 `queue/refs/3-2b-design.md`). `cf14957`, `c80dab6`, `350e4f6`, `68495f0`, `e066cb1`. 앞의 두 커밋은 테스트의 비공개 결합 해소와 동작 고정. `filter_bar.py`는 974줄에서 928줄, `__init__`은 199줄에서 약 50줄, 생성자 필드 53개에서 35개. 단계 메서드가 늘어 메서드 수는 63개에서 65개. 행 묶기 메뉴와 배지는 `row_group_menu.py`의 `RowGroupButton`(592줄 모듈, 소프트 경고), 집계와 예외 토큰은 같은 파일의 `_FilterBarState`가 담당. 상태 객체는 따로 나누면 호출자가 하나인 작은 모듈이 되므로 나누지 않음(감사 지적 기각). 줄 수 여유는 72줄로 작아, 이 파일에 기능을 더할 때 분할 여부를 다시 검토함. 다크와 라이트 필터 바와 메뉴 화면 32장이 픽셀 단위로 동일하고 생성, 폭 변경, 메뉴, 복원, 검색 지연 시간 차이는 측정 편차 범위
- **`3-3` 완료(2026-12-14)**: 설계는 Astra high(원문은 브리지 `queue/refs/3-3-design.md`). `fb51c7c`, `c8afc69`, `7c5b271`, `b11cccf`, `6883ff3`, `ca3a06f`. 앞의 두 커밋은 동작 고정 테스트. 재평가 요청, 저장, 로드 수명을 `session_reevaluation.py`, `session_persistence.py`, `session_load.py`로 나눔. `session_controller.py`는 995줄에서 548줄. 미실행 예외 4건과 불안정 함수 1건 해소. 합성 데이터의 다크/라이트 화면과 저장 기록은 전후 동일, 실행 시간 차이는 편차 안. 정기 통합 리뷰 낮음 4건은 `ca3a06f`로 수정. 실화면 확인은 브리지 사람 확인 항목
- **2차 체크포인트(2026-12-14)**: `3-1a`~`3-3` 병합이 끝나 `encode-history` `2-0` 조사의 선행 조건이 풀림. 착수 순서는 정하지 않았고 대청소는 `4-4a`, `4-4b`를 이어서 진행
- **`4-4a` 완료(2026-12-14)**: `3a56d08`, `40f6724`. `messages.py` 역참조 0건, 판정 기준값과 기준 비트레이트 정의 단일화. `config.py` 크기 경고는 분리하지 않고 기록을 갱신함. `X1-b-D6`은 고치지 않음: 공용 `transaction()`은 `COMMIT` 실패 때 `ROLLBACK`하지 않아 직접 쓴 블록과 동작이 달라짐
- **`4-4b` 완료(2026-12-14)**: `c517467`, `c81e4c1`. 테스트만 쓰던 메서드와 재수출, 콘솔 전용 헤더 필드, 보일 수 없던 열 필터 해제 버튼, 미사용 팔레트 토큰과 SVG를 제거. `invalidate_cache`는 데이터 정리 화면이 쓰므로 유지. 4단계 뒤 정기 통합 리뷰 낮음 3건 반영
- **보류 해제(2026-12-14 사용자)**: 계획을 열어 두고 `4-1a`~`4-3b`와 `X1-b-D6`을 모두 진행함. D1의 "큰 파일 분할은 보류"와 4.3절의 보류 문구는 이 결정으로 대체함
- **`0-4a`~`0-4b` 완료**: `refactor` 원본과 사본에서 `frozen` 의존을 없애고, 최초 소프트 경고 결과와 이후 추가 경고의 검토 기준을 기록한다.
- **1단계 완료**: `gui/dialogs/` 15개 이하(11개), `gui/preview -> gui/dialogs` 임포트 0건, `service/` 직속 15개 이하(14개), 오배치 파일 이동 완료, `gui/controllers/` 순환 없음, 신설 패키지 `__init__.py` 무재수출 유지.
- **2단계 완료**: `encode_progress_window.py`, `encode_summary_view.py`, `encode_service.py`의 OOP 지표 감소와 후속 기능을 덧댈 여유 확인(800줄 안팎 참고), `2-2`의 상태 수명과 파일 보존 조건 검증, 세 작업의 병합 확인.
- **3단계 완료**: `video_table_view.py`, `table_model.py`, `table_grouping.py`, `main_window.py`, `filter_bar.py`, `session_controller.py`의 OOP 지표 감소와 여유 확인(800줄 안팎 참고), `gui/table/`의 모듈별 상태와 갱신 조건 및 유지/통합 근거 기록, 평가 행 의존성 설계 메모 인계, 0절의 설정 변경과 성능 확인, `nondeterministic_functions` 0건.
- **4단계 완료**: `exception_rule_row.py` `call_later` 정리, `core/messages.py -> core/analysis` 역참조 0건, `core/config.py` 화이트리스트 경고 해소, `TODO.md` 6.4절/7절 죽은 코드와 `6b` 이관 잔여 반영(`designations_backup.py` 제외). 보류 해제한 `4-1a`~`4-3b`는 실행할 때 대상 파일의 OOP 지표 감소와 여유를 확인.
- **`4-5a`~`4-5d` 완료**: `verify_module_size.py` `__init__.py` 본문/실행문 호출 집계와 계층 교차 단일 호출자 제외(오탐 4건 해소, `AGENTS.md` 1절 동기화, 단위 테스트 통과), `check_meta_reminders.py` 변경 파일 증분 알림 추가(종료 코드 0, 단위 테스트 통과), Ruff `C901` `max-complexity = 18` 도입 및 위반 5건 정리(`ruff check` `0 errors`), `test_architecture.py` `service/` 하위 패키지 무순환 검사 통과.

---

## 8. 진행 기록

- **`0-0` 완료(2026-12-13)**: `d0730ce` ~ `1962076` 정기 통합 리뷰의 지적 28건 중 27건을 수정 병합하고 `G7`은 기각. 수정분 감사에서 확인한 6건은 `4cc5cb1`로 수정. 구간 기록은 `docs/plans/REVIEW_LOG.md`
- **`0-1` 완료(2026-12-13)**: `24621cc`. 모듈별 테스트 파일 강제와 `ARCHITECTURE.md` 모듈, 심볼 나열 강제를 해제하고 예외 기준선을 122건으로 재산정. `test_architecture.py::test_tests_mirror_source_packages`는 1:1 강제가 아니라 `tests/`의 폴더 구조 검사라 그대로 둠(4.1절 1항과 다름)
- **`0-2a` 완료(2026-12-13)**: `d810211`. 상태 파일 로드까지 같은 조립은 `tests/_session_helpers.py`가 맡고, E2E 검증은 `tests/service/test_e2e_session.py`로 이동. 파사드 전용 함수의 실행 검사는 `0-2b` 삭제 전까지 `tests/cui/test_classifier.py`에서 보충
- **`0-2b` 완료(2026-12-13)**: `9121b98`. 예외 소멸은 예상한 12건이 아니라 삭제 모듈 항목 9건. `requirements-notebook.txt`와 `tests/tools/test_presets_and_notebooks.py`도 삭제. 감사에서 나온 남은 항목: `format_duration_seconds`와 `ColumnLabelSpec`의 CUI 헤더 필드는 `4-4b`, 콘솔을 언급하는 주석은 `4-4a`/`4-4b`, `commit`, `refactor` 스킬의 `cui` 계층 문구는 `0-4a`. 패키지를 지우거나 옮긴 뒤 작업 트리에 `__pycache__`만 남은 폴더가 있으면 `test_architecture.py`의 계층 규칙 검사가 실패하므로 그 폴더를 지움(1단계 이동 때도 같음)
- **`0-2c` 완료(2026-12-13)**: `6eaf990`. 코어 설정 70개, 설정 창 72개 항목. 구 `"cui"` 섹션 무시는 `tests/core/settings/test_state_codec.py`가 고정. `DisplayConfig.duration_decimals`는 유지
- **`0-3a` 완료(2026-12-13)**: `ed43d5c`. 본문과 테스트는 Neon high, 검토는 Sol medium. `ARCHITECTURE.md` 132KB에서 24KB, `README.md` 52KB에서 14KB, 새 `docs/USER_GUIDE.md`(33KB), `docs/QA_CHECKLIST.md`. `ARCHITECTURE.md`는 목표 20KB를 넘지만 내용 보존을 위해 그대로 둠. `docs/plans/done/direct-encoding/`의 `TODO.md` 체크리스트 참조는 과거 기록이라 고치지 않음(`TODO.md`가 새 문서로 연결)
- **`0-4a` 완료(2026-12-13)**: `014f5e7`. 본문은 Neon high, 검토는 Sol medium. `frozen`은 규칙 문구만 지우고 `verify_module_size.py`의 지원 코드는 남김. `verify_hygiene.py`의 노트북 검사는 우발 커밋 차단용으로 남김. 2단계 하위 폴더를 실제로 쓰려면 `test_architecture.py`의 깊이 검사를 먼저 고쳐야 함
- **`0-4b` 완료(2026-12-13)**: `eb6486e`. 검토는 Neon medium(지적 8건 수정). `PLAN.md` 뼈대 검사는 양식 이전 계획서가 있어 넣지 않음. 문서 크기 예산은 테스트가 아니라 `check_meta_reminders.py`의 안내로 둠. 경고 기준선은 `MEASUREMENTS.md` 3.10
- **`1-1` 완료(2026-12-13)**: `d6a25c3`. 순수 이동 확인은 Neon medium. 비교 단축키 판별은 새 `src/gui/shortcut_keys.py`. 예외 파일에 옮긴 모듈 항목은 없었음. 브리지 커밋이 삭제를 스테이징하지 못해 훅에서 실패했고 검토 담당이 작업 트리에서 커밋함(2단계 이후 이동에서도 확인)
- **`1-2` 완료(2026-12-13)**: `4cd8382`, 의존 방향 문서 정정 `38c5ed5`. 순수 이동 확인은 Neon medium. 옮긴 위젯 3개는 `preview`만 쓰는 것을 확인. 예외 파일 갱신 없음
- **`1-3` 완료(2026-12-13)**: `0c579bb`. 순수 이동 확인은 Neon medium(구성도 지적 3건 정정). `sample_tuner_cache`의 로거 이름이 `src.service.encode.sample_tuner_cache`로 바뀌었고 이름에 기대는 설정은 없음
- **`1-4` 완료(2026-12-13)**: `06ba07e`. 순수 이동 확인은 Neon medium(구성도 지적 3건 정정). 캐시 버전과 저장 데이터는 모듈 이름에 기대지 않음. 1단계의 일괄 변환 뒤에는 `ARCHITECTURE.md`의 구성도와 의존 방향 열이 매번 어긋났으므로 이동 작업 뒤에는 실제 임포트와 대조함
- **`2-2` 완료(2026-12-13)**: 테스트 결합 해소 `ccc81b2`, 분리 `4ad7b7c`. 배치 제어, 항목 실행, 사후 게이트/배치를 상태와 함께 나눔. 인코딩 시나리오(트랙, 태그, 일시중지, 실패, 시험 미리 보기) 전후 판정 동일. 감사에서 낮음 1건(`test_encode_service.py`의 실패 항목 경로 예약 해제 테스트 설명이 배치 실패로 적힘)이 남아 다음 테스트 워커에서 고침. 테스트가 `item_executor`의 비공개 조정기에 한 단계 접근하는 부분은 남음
- **`0-3b` 시점(2026-12-13, 사용자 지시)**: 뒤로 더 미루지 않고 `2-2` 병합 직후 `2-1a`와 병렬로 착수
- **`0-3b` 완료(2026-12-13)**: 설계와 분리는 Neon high, 검토는 Sol medium(지적 6건 반영). `docs/terminology/` 5개 파일로 나누고 `TERMINOLOGY.md`를 삭제함. 도메인 파일 4개는 목표 25KB를 넘지만 승인 용어와 툴팁 원문을 보존해 30KB 경고선 안에 둠. 승인 용어 누락은 작성자 스크립트 비교에서 0건. 과거 기록의 옛 파일 이름 표기는 그대로 둠
- **정기 통합 리뷰(2026-12-13)**: `4cc5cb1` ~ `1dba918`, 지적 4건 처리. `4-4b` 몫 중 `format_duration_seconds`와 효과 없는 설정 `duration_decimals`를 앞당겨 제거(`8041230`, 코어 설정 69개). `0-2c` 기록의 `duration_decimals` 유지는 이것으로 대체함

- **`4-1a` 완료(2026-12-14)**: `17759aa`, `0ac7819`, `47d27d6`, `ee188bf`. `video_preview_window.py` 999줄에서 824줄, 메서드 63개에서 52개, `__init__` 필드 43개에서 18개, 생성 인자 25개에서 4개
- **`4-1b` 완료(2026-12-14)**: `8641778`, `9a36e80`. `settings_dialog.py` 997줄에서 766줄, 메서드 53개에서 42개, `src` 임포트 모듈 26개에서 16개. `__init__` 필드는 27개에서 28개
- **`4-1c` 완료(2026-12-14)**: `45a9a87`, `45ca17a`, `33252f5`, `dfb21c6`. `data_cleanup_controller.py` 684줄에서 325줄, 메서드 40개에서 10개. `frame_analysis_controller.py`는 994줄에서 954줄, 필드 25개에서 20개, 임포트 30개 그대로라 여유가 작아 이 파일에 기능을 더할 때 분할 여부를 다시 검토함
- **`4-2a` 완료(2026-12-14)**: `cae63a0`, `1eba378`, `fd7a5d9`, `505dd9a`, `fdd6f7b`, `4f2c8f6`, `35c2874`. 리뷰 수정 `4088873`, `95d382e`. `analysis_store.py` 981줄에서 274줄, `frame_analysis_store.py` 998줄에서 203줄. 위임 메서드가 남아 메서드 수 감소는 39개에서 35개, 33개에서 30개
- **`4-2b` 완료(2026-12-14)**: `e54f967`, `35d6f52`. `sample_tuner_service.py` 995줄에서 662줄
- **`4-3a` 완료(2026-12-14)**: `76115af`, `b74cd04`, `c337214`, `7b93b82`. `frame_compare_canvas.py` 986줄에서 828줄, `exception_rules_dialog.py` 978줄에서 884줄
- **`4-3b` 완료(2026-12-14)**: `c536daa`, `70a78e4`, `6b5879b`, `cfc374a`. `frame_analysis.py` 962줄에서 612줄, `frame_analysis_runner.py` 767줄에서 515줄, `analyze_frames` 247줄에서 73줄. `analyze_frames`의 인자 22개는 그대로 둠
- **`X1-b-D6` 완료(2026-12-14)**: `8832f4b`, `957263b`. 공용 `transaction()`이 `COMMIT` 실패 때 되돌리도록 고친 뒤 프레임 저장소의 직접 작성 블록을 옮김. `4-4a` 기록의 "고치지 않음"은 이것으로 대체함
- **`4-5a`~`4-5d` 완료(2026-12-14~15)**: `b1ffefb`, `a28a01e`, `573e1cb`, `034de2d`, `370ec68`. 파편 경고 15건에서 11건. 복잡도 위반 5건은 분해하지 않고 사유를 단 `noqa`로 둠(심화 정리는 `module-health-and-extensibility`)
- **보류 단계 동작 비교(2026-12-14, 기준 `c39d75e`)**: 여백 계산 출력이 같고 시간 비는 0.94~1.04, 분석 저장소와 프레임 저장소의 공개 호출 결과(스키마, 전체 행, 비우기, 손상본 보존) 303줄 동일(작업 기록 값 이동 경로는 실행하지 않음), 화면 24장 픽셀 단위 동일. 영상을 연 미리 보기처럼 자동 캡처로 확인하지 못한 화면은 브리지 사람 확인 항목
- **전체 검증(2026-12-15)**: `573e1cb`에서 통과(트리 `5ca6077471`, 함수 실행 예외 25건)
- **마감 정기 리뷰(2026-12-15)**: 검사 도구와 테스트 결함 6건 수정(`384ff89`와 후속 테스트 커밋), 3건 기각. 수정 뒤 전체 검증 통과(트리 `754a7a644d`). 2026-12-15 사용자 승인으로 `done/`에 마감

---

## 부록. 개정 이력

| 판 | 날짜 | 변경 내용 |
|---|---|---|
| v0.1~v0.8 | 2026-12-13 | 최초 초안(`698b79e` 실측) 및 결정 R0~R7(파편 감시 도구, OOP 4원칙, 세부 5원칙, 3계층 x 도메인 구조, CUI/노트북 폐지, PyQt6 관용구, 파이썬 핫 패스 가드) 단계적 수립 |
| v1.0 | 2026-12-13 | v0.1~v0.8 단일 계획 통합, 0절 재구조화, `0-3`(CUI/노트북 폐지) -> `0-4`(규칙/도구) 순서 정합화, 목표 디렉터리 트리 추가 |
| v1.1 | 2026-12-13 | `TODO.md` 전수 대조 누락 7건 보강(`data_cleanup_controller`, `flush_pending_selection`, `size_estimator` 중복 곱셈, `exception_rule_row` `call_later`, 미사용/죽은 코드 전체, `6b` 이관 잔여 13건, 8절 동기화 구멍) |
| v1.2 | 2026-12-13 | 결정 R8 추가 및 최종 다듬기: `ARCHITECTURE.md` 6절 20KB 청사진(`0-1`), `sync_docs.py`/`INDEX-PLAN` 일치/`REVIEW_LOG` 알림/문서 크기 및 벽돌 줄 경고(`0-4`), `docs/terminology/` 도메인 분리 + 폐기어 2단 분리 + `README`/`docs/USER_GUIDE.md` + `docs/QA_CHECKLIST.md` 분리(`0-5`), 후속 `terminology-i18n-catalog` 트랙과 i18n-ready 경계 반영 |
| v1.3 | 2026-12-13 | 코드/AST 실측 검토 반영 및 D1~D6 확정(`ready` 전환): 0단계 재작업 제거 순서(`0-1` 게이트 완화 -> `0-2a`/`0-2b` CUI/노트북 폐지 -> `0-3a`/`0-3b` 메타 문서 -> `0-4a`/`0-4b` 규칙/게이트)와 편집 주체 분리, `check_runner.py` 1000줄 상한 회피(`check_meta_reminders.py`), `0-2` 누락 참조(`requirements.txt` `tabulate`, GUI 테스트 14개+, `test_e2e_classifier.py`, `build_console_card`, `data_cleanup_controller` `state.cui`) 보강, `gui/controllers/` 순환 회피(D4), `3-1`/`4-1`~`4-4` 워커 단위 분할 및 `size_estimator` 중복 곱셈 단독 단계(`4-5`) 분리, 5단계 캐시 개편 별도 계획 분리(D5) |
| v1.4 | 2026-12-13 | 착수 전 검토 반영: 브리지 금지 파일과 문서 동기화의 편집 주체, `AGENTS.md` 선행 수정 명시, `0-2b`를 본체 삭제(`0-2b`)와 설정/UI 정리(`0-2c`)로 분할, 1단계 일괄 변환 스크립트 명시, `2-1`/`3-2`를 파일별로 분할, `4-1a`~`4-3b` 보류, `4-5`(`size_estimator`)와 `designations_backup.py` 삭제 제외, 승인 표 R5/R8/D1 갱신 |
| v1.5 | 2026-12-13 | 2차 검토 반영: 선행 정기 리뷰(`0-0`), 동작 유지 확인과 테스트 결합 규칙, 수치 목표와 세부 원칙의 적용 범위 완화, `0-3b`를 필수 순서에서 분리, `3-1b`/`3-1c` 파편 목록 정정, `0-2a` 테스트 도우미, 새 `docs/` 문서 검사, 3절 실측을 `MEASUREMENTS.md`로 분리 |
| v1.6 | 2026-12-13 | 1차 체크포인트의 선행 조건과 착수 결정 기록, 인코딩 시나리오별 전후 판정, 소프트 경고 기준선과 판정, `refactor` 스킬 동기화, 인코딩 상태 수명, 표 모듈별 갱신 경계와 조회 성능 검증, 기록 표의 평가 행 의존성 검토 반영. 최종 확정 검토에서 R7 적용 범위 승인, `0-4a` 모델 칸 복원, 체크포인트 상태 값과 경고 기준선 위치 정리, `2-2` 기준 결과 기록 |
| v1.7 | 2026-12-14 | 모듈 크기 및 모듈 건강 정책 검토 반영: D10(물리 줄 수 유지), D11(파편 `80/1` 유지 및 `__init__.py`/계층 교차 오탐 보정), D12(증분 알림, Ruff `C901 = 18`, `service/` 무순환 도입 및 OOP 결합도/Git 핫스팟/`tests/` 비공개 감시 보류) 추가, 4.4절과 `4-5a`~`4-5d` 단계 신설 |
| v1.8 | 2026-12-14 | D12 보류 항목과 잔여 허브/OCP 경계 정비를 후속 계획 `docs/plans/module-health-and-extensibility/PLAN.md`로 이관 연결 |
