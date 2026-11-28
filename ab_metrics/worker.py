import argparse
import logging
import math
import os
import signal
from threading import Event

from sqlalchemy.exc import OperationalError

from ab_metrics.database import make_engine
from ab_metrics.metrics import refresh_metrics

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description="Refresh experiment metrics")
    parser.add_argument("--once", action="store_true", help="Refresh once and exit")
    parser.add_argument("--interval", type=float, default=os.getenv("WORKER_INTERVAL", "2"))
    args = parser.parse_args()
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval must be a positive, finite number")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    stop = Event()

    def request_stop(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    engine = make_engine()
    try:
        if args.once:
            updated = refresh_metrics(engine)
            logger.info("Refreshed %d experiments", updated)
            return

        while not stop.is_set():
            try:
                updated = refresh_metrics(engine)
                if updated:
                    logger.info("Refreshed %d experiments", updated)
            except OperationalError:
                logger.exception("Could not refresh metrics. Retrying.")

            stop.wait(args.interval)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
