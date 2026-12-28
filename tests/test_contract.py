from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from unittest.mock import patch

from harness.storage import read_input
from .base import Project


class Contract(Project):
    def test_strict_json(self):
        for data in (b"[]", b"null", b"{", b'{"a":1,"a":2}', b'{"a":NaN}', b"\xff", b"[" * 2000):
            with self.subTest(data=data[:16]):
                self.config.write_bytes(data)
                self.denied("invalid_contract")
        self.config.write_text('{"schema_version":1,' + json.dumps(self.contract)[1:])
        self.denied("invalid_contract")

    def test_unknown_fields_wrong_types_and_versions(self):
        for obj, key, value, code in (
                (self.contract, "schema_version", 2, "unsupported_version"),
                (self.policy, "version", True, "unsupported_version"),
                (self.feature["routing"], "version", "H3", "unsupported_version"),
                (self.policy, "budget", True, "invalid_contract"),
                (self.policy, "enabled", 1, "invalid_contract"),
                (self.feature, "approved", "yes", "invalid_contract"),
                (self.feature, "model", "unknown", "invalid_contract"),
                (self.feature, "tools", ["read", "read"], "invalid_contract"),
                (self.feature, "role", "admin", "invalid_contract"),
                (self.feature["routing"], "strategy", "random", "invalid_contract"),
                (self.feature["routing"], "candidates", ["unknown"], "invalid_contract"),
                (self.feature["inputs"][0], "sha256", "0" * 63, "invalid_contract"),
                (self.contract["models"]["standard"], "cost", 0, "invalid_contract"),
                (self.contract["models"]["standard"], "provider", "remote", "invalid_contract")):
            with self.subTest(key=key):
                original = obj[key]
                obj[key] = value
                self.save()
                self.denied(code)
                obj[key] = original
        self.contract["command"] = "make"
        self.save()
        self.denied("invalid_contract")

    def test_unsafe_paths(self):
        for path in ("../outside", "a//b", "./file", "/root", "dir/.env", "C:\\file",
                     "https://example", ".harness/runs/x", "a\x00b", "a\ud800"):
            with self.subTest(path=path):
                self.feature["inputs"][0]["path"] = path
                self.save()
                self.denied("unsafe_path")

    def test_links_and_fifo(self):
        outside = self.work / "outside"
        self.doc.rename(outside)
        self.doc.symlink_to(outside)
        self.denied("unsafe_path")
        self.doc.unlink()
        os.link(outside, self.doc)
        self.denied("unsafe_path")
        self.doc.unlink()
        os.mkfifo(self.doc)
        self.denied("unsafe_path")
        (self.root / "dir").symlink_to(self.work)
        self.feature["inputs"][0]["path"] = "dir/outside"
        self.save()
        self.denied("unsafe_path")

    def test_contract_must_be_regular(self):
        external = self.work / "copy"
        self.config.rename(external)
        self.config.symlink_to(external)
        self.denied("unsafe_path")

    def test_missing_and_size(self):
        self.doc.unlink()
        self.denied("missing_input")
        self.doc.write_bytes(b"x" * (1024 * 1024 + 1))
        self.denied("input_too_large")

    def test_guard_after_read(self):
        def revoke(*args):
            data = read_input(*args)
            self.policy["enabled"] = False
            self.save()
            return data
        with patch("harness.storage.read_input", side_effect=revoke):
            result = self.call("run")
        self.assertEqual((result["code"], result["sends"]), ("contract_changed", 0))

    def test_short_circuit(self):
        content = b"private content"
        self.feature["inputs"].append({"path": "second", "sha256": sha256(content).hexdigest()})
        self.save()
        self.doc.write_bytes(content)
        result = self.cli("run", code=2)
        self.assertNotIn("private content", json.dumps(result))
        self.assertEqual(result["code"], "digest_mismatch")
        self.assertEqual(result["source_reads"], 1)
        self.assertEqual(result["spent"], 0)
        self.assertEqual([e["event"] for e in result["events"]],
                         ["policy", "route", "read", "verify", "finish"])


class Journals(Project):
    def test_cli_and_isolated_status(self):
        other = self.work / "second"
        self.copy(other)
        self.cli("validate")
        self.cli("plan")
        self.assertEqual(self.cli("status")["runs"], 0)
        self.assertFalse((self.root / ".harness/runs").exists())
        row = self.cli("run")
        self.assertEqual(self.cli("status")["last_run"], row)
        self.assertEqual(self.cli("status", root=other)["runs"], 0)
        self.assertEqual(self.cli("run", feature="XX-200", code=2)["code"], "unknown_feature")
        self.assertEqual(self.cli("status")["runs"], 2)

    def test_isolation_same_id_and_replay(self):
        other = self.work / "second"
        self.copy(other)
        (other / ".harness/project.json").write_bytes(self.config.read_bytes())
        row = self.call("run")
        self.denied("replay_mismatch", "--replay", row["run_id"], root=other)
        repeat = self.call("run", "--replay", row["run_id"])
        self.assertEqual((repeat["spent"], repeat["sends"]), (0, 0))
        self.assertNotEqual(row["run_id"], repeat["run_id"])
        self.assertNotEqual(row["trace_id"], repeat["trace_id"])
        self.doc.write_text("changed")
        self.assertEqual(self.call("run", "--replay", row["run_id"])["code"], "digest_mismatch")
        self.feature["revision"] = "v2"
        self.save()
        self.denied("replay_mismatch", "--replay", row["run_id"])

    def test_changed_journal(self):
        row = self.call("run")
        record = self.root / ".harness/runs" / (row["run_id"] + ".json")
        record.write_text(record.read_text().replace("verified", "edited"))
        self.assertEqual(self.call("status")["code"], "storage_error")
        self.denied("replay_mismatch", "--replay", row["run_id"])

    def test_symlink_journal_denied(self):
        runs = self.root / ".harness/runs"
        runs.symlink_to(self.work)
        self.assertEqual(self.call("status")["code"], "storage_error")
        self.assertEqual(self.call("run")["code"], "storage_error")
        self.assertEqual(list(self.work.glob("*.json")), [])

    def test_parallel_runs(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda _: self.call("run"), range(12)))
        self.assertTrue(all(row["ok"] for row in rows))
        self.assertEqual(len({row["run_id"] for row in rows}), 12)
        self.assertEqual(self.call("status")["runs"], 12)
