"""Runs the oversight map's prototype for the judge pages, and stops it with them.

    python -m comprehension_analysis.judge_ui.oversight_child <script> <the script's arguments>

The pages (oversight.py) start this in a process group of its own, so that the prototype and
every call to Claude Code it has going can be stopped together. If the pages go away without
stopping it, because their terminal was closed or the app was killed, this notices that the
process that started it is gone and stops the group itself. A map is never left asking a
model with nobody at the page.

The prototype's file is run as its own command would run it, with its own arguments.
"""

from __future__ import annotations

import os
import runpy
import signal
import sys
import threading
import time

PARENT = "JUDGE_PAGES_PID"  # the process to stop with, as the pages give it


def stop_with(parent: int, every: float = 2.0) -> None:
    """Wait until the process that started this one is no longer its parent, then end this
    process and what it started: its whole group, when the group is its own."""
    while os.getppid() == parent:
        time.sleep(every)
    try:
        if os.getpgrp() == os.getpid():  # never a group this program was only put in
            # Killed, not asked: nobody is left to wait for a call that doesn't heed asking.
            os.killpg(os.getpgrp(), signal.SIGKILL)
    finally:
        os._exit(1)


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("usage: python -m comprehension_analysis.judge_ui.oversight_child <script> ...")
    parent = os.environ.get(PARENT, "")
    if parent.isdigit() and hasattr(os, "killpg"):
        if os.getppid() != int(parent):
            sys.exit("the pages that started this are gone: nothing was run")
        threading.Thread(target=stop_with, args=(int(parent),), daemon=True).start()
    sys.argv = sys.argv[1:]  # as the script's own command has them
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
