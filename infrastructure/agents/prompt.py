"""Optional one-shot request with no project credentials or personal profiles."""
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import os

TAG = "qwen3.5:4b"
conn = HTTPConnection("ollama", 11434, timeout=4)
try:
    conn.request("GET", "/api/tags")
    response = conn.getresponse()
    if response.status != 200 or TAG not in {x["name"] for x in json.loads(response.read())["models"]}:
        raise SystemExit("Загрузите модель явно через docker compose exec ollama ollama pull " + TAG)
except (OSError, HTTPException):
    raise SystemExit("Запустите docker compose up -d --wait ollama")
finally:
    conn.close()

spec = Path("/input/spec.md").read_text(encoding="utf-8")
if len(spec) > 4096:
    raise SystemExit("Для этого примера используйте короткую спецификацию HE-100")
query = "Укажи одно наблюдаемое условие отказа из инструкции. Ответь одной фразой.\n" + spec
os.execvp("hermes", [
    "hermes", "chat", "--oneshot", "-Q", "--provider", "custom", "--base-url",
    "http://ollama:11434/v1", "--api-key", "local", "--model", TAG,
    "--max-turns", "1", "--run-budget", "180", "--safe-mode", "-q", query,
])
