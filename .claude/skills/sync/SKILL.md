---
name: sync
description: >-
  Use this skill when adding, deleting, or renaming modules under src/ or skills under
  .agents/skills, or changing GUI shortcuts, button labels, or domain terms. Synchronizes
  package exports, ARCHITECTURE.md, README.md, and IDE settings.
---

# 모듈, 문서 동기화 (`sync`)

1. export: 해당 패키지 `__init__.py`의 import와 `__all__` 갱신
2. 문서: `ARCHITECTURE.md` 모듈 표와 `README.md` 구조, 기능 설명, `docs/USER_GUIDE.md` 상세 사용법을 코드에 맞추고, 단축키(표는 `docs/USER_GUIDE.md`가 기준), 버튼 문구, 열 수 변경도 해당 문서에 반영
3. 스킬: 스킬을 추가, 삭제, 개명했다면 `README.md` 스킬 표와 `ARCHITECTURE.md` 스킬 목록을 갱신하고 `python scripts/sync_skills.py --write`로 사본 재생성
4. IDE 설정: `pyproject.toml` 규칙을 바꿨다면 `.vscode/settings.json`을 동기화
5. 스킬 참조: 모듈, 심볼을 개명, 이동했다면 `.agents/skills/*/SKILL.md`가 가리키는 파일 경로와 심볼(예: [`setting`](../setting/SKILL.md)의 `state_codec.py`, `CORE_SETTING_COUNT`)이 남아 있는지 검색해 갱신
6. 검증: `tests.tools.test_metadata_sync` 실행 후 `check.ps1`로 마무리

```powershell
.venv\Scripts\python.exe -m unittest tests.tools.test_metadata_sync -b
```
