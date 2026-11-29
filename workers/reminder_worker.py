"""
DoseWeave AI - Independent Background Reminder Worker
Runs independently of Streamlit browser sessions and page reruns.

Usage:
  python workers/reminder_worker.py                 # Continuous polling loop
  python workers/reminder_worker.py --once          # Process one cycle and exit
  python workers/reminder_worker.py --interval 30   # Custom poll interval (seconds)
"""

import os
import sys
import time
import signal
import socket
import argparse
from dotenv import load_dotenv

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

load_dotenv(os.path.join(ROOT_DIR, ".env"))

from database.database import init_db, upsert_worker_heartbeat
from services.reminder_service import reminder_service
from utils.logging_config import logger


class GracefulKiller:
    stop_requested = False

    def __init__(self):
        signal.signal(signal.SIGINT, self._handle)
        signal.signal(signal.SIGTERM, self._handle)

    def _handle(self, signum, frame):
        logger.info(f"Received signal {signum}; shutting down reminder worker gracefully...")
        self.stop_requested = True


def main():
    parser = argparse.ArgumentParser(description="DoseWeave AI Independent Background Reminder Worker")
    parser.add_argument("--once", action="store_true", help="Run a single reminder processing cycle and exit.")
    parser.add_argument(
        "--interval",
        type=int,
        default=int(os.getenv("REMINDER_POLL_INTERVAL_SECONDS", "30")),
        help="Polling interval in seconds (default: 30).",
    )
    args = parser.parse_args()

    init_db()
    worker_id = f"worker-{socket.gethostname()}-{os.getpid()}"
    killer = GracefulKiller()

    logger.info(f"Starting DoseWeave independent reminder worker ({worker_id}, interval={args.interval}s)")
    upsert_worker_heartbeat(worker_id, status="running")

    try:
        while not killer.stop_requested:
            try:
                stats = reminder_service.process_due_reminders(worker_id=worker_id)
                upsert_worker_heartbeat(
                    worker_id,
                    status="running",
                    processed_delta=stats.get("processed", 0),
                    error_delta=stats.get("failed", 0),
                )
            except Exception as exc:
                logger.error(f"Worker cycle error: {exc}")
                upsert_worker_heartbeat(worker_id, status="error", error_delta=1, last_error=str(exc))

            if args.once:
                break

            slept = 0
            while slept < max(1, args.interval) and not killer.stop_requested:
                time.sleep(1)
                slept += 1
    finally:
        upsert_worker_heartbeat(worker_id, status="stopped")
        logger.info(f"DoseWeave reminder worker {worker_id} stopped cleanly.")


if __name__ == "__main__":
    main()
