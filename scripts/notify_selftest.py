#!/usr/bin/env python3
"""Local end-to-end notification self-test using apprise's json:// sink.

Starts a loopback HTTP sink, asks QuotaPilot's notifier to deliver a message,
and exits 0 only if apprise actually POSTed the notification.
"""

from __future__ import annotations

import http.server
import json
import sys
import threading

from fleet_hub.config import RuntimeSecrets
from fleet_hub.notifier import send_notification


class Sink(http.server.BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler name
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length).decode("utf-8", "replace")
        try:
            self.received.append(json.loads(body))
        except json.JSONDecodeError:
            self.received.append({"raw": body})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


def main() -> int:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Sink)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        secrets = RuntimeSecrets(fleet_notify_urls=f"json://127.0.0.1:{port}/quotapilot")
        ok, message = send_notification(secrets, "QuotaPilot notify self-test", "hello from release check")
        print(f"send_notification ok={ok} message={message}")
        print(f"received={len(Sink.received)}")
        if Sink.received:
            print(json.dumps(Sink.received[0], ensure_ascii=False)[:500])
        return 0 if ok and Sink.received else 1
    finally:
        server.shutdown()
        thread.join(timeout=3)


if __name__ == "__main__":
    sys.exit(main())
