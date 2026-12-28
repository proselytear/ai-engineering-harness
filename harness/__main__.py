"""CLI с одной строкой JSON на результат."""
import argparse
import json
from time import monotonic_ns
import sys

from .contract import Refusal
from .fallback import SCENARIOS
from .runtime import finish, run, start


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refusal("invalid_arguments")


def parse(argv):
    parser = Parser(prog="python3 -m harness", allow_abbrev=False)
    parser.set_defaults(feature=None, replay=None, observe=False,
                        simulate=None, pause_before_fallback=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "plan", "run", "status", "approval"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--project", required=True)
        if name in ("plan", "run", "approval"):
            sub.add_argument("--feature", required=True)
        if name in ("plan", "run"):
            sub.add_argument("--routing", choices=("H1", "H2"), default="H1")
            sub.add_argument("--approval")
            sub.add_argument("--fallback", metavar="PROFILE")
            sub.add_argument("--allow-fallback-ollama", metavar="TAG")
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--allow-ollama", metavar="TAG")
            if name == "run":
                mode.add_argument("--replay", metavar="RUN_ID")
                sub.add_argument("--observe", action="store_true")
                sub.add_argument("--simulate", choices=SCENARIOS)
                sub.add_argument("--pause-before-fallback", action="store_true")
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
        observation = None
        if options.observe:
            from .signals import Observation, export
            observation = Observation()
        result = run(options, observation)
        if observation and result["run_id"]:
            result["exported"] = export(result, observation)
    print(json.dumps(result, separators=(",", ":"), ensure_ascii=True))
    if result.get("exported") is False:
        return 3
    return 0 if result.get("ok") or result.get("approved") else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
