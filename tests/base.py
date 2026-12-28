from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness.__main__ import parse
from harness.runtime import run

ROOT = Path(__file__).resolve().parents[1]
KEY = "OP-17"


class Project(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "project"
        self.copy(self.root)
        self.config = self.root / ".harness/project.json"
        self.doc = self.root / "spec.md"
        self.contract = json.loads(self.config.read_text())
        self.feature = self.contract["features"].pop("HE-100")
        self.contract["features"][KEY] = self.feature
        self.policy = self.contract["policy"]
        self.approval = self.work / "approval.json"
        self.h2 = ("--routing", "H2", "--approval", str(self.approval))
        self.save()

    def copy(self, root):
        shutil.copytree(ROOT / "examples/routing", root, ignore=shutil.ignore_patterns("runs"))

    def save(self):
        self.config.write_text(json.dumps(self.contract))

    def args(self, command, *args, root=None, feature=KEY):
        flags = [command, "--project", str(root or self.root)]
        if command in ("run", "plan", "approval"):
            flags += ["--feature", feature]
        return [*flags, *args]

    def call(self, *args, **kwargs):
        return run(parse(self.args(*args, **kwargs)))

    def cli(self, *args, code=0, **kwargs):
        proc = subprocess.run([sys.executable, "-B", "-m", "harness",
                               *self.args(*args, **kwargs)], cwd=ROOT, timeout=10,
                              capture_output=True, text=True)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, code, proc.stdout)
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        return json.loads(proc.stdout)

    def approve(self):
        receipt = self.call("approval", "--author", "one", "--reviewer", "two")
        self.approval.write_text(json.dumps(receipt))
        return receipt

    def denied(self, code, *args, **kwargs):
        result = self.call("run", *args, **kwargs)
        self.assertEqual(result["code"], code, result)
        self.assertFalse(result["ok"])
        self.assertEqual((result["source_reads"], result["sends"]), (0, 0))
        return result
