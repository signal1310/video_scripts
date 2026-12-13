# 대청소 리팩터링

> **상태 `deciding`** | 규칙/게이트와 메타 문서 건강화, CUI/노트북 폐지 및 순수 3계층 전환, 도메인 패키지 재편, 대형 클래스 OOP 재편과 미세 파편 통폐합, 구조 위생 일괄 정리 | v1.2 (2026-12-13)

| 항목 | 내용 |
|---|---|
| 위치 | `docs/plans/codebase-cleanup/PLAN.md` (관련 계획: `docs/plans/encode-history/PLAN.md`, `TODO.md` 6~9절) |
| 문서 위치(`TEMPLATE.md` 뼈대) | 규칙 절 0절, 승인 표 2.1절, 단계표 6.1절, 진행 기록 8절 |
| 표기 | 확인은 `698b79e` 기준 코드와 AST/스크립트 실측 사실, 미확정은 2.2절 결정 대기 항목. 이 계획서는 진행 중에도 상시 개정과 개선을 전제로 함 |
| 개정 | 판 변경 내용은 문서 끝 "부록. 개정 이력" |

---

## 한눈에 보기

> 규칙/게이트가 만든 미세 파편화, 잡동사니 패키지 비대화, 990줄대 God Object 포화, 545KB에 달하는 비대 메타 문서를 규칙과 문서 정비부터 CUI/노트북 폐지, 도메인 패키지 재편, OOP 구조 개선까지 일관된 단일 계획으로 해소하는 전면 리팩터링.

| | |
|---|---|
| **무엇을** | 검증 게이트/메타 문서 전면 건강화와 CUI/노트북 폐지(0단계), 순수 3계층(`core/service/gui`) x 도메인 패키지 재편(1단계), 900줄 이상 18개 파일의 OOP 재편과 단일 호출자 미세 파편 통폐합(2~4단계), 역참조/죽은 코드/설정 경고 청소(4단계), 선택적 인메모리 캐시 개편(5단계) |
| **왜** | `src/` 384개 모듈(116,244줄) 중 900줄 이상 18개(990줄+ 9개)가 한계에 닿아 `encode-history` 1~2단계가 막혀 있고, 100줄 미만 조각 80개(21.0%)와 `gui/dialogs`(40개), `gui/table`(48개), `service/` 직속(22개) 과밀 및 God Object(`MainWindow` 79메서드/42임포트 등)가 누적됨. 동시에 `ARCHITECTURE.md`(133KB), `TERMINOLOGY.md`(138KB), `README.md`(52KB, 5절 누락/6.4KB 1줄 문단) 등 메타 문서 비대와 1:1 테스트 파일 강제가 리팩터링 자체를 가로막고 있음 |
| **지금 어디** | `encode-history` 0단계 병합 완료(`698b79e`). 본 계획 v1.2 통합 완료, 2.2절 D1~D6 확정 뒤 0단계 착수 가능 |
| **다음 한 걸음** | 2.2절 결정 대기 항목(D1~D6)을 확정한 뒤 `0-1`(`ARCHITECTURE.md` 6절 20KB 청사진 재구성과 `test_metadata_sync.py` 정비) 착수 |

**단계 로드맵**

| 묶음 | 단계 번호 | 얻는 효과 | 조건 |
|---|---|---|---|
| **0단계: 기반 정비, CUI/노트북 폐지, 메타 문서 건강화** | `0-1`~`0-5` | `ARCHITECTURE.md` 20KB 지도화, 1:1 테스트 강제 완화, CUI/노트북 폐지, 파편/문서 최신화 자동 게이트(`sync_docs.py` 등) 확립, `docs/terminology/`와 `README`/`TODO` 경량화 | 2.2절 D1~D3 확정 |
| **1단계: 패키지 경계 재편** | `1-1`~`1-4` | `gui/encode`, `gui/compare`, `service/frame_analysis` 신설과 오배치 이동으로 폴더 정체성 회복(순수 이동, 동작 불변) | 0단계 병합, D4 확정 |
| **2단계: 인코딩 영역 재편** | `2-1`~`2-2` | 인코딩 창과 서비스의 한계 해소와 OOP 재편 -> `encode-history` 1단계 착수 길 확보(동작 불변) | 1단계 병합 |
| **3단계: 표/뷰/메인 창/세션 재편** | `3-1`~`3-3` | `gui/table`(48개) 파편 통폐합과 974~1000줄 한계 해소 -> `encode-history` 2-0 조사와 2단계 착수 길 확보(동작 불변) | 1단계 병합 |
| **4단계: 잔여 한계 파일과 구조 위생** | `4-1`~`4-4` | 나머지 900줄+ 9개와 `data_cleanup_controller` OOP 정리, 역참조/중복 계산/죽은 코드/`6b` 이관 잔여/`config.py` 경고 일괄 종료(동작 불변) | 1단계 병합 |
| **5단계(선택): 인메모리 캐시 개편** | `5-1`~`5-3` | `TODO.md` 6.5절 단일 폴더 통합 스냅샷 전환, 0-I/O 재평가, 전역 `CacheRegistry` 제거(동작 변경) | D5 포함 결정 시, 4단계 뒤 |

**결정 대기**: 2.2절 D1~D6 (착수 순서, `ARCHITECTURE.md` 동기화 방식, 1:1 테스트 파일 강제 완화, 패키지 신설 범위, `TODO.md` 6.5절 포함 여부, `scripts/` 정리 여부).

---

## 0. 작업 규칙

전역 규칙(`AGENTS.md`, `REVIEW.md`) 위에 이 계획에 적용되는 규칙을 둔다. `0-4`에서 전역 규칙으로 승격한 항목은 그 시점에 포인터로 바꾼다.

1. **동작 불변 경계 (1~4단계, 결정 R5)**:
   - `0-3`에서 CUI와 Jupyter 노트북 계약을 먼저 폐지한 뒤, 1~4단계는 PyQt6 데스크톱 앱의 외부 동작, UI 배치, 설정 형식(구 `"cui"` 섹션이 남은 기존 `data/config.json` 무오류 로드 포함), SQLite 스키마를 바꾸지 않는다.
   - 동작이나 수명이 바뀌는 개편(`TODO.md` 6.5절, 추후 다국어 카탈로그)은 5단계 또는 별도 계획으로 분리한다.
2. **OOP 구조 분리와 코드 품질 기준 (결정 R2, R3, R8)**:
   - 900줄 이상 파일의 분할 목표는 대략 **750~800줄 이하**(200줄 이상 여유)다. 단, **상태(`self.*`)는 부모에 남긴 채 계산 함수만 외부 파일로 빼고 부모에 얇은 위임 메서드를 남기는 절차적 추출을 금지**한다.
   - 대형 클래스는 **자기 상태와 불변식을 캡슐화한 협력 객체(Composition)**로 분리해 부모의 메서드 수, `__init__` 필드 수, `src` 임포트 수(Fan-Out)를 실제로 줄인다(무상태 순수 계산만 순수 함수 모듈로 구분).
   - **단일 호출자 80줄 미만 파편 신규 분리를 금지**하고, 대형 파일 재편 시 주변의 기존 초소형 단일 호출자 조각을 응집된 모듈로 함께 통폐합한다.
   - Qt 위젯/모델(`EncodeProgressWindow`, `VideoTableModel`, `VideoTableView`)의 상태 전이와 집계는 **Qt 비의존 상태/프레젠터 객체**로 분리하고, 거대 허브(`MainWindow`, `EncodeRunner`)는 **조립(Composition Root)과 런타임 제어**를 분리하며 협력자에게는 좁은 `Protocol`(ISP)만 넘긴다.
   - 수정 범위에서 **인자 8개 이상/데이터 뭉치**는 불변 `dataclass`(Parameter Object)로 묶고, **100줄 초과 로직 함수와 5단계 초과 중첩**은 보호 절(Guard Clause)과 단계 메서드로 분해하며, `self.a.b.c.d` 체인 대신 소유 객체에 행동을 요청(디미터 법칙)한다.
   - 거대 허브 분리 직전 경계 조건 단언(assert)이 얇은 구간은 **특성화 테스트를 먼저 고정**하고, 새 협력 객체는 전역 싱글턴(`CacheRegistry`, `SHARED_ENCODER_TRIAL_CACHE`, `command_history`)을 직접 참조하지 않고 **생성자 주입(DI)**받는다(기본값 연결은 조립 경계에만 둠).
   - **i18n-ready 경계 유지(결정 R8)**: 2~4단계에서 새로 분리하는 `core`/`service` 모듈에는 한국어 UI 문장을 직접 하드코딩하지 않고 Enum/코드와 파라미터 반환을 우선한다.
