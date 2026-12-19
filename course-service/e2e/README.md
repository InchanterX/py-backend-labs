# Ручной прогон E2E

Тесты запускают HTTP-запросы к уже развёрнутому API. Обычный pytest и CI собирают
тесты из `tests/`. Для демонстрации выполните команды ниже из каталога
`course-service` на машине с доступом к Kubernetes.

Mock выбирает UUID и роли при старте каждого экземпляра приложения. Публичный
API работает от имени студента. Для первого теста запустите временный экземпляр
с ролью администратора, с тем же образом и подключением к PostgreSQL. Его API
слушает loopback внутри Pod, а публичный Service этот Pod не выбирает. Пароли из
скрипта Sealed Secrets используются инфраструктурой. Для HTTP-запросов с mock
логин, пароль и Bearer-токен не нужны.

## 1. Создать курс, записать студента и открыть приём сдач

В первом терминале:

```bash
kubectl -n course-service get deployment course-service -o json \
  | python3 e2e/staff_pod.py \
  | kubectl apply -f -
kubectl -n course-service wait --for=condition=Ready pod/course-service-e2e-staff --timeout=120s
kubectl -n course-service port-forward pod/course-service-e2e-staff 18000:8000
```

Во втором терминале, в том же каталоге:

```bash
E2E_STAFF_BASE_URL=http://127.0.0.1:18000 \
  uv run --locked pytest --no-cov -v -s e2e/test_course_workflow.py::test_staff_creates_course
```

Студент по умолчанию использует UUID `22222222-2222-2222-2222-222222222222`,
как в dev overlay. Если он переопределён, задайте `E2E_STUDENT_ID` с его фактическим
`AUTH_MOCK_USER_ID` при запуске первого теста. Тест использует префикс `E2E`
в названии курса и передаёт ID ресурсов второму тесту через `e2e/.state.json`.

## 2. Прочитать задание и отправить решение от имени студента

```bash
E2E_STUDENT_BASE_URL=https://courses.faberge-eggs.ru \
  uv run --locked pytest --no-cov -v -s e2e/test_course_workflow.py::test_student_submits_assignment
```

Второй тест проверяет, что студент видит свой курс и задание, получает `403` при
чтении списка участников, может отправить решение и получить его по ID. Повторный
POST использует сохранённый `Idempotency-Key` и возвращает ту же сдачу. Завершение
автоматической проверки в этот сценарий не входит. Учебные записи остаются в БД.

По завершении остановите port-forward и удалите временный Pod:

```bash
kubectl -n course-service delete pod course-service-e2e-staff
```
