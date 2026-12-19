# Course service

Учебный backend для курсов, заданий, сдач, автоматических проверок и ручных оценок.
Администратор управляет курсами, преподаватель — заданиями и оценками,
студент отправляет решения и получает результаты.

В репозитории реализован `course-service`. Каталоги `bff`, `code-coordinator`
и `plagiarism-service` обозначают остальные компоненты системы.
Проверки кода и сходства выполняют внешние сервисы; материалы и артефакты
хранятся снаружи, здесь сохраняются их адреса. Учётные записи принадлежат Keycloak.

Целевая среда запуска — Linux-сервер или виртуальная машина.
Требуются Python 3.13, uv и Docker Compose для локальных баз данных.
Все команды ниже выполняются из каталога `course-service`.

```bash
cp .env.example .env
uv sync --group dev
docker compose up -d --wait postgres
uv run alembic upgrade head
uv run uvicorn src.main:app --host 0.0.0.0 --port 8000
```

Настройки читаются из `.env` и переменных окружения. `DATABASE_URL` задаёт
подключение к PostgreSQL; при использовании другого пароля в Compose обновите
и `POSTGRES_PASSWORD`, и пароль в URL. Миграции применяются перед запуском сервиса.

По умолчанию пример окружения включает `AUTH_PROVIDER=mock`: адаптер всегда
возвращает пользователя из `AUTH_MOCK_USER_ID` с ролями `AUTH_MOCK_ROLES`.
Для Keycloak задайте `AUTH_PROVIDER=keycloak`, `AUTH_KEYCLOAK_ISSUER`
и `AUTH_KEYCLOAK_AUDIENCE`, а в запросах передавайте Bearer JWT.

API доступно на `/api/v1`, состояние сервиса — `/api/v1/health`, Swagger — `/docs`,
генерируемый контракт — `/openapi.json`. Согласованный контракт: [openapi.yaml](openapi.yaml).

Для отправки команд включите `OUTBOX_ENABLED=true` и задайте `CHECKS_BASE_URL`
и `SIMILARITY_BASE_URL`. Для получения результатов задайте разные
`WEBHOOK_CHECK_SECRET` и `WEBHOOK_SIMILARITY_SECRET` длиной минимум 32 байта.
Прочие таймауты и ограничения перечислены в [.env.example](.env.example).

## Celery, Cache Aside и rate limiting

Для демонстрации лабораторной из корня репозитория запустите
`docker compose up --build -d`. Корневой Compose запускает PostgreSQL, Redis,
миграции и API. Единственный опубликованный порт — `127.0.0.1:8000`. Для имени
образа `course-service/<фамилия>:20261219` задайте `LAB_SURNAME` в корневом `.env`.
Для доставки через Celery укажите `CHECKS_BASE_URL` и `SIMILARITY_BASE_URL`
в том же файле и запустите `docker compose --profile outbox up --build -d`.

Для локального запуска на Linux поднимите PostgreSQL и Redis. В `.env` задайте
`OUTBOX_ENABLED=true`, `OUTBOX_MODE=celery`, адреса обоих HTTP-исполнителей,
`CACHE_ENABLED=true` и `RATE_LIMIT_ENABLED=true`. В примере окружения Celery
использует Redis DB 0, а кэш и лимитер используют DB 1.

```bash
docker compose up -d --wait postgres redis
uv run alembic upgrade head
# Выполните в отдельных терминалах
uv run uvicorn src.main:app --host 0.0.0.0 --port 8000
uv run celery -A src.infrastructure.celery_entry:app worker --loglevel=INFO
uv run celery -A src.infrastructure.celery_entry:app beat --loglevel=INFO --schedule=/tmp/course-service-beat
```

Один Beat ставит задачу в очередь раз в секунду. Worker по умолчанию использует
два процесса. Задача забирает одну готовую команду. При сбое PostgreSQL задача
Celery может повториться трижды с интервалами 1, 2 и 4 секунды. Повторы HTTP-доставки
считает Outbox. По умолчанию допускается пять попыток, включая первую.
Если worker прервался на последней попытке, следующий захват после истечения lease
закрывает запись без новой отправки. Ошибка доставки остаётся в Outbox. Поздний
webhook всё ещё может завершить запуск. Запуск без результата остаётся в своём
текущем состоянии и требует разбора вместе с соответствующей записью Outbox.

