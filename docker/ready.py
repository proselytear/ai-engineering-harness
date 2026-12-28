"""Check the internal data path before the first event. Never read a token."""
from http.client import HTTPConnection, HTTPException
from time import monotonic, sleep

checks = {"collector": (4318, "/v1/traces"), "grafana": (3000, "/api/health"),
          "tempo": (3200, "/ready"), "mimir": (9009, "/ready"), "loki": (3100, "/ready")}
deadline = monotonic()+150
while checks:
    for host, (port, path) in list(checks.items()):
        conn = HTTPConnection(host, port, timeout=3)
        try:
            if host == "collector":
                conn.request("POST", path, b"{}", {"Content-Type":"application/json"})
            else:
                conn.request("GET", path)
            if conn.getresponse().status == 200:
                print(host, "OK", flush=True)
                del checks[host]
        except (OSError, HTTPException):
            pass
        finally:
            conn.close()
    if checks:
        if monotonic() >= deadline:
            raise SystemExit("Нет готовности. Выполните docker compose logs --tail 40 " + " ".join(checks))
        sleep(2)
