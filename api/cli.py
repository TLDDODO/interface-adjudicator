"""Console entry point for the web client: `interface-adjudicator-web`.

Kept separate from api/main.py so importing the app never starts a server.
"""
from __future__ import annotations

import argparse


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="interface-adjudicator-web",
        description="Serve the web client and REST API (open the printed address in a browser).")
    ap.add_argument("--host", default="127.0.0.1",
                    help="interface to bind (default 127.0.0.1: localhost only)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--reload", action="store_true", help="reload on code changes (development)")
    args = ap.parse_args(argv)

    import uvicorn
    print(f"Interface Adjudicator: http://{args.host}:{args.port}/")
    uvicorn.run("api.main:app", host=args.host, port=args.port, reload=args.reload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
