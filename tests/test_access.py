from unittest.mock import patch
import json

from .base import Project


@patch.dict("os.environ", HARNESS_OPA="required")
@patch("harness.access.HTTPConnection")
class Access(Project):
    def response(self, connection, answer):
        reply = connection.return_value.getresponse.return_value
        reply.status = 200
        reply.read.return_value = json.dumps({"result": answer}).encode()

    def test_allow(self, connection):
        self.response(connection, {"version": "access-v1", "verdict": "ALLOW"})
        result = self.call("run")
        self.assertTrue(result["ok"])
        self.assertEqual(result["opa"]["verdict"], "ALLOW")
        sent = json.loads(connection.return_value.request.call_args.args[2])["input"]
        self.assertEqual(set(sent), {"action", "role", "provider", "tools", "feature_trace_id"})

    def test_deny_before_read(self, connection):
        for reason in ("DENY", "REQUIRE_APPROVAL"):
            self.response(connection, {"version": "access-v1", "verdict": reason})
            self.denied("opa_denied")

    def test_missing_invalid_timeout(self, connection):
        for answer in (None, {}, {"version": "old", "verdict": "ALLOW"}):
            self.response(connection, answer)
            self.denied("opa_unavailable")
        connection.return_value.request.side_effect = TimeoutError()
        self.denied("opa_unavailable")

    def test_local_policy_still_applies(self, connection):
        self.policy["enabled"] = False
        self.save()
        self.denied("disabled")
        connection.assert_not_called()
