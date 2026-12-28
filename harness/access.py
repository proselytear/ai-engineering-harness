"""Optional extra gate controlled only by the operator. Never send input documents."""
from http.client import HTTPConnection, HTTPException
import json
import os

from .contract import Refusal, parse, require


def decision(request):
    conn = HTTPConnection("opa", 8181, timeout=3)
    try:
        conn.request("POST", "/v1/data/access/decision", json.dumps({"input": request}).encode(),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise Refusal("opa_unavailable")
        body = response.read(4097)
        require(len(body) <= 4096, "opa_unavailable")
        data = parse(body)
        result = data["result"]
        if (set(result) != {"version", "verdict"} or result["version"] != "access-v1"
                or result["verdict"] not in ("ALLOW", "DENY", "REQUIRE_APPROVAL")):
            raise Refusal("opa_unavailable")
        return result
    except (HTTPException, OSError, TypeError, KeyError, Refusal) as exc:
        raise Refusal("opa_unavailable") from exc
    finally:
        conn.close()


def gate(result):
    mode = os.getenv("HARNESS_OPA")
    if mode is None:
        return
    require(mode == "required", "opa_configuration")
    request = {key: result[key] for key in ("role", "provider", "tools", "feature_trace_id")}
    answer = decision(dict(action="inspect", **request))
    result["opa"] = answer
    require(answer["verdict"] == "ALLOW", "opa_denied")
