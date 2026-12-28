import json
from unittest.mock import patch

from .base import Project


class Policy(Project):
    def test_denials_precede_read(self):
        for obj, key, value, code in (
                (self.policy, "enabled", False, "disabled"),
                (self.policy, "allowed_tools", ["read"], "tool_denied"),
                (self.policy, "allowed_models", [], "model_denied"),
                (self.policy, "budget", 3, "budget_exceeded"),
                (self.feature, "approved", False, "not_approved"),
                (self.feature, "tools", ["read", "verify", "send"], "tool_denied"),
                (self.feature, "role", "reader", "tool_denied")):
            with self.subTest(key=key):
                original = obj[key]
                obj[key] = value
                self.save()
                with patch("harness.storage.read_input", side_effect=AssertionError):
                    result = self.denied(code)
                self.assertEqual([e["event"] for e in result["events"]], ["policy", "finish"])
                obj[key] = original

    def test_h1_h2_and_rollback(self):
        self.approve()
        h1 = self.cli("run")
        h2 = self.cli("run", *self.h2)
        rollback = self.cli("run", "--routing", "H1")
        self.assertEqual([row["spent"] for row in (h1, h2, rollback)], [4, 1, 4])
        self.assertEqual([row["model"] for row in (h1, h2, rollback)],
                         ["standard", "light", "standard"])
        for field in ("verdict", "contract_sha256", "feature", "revision", "feature_trace_id"):
            self.assertEqual(h1[field], h2[field])
            self.assertEqual(rollback[field], h1[field])

    def test_h2_explicit_independent_and_current(self):
        self.denied("approval_required", "--routing", "H2")
        self.denied("approval_required", *self.h2)
        self.assertEqual(self.cli("approval", "--author", "one", "--reviewer", "ONE",
                                  code=2)["code"], "approval_required")
        receipt = self.approve()
        for key, value in (("schema_version", True), ("approved", 1), ("reviewer", "ONE"),
                           ("contract_sha256", "0" * 64), ("feature", "ZZ-5"),
                           ("project_id", "unrelated")):
            with self.subTest(key=key):
                self.approval.write_text(json.dumps({**receipt, key: value}))
                self.denied("approval_required", *self.h2)
        self.approve()
        self.policy["budget"] -= 1
        self.save()
        self.denied("approval_required", *self.h2)

    def test_approval_inside_root_denied(self):
        self.approve()
        inside = self.root / "approval.json"
        self.approval.rename(inside)
        self.denied("approval_required", "--routing", "H2", "--approval", str(inside))

    def test_priority_and_fallback(self):
        self.feature["routing"]["strategy"] = "priority"
        self.save()
        self.approve()
        self.assertEqual(self.call("plan", *self.h2)["model"], "standard")
        self.policy["budget"] = 1
        self.save()
        self.approve()
        self.assertEqual(self.call("plan", *self.h2)["model"], "light")
        self.policy["allowed_models"] = ["standard"]
        self.save()
        self.approve()
        self.denied("budget_exceeded", *self.h2)

    def test_missing_route(self):
        self.feature.pop("routing")
        self.save()
        self.denied("routing_unavailable", *self.h2)

    def test_unchanged_snapshot_required_for_replay(self):
        self.approve()
        first = self.call("run", *self.h2)
        self.denied("replay_mismatch", "--replay", first["run_id"])
        self.assertTrue(self.call("run", *self.h2, "--replay", first["run_id"])["ok"])

    def test_no_third_party_code_loaded(self):
        trap = "raise SystemExit(25)"
        for p in ("harness.py", "json.py", "sitecustomize.py"):
            (self.root / p).write_text(trap)
        self.assertTrue(self.cli("run")["ok"])