3. **PyQt6 관용구와 파이썬 핫 패스 성능 가드 (결정 R6, R7)**:
   - 하위 위젯/패널은 상위 창 참조나 거대 콜백 묶음 대신 **`pyqtSignal` 방출**을 우선하고 상위 조율자가 슬롯으로 연결한다.
   - `QObject`/타이머/미디어 핸들을 품은 협력 객체는 Qt **`parent` 소유권과 `closeEvent`/`call_later`/`release_media_sources` 정리 수명**을 명시적으로 묶고, 코드 기반 위젯의 `__init__`은 조립/시그널 연결/상태 바인딩 단계 메서드로 분리한다.
   - **`VideoTableModel.data()`/`SortFilterProxyModel`/`delegates.paint()`** 핫 패스에서는 셀 단위 임시 `dataclass` 할당을 금지하고 1홉 이내 캐시 조회를 유지하며, **`frame_analysis`/`frame_scan`/`frame_margins`** 픽셀/프레임 내부 루프 안에는 새 함수 호출이나 임시 객체 할당을 넣지 않는다.
   - 신설 패키지 `__init__.py`는 무거운 재수출 없이 비워 지연 임포트를 유지하고, Parameter Object는 `slots=True`, `Protocol`은 정적 전용(`@runtime_checkable` 미부착)을 기본으로 쓴다.
4. **작업 단위, 이동/수정 분리, 예외 동시 해소**:
   - **패키지 이동(1단계)과 내부 로직 재편(2~4단계)은 같은 커밋에 섞지 않는다.** 이동 커밋은 `git mv`와 import/테스트 경로 갱신만 담는다.
   - 워커 1회 작업은 소단계(`1-1`, `2-1` 등) 단위로 자르고 각 소단계마다 `check.ps1` 통과 후 병합하며, 수정/통폐합하는 모듈에 남은 `test_coverage_exceptions.json` 항목은 같은 커밋에서 해소한다.
5. **살아있는 계획서와 적용 범위**:
   - 소단계 완료나 착수 전 실측에서 더 나은 경계가 드러나면 4절과 6절을 개정하고 부록에 기록한다(2.1절 승인 표는 사용자 승인 없이 수정 금지).
   - 적용 범위: `AGENTS.md`, `REVIEW.md`, `ARCHITECTURE.md`, `README.md`, `TERMINOLOGY.md`, `TODO.md`, `docs/**`, `pyproject.toml`, `scripts/verify_*.py`, `scripts/sync_*.py`, `tests/tools/test_*.py`, `src/**`, `tests/**`.

---

## 1. 배경과 목표

### 1.1 출발점

2026-12-13 기준(`698b79e`) 전수조사에서 다섯 가지 구조적 문제가 맞물려 있음이 확인되었다.

1. **핵심 화면/서비스의 1000줄 포화와 God Object**: `encode-history` 1~2단계가 고칠 `encode_progress_window.py`(999), `video_table_view.py`(1000), `main_window.py`(999), `session_controller.py`(995), `table_model.py`(987) 등 **18개 파일이 900줄 이상**(990줄+ 9개)이며, 핵심 클래스들이 50~90개 메서드, 25~42개 필드, 27~42개 임포트를 한 몸에 쥔 상태다.
2. **과다 분리와 패키지 과밀의 공존**: 1000줄 상한 회피용 단일 호출자 18~80줄 조각이 쌓여 `src/` 384개 중 **100줄 미만이 80개(21.0%)**에 이르고(`gui/table/` 48개), 반대로 도메인 패키지가 부족해 `gui/dialogs/`(40개, 15,823줄), `service/` 직속(22개, 11,335줄), `gui/widgets/`(23개), `gui/controllers/`(33개)에 이질적 영역이 혼재되어 있다.
3. **규칙과 자동 게이트의 역효과**: `ARCHITECTURE.md`(133KB) 전 모듈/심볼 수동 동기화 강제와 `verify_test_coverage.py`의 1:1 `test_<모듈>.py` 강제가 구조 재편의 마찰을 키웠고, 이미 비어 있는 `frozen` 규칙이 문서에 남아 있다.
4. **불필요한 다중 진입 계약**: 사용하지 않을 CUI(`src/cui/`)와 Jupyter 노트북(`src/classifier.py`, `from src import *`, `CuiConfig`, `tabulate`)이 공개 계약과 설정, 테스트 예외를 붙잡고 있다.
5. **메타 문서 비대화와 노후화**: 전체 메타 문서가 **545.6KB**에 이르며, `ARCHITECTURE.md`(133KB, 3절이 116KB, 2/4절 구성도는 옛 구조), `TERMINOLOGY.md`(138KB, 6.6~6.24절 날짜 일지 누적 + 8절 62행 폐기어 표), `README.md`(52KB, H1 6개/5절 누락/6.4KB 1줄 문단), `TODO.md`(50KB, 실기 체크리스트 혼재)가 모두 1회 읽기 한도(46KB)를 넘겨 탐색성과 최신성이 떨어졌다.

### 1.2 목표

1. **기반 정비, 순수 3계층 전환, 메타 문서 건강화(0단계)**: 문서/테스트 게이트 마찰을 풀고 CUI/노트북을 폐지해 순수 PyQt6 데스크톱 앱 3계층(`core`, `service`, `gui`)으로 전환한다. `ARCHITECTURE.md`를 한눈에 들어오는 20KB 지도로 재구성하고, `docs/terminology/` 도메인 분리와 자동 최신화 게이트(`sync_docs.py`, `INDEX-PLAN` 일치, 크기 예산)로 문서 노후화를 구조적으로 차단한다.
2. **일관된 도메인 패키지 구조(1단계)**: 바깥 3계층 x 안쪽 1단계 도메인 원칙으로 `gui/encode`, `gui/compare`, `service/frame_analysis`를 신설하고 오배치 파일을 제자리로 옮긴다.
3. **900줄+ 0건, God Object 해소, 파편 감축(2~4단계)**: 900줄 이상 18개 파일과 `data_cleanup_controller`를 800줄 이하의 응집된 협력 객체로 재편하면서 미세 파편을 흡수하고, 매개변수/긴 메서드/디미터 체인 결함을 함께 정리하되 핫 패스 성능을 보존한다.
4. **구조 위생 완료(4단계)**: 역참조, 중복 계산, 죽은 코드, `6b` 이관 잔여, `config.py` 화이트리스트 경고를 일괄 종료한다.

### 1.3 이 문서의 용어

- **미세 파편**: 1000줄 상한을 피하려고 떼어낸 단일 호출자 소형 파일(80줄 미만, 함수 1~2개 또는 얇은 배선 클래스). 다수 영역이 공유하는 어휘 파일(`app_version.py`, `encode_state.py`, `sql_transaction.py` 등)은 파편이 아니다.
- **선제 분할**: 900줄 이상 파일을 수정할 때 덧대기 전에 브리프에서 책임 단위 분할을 먼저 결정하는 절차.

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
| **R5** | CUI(`src/cui/`)와 Jupyter 노트북(`src/classifier.py`, `from src import *` 재수출, 노트북 템플릿, `CuiConfig`, `tabulate`)을 폐지해 순수 PyQt6 데스크톱 앱 3계층(`core`, `service`, `gui`)으로 단순화하고, 1단계 이동 전 `0-3`에서 먼저 제거한다 | 2026-12-13 |
| **R6** | GUI 재편 시 PyQt6 관용구 3가지(하위 위젯 `pyqtSignal` 우선, `QObject`/타이머/미디어 협력 객체의 `parent`와 정리 수명 명시, 위젯 `__init__`의 조립/연결/바인딩 단계 분리)를 적용한다 | 2026-12-13 |
| **R7** | 파이썬 핫 패스 성능 가드(`data()`/`paint()` 무할당 1홉 조회, 픽셀/프레임 내부 루프 분리 금지, 신설 `__init__.py` 빈 파일 유지, `slots=True`와 정적 `Protocol` 기본)를 0절 작업 규칙에 적용한다 | 2026-12-13 |
| **R8** | 메타 문서 전면 건강화와 최신화 강제 체계를 0단계에 포함한다: `ARCHITECTURE.md` 6절 20KB 지도 재구성(`0-1`), `sync_docs.py` 자동 생성/`INDEX-PLAN` 일치/`REVIEW_LOG` 주기 알림/크기 및 벽돌 줄 경고 도입(`0-4`), `TERMINOLOGY.md` -> `docs/terminology/` 도메인 분리 + 폐기어 2단 분리(문맥어는 각 도메인 `쓰지 않음` 열, 기계 금지어는 테스트 단일 관리) + `README.md`/`docs/USER_GUIDE.md` 분리 + `TODO.md` 실기 체크리스트 `docs/QA_CHECKLIST.md` 분리(`0-5`). 코드 연계 JSON 카탈로그와 다국어(`i18n`)는 대청소 후 별도 계획으로 분리하되 2~4단계에서 i18n-ready 경계를 지킨다 | 2026-12-13 |