Кэшируется успешный ответ `GET /api/v1/courses`, включая пагинацию, на 60 секунд.
Ключ содержит версию данных, пользователя, роли, фильтр, параметры страницы и сортировку.
Триггеры PostgreSQL меняют версию в транзакции при изменении курсов или записей
студентов. После commit старые ключи перестают использоваться и удаляются по TTL.
Промах кэша читает страницу из БД и сохраняет её в Redis. При недоступности Redis
API берёт страницу из PostgreSQL. `CACHE_ENABLED=false` отключает и обращение
к Redis за страницей, и запрос за версией.

Лимит по умолчанию — 120 запросов на аутентифицированного пользователя за
60 секунд. Все реплики API используют общий счётчик. Идентификация происходит
до проверки лимита. Health и webhooks исключены. При превышении лимита API
возвращает `429 RATE_LIMIT_EXCEEDED` и `Retry-After`. При недоступности Redis
запросы продолжают обслуживаться с обычной проверкой прав.

Для тестов Redis запустите `docker compose --profile test up -d --wait postgres-test redis`.
Задайте `TEST_REDIS_URL=redis://127.0.0.1:6379/15` при запуске pytest.
Интеграционные тесты используют уникальные префиксы и сравнивают ответы и число
SQL-запросов к данным списка в трёх режимах. Без кэша каждый запрос выполняет
`COUNT` и выборку страницы. Первый запрос с кэшем дополнительно читает версию.
На попадании выполняется только чтение версии, а страница приходит из Redis.

CI выполняет юнит-тесты и интеграционные тесты параллельно на отдельных runner’ах.
Интеграционное задание поднимает PostgreSQL и Redis через Testcontainers.
Отдельное задание проверяет общее покрытие обеих групп перед сборкой образа.
Из каталога `course-service` тесты можно
запустить по отдельности:

```bash
uv run pytest -m "not integration" --no-cov
uv run pytest -m integration --testcontainers --no-cov
```

Тесты используют отдельную БД с именем, оканчивающимся на `_test`;
каждый тест создаёт изолированную схему и удаляет её после завершения.
Использовать основную БД в `TEST_DATABASE_URL` запрещено.

```bash
docker compose --profile test up -d --wait postgres-test
uv run pytest -p no:cacheprovider
```

`TEST_DATABASE_URL` в `.env.example` соответствует тестовой БД Compose на порту 5433.
При другой тестовой БД измените эту переменную. Тесты HTTP-отказов самостоятельно
запускают временный сервер на свободном порту localhost и останавливают его.

Проверки качества:

```bash
uv run ruff check src tests
uv run black --check src tests
uv run isort --check-only src tests
uv run mypy src --check-untyped-defs
uv run pylint src --rcfile pyproject.toml
uv run radon cc src -s -a
uv run radon mi src -s
```

Pylint проверяет ошибки и предупреждения; обязательные docstring и ограничения
размера декларативных схем/портов отключены в настройках. Форматирование проверяют
Black и isort, стиль — Ruff, типы — mypy. Исключения для динамических SQLAlchemy
выражений и generic-типов пояснены в коде и конфигурации.

`fastapi-code-generator` сохранён как необязательная зависимость группы `codegen`.
Его зависимости требуют `isort < 9`, поэтому эта группа несовместима с `lint`/`dev`
и не устанавливается при обычной подготовке среды разработки.

## Kubernetes и Argo CD

Образ: `registry.faberge-eggs.ru/backend-labs/course-service`.
Для скачивания приватного образа API, worker, Beat и миграционный Job используют
`imagePullSecrets` с именем `course-registry-auth` в namespace `course-service`. Workflow
[`.github/workflows/cicd.yml`](../.github/workflows/cicd.yml) использует GitHub Secrets
`HARBOR_USERNAME` и `HARBOR_PASSWORD` для публикации. Учётной записи нужны права
push в этот проект. Для Kubernetes можно использовать отдельный robot account проекта
`backend-labs` с правом `Pull Repository`. GitHub Actions также нужны права записи в репозиторий
для автоматического обновления dev-тега; правила защиты `main` должны допускать
этот коммит от workflow.

