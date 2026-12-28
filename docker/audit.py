"""Send the public evidence of the last completed access test, without issuer rights."""
from collections import Counter
import json
from pathlib import Path
from uuid import uuid4

from harness.signals import attrs, send

# No free text or secret material is part of this projection.
VALUES = {
    "event": {"policy", "approval", "access", "login"},
    "action": {"read_spec", "inspect", "approve_own_review", "edit", "release", "read_data"},
    "role": {"analyst", "worker", "reviewer", "release"},
    "verdict": {"ALLOW", "DENY", "REQUIRE_APPROVAL"},
    "version": {"access-v1"},
    "status": {"NO_GRANT", "OK", "REVOKED", "EXPIRED", "DENIED"},
    "source": {"test_fixture", "operator"},
}


def project(row):
    item = {k: v for k, v in row.items() if isinstance(v, str) and v in VALUES.get(k, ())}
    if "event" not in item or row["feature_trace_id"] != "minimal/HE-100":
        raise ValueError("Неизвестный тип события или задача")
    if type(row.get("rows")) is int and row["rows"] in (0, 1):
        item["rows"] = row["rows"]
    if type(row.get("same_session")) is bool:
        item["same_session"] = row["same_session"]
    return item


def export(records):
    rows = [project(r) for r in records]
    times = [r["at_ns"] for r in records]
    if not all(type(t) is int and t > 0 for t in times) or times != sorted(times):
        raise ValueError("Порядок наблюдений нарушен")
    if [r["status"] for r in rows if r["event"] == "access"] != [
            "NO_GRANT", "OK", "REVOKED", "NO_GRANT", "OK", "EXPIRED"]:
        raise ValueError("Выполните access-test до конца.")
    trace = uuid4().hex
    root = uuid4().hex[:16]
    common = dict(trace_id=trace, run_id=trace, feature_trace_id="minimal/HE-100")
    spans, logs, counts = [], [], Counter()
    spans.append(dict(name="access.test", traceId=trace, spanId=root, kind=1,
                      startTimeUnixNano=str(times[0]), endTimeUnixNano=str(times[-1]+1),
                      attributes=attrs(common)))
    for i, (r, t) in enumerate(zip(rows, times)):
        span = uuid4().hex[:16]
        fields = dict(common, **r, step=i+1)
        spans.append(dict(name="access." + r["event"], traceId=trace, spanId=span,
                          parentSpanId=root, kind=1, attributes=attrs(fields),
                          startTimeUnixNano=str(t), endTimeUnixNano=str(t+1)))
        logs.append(dict(timeUnixNano=str(t), observedTimeUnixNano=str(times[-1]),
                         traceId=trace, spanId=span, flags=1,
                         body={"stringValue": json.dumps(fields, separators=(",", ":"))}))
        counts[(r["event"], r.get("status", r.get("verdict", "checked")))] += 1
    points = [dict(timeUnixNano=str(times[-1]), asDouble=count,
                   attributes=attrs(dict(event=kind, outcome=outcome)))
              for (kind, outcome), count in counts.items()]
    metrics = [dict(name="access_last_events", gauge=dict(dataPoints=points))]
    data = {}
    for kind, suffix, items in [("logs", "Logs", logs), ("traces", "Spans", spans),
                                 ("metrics", "Metrics", metrics)]:
        key = "logRecords" if kind == "logs" else suffix.lower()
        data[kind] = {"resource"+suffix: [{
            "resource": {"attributes": attrs({"service.name": "access-demo"})},
            "scope"+suffix: [{"scope": {"name": "access-demo"}, key: items}]}]}
    if not send(data):
        raise SystemExit("Проверьте collector. Не считайте отсутствующий журнал успешной проверкой.")
    print(json.dumps(dict(common, events=len(rows))))


if __name__ == "__main__":
    report = Path("/audit/latest.json")
    if not report.exists():
        raise SystemExit("Сначала выполните docker compose run --rm --build access-test")
    export(json.loads(report.read_bytes()))
