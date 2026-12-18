"""CLI entrypoint for the standalone Music Sorter Local API daemon (`python -m bakkis_sorter.local_api`)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from .daemon import daemon_status, run_daemon_forever


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Music Sorter Local Promo Metadata API daemon")
    ap.add_argument("--serve", action="store_true", help="Run the read-only Local API server on 127.0.0.1")
    ap.add_argument("--status", action="store_true", help="Print live Local API status as JSON")
    args = ap.parse_args(argv)

    if args.status:
        print(json.dumps(daemon_status(), indent=2))
        return 0
    if args.serve:
        return run_daemon_forever()

    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
