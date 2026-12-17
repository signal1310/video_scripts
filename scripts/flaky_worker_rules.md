# Flaky-test hardening: shared rules for the cleanup workers

These tests are in the open confirmed backlog: they failed in a check run, then passed again, so they are flaky. Every change must be justified by a concrete race you can point at in the test code, not by a guess.

## What to do for each test in your list

1. Read the listed tests and the code they exercise.
2. Classify each test:
   - Real race or hidden dependency: fix it so the test is deterministic. Preferred fixes, in this order:
     - call the function or slot directly, or fire the timer directly, instead of waiting for it (AGENTS.md 3.2 asks for this);
     - wait for the actual condition with a bounded poll or an event-loop wait on a signal, using a helper that already exists in `tests/_gui_helpers.py` (read it first and reuse it);
     - for shared global state (clipboard, active window, patched attributes), save and restore it in `setUp`/`addCleanup`.
   - Not a real race (the state is set synchronously, or the fixed delay only proves a negative with a wide margin and cannot fail by being slow): leave the test unchanged and list it in your final message with one line of reason.
3. Never weaken an assertion, never delete a check, never add `skip`/`expectedFailure`, never fix by only raising a timeout or adding a bare `sleep`. A longer bounded wait on a real condition is fine.
4. Do not change anything under `src/`. If a test cannot be made deterministic without a source change, leave it and describe the needed seam in the final message.
5. Verify each fixed module: run it normally with `unittest -b` (GUI tests with `QT_QPA_PLATFORM=offscreen`), then `.venv\Scripts\python.exe scripts/flaky_repeat.py <module> --times 20 --load 8` must report 0 failures. Run commands in the foreground with output redirected to a temp file under `$TEMP`, then read the tail.
6. Do not run `git commit` or `scripts/check.ps1` (`docs/review.md` 7.3 / bridge worker rule). Before finishing, run Ruff and BasedPyright on the changed test files, leave `.bridge_commit_message.txt` in the worktree root with a Korean `test:` subject and the changed module names/summary in the body (no `Co-Authored-By` trailer), and do not edit files outside your `allowed_paths`.
7. Keep tests that are order-sensitive honest: do not hide ordering problems by running the test in isolation from the rest of its class.
8. In the final message report: modules changed, tests left unchanged with reasons, tests you could not fix with the missing seam, and the `flaky_repeat` result of each changed module.

## Reproduction tool

`.venv\Scripts\python.exe scripts/flaky_repeat.py <module-or-test ids...> --times N --load M` runs the targets N times with M CPU-busy processes. Several targets are run in the given order inside each repetition (useful for order tests).
