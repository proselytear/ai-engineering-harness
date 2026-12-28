# Запуск платформы в Docker

Включите в Docker режим Linux-контейнеров. Если скачали только Harness, откройте его корневую папку. Если идёте по курсу, откройте общую папку `workspace` после подключения Harness. На этом этапе достаточно двух репозиториев. Третий, с оценками платформы, добавите позже.

В выбранной папке выполните `docker compose --profile "*" config --services` и найдите строку `harness`. Если её нет, проверьте, в какой папке открыт терминал и завершено ли подключение платформы. Дальше выполняйте команды из одной папки, чтобы контейнеры и сети относились к одному проекту Compose.

## Откуда платформа берёт задачу

```sh
docker compose build harness
docker compose run --rm harness validate --project /project
docker compose run --rm harness plan --project /project --feature HE-100
docker compose run --rm harness
docker compose run --rm harness status --project /project
```

В первом опыте `/project` внутри контейнера соответствует [минимальному проекту](../examples/minimal). Сравните plan и run. В плане видны выбранные роль, профиль и лимит. Фактическое чтение произойдёт при run. Для HE-100 проверьте `source_reads=1`, `sends=0`, `verdict=verified`. В status число runs должно увеличиться на один. Выход из контейнера сохраняет записи в `.harness/runs` подключённого проекта. Изменения самого Harness применяйте через `docker compose run --rm --build harness`.

Собственный проект можно подключить через переменную PROJECT с путём к его корню. Относительный путь считается от каталога Harness. Используйте обычный Git-клон, доступный Docker. Подготовьте `.harness/project.json` по [описанию контракта](../README.md). В Linux и macOS можно выполнить:

```sh
PROJECT=../my-project FEATURE=FEAT-123 docker compose run --rm harness
```

С Make из отдельного клона Harness подойдут `make project-check PROJECT=../my-project` и `make run PROJECT=../my-project FEATURE=FEAT-123`. В платформе отдельного реестра проектов нет. Для каждого проекта используется свой журнал. При первом запуске с Linux можно заранее создать каталог `.harness/runs` под своей учётной записью.

## Как сравнить два режима допуска

По умолчанию harness работает без сети. Он проверяет контракт проекта. В следующем опыте обязательным условием чтения станет ещё и внешний ответ OPA.

```sh
docker compose --profile security up -d --wait opa access-db vault
docker compose run --rm guarded
docker compose stop opa
docker compose run --rm guarded
docker compose up -d --wait opa
```

В первом ответе найдите `opa.verdict` и `opa.version`. Во втором ожидается код выхода 2, `opa_unavailable`, ноль чтений и передач. Восстановите OPA последней командой. Ограничения из контракта продолжают действовать. Этот опыт моделирует решение исполнителя, запущенного оператором. Пользователь с полным управлением Docker способен выбрать другой профиль. Для реальной эксплуатации нужны независимые ограничения на стороне источников и сервисов.

[Далее проверьте отдельный доступ к данным через Vault](../infrastructure/security/README.md). Для [Hermes, Beads, Hindsight и Ollama](../infrastructure/agents/README.md) используйте другие профили. После явной загрузки подходящей модели можно запустить `PROJECT=./examples/model docker compose run --rm --build local-model`. Без модели пройдите автономный пример выше. Не передавайте на стенд рабочие секреты.

## Как сопоставить события

```sh
docker compose --profile observability up -d --wait collector grafana
docker compose run --rm telemetry-ready
docker compose run --rm --build observed
docker compose run --rm --build access-test
docker compose run --rm audit-export
```

Сначала поднимите security. Откройте [Grafana](http://127.0.0.1:23000). В [истории задачи](http://127.0.0.1:23000/d/harness-feature/history) задайте `minimal/HE-100`. Сверьте trace_id запуска из observed с результатом в Loki. Откройте [решения OPA](http://127.0.0.1:23000/d/harness-policy/policy) и [временные доступы](http://127.0.0.1:23000/d/harness-access/access). У контрольной серии собственный trace_id. При новом экспорте той же серии не учитывайте события дважды. Контейнер экспорта получает только итог последней полной серии. У него нет прав выдавать полномочия.

В панели [исполнителя](http://127.0.0.1:23000/d/harness-agents/agents) видны исход и этап остановки. В [моделях](http://127.0.0.1:23000/d/harness-models/models) сопоставьте отправки и учебный расход. [Оценки](http://127.0.0.1:23000/d/harness-evals/evals) заполняет отдельный экспортёр общего комплекта. Подробные запросы к Tempo, Mimir и Loki описаны [здесь](../observability/README.md). При работе через корневой Compose не поднимайте вторую копию этого же стека.

В корне Harness команды `make up` и `make smoke` запускают короткий пример. Для завершения выполните `docker compose --profile "*" down`. Данные Vault dev и временные состояния сервисов будут потеряны. Журналы в подключённых каталогах и именованные тома останутся.
