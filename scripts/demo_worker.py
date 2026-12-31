"""Harmless background worker for safe restart demonstration."""
import argparse
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target-id", default="demo-worker")
    args = parser.parse_args()

    hb = Path(f"index/{args.target_id}.heartbeat")
    hb.parent.mkdir(parents=True, exist_ok=True)
    print(f"[{args.target_id}] worker started, pid heartbeat file {hb}")
    while True:
        hb.write_text(str(time.time()), encoding="utf-8")
        time.sleep(1)


if __name__ == "__main__":
    main()