### 2.2 결정 상태 및 대기 항목

아래 D1~D6은 미확정이며, 추천안을 기본 가정으로 4절과 6절을 구성했다. 확정된 항목은 2.1절 승인 표로 올린다.

| 번호 | 정할 것 | 추천안 | 대안 | 막는 단계 |
|---|---|---|---|---|
| **D1** | **착수 시기와 `encode-history`와 순서** | 지금(`encode-history` 0단계 직후) 본 계획 0~2단계를 먼저 끝낸 뒤 `encode-history` 1단계를 열거나, 0~4단계 완료 후 1~2단계를 이어감 | `encode-history` 1단계를 임시 분리로 먼저 끝내고 2단계 전에 대청소 착수 | 전체 순서(`INDEX.md`) |
| **D2** | **`ARCHITECTURE.md` 동기화 방식** | 6절 20KB 청사진으로 재구성하고 384개 개별 모듈/심볼 수동 강제(`test_metadata_sync.py`)를 해제, 변동 표는 `sync_docs.py`로 자동 생성 | 현행 384개 전 모듈 수동 표 유지(133KB 수동 편집 감수) | `0-1` |
| **D3** | **`verify_test_coverage.py` 1:1 파일 강제 완화** | **전 함수 실행 커버리지 검사는 유지**하되 `modules_without_test`(1:1 `test_<모듈>.py` 강제)를 폐지해 행동 기반 테스트와 구조 재편 자유 확보 | 순수 데이터/배선 모듈만 자동 면제, 또는 현행 유지 | `0-2` |
| **D4** | **1단계 새 패키지 범위와 컨트롤러 기준** | `src/gui/encode/`, `src/gui/compare/`, `src/service/frame_analysis/` 3개 신설 + 오배치 이동. 도메인 전용 컨트롤러는 순환 없는 범위에서 도메인으로 점진 이동, 공용/메인 창만 `gui/controllers/` 유지 | `gui/encode/`와 `service/encode/` 이동만 최소 적용 | `1-1`~`1-4` |
| **D5** | **`TODO.md` 6.5절(인메모리 캐시 개편) 포함 여부** | 동작 불변 대청소(0~4단계)와 분리해 **별도 계획**으로 두고 본 계획 완료 뒤 착수 | 본 계획 5단계(동작 변경 단계)로 포함 | `5-1`~`5-3` |
| **D6** | **`scripts/`(39개 평면 나열) 정리 포함 여부** | 이번 계획에서는 `src/`와 검증 게이트에 집중하고 `scripts/` 정리는 범위 밖 보류 | 4단계에 `scripts/measurements/` 등 정리 추가 | 5절 범위 |

---

## 3. 현재 상태

**기준 커밋**: `698b79e` (`docs: encode-history 0단계 병합 상태 기록`, 2026-12-13 실측).

### 3.1 전체 규모와 줄 수 분포 (`src/`)

- 전체 `.py`: `src/` 404개(`__init__.py` 20개 제외 **384개**, 116,244줄, 평균 305.1줄, 중앙값 218줄), `tests/` 458개(`test_*.py` 429개), `scripts/` 40개.
- `src/` 줄 수 분포: 0~49줄 21개(5.5%), 50~99줄 59개(15.5%) -> **100줄 미만 80개(21.0%, 그중 단일 호출자 34개)** / 100~499줄 236개(62.0%) / 500~899줄 47개(12.3%) / **900~1000줄 18개(4.7%)**.
- `verify_module_size.py`: 444개 검사, 소프트 경고 78건(`src/` 64, `scripts/` 14), 화이트리스트 2건(`src/core/config.py` 885 vs 644 +37% 경고, `src/gui/help/glossary_data.py` 750 vs 740 정상), `frozen` 0건.

### 3.2 디렉터리별 현황과 과밀 지점

| 디렉터리 | 파일 수 | 총 줄 수 | 중앙값 | 100줄 미만 | 900줄+ | 핵심 진단 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `src/gui/table` | 48 | 12,675 | 196 | 15 | 3 | 최다 파일, `table_model`/`video_table_view` 주변 미세 파편 집중 |
| `src/gui/dialogs` | 40 | 15,823 | 300 | 5 | 4 | 최대 줄 수, `encode_*`(17개, 5,628줄) + `frame_compare_*`(12개, 5,419줄) 혼재 |
| `src/gui/controllers` | 33 | 9,176 | 168 | 11 | 2 | `encode_*`(10), `frame_*`(9), 일반(14) 혼재, 소형 배선 다수 |
| `src/core/encode` | 29 | 6,077 | 175 | 6 | 0 | 양호 (`encode_eta_forecast.py` 687줄은 `encode-eta-accuracy` 연결 대기) |
| `src/core` (직속) | 27 | 6,370 | 195 | 8 | 0 | 대부분 공용 어휘, `encode_fingerprint.py`(73줄)는 `service/encode` 단독 참조 |
| `src/gui/settings` | 27 | 8,572 | 220 | 2 | 1 | 양호 (`settings_dialog.py` 997줄, `settings_form_fields.py` 17줄) |
| `src/service/encode` | 24 | 6,459 | 207 | 6 | 1 | `encode_service.py`(969줄) 주변 34~74줄 단일 호출자 3개 |
| `src/gui/widgets` | 23 | 7,715 | 309 | 3 | 1 | 범용 6~7개와 메인 창 전용 12개, `preview` 전용 3개, `encode` 전용 2개 혼재 |
| `src/service` (직속) | 22 | 11,335 | 458 | 2 | 3 | 하위 패키지 부족(평균 515줄), `sample_tuner_*` 2개 오배치, `frame_*` 7개 혼재 |
| `src/gui/preview` | 18 | 5,770 | 289 | 2 | 1 | `gui/dialogs/frame_compare_*`를 10곳 임포트 (`frame_compare_view` 유일 호출자) |
| `src/core/analysis` | 15 | 5,862 | 348 | 4 | 1 | `frame_analysis.py`(962줄) 1개 한계 근접 |
| `src/core/diagnostics` | 14 | 2,913 | 198 | 3 | 0 | 균형 양호 |
| `src/gui` (직속) | 14 | 3,353 | 163 | 6 | 1 | `main_window.py`(999줄) + 18~27줄 배선(`main_window_menu_wiring`, `log_file`) |
| 기타 6개 패키지 | 각 3~12 | - | - | - | 0 | `core/evaluation`, `core/settings`, `gui/menus`, `gui/help`, `gui/styles` 양호 / `cui`(3파일, `0-3` 폐지) |

### 3.3 900줄 이상 파일 18개 목록 (`698b79e` 실측)

| 구분 | 파일 | 줄 수 | 비고 | 배치 단계 |
|---|---|---:|---|---|
| 990줄+ | `src/gui/table/video_table_view.py` | 1000 | `encode-history` 2단계, 주변 조각 4개+ | `3-1` |
| 990줄+ | `src/gui/dialogs/encode_progress_window.py` | 999 | `encode-history` 1단계 직접 차단 | `2-1` |
| 990줄+ | `src/gui/main_window.py` | 999 | `encode-history` 2단계 | `3-2` |
| 990줄+ | `src/gui/preview/video_preview_window.py` | 999 | 미리 보기 본체 (`__init__` 25인자) | `4-1` |
| 990줄+ | `src/service/frame_analysis_store.py` | 998 | 화질 분석 저장소 (`1-4` 이동) | `4-2` |
| 990줄+ | `src/gui/settings/settings_dialog.py` | 997 | 설정 대화상자 본체 | `4-1` |
| 990줄+ | `src/gui/controllers/session_controller.py` | 995 | `encode-history` 2단계, 미실행 예외 4건 + 불안정 1건 | `3-3` |
| 990줄+ | `src/service/sample_tuner_service.py` | 995 | `service/encode/` 이동(`1-3`), 15~18인자 4개 | `4-2` |
| 990줄+ | `src/gui/controllers/frame_analysis_controller.py` | 994 | 화질 분석 컨트롤러 | `4-1` |
| 900~989 | `src/gui/table/table_model.py` | 987 | `encode-history` 2단계, 조각 7개(합 478줄) | `3-1` |
| 900~989 | `src/gui/dialogs/frame_compare_canvas.py` | 986 | 전후 비교 캔버스 (`1-2` 이동) | `4-3` |
| 900~989 | `src/service/analysis_store.py` | 981 | 분석 캐시 핵심 저장소(22곳 참조) | `4-2` |
| 900~989 | `src/gui/table/table_grouping.py` | 980 | `encode-history` 2단계, 그룹 프록시 | `3-1` |
| 900~989 | `src/gui/dialogs/exception_rules_dialog.py` | 978 | 예외 규칙 대화상자 (`call_later` 후보 인접) | `4-3` |
| 900~989 | `src/gui/widgets/filter_bar.py` | 974 | `encode-history` 2단계 (`__init__` 199줄) | `3-2` |
| 900~989 | `src/service/encode/encode_service.py` | 969 | 인코딩 실행기, 소형 조각 3개 | `2-2` |
| 900~989 | `src/core/analysis/frame_analysis.py` | 962 | 화질 분석 순수 규칙 | `4-3` |
| 900~989 | `src/gui/dialogs/encode_summary_view.py` | 954 | `encode-history` 1단계 직접 연관 | `2-1` |

