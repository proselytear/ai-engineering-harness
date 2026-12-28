"""CLI с одной строкой JSON на результат."""
import argparse
import json
from time import monotonic_ns
import sys

from .contract import Refusal
from .runtime import finish, run, start


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refusal("invalid_arguments")


def parse(argv):
    parser = Parser(prog="python3 -m harness", allow_abbrev=False)
    parser.set_defaults(feature=None, replay=None, observe=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "plan", "run", "status", "approval"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--project", required=True)
        if name in ("plan", "run", "approval"):
            sub.add_argument("--feature", required=True)
        if name in ("plan", "run"):
            sub.add_argument("--routing", choices=("H1", "H2"), default="H1")
            sub.add_argument("--approval")
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--allow-ollama", metavar="TAG")
            if name == "run":
                mode.add_argument("--replay", metavar="RUN_ID")
                sub.add_argument("--observe", action="store_true")
        if name == "approval":
            sub.add_argument("--author", required=True)
            sub.add_argument("--reviewer", required=True)
    return parser.parse_args(argv)


def main(argv):
    try:
        options = parse(argv)
    except Refusal:
        result = start("invalid")
        finish(result, "invalid_arguments", monotonic_ns())
    else:
        result = run(options)
        if options.observe and result["run_id"]:
            from .signals import export
            result["exported"] = export(result)
    print(json.dumps(result, separators=(",", ":"), ensure_ascii=True))
    if result.get("exported") is False:
        return 3
    return 0 if result.get("ok") or result.get("approved") else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
