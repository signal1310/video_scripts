---
name: sync
description: >-
  Use this skill when adding, deleting, or renaming modules under src/ or skills under
  .agents/skills, or changing GUI shortcuts, button labels, domain terms, or runtime
  policies/calibration constants. Synchronizes package exports, ARCHITECTURE.md,
  README.md, docs/user_guide.md, docs/policy/, TODO.md, and IDE settings.
---

# 모듈, 문서 동기화 (`sync`)

1. export: 기존에 재수출을 두는 패키지라면 `__init__.py`의 import와 `__all__`을 갱신하고, 신설 패키지 `__init__.py`는 무거운 재수출 없이 비워 지연 임포트를 유지
2. 문서: `docs/architecture.md`(1절 영역 패키지 목록, 3절 패키지 지도, 존재하지 않는 경로 제거), `README.md` 구조/기능 설명, `docs/user_guide.md` 상세 사용법, `docs/policy/`(도메인 규칙, 경계, 기각 대안)와 `docs/policy/calibration.md`(상수 실측 근거, `AGENTS.md` 7.1절), `docs/todo.md` 관련 경로/설명을 코드에 맞춤(검토 담당을 둔 작업의 `docs/todo.md`는 `docs/review.md` 1절, 7.1절에 따라 검토 담당이 갱신). 단축키(표는 `docs/user_guide.md` 기준), 버튼 문구, 열 수와 설정 키 수도 반영하되 파일 수/줄 수 같은 변동 수치는 적지 않음(`AGENTS.md` 4절)
3. 스킬: 스킬을 추가, 삭제, 개명했다면 `README.md` 스킬 표와 `docs/architecture.md` 스킬 목록을 갱신하고 `python scripts/sync_skills.py --write`로 사본 재생성
4. IDE 설정: `pyproject.toml` 규칙을 바꿨다면 `.vscode/settings.json`을 동기화
5. 스킬 참조: 모듈, 심볼을 개명, 이동했다면 `.agents/skills/*/SKILL.md`가 가리키는 파일 경로와 심볼(예: [`setting`](../setting/SKILL.md)의 `state_codec.py`, `CORE_SETTING_COUNT`)이 남아 있는지 검색해 갱신
6. 검증: `tests.tools.test_metadata_sync`, `tests.tools.test_architecture`, `tests.tools.test_check_meta_reminders` 실행 후 `check.ps1`로 마무리

```powershell
.venv\Scripts\python.exe -m unittest tests.tools.test_metadata_sync tests.tools.test_architecture tests.tools.test_check_meta_reminders -b
```
