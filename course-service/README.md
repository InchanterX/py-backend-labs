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
Проект `backend-labs` в Harbor публичный: для скачивания образа Secret не нужен. Workflow
[`.github/workflows/cicd.yml`](../.github/workflows/cicd.yml) использует GitHub Secrets
`HARBOR_USERNAME` и `HARBOR_PASSWORD` для публикации. Учётной записи нужны права
push в этот проект. GitHub Actions также нужны права записи в репозиторий
для автоматического обновления dev-тега; правила защиты `main` должны допускать
этот коммит от workflow.

На pull request выполняются проверки, тесты с PostgreSQL и сборка Linux/amd64
образа без публикации. После изменения `course-service` в `main` (или ручного
запуска workflow из `main`) образ получает теги `sha-<полный commit SHA>` и `latest`.
После проверки запуска образ публикуется, а workflow записывает SHA-тег в
`kustomization/course-service/overlays/dev/kustomization.yaml` отдельным коммитом.
Argo CD использует этот тег. Изменение только dev-тега не запускает сборку повторно.

Перед первым развёртыванием:

1. Настройте GitHub Secrets, запустите workflow и дождитесь публикации образа
   и замены `newTag: bootstrap` на `sha-...` в dev-overlay.
2. Подготовьте PostgreSQL: базу `course_service` и пользователя с правом
   создавать/изменять таблицы. База должна быть доступна из namespace
   `course-service`. PostgreSQL этими манифестами не разворачивается.
3. Создайте namespace и Secret с настройками приложения. Команды ниже выполняются из корня репозитория.
   Файл `/secure/course-service.env` хранится вне Git и должен содержать как минимум
   `DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@DB_HOST:5432/course_service`.
   При необходимости добавьте туда HMAC-секреты и настройки Keycloak.

```bash
kubectl create namespace course-service --dry-run=client -o yaml | kubectl apply -f -
kubectl -n course-service create secret generic course-service-env \
  --from-env-file=/secure/course-service.env --dry-run=client -o yaml | kubectl apply -f -
kubectl kustomize kustomization/course-service/overlays/dev
kubectl apply -f argocd/course-service.yaml
```

Argo CD Application находится в namespace `argocd`, использует проект `default`,
ветку `main` и текущий кластер. Для приватного репозитория настройте доступ Argo CD
к GitHub отдельно. Автоматическая синхронизация, self-heal и prune включены.
Порядок полной синхронизации: ConfigMap → migration Job → Deployment и Service.
Миграции используют тот же SHA-образ и Secret; при ошибке миграции новый Deployment
не применяется. Используйте полную синхронизацию приложения: selective sync
отдельного Deployment не выполняет hooks. Миграции должны сохранять совместимость
с работающей предыдущей версией приложения при rolling update.

Настройки демонстрационного запуска находятся в
`kustomization/course-service/base/config.env`: mock-студент, Outbox выключен.
Значения Secret имеют приоритет над ConfigMap. Для Keycloak или внешних исполнителей
измените настройки и задайте адреса сервисов. HMAC-endpoint без секрета возвращает 503.
Изменение ConfigMap автоматически меняет шаблон Pod; после изменения внешнего Secret
нужна повторная полная синхронизация с выполнением миграций и перезапуск Pod.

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
и тот же `event_id` в `Idempotency-Key`: доставка имеет гарантию at least once,
получатель должен устранять дубликаты. Ответ `2xx` подтверждает приём команды,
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
выполняет только Outbox: backoff с jitter и ограниченный Retry-After для
408/429/500/502/503/504 и сетевых ошибок. Остальные HTTP-ошибки останавливают
доставку (`stopped_at`, `last_error`), сохраняя событие для разбора оператором.
Автоматического повторного запуска остановленных событий нет.
Таймаут ограничивает весь вызов, включая ожидание свободного места в Bulkhead;
connect/read/write/pool также ограничены HTTP-клиентом.
