"""One feature. Beads controls readiness. Hermes keeps a linked execution card."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

FEATURE = "HE-100"
PREPARE = "lab-100"
REVIEW = "lab-101"
NAMES = {
    PREPARE: "HE-100. Сверить контрольную сумму спецификации",
    REVIEW: "HE-100. Проверить условия приёмки",
}


def call(*argv, output="text"):
    proc = subprocess.run(argv, text=True, capture_output=True, timeout=90)
    if proc.returncode:
        print(proc.stderr[-600:] or proc.stdout[-600:], file=sys.stderr)
        raise SystemExit(f"Команда {argv[0]} {argv[1]} завершилась с кодом {proc.returncode}")
    if output == "json":
        return json.loads(proc.stdout)
    return proc.stdout.strip()


def issues(view, *args):
    rows = call("board", view, *args, "--json", output="json") or []
    return {row["id"]: row for row in rows}


def stage():
    tasks = issues("list", "--all", "--limit", "0")
    for ident, title in NAMES.items():
        if ident in tasks and tasks[ident]["title"] != title:
            raise SystemExit(f"Задача {ident} уже занята. Учебный сценарий её не тронул.")
    for ident, title in NAMES.items():
        if ident not in tasks:
            args = ["--deps", PREPARE] if ident == REVIEW else []
            call("board", "create", title, "--id", ident, "--description", title, *args)
    tasks = issues("list", "--all", "--limit", "0")
    if tasks[REVIEW]["status"] != "open":
        raise SystemExit("Карточка lab-101 уже взята или закрыта. Проверьте её через beads show lab-101.")
    if tasks[PREPARE]["status"] != "closed":
        if REVIEW not in issues("blocked") or PREPARE not in issues("ready"):
            raise SystemExit("Ожидалась зависимость lab-101 от lab-100. Проверьте beads dep list lab-101.")
        print("beads: lab-100 ready, lab-101 blocked", flush=True)
        return True
    return False


def check_input():
    root = Path("/input")
    feature = json.loads((root / "project.json").read_text(encoding="utf-8"))["features"][FEATURE]
    item, = feature["inputs"]
    digest = hashlib.sha256((root / "spec.md").read_bytes()).hexdigest()
    if not (feature["approved"] is True and item["path"] == "spec.md" and item["sha256"] == digest):
        raise SystemExit("Вход не одобрен или его хеш изменился. Новое поручение в Hermes не создано.")
    print(f"feature_trace_id={FEATURE} revision={feature['revision']} digest=verified", flush=True)


def main():
    pending = stage()
    check_input()
    if pending:
        call("board", "close", PREPARE, "--reason", "Содержимое совпадает с утверждённой версией")
    if REVIEW not in issues("ready") or REVIEW in issues("blocked"):
        raise SystemExit("Карточка lab-101 пока недоступна. Останавливаем передачу.")
    profile = Path(os.environ["HERMES_HOME"])
    skill = profile / "skills" / "lab-criteria" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    if not skill.exists():
        skill.write_text("""---
name: lab-criteria
description: Проверить, можно ли воспроизвести критерий приёмки.
---
Найди условие, действие и наблюдаемый результат. Для пропуска укажи, какое
решение требуется от автора. Не придумывай требование вместо него.
""", encoding="utf-8")
    card = call("hermes", "kanban", "create", NAMES[REVIEW], "--body",
                f"feature_trace_id={FEATURE} beads_task_id={REVIEW}. Сверить условия с утверждённой спецификацией.",
                "--skill", "lab-criteria", "--idempotency-key", "course-he-100-review", "--json", output="json")
    listing = call("hermes", "kanban", "list", "--json", output="json")
    if not any(row["id"] == card["id"] and REVIEW in row["body"] and "lab-criteria" in row["skills"]
               for row in listing):
        raise SystemExit("Не найдена связанная карточка Hermes")
    print(f"beads_task_id={REVIEW} ready, hermes_task_id={card['id']} skill=lab-criteria sends=0")


if __name__ == "__main__":
    main()
