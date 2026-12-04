"""Top-level PyInstaller entrypoint for Music Toolbox."""

from __future__ import annotations

import sys
import traceback


def _run() -> int:
    try:
        from music_toolbox.app import main

        return main()
    except Exception:
        if "--smoke-test" in sys.argv:
            traceback.print_exc()
            return 1
        raise


if __name__ == "__main__":
    rc = _run()
    try:
        from music_toolbox.app import exit_process_cleanly

        exit_process_cleanly(rc)
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(rc)
