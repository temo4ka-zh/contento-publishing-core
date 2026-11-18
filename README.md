# Publishing Core

Независимый учебный фундамент сервиса разрешённых публикаций. Этапы 0/А, 1/А и панель 1/С.
Репозиторий: https://github.com/temo4ka-zh/contento-publishing-core

Этап 0 по ТЗ v1.6 (100+, исполнение Contento) дорабатывается:
[контракт и открытые решения](docs/stage0-contract.md),
[матрица автоматической и ручной приёмки](docs/stage0-acceptance.md).
Полный этап ещё не закрыт; личная ручная приёмка владельца обязательна.

Локальная реализация 1/A: [состояние](docs/stage-1-audit.md),
[контракт](docs/stage-1a-contract.md), [как проверить](docs/stage-1a-quickstart.md),
[секреты и ротация](docs/secrets.md), [отчёт проверок](docs/verification-stage1a.md).
Панель 1/C подключена к API: [контракт и решения](docs/stage-1-ui-contract.md), [проверки и границы](docs/verification-stage1c.md). Серверный деплой не выполнялся.

## Что работает

- FastAPI Gateway с Bearer API-ключами, scopes и изоляцией организаций.
- PostgreSQL: версии схемы через Alembic, ограничения связей и статусов.
- Транзакционная идемпотентность: операция, аудит и сохранённый ответ фиксируются вместе.
- Docker Compose: PostgreSQL, Redis, S3-мок Moto, миграции, синтетические сиды, Gateway.
- CI: lint, форматирование, сборка, миграции туда/обратно и интеграционные тесты на настоящем PostgreSQL.

Доступны CRUD/архивирование карточек, подтверждение и ревизии персон, шифрованные секреты,
назначения прокси 1:1, lifecycle и атомарные бюджеты. API управляет локальными данными;
он не создаёт аккаунты соцсетей. Публикация, OAuth соцсетей, исполнители, аналитика, webhook-доставка и обмен контентом с Contento пока не реализованы. Авторизация Contento и workspace реализованы отдельным локальным патчем (см. инструкцию SSO). Таблицы для их будущих контрактов — заготовки. Интерфейс аккаунтов работает с данными PostgreSQL через тот же API.

## Проверка консистентности персоны

Импорт существующих аккаунтов доступен через `POST /v1/accounts/import`; чтение метаданных — `GET /v1/accounts` и `GET /v1/accounts/{id}`. Требуются scopes `accounts:import` / `accounts:read`. Формат, шифрование cookies и настройка ключа описаны в [docs/account-import.md](docs/account-import.md), сверка этапа 1 / A — в [docs/stage-1-audit.md](docs/stage-1-audit.md).

При создании `POST /v1/personas` можно передать необязательные `country`, `city`, `timezone`, `locale`, `asn`, `network_country`, `device_timezone`, `device_locale`. Поля существующей персоны изменяются через `PATCH /v1/personas/{id}/attributes` со scope `personas:write` и заголовком `Idempotency-Key`; `null` очищает поле. Подтверждённая персона неизменяема. Старый PATCH поддерживает опциональный If-Match; новым клиентам рекомендуется PATCH карточки с expected_version.

`GET /v1/personas/{id}/consistency` требует `personas:read` и возвращает `{status, warnings, unverified}`. `warning` означает обнаруженные различия, `incomplete` — наличие непроверенных связей. В `warnings` содержатся код и описание каждого различия; `unverified` перечисляет связи, для которых не хватает данных или подтверждения. Проверяются страна и часовой пояс по справочнику IANA, регион locale и страна, заявленная страна сети и страна персоны, а также часовой пояс и locale устройства относительно данных персоны. Различия — признаки для ручной проверки, а не доказательство ошибки или злоупотребления.