На pull request выполняются проверки, юнит- и интеграционные тесты и сборка Linux/amd64
образа без публикации. После изменения `course-service` в `main` (или ручного
запуска workflow из `main`) образ получает теги `sha-<полный commit SHA>` и `latest`.
После проверки запуска образ публикуется, а workflow записывает SHA-тег в
`kustomization/course-service/overlays/dev/kustomization.yaml` отдельным коммитом.
Argo CD использует этот тег. Изменение только dev-тега не запускает сборку повторно.

Родительское приложение `course-stack` управляет четырьмя дочерними приложениями.
В wave `-3` контроллер Sealed Secrets создаёт Secret из двух запечатанных манифестов
в приложении `course-stack-secrets`. PostgreSQL и Redis синхронизируются
параллельно в wave `-2`. После их перехода
в `Synced` и `Healthy` Argo CD создаёт приложение сервиса в wave `0`.
В приложении сервиса ConfigMap применяется в wave `-2`, Alembic Job в `-1`,
API, Celery worker, Beat, Service и HTTPRoute в `0`. Job также проверяет доступность
обеих баз перед миграциями при самостоятельной синхронизации приложения сервиса.

Перед первым развёртыванием настройте Harbor и дождитесь актуального SHA в
dev overlay. В кластере нужны установленный Argo CD, готовый Gateway и StorageClass
по умолчанию для PVC PostgreSQL на 5 GiB. Установите [контроллер Sealed Secrets](https://github.com/bitnami/sealed-secrets/releases)
в целевой кластер, если его там ещё нет. На машине, где будете запечатывать секреты,
нужны `python3`, `kubectl` с kubeconfig целевого кластера и `kubeseal`.
Проверьте, что при использовании внешнего
инсталлятора Argo CD настройка health check дочерних Application попадает в его
исходный `argocd-cm`.

Из корня репозитория запустите `python3 scripts/seal-course-secrets.py`. Скрипт
получит сертификат контроллера из текущего контекста kubeconfig, запросит оба
пароля PostgreSQL, адреса исполнителей и, по желанию, секреты webhook.
`DATABASE_URL` формируется из пароля роли приложения с URL-кодированием.
Если контроллер установлен с другим именем или namespace, передайте
`--controller-name` и `--controller-namespace`. Контекст можно явно задать
через `--context`.

Для приватного Harbor после запечатывания основных секретов запустите
`python3 scripts/seal-course-secrets.py --controller-namespace infrastructure-dev --registry-only`
из корня репозитория. Подставьте namespace своего контроллера, если он отличается.
Скрипт запросит логин Harbor и пароль или токен, добавит `course-registry-auth`
в существующий файл и сохранит ранее запечатанные значения PostgreSQL и приложения.

Добавьте в коммит `argocd/secrets/course-stack.sealed.yaml` и опубликуйте его
в `main` до первого запуска. Этот файл создаётся только скриптом и содержит
`SealedSecret` для namespace `course-service`. Пароли и исходные Secret остаются
в памяти во время выполнения. Дочернее приложение секретов ждёт файл в Git
и успешное распечатывание перед синхронизацией баз. Затем выполните:

```bash
kubectl -n argocd patch configmap argocd-cm --type merge --patch-file argocd/application-health.patch.yaml
kubectl apply -f argocd/course-service.yaml
```

Argo CD Application находится в namespace `argocd`, использует проект `default`,
ветку `main` и текущий кластер. Для приватного репозитория настройте доступ Argo CD
к GitHub отдельно. Автоматическая синхронизация, self-heal и prune включены.
Патч `argocd-cm` добавляет проверку готовности дочерних Application, чтобы родитель
дожидался завершения их синхронизации перед следующей волной.
Если одноимённые Secret уже созданы вручную, перед первой синхронизацией
разрешите контроллеру принять их под управление аннотацией
`sealedsecrets.bitnami.com/managed=true` на каждом существующем Secret.
Новый запечатанный манифест заменит их содержимое. PostgreSQL создаёт базу
и роль-владельца на пустом PVC. Для ротации паролей на существующем PVC
согласуйте смену паролей ролей в PostgreSQL с обновлением SealedSecret.
Миграции используют тот же SHA-образ и Secret; при ошибке миграции новый Deployment
не применяется. Используйте полную синхронизацию приложения: selective sync
отдельного Deployment не выполняет hooks. Миграции должны сохранять совместимость
с работающей предыдущей версией приложения при rolling update.

В dev overlay включены mock-студент, Cache Aside, rate limiting, worker и Beat.
Для доставки команд добавьте в `course-service-env` адреса HTTP-исполнителей
`CHECKS_BASE_URL` и `SIMILARITY_BASE_URL`. Для получения результатов добавьте два независимых секрета
webhook. Значения Secret имеют приоритет над ConfigMap. HMAC-endpoint без секрета
возвращает 503.
Если HTTP-исполнители ещё не готовы, для первого запуска API задайте
`OUTBOX_ENABLED=false` и установите ноль реплик worker и Beat в dev overlay.
При запечатывании используйте `--without-outbox`. Кэш и rate limiting
в этом режиме продолжают использовать Redis.
Изменение ConfigMap автоматически меняет шаблон Pod; после изменения внешнего Secret
нужна повторная полная синхронизация с выполнением миграций и перезапуск Pod.

У баз есть только внутренние Service. NetworkPolicy разрешает доступ с нужных
компонентов, включая Job миграций. Команды хранятся в PostgreSQL Outbox.
После перезапуска Redis кэш и счётчики
заполняются заново, Beat возобновляет опрос Outbox. Стратегия `Recreate`
исключает наложение двух планировщиков при штатном обновлении Deployment.
Worker можно масштабировать отдельно. Все компоненты приложения используют
один SHA-тег и Secret.

Если сервис уже работает со старой PostgreSQL, переключение `DATABASE_URL` на
новую базу требует предварительного переноса нужных данных. При переходе со
старого манифеста дочернее приложение сохраняет имя `course-service`. Redis
переходит под управление отдельного Application и получает DNS `course-stack-redis`.
Уберите старые переопределения `REDIS_URL` и `CELERY_BROKER_URL` из Secret,
чтобы API и Celery использовали эту конфигурацию. При переключении Beat подхватит
команды из PostgreSQL Outbox, а кэш и счётчики Redis наполнятся заново.

```bash
kubectl -n course-service rollout restart deployment/course-service
kubectl -n course-service rollout status deployment/course-service
kubectl -n course-service port-forward svc/course-service 8000:80
# http://127.0.0.1:8000/docs
```

В dev-overlay HTTPRoute направляет запросы для `courses.faberge-eggs.ru`
с префиксом `/` в `course-service:80`. В
`kustomization/course-service/overlays/dev/httproute.yaml` маршрут привязан
к Cilium Gateway `home-gateway` в namespace `default`.
Gateway должен разрешать маршруты из namespace `course-service` через
`listeners[].allowedRoutes`; при необходимости добавьте `sectionName` выбранного
listener в `parentRefs`. DNS, TLS-сертификат и listeners на Gateway настраиваются
со стороны кластера. Gateway и Ingress этим приложением не создаются.
Проверка привязки маршрута:

```bash
kubectl -n course-service get httproute course-service -o yaml
# В status.parents.conditions ожидаются Accepted=True и ResolvedRefs=True.
```

Service имеет тип ClusterIP. Контейнер работает
от UID 10001, с read-only root filesystem и ограничениями ресурсов. `/api/v1/health`
используется для probes; это проверка процесса, она не проверяет доступность БД
или внешних исполнителей.

## ADR: архитектура и паттерны

Выбрана слоистая архитектура с портами и адаптерами:
HTTP-маршруты → use cases → интерфейсы инфраструктуры. Маршруты отвечают
за HTTP, use cases — за права и бизнес-правила. Доменные модели не зависят
от FastAPI и SQLAlchemy; интерфейсы определяются через `Protocol`.

| Паттерн | Назначение |
| --- | --- |
| Adapter | Подключение Keycloak/mock и внешних HTTP-сервисов через общие интерфейсы. |
| Repository | Доступ к данным без привязки бизнес-логики к способу хранения. |
| Unit of Work | Общая транзакция нескольких репозиториев с явным commit и rollback. |
| Transactional Outbox | Сохранение изменений и исходящих событий в одной транзакции; доставка после commit. |

Такое разделение позволяет тестировать бизнес-сценарии и менять инфраструктуру
без изменения правил сервиса. Цена решения —
дополнительные интерфейсы и преобразования данных. Доставку Outbox выполняем
с повторами; получатели должны обрабатывать дубликаты.

Единственное рабочее хранилище — PostgreSQL с SQLAlchemy Async и asyncpg.
Схема: [ER-диаграмма](erd.svg). Миграции Alembic применяются отдельной командой,
а не при запуске каждого экземпляра приложения. ORM-модели отделены от доменных
моделей и схем API. Права, фильтры, сортировка и пагинация списков выполняются в SQL.

Транзакционные блокировки строк защищают приём попыток и изменение связанных
данных; advisory lock сериализует запросы с одним ключом идемпотентности.
Внешние ключи, CHECK и уникальные индексы дополнительно защищают инварианты.
API- и интеграционные тесты используют отдельную тестовую БД и изолированные схемы.
In-memory адаптер удалён.

Исходящие события сохраняются вместе со сдачами и запусками;
фоновый обработчик доставляет их при `OUTBOX_ENABLED=true`. Для отправки нужны
`CHECKS_BASE_URL` и `SIMILARITY_BASE_URL` (настройки в `.env.example`).

Обработчик закрепляет событие короткой транзакцией с lease и токеном захвата,
отправляет команду вне транзакции и отдельно фиксирует подтверждение или повтор.
Просроченный токен не может изменить событие. Повторы используют backoff с jitter
и тот же `event_id` в `Idempotency-Key`. Получатель должен устранять дубликаты,
поскольку успешная отправка может повториться после сбоя. Ответ `2xx` подтверждает приём команды,
а не завершение проверки. Выбор событий использует `FOR UPDATE SKIP LOCKED`;
события и lease сохраняются в PostgreSQL после перезапуска приложения.

Входящие результаты принимаются через подписанные HMAC-SHA256 webhooks.
Для каждого источника используется отдельный секрет из `.env.example`.
Подпись `X-Webhook-Signature: sha256=<hex>` вычисляется от UTF-8 timestamp,
точки и исходных байтов тела; `X-Webhook-Timestamp` содержит Unix seconds.
По умолчанию окно составляет ±300 секунд, размер тела ограничен 1 MiB.
Без секрета соответствующий endpoint возвращает 503.

Inbox и изменение результата фиксируются одной транзакцией. Повтор `event_id`
с тем же нормализованным содержимым подтверждается без изменений, с другим — 409.
Терминальный результат и снимок неизменяемы; запоздалый PROCESSING игнорируется.
Результат старого запуска не меняет статус нового. Similarity не выставляет оценки.

Для внешних HTTP-вызовов выбраны Circuit Breaker и Bulkhead: после серии временных
сбоев запросы временно прекращаются, затем допускается один пробный вызов;
число одновременных запросов ограничено отдельно для каждого адаптера.
Состояние этих ограничителей локально для процесса. Персистентные повторы команд
выполняет Outbox: backoff с jitter и ограниченный Retry-After для
408/429/500/502/503/504 и сетевых ошибок. Остальные HTTP-ошибки останавливают
доставку (`stopped_at`, `last_error`), сохраняя событие для разбора оператором.
Автоматического повторного запуска остановленных событий нет.
Таймаут ограничивает весь вызов, включая ожидание свободного места в Bulkhead;
connect/read/write/pool также ограничены HTTP-клиентом.
