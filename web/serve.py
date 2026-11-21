"""Production server for the web app (Waitress), for running it permanently on the shop PC.

    python -m web.serve                    # 127.0.0.1:5000, this PC only
    python -m web.serve --host 0.0.0.0     # every PC on the store network

HOST and PORT in .env are used when --host / --port are not given. Requests and errors are
written to logs/server.log (rotated) as well as the console. deploy/install-windows.ps1 runs
this automatically when Windows starts.
"""

from __future__ import annotations

import argparse
import logging
import os
from logging.handlers import RotatingFileHandler

from dotenv import load_dotenv
from waitress import serve

from web.app import DEFAULT_HOST, DEFAULT_PORT, PROJECT_DIR, create_app

LOG_DIR = PROJECT_DIR / "logs"
LOG_FILE = LOG_DIR / "server.log"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 5
SERVER_THREADS = 4


def configure_logging() -> None:
    """Log to logs/server.log (rotated) and the console."""
    LOG_DIR.mkdir(exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
    )
    console_handler = logging.StreamHandler()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in (file_handler, console_handler):
        handler.setFormatter(formatter)
        root.addHandler(handler)


def main(argv: list[str] | None = None) -> None:
    load_dotenv(PROJECT_DIR / ".env")
    parser = argparse.ArgumentParser(description="Run the invoice web app (production server).")
    parser.add_argument("--host", default=os.environ.get("HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", DEFAULT_PORT)))
    args = parser.parse_args(argv)

    configure_logging()
    app = create_app()
    logging.getLogger("invoice_extractor.web").info("Serving on http://%s:%s", args.host, args.port)
    serve(app, host=args.host, port=args.port, threads=SERVER_THREADS)


if __name__ == "__main__":
    main()
