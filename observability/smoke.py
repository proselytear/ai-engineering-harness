"""Проверка запусков в изолированной копии. Проверка данных через API Grafana."""
import base64
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]


def check(value, error):
    if not value:
        raise RuntimeError(error)


def api(path, **params):
    conn = HTTPConnection("127.0.0.1", 23000, timeout=4)
    try:
        conn.request("GET", "/api/" + path + ("?" + urlencode(params) if params else ""),
                     headers={"Accept": "application/json"})
        response = conn.getresponse()
        check(response.status == 200, f"{path} HTTP {response.status}")
        body = response.read()
        return None if path.endswith("/ready") else json.loads(body)
    finally:
        conn.close()


def source(name, path, **params):
    return api("datasources/proxy/uid/harness-" + name + "/" + path, **params)


def wait(test, seconds=100):
    deadline = time.monotonic() + seconds
    while True:
        try:
            return test()
        except (HTTPException, OSError, ValueError, RuntimeError) as err:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Тайм-аут проверки. {err}") from None
            time.sleep(2)


def ready():
    dashboard = api("dashboards/uid/harness-main")["dashboard"]
    check(len(dashboard["panels"]) == 5, "Панель обзора недоступна")
    fallback = api("dashboards/uid/harness-fallback")["dashboard"]
    check(len(fallback["panels"]) == 7, "Нет панели резервной модели")
    feature = api("dashboards/uid/harness-feature")["dashboard"]
    check(feature["templating"]["list"][0]["name"] == "feature_trace_id",
          "Нет параметра истории задачи")
    detail = api("dashboards/uid/harness-run")
    check(detail["dashboard"]["panels"][0]["type"] == "traces", "Нет панели запуска в Grafana")
    link = api("datasources/uid/harness-loki")["jsonData"]["derivedFields"][0]["url"]
    check(link.startswith("/d/harness-run/trace?var-trace_id=${__value.raw}"),
          "Неверная ссылка из Loki")
    source("tempo", "ready")
    source("loki", "ready")
    check(source("mimir", "api/v1/query", query="vector(1)")["status"] == "success",
          "Не готов Mimir")


def verify(result):
    trace_id = result["trace_id"]
    raw = source("tempo", "api/traces/" + trace_id)
    spans = [s for batch in raw["batches"] for scope in batch["scopeSpans"] for s in scope["spans"]]
    roots = [s for s in spans if s["name"] == "harness.run"]
    check(len(roots) == 1, "Нужен один корневой интервал")
    root = roots[0]
    attributes = {a["key"]: a["value"].get("stringValue") for a in root["attributes"]}
    for field in ("project_id", "run_id", "feature", "code", "contract_sha256", "feature_trace_id"):
        check(attributes[field] == result[field], "Tempo не совпадает с журналом по " + field)
    by_id = {event["span_id"]: event for event in result["events"]}
    for span in spans:
        event = by_id[base64.b64decode(span["spanId"]).hex()]
        actual = {a["key"]: a["value"].get("stringValue") for a in span["attributes"]}
        for key in ("code", "model", "reason", "input_index", "cost"):
            if key in event:
                check(actual.get(key) == str(event[key]), "Отличается поле интервала " + key)
        check(base64.b64decode(span["traceId"]).hex() == trace_id, "Посторонняя трасса")
        if span != root:
            check(span["parentSpanId"] == root["spanId"], "Оторванный интервал")
    check({base64.b64decode(s["spanId"]).hex() for s in spans}
          == {e["span_id"] for e in result["events"]}, "Расхождение событий и интервалов")

    query = '{service_name="harness"} | trace_id=~"0*' + trace_id + '"'
    log = source("loki", "loki/api/v1/query_range", query=query, limit=100, direction="forward")
    samples = [v for stream in log["data"]["result"] for v in stream["values"]]
    rows = [json.loads(body) for _, body in sorted(samples)]
    check([r["event"] for r in rows] == [e["event"] for e in result["events"]],
          "Расхождение порядка событий Loki")
    check(rows[-1]["run_id"] == result["run_id"] and rows[-1]["code"] == result["code"],
          "Результат Loki отличается от журнала")

    for row, event in zip(rows, result["events"]):
        for field in ("model", "reason", "index", "cost", "code", "input_index"):
            if field in event:
                check(row[field] == event[field], "Loki не совпадает с журналом по " + field)
    check(rows[-1]["spent"] == result["spent"] and attributes["spent"] == str(result["spent"]),
          "Расхождение списаний в Tempo и Loki")

    for key in ("policy_ok", "policy_code", "verification", "token_usage"):
        check(str(rows[-1][key]) == attributes[key], "Не совпали данные политики и сверки " + key)
    check(rows[-1]["token_usage"] == "unavailable", "В опыте без модели появились токены")
    if result.get("role"):
        check(rows[-1]["role"] == result["role"] and rows[-1]["allowed_tools"] == sorted(result["tools"]),
              "Расхождение полномочий")
        check(rows[-1]["spec_id"] == result["feature_trace_id"] + "@" + result["revision"],
              "Неверная спецификация")
        check(rows[1]["selected_at_ns"] == result["events"][1]["at_ns"], "Время выбора изменилось")
        check(rows[-1]["verification"] == "passed" and rows[-1]["policy_ok"], "Входы не проверены")
    else:
        check(rows[-1]["verification"] == "not_started" and not rows[-1]["policy_ok"],
              "При отказе до чтения обнаружена сверка")

    finish = result["events"][-1]["at_ns"] / 1e9
    outcome = "ok" if result["ok"] else "denied"
    labels = '{job="harness",outcome="' + outcome + '"}'
    for key, expected in (("completed_unixtime", finish), ("reads", result["source_reads"]),
                          ("sends", result["sends"]), ("spent", result["spent"])):
        query = f"last_over_time(harness_last_{key}{labels}[10m])"
        points = source("mimir", "api/v1/query", query=query)["data"]["result"]
        check(any(abs(float(pt["value"][1]) - expected) < .001 for pt in points),
              "Значение Mimir не найдено для " + key)
    count = 4
    if "attempts" in result:
        expected = dict(attempts=len(result["attempts"]), used=int(result["fallback_used"]),
                        spent=result["spent"], verified_inputs=result["source_reads"],
                        sends=result["sends"], simulated_sends=result["simulated_sends"])
        source_code = result["attempts"][0]["code"]
        labels = ('{job="harness",mode="simulation",code="' + result["code"]
                  + '",primary_failure="' + source_code + '"}')
        for key, value in expected.items():
            query = f"last_over_time(harness_fallback_last_{key}{labels}[10m])"
            points = source("mimir", "api/v1/query", query=query)["data"]["result"]
            check(len(points) == 1 and float(points[0]["value"][1]) == value,
                  "Расхождение показателя резерва в Mimir " + key)
            count += 1
        check(rows[-1]["verified_inputs"] == expected["verified_inputs"],
              "Количество сверенных файлов не совпадает")
    return dict(trace_id=trace_id, run_id=result["run_id"], spans=len(spans), logs=len(rows),
                metrics=count, code=result["code"], spent=result["spent"])


