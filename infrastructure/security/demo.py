"""A trusted operator and an unprivileged psql client. Print only public control results."""
from contextlib import contextmanager
from http.client import HTTPConnection
import fcntl
import json
import os
from pathlib import Path
import re
from select import select
import subprocess
import sys
import time

from harness.access import decision

FEATURE = "minimal/HE-100"
AUDIT = []


def emit(event, **fields):
    entry = dict(feature_trace_id=FEATURE, event=event, at_ns=time.time_ns(), **fields)
    AUDIT.append(entry)
    print(json.dumps(entry), flush=True)


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def policy(role, action, expected, **args):
    result = decision(dict(feature_trace_id=FEATURE, action=action, role=role, **args))
    emit("policy", action=action, role=role, **result)
    check(result["verdict"] == expected, "Неожиданное решение OPA")


def exercise():
    policy("analyst", "read_spec", "ALLOW")
    policy("analyst", "edit", "DENY", scope="workspace")
    policy("worker", "edit", "ALLOW", scope="workspace")
    policy("reviewer", "approve_own_review", "DENY")
    policy("release", "release", "REQUIRE_APPROVAL", risk="high", owner_approved=False)
    policy("release", "release", "ALLOW", risk="low")
    policy("reviewer", "read_data", "DENY", scope="draft", owner_approved=True)


def vault(method, path, body=None):
    token = Path("/operator/token").read_text().strip()
    conn = HTTPConnection("127.0.0.1", 8200, timeout=6)
    try:
        conn.request(method, "/v1/" + path, body, {"X-Vault-Token": token,
                                                  "Content-Type": "application/json"})
        response = conn.getresponse()
        check(response.status in (200, 204), "Vault отклонил операцию")
        return json.loads(response.read(16384) or b"{}")
    finally:
        conn.close()


@contextmanager
def client(login):
    # Do not pass the Vault token or credentials on the command line or in the query.
    env = dict(PATH=os.environ["PATH"], PGUSER=login["username"], PGPASSWORD=login["password"],
               PGCONNECT_TIMEOUT="3", PGSSLMODE="disable")
    with subprocess.Popen(["psql", "-XqAtw", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
                           "-d", "postgres"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=env) as proc:
        try:
            yield proc
        finally:
            proc.stdin.close()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()


def sample(proc):
    query = b"SELECT pg_backend_pid(), count(*), coalesce(max(id),0), (SELECT rolcanlogin FROM pg_roles WHERE rolname=session_user), has_table_privilege('source','SELECT') FROM visible;\n"
    proc.stdin.write(query)
    proc.stdin.flush()
    check(select([proc.stdout], [], [], 5)[0], "Таймаут чтения PostgreSQL")
    pid, count, maximum, can_login, raw = proc.stdout.readline().decode().strip().split("|")
    check(raw == "f" and count == maximum, "Нарушена изоляция данных")
    return pid, int(count), can_login == "t"


def read(mode):
    policy("reviewer", "read_data", "REQUIRE_APPROVAL", scope="published", owner_approved=False)
    emit("access", status="NO_GRANT", rows=0, same_session=False)
    if mode == "request":
        return
    # Confirmation is a course fixture in automatic tests, or the explicit owner command.
    emit("approval", source="operator" if mode == "approve" else "test_fixture")
    policy("reviewer", "read_data", "ALLOW", scope="published", owner_approved=True)
    expiry = mode == "expire"
    role = "short" if expiry else "reader"
    lease = vault("GET", "database/creds/" + role)
    lease_id = lease["lease_id"]
    check(re.fullmatch("database/creds/" + role + "/[A-Za-z0-9_-]+", lease_id),
          "Неизвестная аренда")
    check(0 < lease["lease_duration"] <= (8 if expiry else 90), "Неверный срок")
    login = lease["data"]
    with client(login) as proc:
        session, count, enabled = sample(proc)
        check(count == 1 and enabled, "Ожидалась ровно одна разрешённая строка")
        emit("access", status="OK", rows=count, same_session=True, ttl=lease["lease_duration"])
        if not expiry:
            vault("PUT", "sys/leases/revoke/" + lease_id, '{"sync":true}')
        end = time.monotonic() + 24
        while True:
            pid, count, enabled = sample(proc)
            check(pid == session, "Сеанс заменён")
            if count == 0 and not enabled:
                break
            check(time.monotonic() < end, "Не дождались отзыва в PostgreSQL")
            time.sleep(0.3)
        emit("access", status="EXPIRED" if expiry else "REVOKED", rows=0, same_session=True)
    with client(login) as attempt:
        check(attempt.wait(5) == 2, "Ожидался отказ при входе после отзыва")
    emit("login", status="DENIED")


def main():
    mode = sys.argv[1]
    if mode == "policy":
        exercise()
    elif mode == "all":
        output = Path("/audit/latest.json")
        with output.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            output.unlink(missing_ok=True)
            exercise()
            read("revoke")
            read("expire")
            temporary = output.with_suffix(".next")
            temporary.write_text(json.dumps(AUDIT) + "\n")
            temporary.replace(output)
    elif mode in ("revoke", "expire", "request", "approve"):
        read(mode)
    else:
        raise RuntimeError("Допустимы policy, request, approve, revoke, expire, all")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(error.args[0])
    except Exception:
        # A Vault error body, server message or a psql response can contain private fields.
        sys.exit("Проверьте docker compose ps и запустите профиль security заново.")
