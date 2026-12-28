"""Экспорт данных текущего процесса через явный флаг --observe."""
from http.client import HTTPConnection, HTTPException
import json

SERVICE = "harness"


def attrs(values):
    return [{"key": k, "value": {"stringValue": str(v)}} for k, v in values.items()]


def packets(result):
    trace_id = result["trace_id"]
    start = result["started_at_ns"]
    end = max(start + 1, result["events"][-1]["at_ns"])
    parent = result["events"][-1]["span_id"]
    common = {k: result[k] for k in ("trace_id", "run_id", "feature", "project_id",
                                       "harness_version", "contract_sha256", "feature_trace_id")}
    rows = []
    spans = []
    previous = start
    for event in result["events"]:
        kind = event["event"]
        root = kind == "finish"
        fields = dict(common, event=kind, ok=event["ok"])
        if root:
            fields.update((k, result[k]) for k in ("code", "revision", "model", "strategy",
                          "provider", "source_reads", "sends", "spent", "routing_version") if k in result)
        if "input_index" in event:
            fields["input_index"] = event["input_index"]
        span_id = event["span_id"]
        now = max(previous, min(end, event["at_ns"]))
        span = dict(name="harness.run" if root else "harness." + kind, traceId=trace_id,
                    spanId=span_id, kind=1, startTimeUnixNano=str(start if root else previous),
                    endTimeUnixNano=str(end if root else now), attributes=attrs(fields),
                    status={"code": 1 if event["ok"] else 2})
        if not root:
            span["parentSpanId"] = parent
        spans.append(span)
        rows.append(dict(timeUnixNano=str(now), observedTimeUnixNano=str(end), flags=1,
                         traceId=trace_id, spanId=span_id,
                         body={"stringValue": json.dumps(fields, separators=(",", ":"))}))
        previous = now
    labels = attrs({"outcome": "ok" if result["ok"] else "denied",
                    "strategy": result.get("strategy", "none")})
    data = {"completed_unixtime": end / 1e9, "duration_seconds": result["duration_ns"] / 1e9,
            "reads": result["source_reads"], "sends": result["sends"], "spent": result["spent"]}
    metrics = [dict(name="harness_last_" + key, gauge={"dataPoints": [
        dict(timeUnixNano=str(end), asDouble=value, attributes=labels)]})
        for key, value in data.items()]

    def packet(resource, scope, field, contents):
        return {resource: [{"resource": {"attributes": attrs({"service.name": SERVICE})},
                            scope: [{"scope": {"name": SERVICE}, field: contents}]}]}
    return {"traces": packet("resourceSpans", "scopeSpans", "spans", spans),
            "logs": packet("resourceLogs", "scopeLogs", "logRecords", rows),
            "metrics": packet("resourceMetrics", "scopeMetrics", "metrics", metrics)}


def export(result):
    for signal, packet in packets(result).items():
        conn = HTTPConnection("127.0.0.1", 24318, timeout=5)
        try:
            conn.request("POST", "/v1/" + signal, json.dumps(packet).encode(),
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            body = json.loads(response.read(4096))
            if response.status != 200 or not isinstance(body, dict) or body.get("partialSuccess"):
                return False
        except (HTTPException, OSError, ValueError, RecursionError):
            return False
        finally:
            conn.close()
    return True
