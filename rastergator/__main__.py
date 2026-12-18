"""Run RasterGator locally:  python -m rastergator  (or RasterGator.bat / run.ps1 on Windows)."""
from __future__ import annotations

import argparse
import os
import threading
import webbrowser


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="rastergator", description="RasterGator — calm, local-first, non-destructive photo editor")
    parser.add_argument("--host", default=os.environ.get("RASTERGATOR_HOST", "127.0.0.1"), help="Interface to bind (default: 127.0.0.1, local only)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("RASTERGATOR_PORT", "8765")), help="Port to serve on (default: 8765)")
    parser.add_argument("--data", default=None, help="Folder for projects and assets (default: ./data or $RASTERGATOR_DATA)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")
    parser.add_argument("--log-level", default="info", choices=["critical", "error", "warning", "info", "debug"], help="Server log level")
    args = parser.parse_args(argv)

    if args.data:
        os.environ["RASTERGATOR_DATA"] = os.path.abspath(args.data)
    if not os.environ.get("RASTERGATOR_DATA"):
        # Default inside the repository (ignored by git) so projects survive reinstalls.
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        os.environ["RASTERGATOR_DATA"] = os.path.join(repo_root, "data")

    import uvicorn

    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}"
    print("\n  RasterGator — calm, capable photo editing")
    print(f"  Open:      {url}")
    print(f"  Projects:  {os.environ['RASTERGATOR_DATA']}")
    print("  Privacy:   local only. No accounts, no uploads, no telemetry.\n")

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    uvicorn.run("rastergator.app:app", host=args.host, port=args.port, log_level=args.log_level, access_log=False)


if __name__ == "__main__":
    main()
