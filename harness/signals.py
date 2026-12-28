"""Экспорт данных текущего процесса через явный флаг --observe."""
from http.client import HTTPConnection, HTTPException
import json
import os

from .contract import CAPABILITIES

SERVICE = "harness"


class Observation:
    """Данные одного запуска только для OTLP. Не входят в контракт и журнал v1."""

    def __init__(self):
        self.context = {}
        self.tokens = {}

    def describe(self, project, feature_id):
        policy = project["policy"]
        self.context["policy_version"] = policy["version"]
        feature = project["features"].get(feature_id)
        if feature:
            role = feature["role"]
            allowed = CAPABILITIES[role].intersection(policy["allowed_tools"])
            self.context.update(role=role, revision=feature["revision"],
                                allowed_tools=sorted(allowed), expected_inputs=len(feature["inputs"]))

    def usage(self, index, inputs, outputs):
        # Обычный ответ с verdict требует и входа, и выхода. bool не является счётчиком.
        if all(type(n) is int and 0 < n <= 2**31 - 1 for n in (inputs, outputs)):
            self.tokens[index] = dict(token_usage="reported", input_tokens=inputs,
                                      output_tokens=outputs, total_tokens=inputs + outputs)

    def totals(self, sends):
        # При двух передачах статистика одной генерации не доказывает общий расход.
        if sends == len(self.tokens) == 1:
            return next(iter(self.tokens.values()))
        return {"token_usage": "unavailable"}


def verification(events, expected):
    checks = [e for e in events if e["event"] in ("read", "verify")]
    if not checks:
        return "not_started"
    if any(not e["ok"] for e in checks):
        return "failed"
    if sum(e["event"] == "verify" for e in checks) == expected:
        return "passed"
    return "incomplete"


def attrs(values):
    return [{"key": k, "value": {"stringValue": ",".join(v) if isinstance(v, list) else str(v)}}
            for k, v in values.items()]


def packets(result, observation=None):
    observation = observation or Observation()
    trace_id = result["trace_id"]
    start = result["started_at_ns"]
    end = max(start + 1, result["events"][-1]["at_ns"])
    parent = result["events"][-1]["span_id"]
    common = {k: result[k] for k in ("trace_id", "run_id", "feature", "project_id",
                                       "harness_version", "contract_sha256", "feature_trace_id")}
    context = dict(observation.context)
    if "role" in result:
        context.update(role=result["role"], revision=result["revision"],
                       policy_version=result["policy_version"], allowed_tools=sorted(result["tools"]))
    if "revision" in context:
        common["spec_id"] = result["feature_trace_id"] + "@" + context["revision"]
    policy = next((e for e in result["events"] if e["event"] == "policy"), None)
    if policy:
        context.update(policy_ok=policy["ok"], policy_code="ok" if policy["ok"] else result["code"])
    if "opa" in result:
        context.update(opa_verdict=result["opa"]["verdict"], opa_version=result["opa"]["version"])
    attempts = result.get("attempts", [])
    reason = attempts[0]["code"] if attempts and not attempts[0]["ok"] else "none"
    verified = sum(e["event"] == "verify" and e["ok"] for e in result["events"])
    rows = []
    spans = []
    previous = start
    for event in result["events"]:
        kind = event["event"]
        root = kind == "finish"
        fields = dict(common, event=kind, ok=event["ok"])
        if root or kind == "policy":
            fields.update(context)
        if root:
            fields.update(observation.totals(result["sends"]))
            fields["verification"] = verification(result["events"], context.get("expected_inputs"))
            fields.update((k, result[k]) for k in ("code", "revision", "model", "strategy",
                          "provider", "source_reads", "sends", "spent", "routing_version",
                          "budget", "mode", "fallback_used", "effective_model", "simulated_sends",
                          "verdict") if result.get(k) is not None)
            fields.update(verified_inputs=verified)
            if "attempts" in result:
                fields.update(attempt_count=len(attempts), primary_failure=reason)
        else:
            fields.update((k, event[k]) for k in ("input_index", "index", "code", "reason",
                          "model", "cost", "duration_ns") if k in event)
            if kind == "route":
                fields.update(strategy=result["strategy"], routing_version=result["routing_version"],
                              cost=result["cost"], selected_at_ns=event["at_ns"])
            if kind == "fallback" and event["ok"]:
                fields["selected_at_ns"] = event["at_ns"]
            if kind in ("generate", "attempt"):
                fields.update(observation.tokens.get(event.get("index", 0), {"token_usage": "unavailable"}))
            if kind in ("attempt", "fallback"):
                fields["mode"] = result["mode"]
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

    if "attempts" in result:
        # В измерениях только ограниченный словарь. Имена моделей и ID остаются в трассе.
        dimensions = attrs(dict(mode=result["mode"], code=result["code"], primary_failure=reason))
        counters = dict(attempts=len(attempts), used=int(result["fallback_used"]),
                        verified_inputs=verified, spent=result["spent"], sends=result["sends"],
                        simulated_sends=result["simulated_sends"])
        for key, value in counters.items():
            point = dict(timeUnixNano=str(end), asDouble=value, attributes=dimensions)
            metrics.append(dict(name="harness_fallback_last_" + key, gauge={"dataPoints": [point]}))

    def packet(resource, scope, field, contents):
        return {resource: [{"resource": {"attributes": attrs({"service.name": SERVICE})},
                            scope: [{"scope": {"name": SERVICE}, field: contents}]}]}
    return {"traces": packet("resourceSpans", "scopeSpans", "spans", spans),
            "logs": packet("resourceLogs", "scopeLogs", "logRecords", rows),
            "metrics": packet("resourceMetrics", "scopeMetrics", "metrics", metrics)}


def export(result, observation=None):
    return send(packets(result, observation))


def send(payload):
    for signal, packet in payload.items():
        endpoint = ("collector", 4318) if os.getenv("HARNESS_COLLECTOR") == "compose" else ("127.0.0.1", 24318)
        conn = HTTPConnection(*endpoint, timeout=5)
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
