"""Матрица допуска, отказов и контролируемых ответов локального сервера."""
import json
import subprocess
import sys
from unittest.mock import patch

from .base import Project, ROOT
from .test_integrations import sample


class Fallback(Project):
    def setUp(self):
        super().setUp()
        self.policy["budget"] = 5
        self.feature["routing"]["strategy"] = "priority"
        self.save()
        self.approve()
        self.flags = (*self.h2, "--fallback", "light")

    def simulate(self, scenario):
        return self.call("run", *self.flags, "--simulate", scenario)

    def test_scenarios(self):
        for scenario, expected, codes in (
                ("ok", "ok", ["ok"]),
                ("unavailable", "ok", ["model_unavailable", "ok"]),
                ("connect_timeout", "ok", ["connect_timeout", "ok"]),
                ("both_unavailable", "model_unavailable", ["model_unavailable"] * 2),
                ("timeout", "model_timeout", ["model_timeout"]),
                ("unknown", "model_unconfirmed", ["model_unconfirmed"]),
                ("review", "ok", ["review"])):
            with self.subTest(scenario=scenario), patch("harness.model.HTTPConnection",
                                                       side_effect=AssertionError):
                row = self.simulate(scenario)
                self.assertEqual(row["code"], expected)
                self.assertEqual([a["code"] for a in row["attempts"]], codes)
                self.assertEqual(row["sends"], 0)
                self.assertEqual(row["source_reads"], 1)
                self.assertEqual(row["simulated_sends"], len(codes))
                self.assertEqual(row["spent"], 5 if len(codes) == 2 else 4)
                self.assertEqual(row["fallback_used"], len(codes) == 2)
                self.assertEqual(row["model"], "standard")
                self.assertEqual(row["effective_model"], row["attempts"][-1]["model"]
                                 if expected == "ok" else None)
                if scenario == "review":
                    self.assertEqual(row["verdict"], "review")
                steps = ["policy", "route", "read", "verify", "attempt"]
                if len(codes) == 2:
                    steps += ["fallback", "attempt"]
                self.assertEqual([e["event"] for e in row["events"]], steps + ["finish"])
                attempts = [e for e in row["events"] if e["event"] == "attempt"]
                for index, event in enumerate(attempts):
                    self.assertEqual(event["index"], index)
                    self.assertEqual(event["span_id"], row["attempts"][index]["span_id"])
                    self.assertGreaterEqual(event["duration_ns"], 0)

    def test_combined_budget(self):
        self.policy["budget"] = 4
        self.save()
        self.approve()
        row = self.simulate("unavailable")
        self.assertEqual((row["code"], row["spent"], len(row["attempts"])),
                         ("budget_exceeded", 4, 1))
        self.assertFalse(row["fallback_used"])
        transition = row["events"][-2]
        self.assertEqual(transition["event"], "fallback")
        self.assertFalse(transition["ok"])
        self.assertEqual(transition["reason"], "model_unavailable")
        self.assertEqual(transition["code"], "budget_exceeded")
        self.assertTrue(self.simulate("ok")["ok"])

    def test_denials_precede_input(self):
        for obj, key, value, code in (
                (self.policy, "enabled", False, "disabled"),
                (self.policy, "allowed_tools", ["verify"], "tool_denied"),
                (self.feature, "role", "reader", "tool_denied"),
                (self.feature, "approved", False, "not_approved"),
                (self.policy, "allowed_models", ["standard"], "model_denied"),
                (self.feature["routing"], "candidates", ["standard"], "fallback_invalid")):
            with self.subTest(key=key):
                previous = obj[key]
                obj[key] = value
                self.save()
                self.approve()
                row = self.denied(code, *self.flags, "--simulate", "unavailable")
                self.assertEqual(row["attempts"], [])
                self.assertEqual(row["spent"], 0)
                self.assertNotIn("model", row)
                self.assertEqual([e["event"] for e in row["events"]], ["policy", "finish"])
                obj[key] = previous

    def test_invalid_combinations(self):
        for args in (("--fallback", "light"), (*self.h2, "--fallback", "standard"),
                     (*self.h2, "--fallback", "unknown"), (*self.h2, "--simulate", "ok"),
                     (*self.flags, "--replay", "0" * 32),
                     (*self.flags, "--pause-before-fallback"),
                     (*self.flags, "--allow-fallback-ollama", "local:large")):
            self.denied("fallback_invalid", *args)
        self.denied("approval_required", "--routing", "H2", "--fallback", "light")

    def test_bad_document_stops_before_attempt(self):
        self.doc.write_bytes(b"edited")
        row = self.simulate("unavailable")
        self.assertEqual(row["code"], "digest_mismatch")
        self.assertEqual((row["spent"], row["attempts"]), (0, []))

    def test_pause_between_attempts(self):
        for change, code in (("permit", "approval_required"), ("contract", "contract_changed"),
                             ("cancel", "fallback_cancelled")):
            with self.subTest(change=change):
                self.save()
                self.approve()
                args = self.args("run", *self.flags, "--simulate", "unavailable",
                                 "--pause-before-fallback")
                with subprocess.Popen([sys.executable, "-B", "-m", "harness", *args],
                                      cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True) as proc:
                    self.assertEqual(proc.stderr.readline(), "before_fallback\n")
                    if change == "permit":
                        permit = json.loads(self.approval.read_bytes())
                        permit["approved"] = False
                        self.approval.write_text(json.dumps(permit))
                    elif change == "contract":
                        self.config.write_bytes(self.config.read_bytes() + b"\n")
                    out, err = proc.communicate("" if change == "cancel" else "\n", timeout=5)
                    self.assertEqual((proc.returncode, err), (2, ""))
                    row = json.loads(out)
                self.assertEqual(row["code"], code)
                self.assertEqual(row["events"][-2]["code"], code)
                self.assertEqual((row["simulated_sends"], row["spent"]), (1, 4))
                self.assertFalse(row["fallback_used"])

    def test_plan_and_rollback(self):
        before = self.call("plan", *self.flags)
        self.assertEqual((before["attempts"], before["effective_model"], before["spent"]),
                         ([], None, 0))
        candidate = self.simulate("unavailable")
        self.denied("replay_mismatch", *self.h2, "--replay", candidate["run_id"])
        offline = self.call("run", *self.flags)
        self.assertEqual(offline["attempts"], [])
        self.assertEqual(offline["effective_model"], "standard")
        for args in (self.h2, ("--routing", "H1")):
            row = self.call("run", *args)
            self.assertNotIn("attempts", row)
            self.assertEqual(row["spent"], 4)
            self.assertEqual([e["event"] for e in row["events"]],
                             ["policy", "route", "read", "verify", "finish"])


