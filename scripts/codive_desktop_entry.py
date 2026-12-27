"""Frozen GUI Desktop Entrypoint for PyInstaller (`CoDive.exe`)."""

from __future__ import annotations

import multiprocessing
import os
import sys


def _launch() -> int:
    multiprocessing.freeze_support()
    os.environ.setdefault("CODIVE_FROZEN_APP", "1")
    from nano_skydive.main import main

    return main()


if __name__ == "__main__":
    raise SystemExit(_launch())