### 3.4 미세 파편, 구조 위생, 메타 문서와 폐지 대상 실측

- **미세 파편(80줄 미만 단일 호출자 26개 중심)**:
  - `gui/table/`: `table_model` 전용 7개(`table_encode_changes` 28, `table_sort_keys` 37, `planned_commands` 51, `table_cell_fonts` 53, `table_display_values` 83, `table_value_collection` 103, `table_encode_labels` 123), `video_table_view`/기타(`table_column_resize` 20, `row_spans` 29, `group_collapse_state` 48, `table_drag` 58, `table_overlay_layout` 59).
  - `gui/`와 `controllers/`: `main_window_menu_wiring`(18), `log_file`(27), `chip_filter_sync`(41), `frame_review_flags`(53), `reevaluation_progress`(66), `view_persistence`(75).
  - `service/encode/`와 기타: `encode_path_claims`(34), `encode_early_stop`(53), `encode_placement`(74), `core/evaluation/reanalysis_display`(12), `gui/settings/settings_form_fields`(17), `gui/dialogs/encode_progress_banner`(50).
- **구조 위생/결합 누수**: `core/messages.py -> core/analysis/storage_probe.py` 역참조, `encode_flow_layout.py`(타 대화상자 공용), `frame_compare_shortcuts.py::compare_shortcut_pressed`(`encode_*` 4곳 참조), `exception_rule_row.py` `QTimer.singleShot`, `size_estimator` 중복 곱셈(`E3-4a`), `service/designations_backup.py`(457줄, 호출자 0건), `REFERENCE_OUTPUT_TARGET_KBPS`(1500) 중복, `TODO.md` 6.4절/7절 미사용 메서드와 `6b` 잔여 13건.
- **폐지 대상 CUI/노트북**: `src/cui/`(975줄), `src/classifier.py`(276줄), `src/__init__.py`(95줄 재수출), `src/__main__.py`(CLI 분기), `CuiConfig`, 노트북 템플릿, `tabulate` (제거 시 `test_coverage_exceptions.json` 예외 12건 소멸).
- **메타 문서 현황(합계 545.6KB + 스킬 34.3KB)**: `TERMINOLOGY.md`(137.6KB, 6.6~6.24절 날짜 일지 70KB+ 및 8절 62행 폐기어), `ARCHITECTURE.md`(133.0KB, 3절 116.2KB 및 최대 1줄 6,341B), `README.md`(52.1KB, H1 6개, 5절 누락, 최대 1줄 6,400B), `TODO.md`(50.2KB, `6b` 실기 체크리스트 47줄 혼재), `REVIEW.md`(28.9KB, 최대 1줄 956B), `AGENTS.md`(17.0KB, 문서 지도 누락), `REVIEW_LOG.md`(2026-12-05 이후 미갱신).

### 3.5 핵심 거대 클래스 OOP 지표와 AST 결함 (`698b79e` 실측)

| 클래스 | 파일 | 메서드 수 | `__init__` 필드 수 | `src` 임포트 수 | 핵심 OOP 결함 |
|---|---|---:|---:|---:|---|
| `MainWindow` | `src/gui/main_window.py` | 79 | 30 | 42 | God Object, 조립과 런타임 제어 혼재 |
| `VideoTableView` | `src/gui/table/video_table_view.py` | 90 | 31 | 19 | God View(선택/드래그/오버레이/열폭/복원 혼재) |
| `VideoTableModel` | `src/gui/table/table_model.py` | 78 | 26 | 27 | God Model(정렬/표시/인코딩/화질/명령 캐시 혼재) |
| `EncodeProgressWindow` | `src/gui/dialogs/encode_progress_window.py` | 63 | 42 | 28 | QWidget에 가변 상태 42개 직접 보유 |
| `EncodeRunner` | `src/service/encode/encode_service.py` | 50 | 26 | 37 | 실행기/상태기계/배치 제어/경로/이력 강결합 |
| `SessionCoordinator` | `src/gui/controllers/session_controller.py` | 51 | 11 | 29 | 로드/재평가/영속화/UI 복원 혼재 |
| `FrameAnalysisController` | `src/gui/controllers/frame_analysis_controller.py` | 47 | 25 | 30 | 캐시/진행 버퍼/리뷰 플래그/워커 수명 혼재 |
| `AnalysisStore` | `src/service/analysis_store.py` | 39 | 4 | 12 | 단일 거대 Repository(모듈 함수 32개 포함) |
| `FrameAnalysisStore` | `src/service/frame_analysis_store.py` | 33 | 4 | 9 | 단일 거대 Repository(모듈 함수 12개 포함) |

추가 AST 구조 결함 (`src/` 전수):

- **거대 매개변수(8개 이상)**: **96개 함수** (`window_layout.py::build_menu_callbacks` 31, `video_preview_window.py::__init__` 25, `frame_analysis_runner.py::analyze_frames` 22, `sample_tuner_service.py` 15~18인자 4개, `encode_plan.py::build_encode_plan` 18, `preview_modes.py::__init__` 18 등).
- **긴 함수(90줄 이상)**: **56개** (QSS/HTML 제외: `analyze_frames` 247, `filter_bar.__init__` 199, `header_bar.__init__` 192, `execution_sections._build_ui` 187, `evaluator._evaluate_precomputed` 183, `video_preview_window.__init__` 171, `show_row_context_menu` 161, `_resolve_frame_cache_for` 157).
- **깊은 중첩(6단계 이상)**: **9개** (`preview_keys._run` 14, `exception_rules._validate_expr_ast` 13, `read_mp4_probe_info` 7, `_probe_windows_gpu_names` 7 등).
- **디미터 법칙 위반(`self.a.b.c.d` 깊이 4+)**: **58곳** (`data_cleanup_controller` 10, `frame_analysis_controller` 9, `main_window` 9, `settings_dialog` 5, `session_controller` 4 등).
- **전역 가변 상태**: 비상수 모듈 전역 변수는 0건이나 대문자 싱글턴(`CacheRegistry`, `SHARED_ENCODER_TRIAL_CACHE`, `command_history`)을 직접 임포트함.

---

## 4. 설계

### 4.1 0단계: 기반 정비, CUI/노트북 폐지, 메타 문서 건강화 (`0-1`~`0-5`)

이후 이동과 OOP 재편의 마찰을 먼저 없애고, 문서가 다시 낡지 않는 자동 안전장치까지 한 번에 세운다.

1. **`ARCHITECTURE.md` 6절 20KB 청사진 재구성과 `test_metadata_sync.py` 정비 (`0-1`, D2, 결정 R8)**
   - 384개 개별 파일/심볼 수동 표(116.2KB)를 제거하고, 1회 읽기(~18~22KB)로 프로그램 전체가 한눈에 들어오는 6개 절로 재구성한다:
     - `1절` 핵심 설계 원칙(순수 3계층 단방향, 1단계 도메인 기준, 4대 불변식)
     - `2절` 전체 시스템 구성도(현행 GUI/Service/Core/외부 경계 Mermaid 1장)
     - `3절` 계층별 도메인 패키지 지도(패키지 ~18개 단위 표: 책임, 대표 진입점, 의존 방향, `test_architecture.py`와 1:1 자동 동기화)
     - `4절` 3대 핵심 실행 흐름 Mermaid(프로빙/평가/재평가, 화질 분석/전후 비교, 직접 인코딩/정밀 결정/사후 게이트/이력)
     - `5절` 데이터 저장소(`config.json`, `video_cache.sqlite3`, `analyzed_dirs.json`, `logs/`)와 UI 상태 저장 요약
     - `6절` 검증 게이트와 개발 도구(1~2줄 요약, 장황한 내부 구현 설명은 각 스크립트 독스트링에 위임)
   - `tests/tools/test_metadata_sync.py`의 전 `.py`/전 심볼 수동 강제를 해제하되 **문서 유령 경로 방지**와 **패키지 목록 일치**는 유지한다.
