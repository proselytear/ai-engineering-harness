"""Два варианта маршрута с общими ограничениями полномочий."""
from .access import gate
from .contract import CAPABILITIES, Refusal, name, require
from .storage import approval_file


def receipt(result, author, reviewer):
    require(name(author) and name(reviewer) and author.casefold() != reviewer.casefold(),
            "approval_required")
    return dict(schema_version=1, project_id=result["project_id"], feature=result["feature"],
                contract_sha256=result["contract_sha256"], author=author,
                reviewer=reviewer, approved=True)


def check_approval(result, options):
    require(options.approval, "approval_required")
    data = approval_file(options.approval, options.project)
    require(type(data) is dict and type(data.get("schema_version")) is int
            and data.get("approved") is True
            and data == receipt(result, data.get("author"), data.get("reviewer")),
            "approval_required")


def choose(project, result, options):
    policy = project["policy"]
    feature = project["features"].get(result["feature"])
    require(feature, "unknown_feature")
    require(policy["enabled"], "disabled")
    require(feature["approved"], "not_approved")
    requested = set(feature["tools"])
    require(requested == {"read", "verify"} and requested <= CAPABILITIES[feature["role"]]
            and requested <= set(policy["allowed_tools"]), "tool_denied")

    models = project["models"]
    candidates = [feature["model"]]
    strategy = "fixed"
    if options.routing == "H2":
        require("routing" in feature, "routing_unavailable")
        check_approval(result, options)
        route = feature["routing"]
        candidates = route["candidates"]
        strategy = route["strategy"]
    elif options.approval:
        raise Refusal("invalid_arguments")

    def enabled(key):
        item = models[key]
        return key in policy["allowed_models"] and (
            item["provider"] == "offline" or options.replay or item["tag"] == options.allow_ollama
        )

    candidates = [key for key in candidates if enabled(key)]
    require(candidates, "model_denied")
    candidates = [key for key in candidates if models[key]["cost"] <= policy["budget"]]
    require(candidates, "budget_exceeded")
    if strategy == "economy":
        candidates.sort(key=lambda key: models[key]["cost"])
    selected = candidates[0]
    profile = models[selected]
    result.update(revision=feature["revision"], role=feature["role"],
                  tools=feature["tools"], policy_version=policy["version"],
                  routing_version=options.routing, strategy=strategy,
                  budget=policy["budget"], model=selected,
                  provider=profile["provider"], cost=profile["cost"])
    gate(result)
    return feature, profile
