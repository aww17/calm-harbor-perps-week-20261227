"""Sandbox entrypoint for Calm Harbor Perps (predicted-perps-week-01).

The make.fun grader runs this offline with no environment secrets; it
only copies the bind-by-receipt file from the repository root (/bot)
to /output/PREDICTED.json. The live trading bot is bot.py and runs on
our own infrastructure against predicted.gg.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    if not src.exists():  # local run beside the repo files
        src = Path(__file__).with_name("PREDICTED.json")
    try:
        shutil.copyfile(src, output_dir / "PREDICTED.json")
    except OSError as exc:
        print(f"PREDICTED.json could not be copied: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
