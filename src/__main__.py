"""python -m src 루트 패키지 GUI 진입점"""

from __future__ import annotations

import sys

from src.gui import run_gui

if __name__ == "__main__":
    sys.exit(run_gui())