def history(attempts):
    """Запросы панели с временным окном, включающим оба запуска."""
    feature = attempts[0]["feature_trace_id"]
    start = min(a["started_at_ns"] for a in attempts) - 1_000_000_000
    end = max(a["events"][-1]["at_ns"] for a in attempts) + 1_000_000_000
    panels = api("dashboards/uid/harness-feature")["dashboard"]["panels"]
    for panel in panels:
        query = panel["targets"][0]["expr"].replace("${feature_trace_id:doublequote}", json.dumps(feature))
        log = source("loki", "loki/api/v1/query_range", query=query, limit=200, start=start, end=end)
        records = [json.loads(body) for s in log["data"]["result"] for _, body in s["values"]]
        check(all(r["feature_trace_id"] == feature for r in records), "Другая задача в истории")
        for attempt in attempts:
            found = [r for r in records if r["run_id"] == attempt["run_id"]]
            expected = 1 if panel["id"] == 1 else len(attempt["events"])
            check(len(found) == expected and all(r["trace_id"] == attempt["trace_id"] for r in found),
                  "Неполная история задачи")
    query = '{ span.feature_trace_id = "' + feature + '" && name = "harness.run" }'
    response = source("tempo", "api/search", q=query, limit=100,
                      start=start // 10**9, end=end // 10**9 + 1)
    traces = {item["traceID"].zfill(32) for item in response.get("traces", [])}
    check({attempt["trace_id"] for attempt in attempts} <= traces, "Нет двух запусков в окне Tempo")


def smoke():
    wait(ready)
    with tempfile.TemporaryDirectory() as work:
        project = Path(work) / "sample"
        shutil.copytree(ROOT / "examples/minimal", project, ignore=shutil.ignore_patterns("runs"))
        attempts = []
        for feature, expected in (("HE-100", "ok"), ("XX-900", "unknown_feature")):
            proc = subprocess.run([sys.executable, "-B", "-m", "harness", "run", "--observe",
                                   "--project", str(project), "--feature", feature],
                                  cwd=ROOT, capture_output=True, timeout=25)
            row = json.loads(proc.stdout)
            check(row["code"] == expected and row["exported"], "Ошибка экспорта из CLI")
            attempts.append(row)
        project = Path(work) / "fallback"
        shutil.copytree(ROOT / "examples/fallback", project, ignore=shutil.ignore_patterns("runs"))
        permit = Path(work) / "permit.json"
        cli = [sys.executable, "-B", "-m", "harness"]
        target = ["--project", str(project), "--feature", "HE-101"]
        approval = subprocess.check_output([*cli, "approval", *target, "--author", "writer",
                                            "--reviewer", "auditor"], cwd=ROOT, timeout=5)
        permit.write_bytes(approval)
        for scenario, expected, spent in (("unavailable", "ok", 3), ("timeout", "model_timeout", 2)):
            proc = subprocess.run([*cli, "run", *target, "--routing", "H2", "--observe",
                                   "--approval", str(permit), "--fallback", "backup",
                                   "--simulate", scenario], cwd=ROOT, capture_output=True, timeout=25)
            row = json.loads(proc.stdout)
            check(row["code"] == expected and row["spent"] == spent and row["exported"],
                  "Резерв не соответствует ожидаемому результату")
            attempts.append(row)
        results = [wait(lambda: verify(item)) for item in attempts]
        wait(lambda: history(attempts[-2:]))
        return results


if __name__ == "__main__":
    print(json.dumps(smoke()))
