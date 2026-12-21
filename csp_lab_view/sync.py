"""Replay retained training data without starting a new run."""
import argparse
import os
import time
from . import Transport
from .outbox import Outbox, RETRY_SECONDS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="retry until uploads finish")
    args = parser.parse_args()
    url = os.getenv("CSP_LAB_VIEW_URL")
    password = os.getenv("CSP_LAB_VIEW_PASSWORD")
    if not url or not password:
        parser.error("Set CSP_LAB_VIEW_URL and CSP_LAB_VIEW_PASSWORD")
    box = Outbox(Transport(url, password, 30))
    while True:
        state = box.attempt()
        if state == "empty":
            print("No pending uploads.")
            return
        if not args.watch or state in ("auth", "blocked"):
            raise SystemExit(f"Pending uploads retained ({state}): {box.path}")
        time.sleep(RETRY_SECONDS if state == "offline" else .5)


if __name__ == "__main__":
    main()
