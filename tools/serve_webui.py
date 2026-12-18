#!/usr/bin/env python3
"""Serve the ECG-Gen web UI on localhost.

Web Serial (Chrome/Edge) requires a secure context; http://localhost is
treated as secure, so opening the page through this server is the reliable
way to use the control panel.

Usage:
    python tools/serve_webui.py [--port 8000] [--no-browser]
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os
import socket
import sys
import threading
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep the console readable
        pass


def choose_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit(f"no free port in {preferred}..{preferred + 19}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    if not os.path.isdir(WEB_DIR):
        print(f"web directory not found: {WEB_DIR}", file=sys.stderr)
        return 1

    port = choose_port(args.port)
    handler = functools.partial(QuietHandler, directory=WEB_DIR)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{port}/"
    print("ECG-Gen Web UI")
    print(f"  打开: {url}")
    print("  浏览器: Chrome / Edge（Web Serial）")
    print("  连接设备: 右上角「连接设备」选择 STM32 Virtual COM Port")
    print("  停止: Ctrl+C")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
