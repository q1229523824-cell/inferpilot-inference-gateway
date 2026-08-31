from __future__ import annotations

import argparse

import uvicorn

from inferpilot.config import Settings


def main() -> None:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Run the InferPilot gateway")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    args = parser.parse_args()
    uvicorn.run("inferpilot.app:app", host=args.host, port=args.port)