Страны задаются ISO 3166-1 alpha-2, часовые пояса — идентификаторами IANA, locale — тегом вида `ru-RU`, ASN — целым числом от 1 до 4294967295. `network_country` — только заявленная страна: API не обращается к провайдеру ASN или геолокации и всегда отмечает `asn_geolocation` как непроверенный. Без страны, региона в locale или географической привязки пояса соответствующая проверка будет неполной. Устройство описано только заявленными часовым поясом и locale: модель не собирает отпечатки, IP-адреса и параметры браузера. Фиксация персоны реализована через отдельное подтверждение или синтетическое событие регистрации; внешний источник геолокации не подключён.

## Запуск с нуля

Нужны Docker Engine/Desktop с Compose v2+ и Python 3.12+ для локальных вспомогательных скриптов.

```sh
python3 scripts/init_env.py
docker compose up --build -d --wait
python3 scripts/bootstrap_key.py
```

- Панель и Gateway: http://127.0.0.1:8087 (один origin; UI входит в Docker-образ)
- Swagger локального стенда: http://127.0.0.1:8087/docs
- Живость: `/health/live`; готовность PostgreSQL/Redis/S3: `/health/ready`.
- `.env` и `secrets/local-api-key.json` генерируются локально, исключены из Git, права файлов `0600`.
- Повторный `init_env.py` сохраняет существующие секреты; повторный `bootstrap_key.py` не заменяет ключ.
- Ключ показывается только в приватном локальном JSON. Передавайте его через `Authorization: Bearer ...`, не в URL.
- `Idempotency-Key` обязателен для всех мутаций API: 8–128 символов `[A-Za-z0-9._:-]`. Панель назначает его автоматически и сохраняет при повторе запроса после потери ответа.
- Для удаления/перевыпуска ключей используйте CLI ниже. Не передавайте ключи через GitHub issues или коммиты.

PostgreSQL, Redis и S3 не публикуют порты хоста. HTTP-порт Gateway привязан к localhost. Compose — **локальный dev-стенд**, не production: для внешнего доступа нужны TLS, отдельные инфраструктурные роли, secret manager, резервные копии и эксплуатационные лимиты. Swagger по умолчанию выключен в приложении, явно включён только в Compose.