class Transport(Project):
    def setUp(self):
        super().setUp()
        self.policy["budget"] = 5
        self.feature["routing"]["strategy"] = "priority"
        self.models = self.contract["models"]
        self.models["standard"].update(provider="ollama", tag="local:first")
        self.models["light"].update(provider="ollama", tag="local:second")
        self.save()
        self.approve()
        self.first = (*self.h2, "--fallback", "light", "--allow-ollama", "local:first")
        self.flags = (*self.first, "--allow-fallback-ollama", "local:second")

    def test_two_explicit_capabilities(self):
        self.denied("model_denied", *self.first)
        self.denied("model_denied", *self.first, "--allow-fallback-ollama", "local:wrong")
        self.denied("fallback_invalid", *self.flags, "--simulate", "ok")
        self.models["light"]["tag"] = "local:first"
        self.save()
        self.approve()
        self.denied("fallback_invalid", *self.flags)
        self.models["light"] = dict(provider="offline", cost=1)
        self.save()
        self.approve()
        self.denied("fallback_invalid", *self.flags)

    def test_fallback_only_for_recognized_unavailability(self):
        missing = {"error": "model 'local:first' not found"}
        for primary, error, sends in ((sample(404, missing), None, 2), (sample(503), None, 2),
                                      (sample(), TimeoutError(), 1),
                                      (sample(), ConnectionRefusedError(), 1)):
            primary.connect.side_effect = error
            backup = sample(data={"done": True, "model": "local:second",
                                  "response": '{"verdict":"pass"}'})
            with patch("harness.model.HTTPConnection", side_effect=[primary, backup]) as connection:
                row = self.call("run", *self.flags)
            self.assertEqual(connection.call_count, 2)
            self.assertEqual((row["code"], row["sends"], row["spent"]), ("ok", sends, 5))
            self.assertEqual((row["verdict"], row["effective_model"]), ("pass", "light"))
            self.assertEqual(row["simulated_sends"], 0)
            backup.request.assert_called_once()

    def test_never_retry_uncertain_or_denied(self):
        for status, error in ((403, None), (404, None), (500, None), (200, None),
                              (200, TimeoutError()), (200, ConnectionResetError())):
            primary = sample(status)
            primary.getresponse.side_effect = error
            with patch("harness.model.HTTPConnection", return_value=primary) as connection:
                row = self.call("run", *self.flags)
            connection.assert_called_once()
            self.assertEqual(row["code"], "model_timeout" if isinstance(error, TimeoutError)
                             else "model_unconfirmed")
            self.assertEqual((row["sends"], row["spent"]), (1, 4))

    def test_review_is_a_successful_reply(self):
        primary = sample(data={"done": True, "model": "local:first",
                               "response": '{"verdict":"review"}'})
        with patch("harness.model.HTTPConnection", return_value=primary) as connection:
            row = self.call("run", *self.flags)
        connection.assert_called_once()
        self.assertEqual((row["ok"], row["verdict"], row["sends"]), (True, "review", 1))
        self.assertFalse(row["fallback_used"])


class Telemetry(Project):
    def test_dashboard_and_bounded_dimensions(self):
        from harness.signals import packets

        self.policy["budget"] = 5
        self.save()
        self.approve()
        row = self.call("run", *self.h2, "--fallback", "standard", "--simulate", "unavailable")
        payload = packets(row)
        spans = payload["traces"]["resourceSpans"][0]["scopeSpans"][0]["spans"]
        logs = payload["logs"]["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        attempts = [s for s in spans if s["name"] == "harness.attempt"]
        self.assertEqual([a["spanId"] for a in attempts], [a["span_id"] for a in row["attempts"]])
        entries = [json.loads(log["body"]["stringValue"]) for log in logs]
        self.assertEqual(entries[-1]["spent"], 5)
        self.assertEqual(entries[-1]["verified_inputs"], 1)
        self.assertEqual(entries[-1]["effective_model"], "standard")
        self.assertEqual(entries[-3]["reason"], "model_unavailable")
        self.assertNotIn(self.doc.read_text().split()[0], json.dumps(payload, ensure_ascii=False))
        metrics = payload["metrics"]["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
        dashboard = json.loads((ROOT / "observability/dashboards/fallback.json").read_bytes())
        names = {p["targets"][0]["expr"].split("{")[0] for p in dashboard["panels"][:-1]}
        matching = [m for m in metrics if m["name"] in names]
        self.assertEqual(len(matching), 6)
        for metric in matching:
            attrs = metric["gauge"]["dataPoints"][0]["attributes"]
            self.assertEqual({a["key"]: a["value"]["stringValue"] for a in attrs}, {
                "code": "ok", "mode": "simulation", "primary_failure": "model_unavailable"})
