from hashlib import sha256
import json
from unittest.mock import Mock, patch

from harness.signals import packets, export
from .base import Project, ROOT


def sample(status=200, data=None):
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = status
    response.read.return_value = json.dumps(data or {}).encode()
    return connection


class LocalModel(Project):
    def setUp(self):
        super().setUp()
        self.tag = "local:small"
        self.allow = ("--allow-ollama", self.tag)
        self.contract["models"]["standard"].update(provider="ollama", tag=self.tag)
        self.save()

    def test_offline_by_default(self):
        with patch("harness.model.HTTPConnection", side_effect=AssertionError):
            self.denied("model_denied")
            self.denied("model_denied", "--allow-ollama", "local:other")
            self.assertEqual(self.call("plan", *self.allow)["sends"], 0)

    def test_live_protocol_and_cached_decision(self):
        connection = sample(data={"done": True, "model": self.tag,
                                  "response": '{"verdict":"review"}'})
        with patch("harness.model.HTTPConnection", return_value=connection) as http:
            row = self.call("run", *self.allow)
            self.assertTrue(row["ok"])
            self.assertEqual((row["verdict"], row["sends"]), ("review", 1))
            self.assertNotIn(self.doc.read_text().split()[0], json.dumps(row, ensure_ascii=False))
            repeat = self.call("run", "--replay", row["run_id"])
            self.assertEqual((repeat["verdict"], repeat["sends"]), ("review", 0))
            http.assert_called_once_with("127.0.0.1", 11434, timeout=60)
            method, path, body, _ = connection.request.call_args.args
            self.assertEqual((method, path), ("POST", "/api/generate"))
            message = json.loads(body)
            self.assertEqual(message["model"], self.tag)
            self.assertEqual(json.loads(message["prompt"]), [self.doc.read_text()])

    def test_bad_reply_no_second_dispatch(self):
        for connection in (
                sample(302), sample(400), sample(data={"done": False}),
                sample(data={"model": self.tag, "done": True, "response": "untrusted text"}),
                sample(data={"model": self.tag, "done": True,
                             "response": '{"verdict":"pass","extra":0}'})):
            with patch("harness.model.HTTPConnection", return_value=connection):
                row = self.call("run", *self.allow)
            self.assertEqual((row["code"], row["sends"]), ("model_unconfirmed", 1))
            connection.request.assert_called_once()
            self.assertNotIn("untrusted text", str(row))

    def test_unknown_outcome_preserves_reserved_cost(self):
        connection = sample()
        connection.request.side_effect = TimeoutError("private endpoint diagnostics")
        with patch("harness.model.HTTPConnection", return_value=connection):
            row = self.call("run", *self.allow)
        self.assertEqual(row["code"], "model_unconfirmed")
        self.assertEqual(row["spent"], 4)
        self.assertNotIn("diagnostics", str(row))

    def test_binary_or_large_input_not_sent(self):
        for data, code in ((b"\xff", "invalid_text"), (b"a" * 32769, "input_too_large")):
            self.doc.write_bytes(data)
            self.feature["inputs"][0]["sha256"] = sha256(data).hexdigest()
            self.save()
            with patch("harness.model.HTTPConnection", side_effect=AssertionError):
                row = self.call("run", *self.allow)
            self.assertEqual((row["sends"], row["code"]), (0, code))


class Signals(Project):
    def test_signal_shape_and_metric_dimensions(self):
        row = self.call("run")
        payload = packets(row)
        spans = payload["traces"]["resourceSpans"][0]["scopeSpans"][0]["spans"]
        logs = payload["logs"]["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        metrics = payload["metrics"]["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
        self.assertEqual([s["spanId"] for s in spans], [e["span_id"] for e in row["events"]])
        self.assertTrue(all(s["parentSpanId"] == spans[-1]["spanId"] for s in spans[:-1]))
        self.assertEqual([s["spanId"] for s in spans], [e["spanId"] for e in logs])
        self.assertNotIn("spec.md", str(payload))
        self.assertIn(row["feature_trace_id"], str(spans))
        self.assertIn(row["feature_trace_id"], str(logs))
        self.assertNotIn(row["feature_trace_id"], str(metrics))
        self.assertNotIn(row["project_id"] + '"', json.dumps(metrics))
        for metric in metrics:
            attrs = metric["gauge"]["dataPoints"][0]["attributes"]
            self.assertEqual({a["key"] for a in attrs}, {"outcome", "strategy"})
        dashboard = json.loads((ROOT / "observability/dashboards/overview.json").read_text())
        queries = [panel["targets"][0]["expr"] for panel in dashboard["panels"][:-1]]
        self.assertEqual({q.split("{")[0] for q in queries},
                         {m["name"] for m in metrics} - {"harness_last_completed_unixtime"})

    def test_export_checks_partial_rejection(self):
        row = self.call("run")
        for connection in (sample(503), sample(data={"partialSuccess": {"rejectedSpans": 1}})):
            with patch("harness.signals.HTTPConnection", return_value=connection):
                self.assertFalse(export(row))
                connection.request.assert_called_once()
        with patch("harness.signals.HTTPConnection", return_value=sample()) as http:
            self.assertTrue(export(row))
            self.assertEqual(http.call_count, 3)