2. **`verify_test_coverage.py` 1:1 파일 강제 완화 (`0-2`, D3)**
   - **전 함수 실행 커버리지 검사(`unexecuted_functions`)는 유지**하고, `modules_without_test`(1:1 `test_<모듈>.py` 강제)를 폐지해 예외 43건 형식 부채를 제거한다. `test_tests_mirror_source_packages`는 존재하는 테스트 폴더의 패키지 일치만 검증한다.
3. **CUI와 Jupyter 노트북 폐지 및 순수 3계층 전환 (`0-3`, 결정 R5)**
   - 제거: `src/cui/**`, `tests/cui/**`, `src/classifier.py`, `app_state.py` 노트북 템플릿 생성 로직, `test_presets_and_notebooks.py` 노트북 검사, `pyproject.toml`의 `tabulate`.
   - 진입점과 설정 정리: `src/__init__.py`의 `from src import *` 재수출 제거, `src/__main__.py` GUI 단일 진입점화. `CuiConfig`를 `config.py`, `state_codec.py`, 설정 UI, `CORE_SETTING_COUNT`에서 제거하되 **기존 사용자 `data/config.json`의 구 `"cui"` 섹션은 오류 없이 무시하고 로드**되도록 회귀 테스트로 고정한다.
   - 검증/문서 동기화: `tests/tools/test_architecture.py`를 순수 3계층(`core`, `service`, `gui`) 기준으로 단순화(**`core`/`service`의 PyQt6 비의존 단방향 경계는 유지**). `TODO.md` 4절(CUI) 삭제, `README.md`/`test_metadata_sync.py`에서 CUI/노트북 항목 제거.
4. **규칙 확정과 파편/문서 최신화 자동 게이트 구축 (`0-4`, 결정 R1, R4, R8)**
   - `AGENTS.md` / `REVIEW.md` / `sync` 스킬: 순수 3계층 반영, 문서 지도에 `CLAUDE.md`/`docs/plans/REVIEW_LOG.md`/`docs/terminology/README.md` 추가, 죽은 `frozen` 제거, 900줄 선제 분할, 80줄 미만 단일 호출자 파편 금지, 패키지 신설/공용 폴더 순수성/조건부 2단계 하위 기능 깊이 기준 명시, "사용자 승인으로만" 표현을 0.2절 운영 모드로 통일, `TODO.md` 8절 구멍(`sync` 스킬 목록에 `TODO.md` 추가, `AGENTS.md` 7절 관련 모듈 동기화 예외) 해소, 변동 수치는 상시 문서에 적지 않는 규율 명시.
   - `scripts/verify_module_size.py` (결정 R1): AST로 `src/` 내부 절대/상대 호출자를 집계해 비진입 모듈 중 **`80줄 미만` & 호출자 `1곳 이하`**와 **`호출자 0곳`**(예외 목록 제외)을 소프트 경고(WARN)로 보고. 물리 줄 수 대비 코드 줄 수 기준과 Ruff `C901` 경고 도입 검토.
   - **문서 최신화 4대 안전장치 (결정 R8)**:
     1. `scripts/sync_docs.py --check / --write`: 문서 안의 `<!-- AUTO:... -->` 마커(패키지 목록, 단축키 표, 지원 확장자, 예외 AST 허용 목록, 스킬 목록)를 코드 AST에서 자동 생성하고 `check.ps1`에서 불일치 차단.
     2. `INDEX.md` <-> `PLAN.md` 정합성 검사(`TODO.md` 9절): 폴더와 표 목록 일치, `INDEX.md` `상태` <-> `PLAN.md` 머리말 상태 일치, 적용 범위 경로 실존 확인.
     3. `REVIEW_LOG.md` 5병합 주기 알림과 변경 경로 안내: 마지막 리뷰 커밋 이후 `main` 병합이 5건 이상 쌓였거나 `INDEX.md` 적용 범위 파일이 바뀌면 `check.ps1` 끝에 안내 1줄 출력.
     4. 상시 메타 문서 크기 예산(`AGENTS.md` <=20KB, `ARCHITECTURE.md` <=30KB, `README.md` <=20KB, `docs/terminology/*.md` 각 <=30KB)과 1줄 벽돌 문단(>1,500B)/다중 H1 헤딩 소프트 경고(`verify_hygiene.py`).
5. **메타 문서 구조 건강화 (`0-5`, 결정 R8)**
   - **`TERMINOLOGY.md`(138KB) -> `docs/terminology/` 도메인별 분리**:
     - `README.md`(원칙, 폭 표기, 코드 식별자, 색인), `common.md`, `encode.md`, `frame_analysis.md`, `settings_dialogs.md` 5개 파일(각 10~25KB)로 재편하고 6.6~6.24절 날짜별 일지 문장을 현행 표로 통합.
     - **폐기어 2단 분리**: 문맥성 대체어(`가로/세로`, `띠`, `탐색` 등)는 각 도메인 표의 `쓰지 않음` 열로 흡수하고, 회귀 위험이 큰 명확한 복합 금지어(~25개)만 자동 테스트 단일 목록으로 관리. 참조처 3곳(`test_metadata_sync.py`, `test_settings_advanced_cards.py`, `gui-design/SKILL.md`) 경로 갱신.
   - **`README.md`(52KB) 경량화**: H1 1개 + H2/H3 계층 정상화(누락된 5절 정리), 6.4KB 벽돌 불릿 해소, 상세 GUI 사용 가이드는 `docs/USER_GUIDE.md`로 분리해 `README.md`를 10~15KB로 정돈.
   - **`TODO.md`(50KB) 경량화**: 7절의 `6b` 사용자 실기 확인 체크리스트(47줄)를 `docs/QA_CHECKLIST.md`로 분리하고 `TODO.md`에는 링크 1줄만 남김.

### 4.2 1단계: 순수 3계층 x 도메인 패키지 경계 재편 (`1-1`~`1-4`, 순수 이동)

목표 디렉터리 구조(결정 R4, R5, R7: 신설 `__init__.py` 빈 파일 유지):

```text
src/
|-- core/         (공용 어휘 직속 + analysis, diagnostics, encode[+encode_fingerprint], evaluation, settings)
|-- service/      (세션/분류/분석 저장소/정리 직속 + encode[+sample_tuner_*], frame_analysis[신설])
\-- gui/          (MainWindow/조립/테마/공용 상수 직속 + encode[신설], compare[신설], preview[+전용 위젯 3],
                   table, settings, help, menus, styles, dialogs[공용 11개], widgets[+flow_layout], controllers)
```

1. **`src/gui/encode/` 신설 (`1-1`)**: `encode_flow_layout.py` -> `src/gui/widgets/flow_layout.py`, `frame_compare_shortcuts.py::compare_shortcut_pressed` -> `gui/` 공용 단축키 헬퍼로 선행 분리해 교차 의존을 끊는다. 이어서 `gui/dialogs/encode_*.py` 16개와 `gui/widgets/`의 `bitrate_graph.py`, `batch_view_banner.py` 및 대응 테스트를 `gui/encode/`로 이동한다.
2. **`src/gui/compare/` 신설과 `src/gui/preview/` 정리 (`1-2`)**: `gui/dialogs/frame_compare_*.py` 12개 -> `src/gui/compare/` 이동(`gui/dialogs/`는 예외 규칙 5, 로그/내보내기 4, 데이터 정리 2 총 11개만 유지, `preview -> dialogs` 의존 0건). `gui/widgets/`의 `preview` 전용 3개(`choice_menu`, `shortcut_guide_popover`, `track_slider`) -> `src/gui/preview/` 이동. `preview -> compare` 단방향 무순환 확인.
3. **`src/service/encode/`와 `src/core/encode/` 오배치 정리 (`1-3`)**: `service/sample_tuner_service.py`, `sample_tuner_cache.py` -> `src/service/encode/`, `core/encode_fingerprint.py` -> `src/core/encode/`.
4. **`src/service/frame_analysis/` 신설 (`1-4`)**: `frame_analysis_record`, `frame_analysis_schema`, `frame_analysis_service`, `frame_analysis_store`, `frame_compare_decoder`, `frame_compare_service` 6개 이동. `frame_override_rows.py`는 `analysis_work_records -> frame_override_rows`와 `frame_analysis_store -> analysis_store` 순환 방지를 위해 `service/` 직속 공용 계약으로 남기거나 의존 정리 후 이동한다. `gui/controllers/`의 `encode_*`/`frame_*` 컨트롤러는 순환 없는 범위에서 점진 이동 여부를 실측 판단한다.

