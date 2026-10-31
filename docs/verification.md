# Проверка — 31.10.2026

Проверено на локальном macOS ARM64 через Docker Desktop:

- Сборка Python-образа; контейнер приложения работает под непривилегированным UID 10001, root filesystem read-only.
- `docker compose config --quiet` — успешно.
- `docker compose up --build -d --wait` — успешно; PostgreSQL, Redis, S3 и Gateway healthy; migrate/seed завершились с кодом 0.
- Одноразовая тестовая PostgreSQL-база: upgrade → `alembic check` без drift → downgrade до пустой схемы → повторный upgrade.
- **14 интеграционных тестов прошли**: auth, scopes, срок/отзыв ключей, tenant isolation, конкурентная идемпотентность, conflict, rollback, аудит, валидация, лимит тела, cross-tenant FK, подтверждённый статус публикации.
- Результаты pytest: 14 passed; одно предупреждение стороннего Starlette TestClient о будущем переходе с httpx на httpx2. Работу тестов не нарушает; миграция тестового транспорта не входит в этот этап.
- Живой Gateway: ready 200, OpenAPI 200, whoami с локальным ключом 200.
- Ruff lint и format check — успешно.
- Локальный API-ключ сохранён только в `secrets/local-api-key.json`, права 0600. `.env` тоже 0600; в Git они не включаются.

GitHub Actions воспроизводит сборку и тесты на Ubuntu/Python 3.12; фактические результаты каждого коммита доступны во вкладке Actions репозитория.

Первый [CI run](https://github.com/temo4ka-zh/contento-publishing-core/actions/runs/41198045242) прошёл lint/format, но остановился на скачивании недоступного образа MinIO. После замены на официальный Moto 5.2.5 (digest в Compose) локально повторно прошли сборка/healthchecks, полный цикл миграций и все 14 тестов. Ограничения S3-мока описаны в README; защита доступа к реальному S3 не тестировалась.

## Особенность локальной среды

Первые обращения к Docker Hub задерживались в credential helper Docker Desktop. Публичные образы загружены через временный Docker client config в /private/tmp/publishing-core-docker-client; пользовательская Docker-конфигурация не изменена. Остальные проекты/контейнеры не останавливались и их данные не менялись.

## Не проверено и не заявляется готовым

Production deployment, интеграция Contento, реальные соцаккаунты, публикация в соцсети, webhook-доставка, нагрузочная мощность будущих исполнителей и метрики платформ. Этап 0 проверяет инфраструктуру и внутренние контракты, не конечную систему публикации.
