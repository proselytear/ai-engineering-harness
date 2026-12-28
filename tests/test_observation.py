"""Политика, версии и измерения сервера доступны только в сигналах."""
from contextlib import redirect_stdout
import io
import json
from unittest.mock import patch

from harness.__main__ import main
from harness.signals import packets
from .base import Project
from .test_integrations import sample


class ObservationTests(Project):
    def observe(self, *args, exit_code=0):
        out = io.StringIO()
        with patch("harness.signals.export", return_value=True) as send, redirect_stdout(out):
            actual = main(self.args("run", "--observe", *args))
        self.assertEqual(actual, exit_code, out.getvalue())
        send.assert_called_once()
        data = packets(*send.call_args.args)
        row = json.loads(out.getvalue())
        saved = self.root / ".harness" / "runs" / (row["run_id"] + ".json")
        self.assertTrue(row.pop("exported"))
        self.assertEqual(row, json.loads(saved.read_bytes())["result"])
        for key in ("spec_id", "allowed_tools", "token_usage", "total_tokens", "selected_at_ns"):
            self.assertNotIn(key, str(row))
            self.assertNotIn(key, str(data["metrics"]))
        self.assertNotIn("spec.md", str(data))
        self.assertNotIn(self.doc.read_text(), json.dumps(data, ensure_ascii=False))
        self.assertNotIn("hidden", str(data))
        logs = data["logs"]["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        records = [json.loads(item["body"]["stringValue"]) for item in logs]
        spans = data["traces"]["resourceSpans"][0]["scopeSpans"][0]["spans"]
        for record, span in zip(records, spans, strict=True):
            fields = {a["key"]: a["value"]["stringValue"] for a in span["attributes"]}
            for k, v in record.items():
                self.assertEqual(fields[k], ",".join(v) if isinstance(v, list) else str(v))
        return row, records

    def test_trace_context_and_checked_inputs(self):
        row, entries = self.observe()
        self.assertEqual(entries[1]["selected_at_ns"], row["events"][1]["at_ns"])
        self.assertEqual(entries[1]["strategy"], "fixed")
        self.assertTrue(all(e["spec_id"] == row["feature_trace_id"] + "@v1" for e in entries))
        for item in (entries[0], entries[-1]):
            self.assertTrue(item["policy_ok"])
            self.assertEqual(item["role"], "reviewer")
            self.assertEqual(item["allowed_tools"], ["read", "verify"])
        self.assertEqual(entries[-1]["verification"], "passed")
        self.assertEqual(entries[-1]["token_usage"], "unavailable")
        self.doc.write_text("changed")
        _, failed = self.observe(exit_code=2)
        self.assertEqual(failed[-1]["verification"], "failed")
        self.assertEqual(failed[-1]["code"], "digest_mismatch")
        self.assertTrue(failed[-1]["policy_ok"])

    def test_failed_policy_does_not_disclose_a_route_or_untrusted_tool_name(self):
        self.feature.update(role="reader", tools=["read", "hidden"])
        self.save()
        row, entries = self.observe(exit_code=2)
        self.assertEqual(row["code"], "tool_denied")
        self.assertEqual([e["event"] for e in entries], ["policy", "finish"])
        for item in entries:
            self.assertEqual(item["policy_code"], "tool_denied")
            self.assertFalse(item["policy_ok"])
            self.assertEqual(item["role"], "reader")
            self.assertEqual(item["allowed_tools"], ["read"])
            self.assertNotIn("model", item)
        self.assertEqual(entries[-1]["verification"], "not_started")

    def live(self):
        self.contract["models"]["standard"].update(provider="ollama", tag="local:first")
        self.save()
        return "--allow-ollama", "local:first"

    def response(self, prompts, outputs, tag="local:first"):
        return sample(data=dict(model=tag, done=True, response='{"verdict":"review"}',
                                context=["hidden"], prompt_eval_count=prompts, eval_count=outputs))

    def test_reliable_server_counters_are_scoped_to_generation(self):
        flags = self.live()
        with patch("harness.model.HTTPConnection", return_value=self.response(64, 9)):
            result, entries = self.observe(*flags)
        for record in entries[-2:]:
            self.assertEqual(record["token_usage"], "reported")
            self.assertEqual((record["input_tokens"], record["output_tokens"], record["total_tokens"]),
                             (64, 9, 73))
        self.assertEqual(entries[-1]["verdict"], "review")
        self.assertEqual(entries[-1]["spent"], 4)
        _, replay = self.observe("--replay", result["run_id"])
        self.assertEqual(replay[-1]["token_usage"], "unavailable")
        self.assertNotIn("total_tokens", str(replay))
        self.assertEqual(replay[-1]["spent"], 0)

    def test_invalid_or_partial_counts_leave_the_verdict_untouched(self):
        flags = self.live()
        for a, b in ((None, 1), (12, None), (0, 0), (12, True), (2**32, 1),
                     (1.0, 2), (1, -8), ("hidden", 2)):
            with self.subTest(a=a, b=b), patch("harness.model.HTTPConnection",
                                               return_value=self.response(a, b)):
                result, entries = self.observe(*flags)
                self.assertEqual(result["verdict"], "review")
                self.assertEqual(entries[-1]["token_usage"], "unavailable")
                self.assertNotIn("total_tokens", str(entries))

    def test_fallback_keeps_separate_attempt_counts(self):
        self.policy["budget"] = 5
        self.feature["routing"]["strategy"] = "priority"
        self.contract["models"]["light"].update(provider="ollama", tag="local:second")
        flags = self.live()
        self.approve()
        replies = [sample(503), self.response(61, 8, "local:second")]
        with patch("harness.model.HTTPConnection", side_effect=replies):
            result, entries = self.observe(*self.h2, *flags, "--fallback", "light",
                                           "--allow-fallback-ollama", "local:second")
        self.assertEqual(entries[-4]["token_usage"], "unavailable")
        self.assertEqual(entries[-3]["selected_at_ns"], result["events"][-3]["at_ns"])
        self.assertEqual(entries[-2]["total_tokens"], 69)
        self.assertEqual(entries[-1]["token_usage"], "unavailable")
        self.assertNotIn("total_tokens", entries[-1])
        self.assertEqual(entries[-1]["spent"], 5)