### 4.3 2~4단계: 900줄+ 18개 OOP 재편, 파편 통폐합, 구조 위생 (`2-1`~`4-4`, 동작 불변)

모든 소단계에 0절의 **R2(OOP 4원칙), R3(세부 5원칙), R6(PyQt6 관용구), R7(핫 패스 가드), R8(i18n-ready)**를 적용한다.

- **2단계: 인코딩 영역 (`encode-history` 1단계 길 확보)**
  - `2-1` (`src/gui/encode/`): `encode_progress_window.py`(999줄, 63메서드, 42필드)에서 진행 집계/상태 전이를 Qt 비의존 프레젠터/상태 객체로 분리하고 `encode_progress_banner.py`(50줄) 등 초소형 조각 흡수. `encode_summary_view.py`(954줄)의 결과/폐기 카드 구성을 협력 객체로 분리.
  - `2-2` (`src/service/encode/`): `encode_service.py`(969줄, 50메서드, 26필드, 37임포트)의 조립과 배치/단건 실행을 상태 소유 협력 객체로 분리하고, `encode_path_claims`(34), `encode_early_stop`(53), `encode_placement`(74)를 응집된 실행 지원 객체로 재정리.
- **3단계: 표/뷰/메인 창/세션 (`encode-history` 2단계 길 확보)**
  - `3-1` (`src/gui/table/`): `video_table_view.py`(1000줄, 90메서드, 31필드), `table_model.py`(987줄, 78메서드, 26필드), `table_grouping.py`(980줄)을 750~800줄 이하와 낮은 상태 결합도로 재편(`data()`/`paint()` 핫 패스 무할당 1홉 조회 유지). 주변 미세 파편 12개(`table_encode_changes`, `table_sort_keys`, `planned_commands`, `table_cell_fonts`, `table_display_values`, `table_value_collection`, `table_encode_labels`, `table_drag`, `table_overlay_layout`, `table_column_resize`, `row_spans`, `group_collapse_state`)를 역할별 200~400줄 모듈로 통폐합해 `gui/table/`을 48개 -> 38개 이하로 감축.
  - `3-2` (`src/gui/`, `src/gui/widgets/`): `main_window.py`(999줄, 79메서드, 30필드, 42임포트, 체인 9건)에서 조립(Composition Root)과 런타임 창 동작을 분리하고 좁은 `Protocol`과 `pyqtSignal` 적용, `window_layout.py::build_menu_callbacks`(31인자)를 묶음 객체로 정리, `main_window_menu_wiring`(18), `chip_filter_sync`(41), `log_file`(27) 흡수. `filter_bar.py`(974줄, `__init__` 199줄)를 단계 메서드와 필터 상태 객체로 분리.
  - `3-3` (`src/gui/controllers/`): `session_controller.py`(995줄, 51메서드, 29임포트, 체인 4건)에서 로드/복원, 재평가, 상태 영속화를 협력 객체로 분리하며 `reevaluation_progress`(66), `view_persistence`(75) 통합, 미실행 예외 4건과 유일하게 남은 불안정 함수 `SessionCoordinator.flush_pending_selection`(`nondeterministic_functions` 1건)을 결정적 테스트로 해소.
- **4단계: 잔여 900줄+ 9개와 구조 위생**
  - `4-1` (GUI 한계 3개 + `data_cleanup_controller`): `video_preview_window.py`(999줄, `__init__` 171줄/25인자 -> Parameter Object와 단계 분리, `preview_modes.__init__` 18인자 점검), `settings_dialog.py`(997줄, 체인 5건, `settings_form_fields` 17줄 흡수), `frame_analysis_controller.py`(994줄, 47메서드, 25필드, 체인 9건, `frame_review_flags` 53줄 흡수), `data_cleanup_controller.py`(694줄, 디미터 체인 10건 1위 -> 화면 조립과 서비스 위임 분리) 재편.
  - `4-2` (서비스 저장소/튜너 3개): `analysis_store.py`(981줄, 39메서드)와 `frame_analysis_store.py`(998줄, 33메서드)를 **SQLite 연결/트랜잭션 소유자 + 도메인별 Repository 조합**으로 분리. `sample_tuner_service.py`(995줄, 15~18인자 4개 -> 요청/옵션 `dataclass` 도입) 재편.
  - `4-3` (분석/비교/예외 3개): `frame_compare_canvas.py`(986줄), `exception_rules_dialog.py`(978줄, `exception_rule_row.py::_schedule_focus`의 `QTimer.singleShot` -> `call_later` 정리 포함), `frame_analysis.py`(962줄, 픽셀/프레임 내부 루프 성능 가드 유지)를 800줄 이하로 재편하고, `frame_analysis_runner.py::analyze_frames`(247줄/22인자)와 `preview_keys.py::_run`(중첩 14단계) 분해 및 `reanalysis_display.py`(12줄) 흡수.
  - `4-4` (구조 위생 일괄 청소):
    - 역참조와 설정 경고: `core/messages.py -> core/analysis/storage_probe.py` 역참조 해소, `core/config.py`(885줄, `CuiConfig` 제거 후 기준) 경고 해소.
    - 중복 계산/상수 정리: `size_estimator` 크기 보정 계수 중복 곱셈 정리(`E3-4a` 카드 3번, 참고 패치 `queue/refs/e34a-step3-wip/e34a_step3_wip.patch`), `REFERENCE_OUTPUT_TARGET_KBPS`(1500) 중복 단일화, `TODO.md` 7절 `6b` 낡은 주석/중복 정의 8건(`P4-A-D1`~`D3`, `X1-b-D6`, `X4-b-D6`, `X4-c-D5`, `X4-c-D7`, `X4-a-DD2`) 정리.
    - 죽은 코드/미사용 자산 제거: `service/designations_backup.py`(457줄)와 테스트, `TODO.md` 6.4절/7절 미사용 메서드(`get_rotate_type`, `register_numeric_bucket_builder`, `log_history`, `effective_headers`, `SummaryReport.unmeasured_keyframe_count`, `VideoClassifierService.registry`/`invalidate_cache` 점검), `6b` 미사용 코드/자산(`compare_natural_order`/`compare_natural_tokens`, `on_frame_analysis_selected`/`all`, `CARD_BORDER_PX`, `btn_clear_col_filters`/`set_column_filter_count`, 미사용 팔레트 토큰 6종, 미참조 SVG, `PendingQueueList._palette`) 일괄 정리.

### 4.4 5단계(선택): 인메모리 캐시 전면 개편 (`TODO.md` 6.5절)

D5에서 본 계획 포함 결정 시에만 활성화하며 0~4단계와 명확히 분리한다. 전역 `CacheRegistry` 제거, 단일 작업 폴더 통합 스냅샷 전환, 설정/임계값 변경 시 0-I/O 메모리 재평가(`4-2`와 `3-3` 완료 뒤 착수).

---

## 5. 범위 밖과 리스크

### 5.1 하지 않을 것 (범위 밖과 후속 트랙)

- **UI 기능 추가, 문구 개편, 디자인 변경**: `encode-history` 등 기능 계획의 몫이다.
- **최상위(바깥 1단) 도메인 전환 및 풀 헥사고날(`adapters/inbound`, `adapters/outbound`) 개편**: 단일 메인 창/표/분석 DB 공유, `core`/`service`의 PyQt6 비의존 테스트와 스레드 안전성, GUI 횡단 관리 효율을 위해 순수 3계층(`core`/`service`/`gui`)을 유지하고 외부 I/O와 거대 UI 경계에만 `Protocol`/DI를 선별 적용한다(결정 R4, R5).
- **부품 종류별 2단계 서브폴더(`widgets/`, `helpers/`, `models/` 등)**: 도메인 안 역할 논쟁 재발 방지를 위해 금지한다. 3단계 파편 통폐합 후에도 25개 이상 남는 대형 GUI 도메인만 하위 기능(Sub-domain) 단위 2단계 허용 여부를 추후 별도 개정으로 재검토한다(결정 R4).
- **코드 연계 용어 카탈로그와 다국어 지원(후속 계획 `terminology-i18n-catalog`)**: `src/core/i18n/ko.json` 도입 -> UI/도움말 연계(SSOT) -> `docs/terminology/` 표 자동 검증 -> `en.json` 추가는 본 대청소 완료 후 별도 계획으로 분리한다(결정 R8, `TODO.md` 5절).
- **간헐 실패 청소(`flaky-sweep`)와 무관 모듈 커버리지 소탕**, **`encode_eta_forecast.py`(687줄) 삭제**(`encode-eta-accuracy` 연결 대기), **`scripts/` 하위 폴더 재편**(D6 보류 시).

