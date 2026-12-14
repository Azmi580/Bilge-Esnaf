"""İşçi süreci: `python -m esnaf.entrypoints.worker`. SIGTERM ile temiz kapanır."""

from __future__ import annotations

import logging
import signal
import time

from esnaf.config import get_settings
from esnaf.entrypoints.bootstrap import build_container, configure_logging

log = logging.getLogger("esnaf.worker")


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level)
    container = build_container(s)
    stopping = False

    def stop(*_: object) -> None:
        nonlocal stopping
        stopping = True
        log.info("kapanış sinyali alındı")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("işçi başladı (llm=%s)", s.llm_backend)
    while not stopping:
        try:
            busy = container.worker.run_once()
        except Exception:
            log.exception("işçi turu hata verdi")
            busy = False
        if not busy:
            time.sleep(s.worker_poll_interval_s)


if __name__ == "__main__":
    main()
