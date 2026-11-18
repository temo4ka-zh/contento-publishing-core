# Проверка входа Contento и workspace

10.11.2026 подготовлен и проверен общий локальный стенд с настоящими формами входа.
Для самостоятельного теста используйте [пошаговую инструкцию](local-contento-stack.md).
Свежая приёмка — [отчёт 10.11.2026](verification-local-stack-2026-11-10.md).
Далее сохранены общие настройки интеграции, включая будущие внешние адреса.

Интеграция реализована локально. Код Contento находится в соседнем checkout
`../contento-sso` на main dd2a81275ea845b76f69c18c0e668ab1002209fb с незакоммиченным
патчем. В удалённом Contento клиент Core ещё не зарегистрирован и патч не применён.
Не включайте SSO против такого деплоя до его отдельной проверки и согласованного обновления.

## Настройка после проверки адресов двух приложений

На стороне Contento:

- `PUBLISHING_CORE_CLIENT_ID`: постоянный HTTPS URL-идентификатор клиента Core
  (например, `https://publishing.example/client.json`; файл по URL не загружается).
- `PUBLISHING_CORE_REDIRECT_URI`: точный `https://publishing.example/auth/contento/callback`.
- Существующие `OAUTH_ISSUER_URL`, `MCP_PUBLIC_URL`, `WEB_URL` должны быть настроены.
- Этот клиент может запросить только `identity:read`; другие scopes отклоняются.
- `PUBLISHING_CORE_ALLOW_LOOPBACK_HTTP=true` — исключительно для локального callback.

На стороне Core, в приватном `.env`:

- `CONTENTO_SSO_ENABLED=true`;
- `CONTENTO_ISSUER` равен `OAUTH_ISSUER_URL` Contento;
- `CONTENTO_RESOURCE` равен `MCP_PUBLIC_URL` Contento;
- `CONTENTO_CLIENT_ID` совпадает с зарегистрированным идентификатором;
- `PUBLIC_ORIGIN` — точный origin панели Core;
- `SERVICE_LOGIN_ENABLED=false` скрывает ручной вход по служебному ключу в UI.
  Сами служебные ключи продолжают работать через Bearer для интеграций.
- `SSO_ALLOW_LOOPBACK_HTTP=true` допускает HTTP только на localhost/loopback.
- `CONTENTO_CA_BUNDLE` необязателен: путь к смонтированному CA для локального TLS.
  Проверка сертификата не отключается; по умолчанию используются системные CA.

Ключи шифрования остаются в существующем keyring. OAuth access token зашифрован в БД,
не попадает в браузер. Refresh token не сохраняется. Сессия живёт не дольше access token
и максимум 15 минут; затем нужен новый вход. Это сознательное ограничение MVP.

## Явный допуск оператором

После применения миграций и настройки SSO выполняются команды внутри gateway:

```sh
docker compose exec gateway python -m core.cli bind-workspace --workspace CONTENTO_WORKSPACE_ID --name 'Название компании'
docker compose exec gateway python -m core.cli grant-user --workspace CONTENTO_WORKSPACE_ID --user CONTENTO_USER_ID --scopes identity:read accounts:read personas:read accounts:write personas:write accounts:confirm resources:read resources:write accounts:transition
```

Команды печатают только идентификаторы, не токены. Указываются реальные стабильные ID
из Contento, не email/имя. Роль OWNER Contento сама по себе не создаёт допуск.
`bind-workspace` создаёт новую организацию, не присоединяет учебные данные. Повторное
назначение workspace запрещено. Один workspace соответствует одной сети.

Повторный `grant-user` меняет права и отзывает прежние локальные сессии. Отзыв допуска:

```sh
docker compose exec gateway python -m core.cli revoke-user LOCAL_GRANT_UUID
```

В панели: «Войти через Contento» → выбрать workspace и подтвердить identity scope →
список аккаунтов. «Сменить workspace» запускает новое согласование Contento; успешный
вход отзывает предыдущую сессию этого браузера. После перезагрузки cookie-сессия
восстанавливается. «Выйти» отзывает локальную сессию, а не глобальную сессию Contento.

Членство проверяется через Contento `/me` перед каждым защищённым запросом пользователя,
включая повтор ранее выполненной мутации. При недоступности Contento доступ закрывается.
Внутренние права также проверяются каждый раз. Изменения требуют Origin и CSRF token.

## Автоматические проверки

```sh
docker compose --profile test run --build --rm test
npm test
npm run build
npm run test:e2e -w @contento/web
```

В последнем браузерном прогоне SSO выключен: это регрессия существующего UI на API-ключах.
Модульные UI-тесты отдельно проверяют восстановление cookie, workspace, выход и отзыв.
Серверные OAuth-тесты используют детерминированный провайдер и настоящую PostgreSQL БД.

Дополнительно `scripts/test_contento_live.py` проверяет два приложения через настоящий
OAuth Contento с TLS. Требует отдельной loopback БД `gov09`, временного сертификата и
тестового сервера `contento-sso/apps/api/src/scripts/publishing-core-sso-test-server.ts`.
Параметры сервера: DATABASE_URL, JWT_SECRET (синтетический), SSO_TEST_CERT, SSO_TEST_KEY,
SSO_TEST_FIXTURE. Сервер слушает только 127.0.0.1:9443 и создаёт синтетического пользователя
и два workspace. Не запускается без явно выделенной gov09 БД.

Для runner задаются CONTENTO_LIVE_DATABASE_URL (gov09 на loopback), CONTENTO_LIVE_FIXTURE
(файл сервера) и CONTENTO_LIVE_CA. Он создаёт/удаляет только одноразовую test_publishing_*
БД. Проверяются вход, создание карточки, смена workspace, изоляция, выход и реальное
удаление синтетического членства. Сервер остановить SIGTERM; временную БД и TLS удалить
после проверки. Тест не регистрирует социальные аккаунты и не публикует контент.

## Миграция и откат

0006 аддитивна: прежние ключи, история, карточки и ответы idempotency сохраняются.
Учебные организации не меняют владельца. При наличии SSO-привязок/истории downgrade
останавливается, чтобы не потерять сведения о доступе; нужен проверенный backup/план
восстановления. На пустой схеме и legacy-данных upgrade/downgrade проверяются runner.
Фактическая проверка сети/устройства 1.8 остаётся отложенной по решению владельца.