### 5.2 리스크와 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| 1단계 대량 이동과 `encode-history` 브랜치 충돌 | 병합 충돌 | `encode-history` 0단계 병합 직후(진행 브랜치 없는 시점) 1단계를 연속 완료 |
| `gui/encode`, `gui/compare` 신설 시 패키지 순환 | `test_architecture` 실패 | `1-1`에서 `flow_layout`과 `compare_shortcut_pressed`를 공용으로 선행 분리 |
| `service/frame_analysis` 신설 시 저장소 순환 | 패키지 간 순환 | `frame_override_rows.py`를 `service/` 직속 공용 계약으로 유지하거나 의존 정리 |
| 이동과 로직 분리를 한 커밋에 섞음 | 감사/회귀 추적 난항 | 0절 규칙 4로 1단계(순수 이동)와 2~4단계(내부 재편)를 엄격히 분리 |
| `0-3` `CuiConfig` 제거 시 기존 `data/config.json` 오류 | 업그레이드 시 설정 손상 오탐 | `state_codec.py`에서 구 `"cui"` 섹션 무시 회귀 테스트 고정 |
| `0-5` `TERMINOLOGY.md` 이동 시 테스트/스킬 참조 누락 | 테스트 실패 | 참조처 3곳(`test_metadata_sync`, `test_settings_advanced_cards`, `gui-design`)과 `AGENTS.md` 문서 지도를 같은 커밋에서 갱신 |
| 핫 패스(`data()`, 픽셀 루프) 과도한 객체 래핑 | 스크롤/분석 성능 저하 | 0절 규칙 3(R7) 핫 패스 무할당/내부 루프 분리 금지 준수 및 필요 시 `perf` 비교 |

---

## 6. 단계

### 6.1 단계표

| 단계 | 내용 | 상태 | 선행 | 근거 | 모델 | 기대 효과 |
|---|---|---|---|---|---|---|
| `0-1` | `ARCHITECTURE.md` 6절 20KB 청사진 재구성 및 `test_metadata_sync.py` 수동 심볼 강제 해제 | `미착수` | D2 | 4.1절 1항, R8 | Opus(구조) + Sonnet | 133KB -> 20KB 한눈에 들어오는 지도화, 이동 마찰 해소 |
| `0-2` | `verify_test_coverage.py` 1:1 파일 강제 완화 및 `test_coverage_exceptions.json` 정비 | `미착수` | D3 | 4.1절 2항 | Sonnet | `modules_without_test` 43건 형식 부채 제거, 전 함수 커버리지 유지 |
| `0-3` | CUI(`src/cui/`)와 Jupyter 노트북(`classifier.py`, `from src import *`, 노트북 템플릿, `CuiConfig`, `tabulate`, `TODO` 4절) 폐지 및 순수 3계층 전환 | `미착수` | `0-1`, `0-2` | 4.1절 3항, R5 | Sonnet | 약 1,370줄과 노트북 호환 족쇄 제거, 예외 12건 소멸, `config.py` 경량화 |
| `0-4` | `AGENTS.md`/`REVIEW.md`/`sync` 스킬 규칙 정립 + 파편 감시(`verify_module_size.py`) 및 문서 최신화 게이트(`sync_docs.py`, `INDEX-PLAN` 일치, `REVIEW_LOG` 알림, 크기/벽돌 줄 경고) 구축 | `미착수` | `0-3` | 4.1절 4항, R1, R4, R8 | Opus(규칙) + Sonnet(스크립트) | 재발 방지 규칙, 파편 감시, 문서 노후화 자동 차단 체계 확립 |
| `0-5` | 메타 문서 구조 건강화(`TERMINOLOGY.md` -> `docs/terminology/` 도메인 분리 + 폐기어 2단 분리, `README.md`/`docs/USER_GUIDE.md` 분리, `TODO.md` `6b` 체크리스트 -> `docs/QA_CHECKLIST.md`) | `미착수` | `0-4` | 4.1절 5항, R8 | Sonnet | 모든 상시 메타 문서 30KB 이하 경량화, 1회 읽기 확보 |
| `1-1` | `src/gui/encode/` 신설 (`encode_*` 16개 + `widgets` 2개 이동, `flow_layout`과 `compare_shortcut_pressed` 공용 분리) | `미착수` | `0-5`, D4 | 4.2절 1항, R7 | Sonnet | 인코딩 GUI 영역 독립, `gui/dialogs/` 1차 경량화 |
| `1-2` | `src/gui/compare/` 신설 (`frame_compare_*` 12개 이동) 및 `gui/widgets/`의 `preview` 전용 3개 이동 | `미착수` | `1-1` | 4.2절 2항, R7 | Sonnet | `gui/dialogs/` 11개로 정체성 회복, `preview -> dialogs` 의존 0건 |
| `1-3` | `service/sample_tuner_*` 2개 -> `service/encode/`, `core/encode_fingerprint` -> `core/encode/` 이동 | `미착수` | `0-5` | 4.2절 3항 | Sonnet | 인코딩 서비스/코어 오배치 해소 |
| `1-4` | `src/service/frame_analysis/` 신설 (`frame_*` 6개 이동, `frame_override_rows` 순환 방지 배치) 및 컨트롤러 배치 점검 | `미착수` | `1-3`, D4 | 4.2절 4항, R4, R7 | Sonnet | `service/` 직속 22개 -> 13개 수준으로 경량화, 순환 없음 |
| `2-1` | `encode_progress_window.py`(999), `encode_summary_view.py`(954) OOP 재편 및 초소형 조각 흡수 | `미착수` | `1-1` | 4.3절, R2, R3, R6 | Sonnet | `encode-history` 1단계 착수 길 확보 |
| `2-2` | `encode_service.py`(969) OOP 재편 및 `service/encode/` 소형 조각 3개 재정리 | `미착수` | `1-3` | 4.3절, R2, R3 | Sonnet | 인코딩 서비스 여유 확보와 파편 축소 |
| `3-1` | `video_table_view.py`(1000), `table_model.py`(987), `table_grouping.py`(980) OOP 재편 및 `gui/table/` 파편 12개 통폐합 | `미착수` | `1-2` | 4.3절, R2, R3, R6, R7 | Opus 설계 + Sonnet | `gui/table/` 48개 -> 38개 이하 축소, 핫 패스 보존, 한계 3개 해소 |
| `3-2` | `main_window.py`(999), `filter_bar.py`(974) OOP 재편, `build_menu_callbacks`(31인자) 정리 및 배선 파편 3개 흡수 | `미착수` | `1-1`, `3-1` | 4.3절, R2, R3, R6 | Sonnet | 메인 창/필터 바 여유 확보와 Fan-Out 감축 |
| `3-3` | `session_controller.py`(995) OOP 재편, `reevaluation_progress`/`view_persistence` 통합, 미실행 예외 4건 + `flush_pending_selection` 해소 | `미착수` | `1-4`, `3-2` | 4.3절, R2, R3 | Sonnet | `encode-history` 2-0/2단계 길 확보, `nondeterministic_functions` 0건 |
| `4-1` | `video_preview_window.py`(999), `settings_dialog.py`(997), `frame_analysis_controller.py`(994), `data_cleanup_controller.py`(694) OOP 재편 | `미착수` | `1-2` | 4.3절, R2, R3, R6 | Sonnet | GUI 잔여 990줄+ 3개와 디미터 체인 1위 컨트롤러 해소 |
| `4-2` | `frame_analysis_store.py`(998), `analysis_store.py`(981), `sample_tuner_service.py`(995) Repository/OOP 재편 | `미착수` | `1-3`, `1-4` | 4.3절, R2, R3 | Sonnet | 서비스 저장소/튜너 한계 파일 3개 해소 |
| `4-3` | `frame_compare_canvas.py`(986), `exception_rules_dialog.py`(978, `call_later` 정리), `frame_analysis.py`(962) 재편, `analyze_frames`/`preview_keys` 분해, `reanalysis_display` 흡수 | `미착수` | `1-2` | 4.3절, R2, R3, R7 | Sonnet | `src/` 900줄 이상 파일 0건 달성 |
| `4-4` | 구조 위생 청소(`messages.py` 역참조, `size_estimator` 중복 곱셈, `config.py` 경고, `TODO.md` 6.4절/7절 죽은 코드와 `6b` 이관 잔여 일괄 정리) | `미착수` | `4-1`, `4-2`, `4-3` | 4.3절 | Sonnet | `TODO.md` 2/5/6.4/7절 리팩터링 부채 일괄 종료 |
| `5-1` | (선택) `TODO.md` 6.5절 인메모리 캐시 개편 설계 및 스냅샷 경계 확정 | `보류` | `4-2`, `3-3`, D5 | 4.4절 | Opus | 단일 폴더 통합 스냅샷 설계 확정 |
| `5-2` | (선택) 통합 스냅샷 구현과 0-I/O 재평가 전환 | `보류` | `5-1` | 4.4절 | Sonnet | 설정/임계값 변경 시 디스크/DB 재조회 제거 |
| `5-3` | (선택) 전역 `CacheRegistry` 제거와 정리 | `보류` | `5-2` | 4.4절 | Sonnet | 캐시 수명 단순화 완료 |

