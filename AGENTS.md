## Persistent Project Context

Use the `project-context-management` skill when:

- Entering an unfamiliar repository.
- Project-level AGENTS.md is missing or incomplete.
- Resuming work after context compaction or session reset.
- Significant architectural changes affect persistent project knowledge.
- Unfinished work requires a persistent checkpoint.

At the beginning of each project session, read applicable
AGENTS.md files and restore only the context required for
the current task.

Maintain persistent project knowledge incrementally.

Do not repeat full repository exploration when existing
project context is sufficient.

Keep AGENTS.md concise and separate durable project knowledge
from temporary task state.

## Project Context

«Дозор · Касса» — система оперативного учёта кассы, заказов и возвратов продавцов маркетплейсов. Бэкенд: Python 3.13+, uv, FastAPI, Pydantic, асинхронный SQLAlchemy/asyncpg, PostgreSQL, Alembic, HTTPX, Celery и Redis. Фронтенд и его конфигурация находятся в `frontend/`; интеграция Telegram — в `app/tg_bot/`.

## Architecture and Persistence

- `app/main.py` — точка входа FastAPI и подключение маршрутов. Модули `app/auth/`, `app/users/`, `app/orders/` и `app/audit/` группируют сценарии по предметной области; `routers.py`, `dependencies.py`, `services.py`, `repo.py` и `schemas.py` разделяют HTTP, зависимости, бизнес-логику, доступ к БД и контракты.
- `app/infrastructure/database.py` разделяет системную БД (`User`, реквизиты подключения и магазины пользователя) и PostgreSQL-базы продавцов. `get_db` выбирает tenant по JWT; обработчики уведомлений используют `TenantSessionManager` и поиск пользователя по `campaign_id`. Финансовые данные продавца должны оставаться в его tenant-БД.
- Пользовательские API используют `get_current_username` и/или защищённый `get_db`; вход публичный. Вебхук Маркета проверяет отдельный `MARKET_NOTIFICATION_KEY`, не JWT. Настройка ключей описана в `README.md`.
- ORM-модели находятся в `app/infrastructure/models/`, цепочка Alembic — в `app/infrastructure/migrations/`. При изменениях схемы проверяйте исполняемые ревизии для обоих типов БД: фильтр `include_object` в `env.py` не ограничивает явные операции уже написанных миграций.
- `app/orders/` обрабатывает уведомления Маркета и сохраняет заказы и позиции. `OrderItem.payment`, `subsidy`, `cashback` и `Order.expected_payout` — данные оперативного учёта, а не подтверждение банковской выплаты.
- Финансовую синхронизацию продвигает Celery worker через Redis; HTTP только создаёт задание и читает статус из tenant-БД. Конфигурация Celery — `app/celery_app.py`, задача — `app/fin_report/tasks.py`.

## Development and Validation

- Зависимости и группы: `pyproject.toml`, `uv.lock`; Dockerfile устанавливает зависимости через `uv sync` и запускает `app.main:app` через Uvicorn.
- Цели разработки: `make dev-db`, `make dev-backend`, `make dev-worker`, `make dev-frontend`; Docker-режим — `make up`. Полный перечень и настройки см. в `Makefile` и `docker-compose.yml`.
- Тесты: `tests/`. `tests/conftest.py` описывает тестовый PostgreSQL на порту 5433; `make test` запускает `tests/test_add_order_created.py` в контейнере `backend`, а не весь набор.

## Context Navigation

- При изменении Python-кода в `app/` используй скилл [`backend-style`](.agents/skills/backend-style/SKILL.md) и ближайший существующий сценарий как образец.

- При работе с заказами и уведомлениями: `app/orders/{routers,schemas,services,repo,client}.py` и `app/users/repo.py`.
- При работе с финансовым отчётом и закупками: `app/fin_report/`, `app/infrastructure/models/finance.py`, [docs/finance.md](docs/finance.md). Отчёт по когорте доставок использует tenant-снимки Маркета и отдельные редактируемые данные заказ/SKU; прогноз при оформлении сохраняется отдельно. Издержки с распределением, начисления и банковские выплаты не смешивать. Контракты сверять с [официальной документацией Partner API](https://yandex.ru/dev/market/partner-api/doc/ru/).
- Перед развёртыванием изменений финансовой схемы обновляйте именно существующие tenant-БД через `app.infrastructure.migrate_all_tenatns` или Alembic с `-x db_type=tenant`; Dockerfile отдельно обновляет системную БД.
- Для незавершённой задачи при наличии контрольной точки загружайте `.agents/context/active-task.md`.
