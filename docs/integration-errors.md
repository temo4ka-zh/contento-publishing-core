# Ошибки границы Contento/Core — 0.7

Общий envelope Core: `{error: {code, message, request_id}}`. Существующий Contento
ingest возвращает code/message/field, часть других маршрутов — строку. На границе
используется `normalize_ingest_error`, а не глобальная переделка Contento.
Исходные message/field/тела не выводятся: они могут содержать вход или URL с секретом.
Известный машинный code сохраняется; неизвестная структура → E_UPSTREAM_ERROR.

| Код / группа | Значение | Действие потребителя |
|---|---|---|
| E_INTEGRATION_NOT_READY | Пока каркас этапа 0 | Не начинать публикацию |
| E_ADMISSION_UNAVAILABLE | Недоступна обязательная проверка | До отправки — отложить проверку; при возможной отправке — сверка |
| E_ACCOUNT_NOT_READY / E_CONNECTION_UNAVAILABLE | Состояние/подключение не позволяют действие | Устранить причину; не подменять другим аккаунтом/каналом |
| E_RESOURCE_CHANGED / E_OBSERVATION_INVALID | Ресурс изменился или нет пригодных фактов | Новый допуск запрещён до корректной проверки |
| E_BUDGET_EXHAUSTED | Бюджет действий Core исчерпан | Нет нового резерва |
| E_QUOTA_EXCEEDED Contento | Лимит самого Contento | Не смешивать с бюджетом действий Core |
| E_ADMISSION_REVOKED | Допуск отозван | Остановить новое действие; возможное отправленное сверить |
| E_DISPATCH_ALREADY_AUTHORIZED | Отправка уже могла начаться | Квитанция не разрешает второй внешний вызов |
| E_PROVIDER_REJECTED | Известный отказ провайдера | Сохранить причину; отсутствие поста подтверждается отдельно |
| E_EXTERNAL_OUTCOME_UNKNOWN / E_RESULT_NOT_FOUND | Нет достоверного исхода/квитанции | Держать резерв, сверять, не перепубликовывать |
| E_RESULT_CONFLICT / E_IDEMPOTENCY_CONFLICT | ID/версия уже связаны с другим содержимым | Не перезаписывать результат; разбирать конфликт |
| E_EVENT_SIGNATURE / E_EVENT_TIME / E_EVENT_WORKSPACE | Неподлинная, просроченная доставка либо чужая связь | Не применять событие; свежая подпись не меняет время самого результата |
| E_EVENT_SIZE | Тело превышает 1 MiB | Отклонить до обработки |

Повтор без конфликта возвращает квитанцию, а не ошибку. Политика `recovery_for`
получает отдельно тип операции и доказанность внешнего эффекта. Один HTTP 500/timeout,
строка ошибки, отсутствие квитанции или PUBLISHED без GET не доказывают отсутствие
поста. Повтор notification означает только повтор уведомления. Функция никогда
не выдаёт разрешение повторной публикации; hold_budget=false при завершённом
подтверждённом факте означает учёт committed/released согласно факту, не безусловное
освобождение резерва.

## Сохранённые коды Contento ingest

Источник сверки: main `465e38b2aab59eb0e197f85ccf0e20700aa22df5`,
`apps/api/src/lib/factory-ingest/contract.ts`. Полный список в
`core/integration_failures.py::INGEST_ERROR_CODES` (36 кодов).

- Ввод/контент: E_VALIDATION, E_UNSUPPORTED_TYPE, E_CAPTION_LONG, E_BAD_HASHTAG,
  E_TOO_MANY_HASHTAGS, E_TOO_MANY_MENTIONS, E_AUDIO_LICENSE, E_COVER_MISSING.
- Аккаунт/окно/квота: E_ACCOUNT_UNKNOWN, E_ACCOUNT_DISCONNECTED, E_ACCOUNT_NOT_READY,
  E_WINDOW_INVALID, E_QUOTA_EXCEEDED, E_REVIEW_TIMEOUT, E_WINDOW_EXPIRED.
- Повтор/доступ: E_DUP_EXTERNAL_ID, E_IDEMPOTENCY_CONFLICT, E_IDEMPOTENCY_IN_PROGRESS,
  E_RATE_LIMITED, E_UNAUTHORIZED, E_FORBIDDEN_SCOPE, E_TOO_LATE, E_NOT_FOUND.
- Медиа: E_MEDIA_UNREACHABLE, E_SIZE, E_HASH_MISMATCH, E_CONTAINER, E_CODEC,
  E_DIMENSION, E_DURATION, E_FPS, E_COVER_INVALID, E_DUP_HASH.
- Площадка/сервис: E_PLATFORM_REJECT, E_RATE_PLATFORM, E_INTERNAL.

Наличие адаптера не означает, что ingest интегрирован с Core. Известные коды и
контракт типов готовы к использованию последующими обработчиками.
