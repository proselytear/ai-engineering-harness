"""Exercise Hermes CLI on loopback with a disposable profile and no LLM."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading


def run(*args):
    result = subprocess.run(["hermes", *args], text=True, capture_output=True, timeout=60)
    if result.returncode:
        # Subscription output may contain a generated secret. Do not echo it.
        raise SystemExit(f"Ошибка hermes {args[0]} {args[1]}, код {result.returncode}")
    return result.stdout


def cron(home):
    run("cron", "create", "0 9 * * 1-5", "Review HE-100", "--name", "HE-100",
        "--deliver", "local", "--failure-deliver", "local", "--paused",
        "--paused-reason", "Exercise only")
    job, = json.loads((home / "cron/jobs.json").read_text())["jobs"]
    if job["enabled"] or job.get("last_run_at") or "HE-100" not in run("cron", "list", "--all"):
        raise SystemExit("Проверьте состояние задания в Hermes Cron")
    print("cron HE-100: paused, executions=0", flush=True)


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.events.append((
            self.path, data.get("test") is True, bool(self.headers.get("X-Webhook-Signature-V2")),
        ))
        self.send_response(202)
        self.end_headers()
        self.wfile.write(b"fixture-accepted")


def webhook(home):
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        server.events = []
        settings = {"enabled": True, "extra": {
            "host": "127.0.0.1", "port": server.server_port, "secret": secrets.token_hex(24),
        }}
        (home / "config.yaml").write_text(json.dumps({"platforms": {"webhook": settings}}))
        run("webhook", "subscribe", "he-100", "--prompt", "Review HE-100", "--deliver", "log")
        if "he-100" not in run("webhook", "list"):
            raise SystemExit("Подписка не найдена")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run("webhook", "test", "he-100")
        finally:
            server.shutdown()
            thread.join(3)
        run("webhook", "remove", "he-100")
        if server.events != [("/webhooks/he-100", True, True)] or "he-100" in run("webhook", "list"):
            raise SystemExit("Не подтверждена тестовая доставка или удаление подписки")
        print("webhook /webhooks/he-100: POST=1 HTTP=202 signature_header=present subscription=removed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(HERMES_HOME=home, HOME=home, HERMES_WRITE_SAFE_ROOT=home)
        cron(Path(home))
        webhook(Path(home))
