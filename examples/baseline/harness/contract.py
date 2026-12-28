"""Закрытая схема входа. Одно определение для всех команд."""
from hashlib import sha256
import json
import re

from . import SCHEMA_VERSION

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
FEATURE = re.compile(r"[A-Z][A-Z0-9]{0,15}-[1-9][0-9]{0,7}")
DIGEST = re.compile(r"[a-f0-9]{64}")
RUN_ID = re.compile(r"[a-f0-9]{32}")
TAG = re.compile(r"[a-z0-9][a-z0-9._-]{0,60}:[a-z0-9][a-z0-9._-]{0,30}")
CAPABILITIES = {
    "reader": {"read"},
    "reviewer": {"read", "verify"},
    "worker": {"read", "verify"},
}


class Refusal(Exception):
    """Только фиксированный код. Тексты исключений могут содержать данные входов."""


def require(condition, code="invalid_contract"):
    if not condition:
        raise Refusal(code)


def parse(data):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    def reject(_):
        raise ValueError

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject)
    except (ValueError, RecursionError):
        raise Refusal("invalid_contract") from None


def fields(obj, required, optional=()):
    require(type(obj) is dict and set(required) <= obj.keys() <= set(required) | set(optional))


def name(value, pattern=NAME):
    return type(value) is str and bool(pattern.fullmatch(value))


def number(value, lower=1):
    return type(value) is int and lower <= value <= 10000


def names(items, *, nonempty=False):
    require(type(items) is list and int(nonempty) <= len(items) <= 64)
    require(all(name(i) for i in items) and len(items) == len(set(items)))


def path(value):
    require(type(value) is str and 0 < len(value) <= 1024 and value.isprintable()
            and "\\" not in value and ":" not in value, "unsafe_path")
    parts = value.split("/")
    require(len(parts) <= 32 and all(p and not p.startswith(".") and len(p.encode()) <= 255
                                   for p in parts), "unsafe_path")


def validate_feature(feature, models):
    fields(feature, ("revision", "approved", "role", "tools", "model", "inputs"), ("routing",))
    require(name(feature["revision"]) and type(feature["approved"]) is bool)
    require(name(feature["role"]) and feature["role"] in CAPABILITIES)
    names(feature["tools"])
    require(name(feature["model"]) and feature["model"] in models)
    inputs = feature["inputs"]
    require(type(inputs) is list and 1 <= len(inputs) <= 16)
    seen = set()
    for item in inputs:
        fields(item, ("path", "sha256"))
        path(item["path"])
        require(item["path"] not in seen and name(item["sha256"], DIGEST))
        seen.add(item["path"])
    if "routing" in feature:
        route = feature["routing"]
        fields(route, ("version", "strategy", "candidates"))
        require(route["version"] == "H2", "unsupported_version")
        require(route["strategy"] in ("priority", "economy"))
        names(route["candidates"], nonempty=True)
        require(set(route["candidates"]) <= models.keys())


def validate(data):
    project = parse(data)
    fields(project, ("schema_version", "project_id", "policy", "models", "features"))
    require(type(project["schema_version"]) is int and project["schema_version"] == SCHEMA_VERSION,
            "unsupported_version")
    require(name(project["project_id"]))
    policy = project["policy"]
    fields(policy, ("version", "enabled", "allowed_tools", "allowed_models", "budget"))
    require(type(policy["version"]) is int and policy["version"] == 1, "unsupported_version")
    require(type(policy["enabled"]) is bool and number(policy["budget"], 0))
    names(policy["allowed_tools"])
    names(policy["allowed_models"])
    require(set(policy["allowed_tools"]) <= {"read", "verify"})

    models = project["models"]
    require(type(models) is dict and 1 <= len(models) <= 64)
    for key, model in models.items():
        require(name(key))
        require(type(model) is dict and model.get("provider") in ("offline", "ollama"))
        if model["provider"] == "ollama":
            fields(model, ("provider", "cost", "tag"))
            require(name(model["tag"], TAG) and "cloud" not in model["tag"])
        else:
            fields(model, ("provider", "cost"))
        require(number(model["cost"]))
    require(set(policy["allowed_models"]) <= models.keys())
    features = project["features"]
    require(type(features) is dict and 1 <= len(features) <= 128)
    for key, feature in features.items():
        require(name(key, FEATURE))
        validate_feature(feature, models)
    return project


def digest(data):
    return sha256(data).hexdigest()
