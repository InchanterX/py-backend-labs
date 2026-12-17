# Course service

Сервис курсов, заданий, сдач и оценок.

Целевая среда запуска - Linux-сервер или виртуальная машина.
Требуются Python 3.13 и uv. Из каталога `course-service`:

```bash
uv sync
DEBUG=false uv run uvicorn src.main:app --host 0.0.0.0 --port 8000
```