S3 здесь — официальный [Moto Server](https://docs.getmoto.org/en/latest/docs/server_mode.html), зафиксированный по digest. Он проверяет API-контракты, не надёжность хранения или AWS IAM/подписи доступа. Данные находятся в памяти и теряются при перезапуске S3; после `docker compose restart s3` выполните `docker compose run --rm seed` для восстановления тестового bucket. Не загружайте в мок реальные медиа или секреты. Для следующего этапа с реальными файлами потребуется постоянное S3-хранилище и отдельная проверка доступа.

## Проверка

```sh
docker compose --profile test run --rm test
```

Runner создаёт отдельную временную БД `test_publishing_<uuid>`, проверяет upgrade, отсутствие drift, downgrade до пустой схемы, повторный upgrade, API и ограничения, затем удаляет **только эту тестовую БД**. Рабочая база не очищается. PostgreSQL-роль тестового/dev-стенда имеет право `CREATE DATABASE`; в production такое право приложению не требуется.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Зависимости зафиксированы в `requirements.lock`. `.in` — диапазоны для осознанного обновления; Docker и CI устанавливают только lock. Образ этого этапа содержит также инструменты тестирования; разделение runtime/test images отложено до подготовки deployment.

## Миграции и сиды

```sh
docker compose run --rm migrate alembic current
docker compose run --rm migrate alembic check
docker compose run --rm seed
```

Сиды повторяемы: одна тестовая организация, один виртуальный автор и тестовый bucket. Реальных аккаунтов/паролей/публикаций нет. Автоматическое создание ключа при старте отключено.

Чтобы создать новую ревизию после изменения `core/schema.py`:

```sh
docker compose run --rm -v "$PWD/infra/migrations:/app/infra/migrations" migrate alembic revision --autogenerate -m "describe change"
```

Прочитайте сгенерированный код, проверьте обратимость и обновите ожидаемую версию в readiness. Первую ревизию после публикации не редактировать. Downgrade первой ревизии удаляет таблицы — только на одноразовой БД/с восстановимой копией.

## API-ключи

```sh
# Создать ключ; stdout содержит секрет, сохраняйте в защищённый файл.
docker compose exec -T gateway python -m core.cli create-key --name integration --scopes identity:read personas:read --days 30
# Отозвать по key_id, без передачи самого секрета:
docker compose exec -T gateway python -m core.cli revoke-key KEY_UUID
```

Ключи случайные, в БД хранится HMAC-SHA256 с серверным pepper; срок действия обязателен. Смена pepper инвалидирует все существующие ключи. Нет публичного endpoint выдачи ключей и административного master-key. Доступ CLI к инфраструктуре считается административным.

## Структура

```text
api/                 HTTP Gateway, auth dependencies, validation, health
core/                schema, auth, idempotency, operator CLI
infra/migrations/    immutable Alembic revisions
scripts/             local environment/key bootstrap
tests/              disposable-DB runner and integration tests
docs/               architecture, database, decisions, verification
.github/workflows/   CI
```

Остановить стенд: `docker compose down` (PostgreSQL и Redis сохраняются, S3-мок очищается). `down -v` удаляет данные этого Compose-проекта — не используйте для обычной остановки.

Интеграция с Contento потребует отдельной сверки актуальных репозитория/ветки/SHA и деплоя; текущий каркас не основан на неподтверждённом архиве Contento.

## Монорепозиторий и интерфейс аккаунтов

Python API и инфраструктура остаются в корне репозитория. React-приложение находится в `apps/web` и управляется npm workspaces. Требуется Node.js 22 и npm.

```bash
npm ci
npm run dev       # локальный интерфейс, адрес покажет Vite
npm test          # тесты пользовательских сценариев
npm run build     # проверка TypeScript и production-сборка
```

Интерфейс загружает данные API, поддерживает фильтры состояния/якорности/города,
пагинацию, карточку с отчётом валидатора и историей, создание карточки/персоны,
отдельное подтверждение персоны, назначение ресурса и редактирование заметок.
Город принадлежит персоне; после подтверждения изменяется только через её административную ревизию API.

Временный служебный вход: введите локально выданный API-ключ в форме панели.
Он хранится только в памяти страницы; после перезагрузки требуется повторный вход.
Минимум для списка: identity:read + accounts:read; действия доступны по scopes ключа.
Для полной учебной приёмки подходит отдельный ключ из `scripts/bootstrap_key.py --stage1a`.
В ТЗ v1.1 от 07.11.2026 общий вход через Contento и принадлежность аккаунтов workspace
стали обязательными требованиями этапа 1. Они реализованы локально вместе с патчем Contento; удалённый деплой ещё не подключён.
[Настройка и проверка SSO](docs/contento-auth-quickstart.md), [контракт](docs/contento-auth-contract.md).

Массовые переходы выполняются через серверные preview/apply. Preview не меняет аккаунты,
сохраняет одноразовую квитанцию на 15 минут; apply проверяет версии и правила A заново,
применяет допустимые элементы и фиксирует отказы. Изменение параметров сбрасывает preview.
Неожиданный внутренний сбой откатывает весь запрос; повтор с прежним ключом безопасен.
Якорность определяется состоянием active_anchor, отдельного изменяемого флага нет.

```sh
npm run api:generate -w @contento/web  # после осознанного изменения OpenAPI
npm run api:check -w @contento/web
npx playwright install chromium
npm run test:e2e -w @contento/web      # сначала docker compose up --build -d --wait
```

Браузерные тесты используют реальный API и отдельную синтетическую организацию,
удаляемую после проверки. Трассировка браузера выключена, ключи не записываются в артефакты.
Vite в режиме разработки проксирует /v1 на localhost:8087; CORS и ключи в bundle не нужны.
Схема API → TypeScript генерируется `openapi-typescript`; CI проверяет отсутствие расхождений.
