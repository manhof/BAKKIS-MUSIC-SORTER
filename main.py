"""BAKKIS MUSIC SORTER v2 entry point (pywebview app or headless Local API daemon)."""

import sys


def _run() -> int:
    if "--local-api-daemon" in sys.argv:
        from bakkis_sorter.local_api.daemon import run_daemon_forever

        return run_daemon_forever()
    from bakkis_sorter.app import main

    return main()


if __name__ == "__main__":
    raise SystemExit(_run())
