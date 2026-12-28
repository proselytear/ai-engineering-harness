"""Одна резервная попытка разрешена только для проверенных документов."""
from time import monotonic_ns

from . import model
from .contract import Refusal, name, require

SCENARIOS = {
    "ok": ("ok",),
    "unavailable": ("model_unavailable", "ok"),
    "both_unavailable": ("model_unavailable", "model_unavailable"),
    "connect_timeout": ("connect_timeout", "ok"),
    "timeout": ("model_timeout",),
    "unknown": ("model_unconfirmed",),
    "review": ("review",),
}
RETRYABLE = {"connect_timeout", "model_unavailable"}


def prepare(result, options):
    """Даже при отказе до чтения счётчики должны быть доступны."""
    requested = options.fallback is not None
    if requested or options.simulate or options.allow_fallback_ollama or options.pause_before_fallback:
        result.update(
            attempts=[], fallback_used=False, simulated_sends=0, effective_model=None,
            fallback_model=options.fallback if name(options.fallback) else None,
            mode="simulation" if options.simulate else ("live" if options.allow_ollama else "offline"),
        )
        require(requested and options.routing == "H2" and options.replay is None
                and name(options.fallback), "fallback_invalid")
        require(not options.pause_before_fallback or options.simulate == "unavailable",
                "fallback_invalid")


def authorize(project, feature, primary, result, options):
    backup = options.fallback
    require(backup != result["model"] and backup in feature["routing"]["candidates"],
            "fallback_invalid")
    require(backup in project["policy"]["allowed_models"], "model_denied")
    profile = project["models"][backup]
    require(profile["provider"] == primary["provider"], "fallback_invalid")
    if primary["provider"] == "ollama":
        require(not options.simulate and profile["tag"] != primary["tag"], "fallback_invalid")
        result["mode"] = "live"
        require(options.allow_fallback_ollama == profile["tag"], "model_denied")
    else:
        require(not options.allow_fallback_ollama and not options.allow_ollama, "fallback_invalid")
    return profile


def attempt(result, key, profile, inputs, simulate, event, observation):
    """Стоимость резервируется до соединения. Сетевые отправки считаются отдельно."""
    index = len(result["attempts"])
    require(result["spent"] + profile["cost"] <= result["budget"], "budget_exceeded")
    if not simulate:
        body = model.request(profile["tag"], inputs)
    result["spent"] += profile["cost"]
    begin = monotonic_ns()
    verdict = None
    if simulate:
        result["simulated_sends"] += 1
        code = SCENARIOS[simulate][index]
        if code in ("ok", "review"):
            verdict = "verified" if code == "ok" else "review"
    else:
        def count_send():
            result["sends"] += 1

        try:
            verdict = model.generate(profile["tag"], body, count_send=count_send,
                                     observation=observation, index=index)
            code = "review" if verdict == "review" else "ok"
        except Refusal as refusal:
            code = str(refusal)
    details = dict(index=index, model=key, cost=profile["cost"], code=code,
                   ok=verdict is not None, duration_ns=monotonic_ns() - begin)
    event(result, "attempt", **details)
    result["attempts"].append(dict(details, span_id=result["events"][-1]["span_id"]))
    if verdict is not None:
        result.update(verdict=verdict, effective_model=key)
    return code


def run(result, options, inputs, primary, recheck, event, observation):
    recheck()
    if result["mode"] == "offline":
        result.update(verdict="verified", spent=result["cost"], effective_model=result["model"])
        return

    code = attempt(result, result["model"], primary, inputs, options.simulate, event, observation)
    if code not in RETRYABLE:
        require(result["effective_model"], code)
        return
    transition = dict(reason=code, model=options.fallback)
    try:
        if options.pause_before_fallback:
            import sys
            print("before_fallback", file=sys.stderr, flush=True)
            require(sys.stdin.buffer.readline(2) == b"\n", "fallback_cancelled")
        backup = recheck()
        require(result["spent"] + backup["cost"] <= result["budget"], "budget_exceeded")
    except Refusal as refusal:
        event(result, "fallback", False, code=str(refusal), **transition)
        raise
    event(result, "fallback", code="ok", **transition)
    result["fallback_used"] = True
    code = attempt(result, options.fallback, backup, inputs, options.simulate, event, observation)
    require(result["effective_model"], code)
