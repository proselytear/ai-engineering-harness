"""HE-100. Compare a project bank with an unrelated bank without generation."""
import http.client
import json
import sys

BANK = "/v1/default/banks/"
QUERY = "Как сверить версию технического задания перед проверкой?"
RECORDS = {
    "lab-he-100": ("he-100-r1", "HE-100. Перед проверкой сверьте хеш утверждённой спецификации с файлом из рабочей копии."),
    "lab-sandbox": ("other-r1", "Для макета интерфейса выберите нейтральную цветовую схему."),
}


def request(path, data=None, method="POST"):
    connection = http.client.HTTPConnection("hindsight", 8888, timeout=150)
    try:
        connection.request(method, path, None if data is None else json.dumps(data).encode(), {"Content-Type": "application/json"})
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            raise SystemExit(f"HTTP {response.status} {path}. Проверьте docker compose logs --tail=20 hindsight")
        return json.loads(response.read())
    finally:
        connection.close()


def retire():
    # Only the unique, temporary record introduced by this run may be invalidated.
    from uuid import uuid4
    key = "old-" + uuid4().hex
    root = BANK + "lab-history/memories"
    sentence = f"Устаревшее правило {key} допускало проверку документа по имени файла."
    item = {"document_id": key, "content": sentence}
    request(root, {"items": [item], "async": False})

    def lookup():
        rows = request(root + "/recall", {"query": sentence, "budget": "low"})["results"]
        return [r["id"] for r in rows if r.get("document_id") == key]

    initial = lookup()
    if len(initial) != 1:
        raise SystemExit("Нет единственной записи для отзыва. Проверьте учебный банк lab-history.")
    path = root + "/" + initial[0]
    request(path, {"state": "invalidated", "reason": "HE-100 требует сверки хеша"}, "PATCH")
    if request(path, method="GET").get("state") != "invalidated" or lookup():
        raise SystemExit("После отзыва запись остаётся в выдаче")
    print("lab-history: old_rule_hits_before=1 old_rule_hits_after=0")


def main():
    if sys.argv[1:] == ["--retire"]:
        return retire()
    if sys.argv[1:] not in ([], ["--read-only"]):
        raise SystemExit("Допустимы параметры --read-only или --retire")
    writing = len(sys.argv) == 1
    for name, (document, text) in RECORDS.items():
        path = BANK + name + "/memories"
        if writing:
            payload = {"items": [{"document_id": document, "content": text}], "async": False}
            if not request(path, payload).get("success"):
                raise SystemExit(f"Не удалось записать {document} в {name}")
        rows = request(path + "/recall", {"query": QUERY, "budget": "low"})["results"]
        hits = {r.get("document_id") for r in rows}
        if document not in hits or any(k in hits for k, _ in RECORDS.values() if k != document):
            raise SystemExit(f"Проверьте учебные данные в банке {name}. Выполните memory-demo без параметров.")
        print(f"{name}: {document} found, cross_bank_hits=0")
    print("memory=verified writes=" + ("2" if writing else "0"))


if __name__ == "__main__":
    main()
