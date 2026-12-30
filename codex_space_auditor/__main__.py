import argparse
import json
from pathlib import Path

from .scanner import ScanLimitExceeded, audit


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Count files and bytes in an explicit sample tree."
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--images", action="store_true", help="Also inspect JSONL image payloads")
    parser.add_argument("--max-entries", type=int, default=10000)
    parser.add_argument("--max-bytes", type=int, default=256 * 1024 * 1024)
    parser.add_argument("--max-records", type=int, default=50000)
    args = parser.parse_args(argv)
    try:
        report = audit(**vars(args))
    except ScanLimitExceeded as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    except (OSError, ValueError):
        print(json.dumps({"error": "invalid_or_unreadable_input"}))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
