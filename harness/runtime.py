"""Исполнение поверх проверенного снимка. Никаких импортов из дерева потребителя."""
from contextlib import ExitStack
from time import time_ns, monotonic_ns
from uuid import uuid4

from . import SCHEMA_VERSION, VERSION, fallback, model, storage
from .contract import FEATURE, Refusal, digest, name, require, validate
from .routing import choose, receipt


def start(command, feature=None):
    return dict(schema_version=SCHEMA_VERSION, harness_version=VERSION, command=command,
                ok=False, code="invalid_arguments", feature=feature if name(feature, FEATURE) else None,
                project_id=None, feature_trace_id=None, run_id=None, trace_id=uuid4().hex, started_at_ns=time_ns(),
                source_reads=0, sends=0, spent=0, events=[])


def event(result, kind, ok=True, **details):
    events = result["events"]
    now = max(time_ns(), events[-1]["at_ns"] + 1) if events else time_ns()
    events.append(dict(event=kind, ok=ok, at_ns=now, span_id=uuid4().hex[:16], **details))


def finish(result, code, begin):
    result.update(ok=code == "ok", code=code, duration_ns=monotonic_ns() - begin)
    event(result, "finish", result["ok"], code=code)


def replay_source(result, config, ident):
    try:
        prior = storage.replay(config, ident, result["project_id"])
        keys = ("contract_sha256", "feature", "harness_version", "model", "routing_version")
        require(prior.get("ok") is True and "fallback_model" not in prior
                and all(prior.get(k) == result[k] for k in keys)
                and prior.get("verdict") in ("verified", "pass", "review"), "replay_mismatch")
        return prior["verdict"]
    except Refusal:
        event(result, "replay", False)
        raise


def execute(root, config, result, options, project, observation):
    try:
        fallback.prepare(result, options)
        proposed = dict(result)
        feature, profile = choose(project, proposed, options)
        if options.fallback:
            fallback.authorize(project, feature, profile, proposed, options)
        result.update(proposed)
    except Refusal:
        event(result, "policy", False)
        raise
    event(result, "policy")
    event(result, "route", model=result["model"])
    if options.command == "plan":
        return

    if options.replay:
        verdict = replay_source(result, config, options.replay)
    inputs = []
    for index, item in enumerate(feature["inputs"]):
        try:
            content = storage.read_input(root, item["path"])
        except Refusal:
            event(result, "read", False, input_index=index)
            raise
        result["source_reads"] += 1
        event(result, "read", input_index=index)
        matches = digest(content) == item["sha256"]
        event(result, "verify", matches, input_index=index)
        require(matches, "digest_mismatch")
        inputs.append(content)

    def check_contract():
        require(result["contract_sha256"] == digest(storage.read_contract(config)), "contract_changed")

    if options.fallback:
        def recheck():
            check_contract()
            current, primary = choose(project, result, options)
            return fallback.authorize(project, current, primary, result, options)
        fallback.run(result, options, inputs, profile, recheck, event, observation)
        return

    check_contract()
    if options.replay:
        result.update(verdict=verdict, replay_of=options.replay)
        event(result, "replay")
    elif profile["provider"] == "ollama":
        body = model.request(profile["tag"], inputs)
        choose(project, result, options)  # Повторно проверяем внешнее одобрение.
        result.update(sends=1, spent=result["cost"])
        try:
            verdict = model.generate(profile["tag"], body, observation=observation)
        except Refusal:
            event(result, "generate", False)
            raise
        event(result, "generate")
        result["verdict"] = verdict
    else:
        result.update(verdict="verified", spent=result["cost"])


def run(options, observation=None):
    begin = monotonic_ns()
    result = start(options.command, options.feature)
    with ExitStack() as stack:
        persist = False
        code = "ok"
        try:
            root = stack.enter_context(storage.directory(None, options.project))
            config = stack.enter_context(storage.directory(root, ".harness"))
            data = storage.read_contract(config)
            project = validate(data)
            result.update(project_id=project["project_id"], contract_sha256=digest(data))
            if result["feature"]:
                result["feature_trace_id"] = project["project_id"] + "/" + result["feature"]
            if options.command == "status":
                result.update(storage.status(config, result["project_id"]))
            elif options.command == "approval":
                require(options.feature in project["features"], "unknown_feature")
                require("routing" in project["features"][options.feature], "routing_unavailable")
                return receipt(result, options.author, options.reviewer)
            elif options.command in ("run", "plan"):
                require(result["feature"], "unknown_feature")
                persist = options.command == "run"
                if observation:
                    observation.describe(project, result["feature"])
                execute(root, config, result, options, project, observation)
        except Refusal as refusal:
            code = str(refusal)
        except OSError:
            code = "invalid_project"
        finish(result, code, begin)
        if persist:
            try:
                storage.save(config, result)
            except (Refusal, OSError):
                result["events"].pop()
                result["run_id"] = None
                finish(result, "storage_error", begin)
        return result