* `5-1`~`5-3` 보류 사유: D5(별도 계획 분리 여부) 미결정. D5에서 별도 계획 분리를 채택하면 이 세 줄을 새 계획서로 옮긴다.

### 6.2 다음 순서

1. 사용자와 2.2절 D1~D6 결정 확정 -> 2.1절 승인 표 기록, 상태 `ready` 전환.
2. `0-1` -> `0-2` -> `0-3` -> `0-4` -> `0-5` 순으로 아키텍처 지도화, 게이트 정비, CUI/노트북 폐지, 메타 문서 건강화를 완료.
3. `1-1`~`1-4` 순수 패키지 이동을 연속 병합.
4. `2-1`~`2-2` 완료 시점에 `encode-history` 1단계 병행 가능 여부 확인.
5. `3-1`~`3-3` 완료 시점에 `encode-history` 2-0 조사 잠금 해제.
6. `4-1`~`4-4` 완료 후 정기 통합 리뷰(`REVIEW.md` 8절) 1회로 전체 구조 건전성 검증.

### 6.3 소단계 브리프 작성 지침

- 각 소단계 착수 직전, 대상 파일의 최신 줄 수, 호출 그래프, OOP 지표(메서드/필드/임포트 수)를 다시 실측해 분리 경계와 흡수할 파편 목록을 브리프에 구체적으로 적는다.
- `3-1`(`gui/table/`)과 `4-2`(`analysis_store`, `frame_analysis_store`)처럼 참조처가 10곳 이상인 허브는 구현 전에 특성화 테스트 고정과 인터페이스 설계 메모를 먼저 확인한다.

---

## 7. 수용 기준

### 전 단계 공통 조건

1. `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1` 오류, 경고(모듈 크기/문서 크기 소프트 경고 제외), 스킵 없이 통과.
2. `tests/tools/test_architecture.py`와 `tests/tools/test_metadata_sync.py` 통과(순수 3계층 방향, 1단계 깊이, `core` 영역 간 비임포트, `gui` 패키지 무순환, 문서 유령 경로 0건, `INDEX-PLAN` 일치).
3. 1~4단계에서는 PyQt6 데스크톱 앱의 외부 동작, 설정 JSONC 직렬화(구 `"cui"` 섹션 포함 기존 `data/config.json` 무오류 로드), SQLite 스키마 불변 유지.
4. 2~4단계에서 새로 만드는 모듈은 단일 호출자 80줄 미만 파편이 되지 않게 책임 단위로 응집시킨다.
5. **OOP 지표 개선 확인 (결정 R2)**: 2~4단계 완료 보고에 대상 거대 클래스(3.5절 기준)의 **메서드 수, `__init__` 필드 수, `src` 임포트 수(Fan-Out) 전후 비교**를 기록해 상태와 책임의 실질 이관을 확인한다.
6. **세부 원칙, PyQt6 관용구, 핫 패스 가드, i18n-ready 준수 (결정 R3, R6, R7, R8)**: 인자 8개 이상 Parameter Object(`slots=True`), 100줄 초과 로직 메서드/깊은 중첩/`self.a.b.c.d` 체인 해소, 허브 분리 전 특성화 테스트 고정, 전역 싱글턴 DI, GUI `pyqtSignal` 우선과 Qt 수명 정리, `data()`/`paint()` 무할당 1홉 조회와 픽셀 내부 루프 보존, 신설 `__init__.py` 빈 파일 유지, 새 `core`/`service` 모듈 한국어 직결 지양을 확인한다.

### 단계별 통과 조건

- **0단계 완료**: `ARCHITECTURE.md` 6절 30KB 이하 지도화, `verify_test_coverage.py` 전 함수 커버리지 유지 + D3 반영, CUI/노트북(`src/cui/`, `src/classifier.py`, `CuiConfig`, 노트북 템플릿, `tabulate`) 제거 및 구 `config.json` `"cui"` 무시 회귀 테스트와 순수 3계층 `test_architecture.py` 통과, `AGENTS.md`/`REVIEW.md` 죽은 `frozen` 0건 및 900줄 선제 분할 반영, `verify_module_size.py` 파편/미참조 경고 + `sync_docs.py` + `INDEX-PLAN` 일치 + `REVIEW_LOG` 알림 + 문서 크기/벽돌 줄 경고 작동, `docs/terminology/` 도메인 분리 + `README.md` 20KB 이하 + `docs/QA_CHECKLIST.md` 분리 완료.
- **1단계 완료**: `gui/dialogs/` 15개 이하, `gui/preview -> gui/dialogs` 임포트 0건, `service/` 직속 15개 이하, 오배치 파일 이동 완료, 신설 패키지 `__init__.py` 무재수출 유지.
- **2단계 완료**: `encode_progress_window.py`, `encode_summary_view.py`, `encode_service.py` 모두 800줄 이하 및 OOP 지표 감소.
- **3단계 완료**: `video_table_view.py`, `table_model.py`, `table_grouping.py`, `main_window.py`, `filter_bar.py`, `session_controller.py` 모두 800줄 이하, `gui/table/` 파일 수 48개 -> 38개 이하 감축, `nondeterministic_functions` 0건 달성.
- **4단계 완료**: `src/` 내 900줄 이상 파일 **0건**, `data_cleanup_controller.py` 디미터 체인 해소, `exception_rule_row.py` `call_later` 정리, `core/messages.py -> core/analysis` 역참조 0건, `size_estimator` 중복 곱셈 정리, `core/config.py` 화이트리스트 경고 해소, `TODO.md` 6.4절/7절 죽은 코드와 `6b` 이관 잔여 일괄 반영.

---

## 8. 진행 기록

없음(착수 전)

---

## 부록. 개정 이력

| 판 | 날짜 | 변경 내용 |
|---|---|---|
| v0.1~v0.8 | 2026-12-13 | 최초 초안(`698b79e` 실측) 및 결정 R0~R7(파편 감시 도구, OOP 4원칙, 세부 5원칙, 3계층 x 도메인 구조, CUI/노트북 폐지, PyQt6 관용구, 파이썬 핫 패스 가드) 단계적 수립 |
| v1.0 | 2026-12-13 | v0.1~v0.8 단일 계획 통합, 0절 재구조화, `0-3`(CUI/노트북 폐지) -> `0-4`(규칙/도구) 순서 정합화, 목표 디렉터리 트리 추가 |
| v1.1 | 2026-12-13 | `TODO.md` 전수 대조 누락 7건 보강(`data_cleanup_controller`, `flush_pending_selection`, `size_estimator` 중복 곱셈, `exception_rule_row` `call_later`, 미사용/죽은 코드 전체, `6b` 이관 잔여 13건, 8절 동기화 구멍) |
| v1.2 | 2026-12-13 | 결정 R8 추가 및 최종 다듬기: `ARCHITECTURE.md` 6절 20KB 청사진(`0-1`), `sync_docs.py`/`INDEX-PLAN` 일치/`REVIEW_LOG` 알림/문서 크기 및 벽돌 줄 경고(`0-4`), `docs/terminology/` 도메인 분리 + 폐기어 2단 분리 + `README`/`docs/USER_GUIDE.md` + `docs/QA_CHECKLIST.md` 분리(`0-5`), 후속 `terminology-i18n-catalog` 트랙과 i18n-ready 경계 반영 |
