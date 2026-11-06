import { useEffect, useState } from "react";
import {
  type Account,
  type Api,
  type Persona,
  type Report,
  type Resource,
} from "./api";
import { Dialog, ErrorNotice, states, useAction } from "./ui";

export function AccountDetail({
  api,
  id,
  scopes,
  close,
  changed,
}: {
  api: Api;
  id: string;
  scopes: string[];
  close: () => void;
  changed: () => void;
}) {
  const [account, setAccount] = useState<Account | null>(null);
  const [persona, setPersona] = useState<Persona | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [resources, setResources] = useState<Resource[]>([]);
  const [resourceId, setResourceId] = useState("");
  const [reason, setReason] = useState("");
  const [notes, setNotes] = useState("");
  const [showResource, setShowResource] = useState(false);
  const [host, setHost] = useState("");
  const [port, setPort] = useState("8080");
  const [protocol, setProtocol] = useState("http");
  const [history, setHistory] = useState<
    { id: string; kind: string; reason: string }[]
  >([]);
  const action = useAction();
  const read = async () => {
    const a = await api.account(id);
    const [p, r, pool, events] = await Promise.all([
      a.persona_id && scopes.includes("personas:read")
        ? api.persona(a.persona_id)
        : null,
      a.persona_id && scopes.includes("personas:read")
        ? api.report(a.persona_id)
        : null,
      scopes.includes("resources:read")
        ? api.all<Resource>("/v1/resources")
        : [],
      api.get<{ items: typeof history }>(
        `/v1/accounts/${id}/history?limit=100`,
      ),
    ]);
    return { a, p, r, pool, events };
  };
  const display = (data: Awaited<ReturnType<typeof read>>) => {
    setAccount(data.a);
    setNotes(data.a.notes);
    setPersona(data.p);
    setReport(data.r);
    setResources(data.pool);
    setHistory(data.events.items);
  };
  useEffect(() => {
    let alive = true;
    read()
      .then((data) => {
        if (alive) display(data);
      })
      .catch((e) => {
        if (alive) action.setError(e);
      });
    return () => {
      alive = false;
    };
  }, [api, id]);
  const update = async (operation: () => Promise<unknown>) => {
    await operation();
    display(await read());
    changed();
  };
  return (
    <Dialog
      title={account?.display_name || "Карточка аккаунта"}
      close={close}
      busy={action.busy}
    >
      <ErrorNotice error={action.error} />
      <button
        className="secondary section-button"
        disabled={action.busy}
        onClick={() => void action.run(async () => display(await read()))}
      >
        Обновить карточку
      </button>
      {!account ? (
        <p>Загрузка…</p>
      ) : (
        <>
          <dl className="facts">
            <dt>Логин</dt>
            <dd>{account.login || "Не указан"}</dd>
            <dt>Состояние</dt>
            <dd>{states[account.lifecycle_state]}</dd>
            <dt>Подключение к площадке</dt>
            <dd>
              {(
                {
                  disconnected: "Не подтверждено",
                  connected: "Подключён",
                  needs_attention: "Требует внимания",
                  disabled: "Отключено",
                } as Record<string, string>
              )[account.status] || account.status}
            </dd>
            <dt>Город</dt>
            <dd>{account.city || "Не указан"}</dd>
            <dt>Персона</dt>
            <dd>{persona?.name || "Не привязана или недоступна"}</dd>
            <dt>Персона подтверждена</dt>
            <dd>
              {account.persona_confirmed_at ? "Да, поля зафиксированы" : "Нет"}
            </dd>
            <dt>Ресурс</dt>
            <dd>
              {resources.find((r) => r.id === account.resource_id)?.host ||
                (account.resource_id ? "Назначен" : "Не назначен")}
            </dd>
          </dl>
          {report && (
            <section className="preview">
              <h3>Проверка персоны</h3>
              <p>
                {report.status === "warning"
                  ? "Есть несоответствия"
                  : report.status === "incomplete"
                    ? "Проверка неполная"
                    : "Соответствия подтверждены"}
              </p>
              {report.warnings.map((w) => (
                <p key={w.code}>{w.message}</p>
              ))}
              {!!report.unverified.length && (
                <p>Не проверено: {report.unverified.join(", ")}.</p>
              )}
              <p>
                Отчёт сопоставляет заявленные атрибуты. Реальные сеть и
                устройство не проверяются.
              </p>
            </section>
          )}
          <div className="fields section-button">
            <label>
              Причина действия
              <textarea
                maxLength={500}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            </label>
          </div>
          {persona &&
            !account.persona_confirmed_at &&
            scopes.includes("accounts:confirm") && (
              <>
                <p className="hint">
                  Подтверждение фиксирует все поля персоны. Для существующего
                  аккаунта нужен его внешний ID.
                </p>
                <button
                  className="secondary"
                  disabled={
                    action.busy || !reason.trim() || !account.external_id
                  }
                  onClick={() =>
                    void action.run(() =>
                      update(() =>
                        api.confirm(account, persona, reason.trim()),
                      ),
                    )
                  }
                >
                  Подтвердить персону
                </button>
              </>
            )}
          {!account.resource_id && scopes.includes("resources:write") && (
            <section className="fields subform">
              <h3>Назначить ресурс</h3>
              <label>
                Свободный ресурс
                <select
                  value={resourceId}
                  onChange={(e) => setResourceId(e.target.value)}
                >
                  <option value="">Выберите ресурс</option>
                  {resources
                    .filter(
                      (r) => !r.owner_account_id || r.owner_account_id === id,
                    )
                    .map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.protocol}://{r.host}:{r.port}
                      </option>
                    ))}
                </select>
              </label>
              <p>
                Ресурс закрепляется за аккаунтом постоянно. Здесь сохраняется
                назначение; сетевое подключение не выполняется.
              </p>
              <button
                className="secondary"
                disabled={action.busy || !reason.trim() || !resourceId}
                onClick={() =>
                  void action.run(() =>
                    update(() =>
                      api.assign(account, resourceId, reason.trim()),
                    ),
                  )
                }
              >
                Назначить ресурс
              </button>
              <button
                className="secondary"
                disabled={action.busy}
                onClick={() => setShowResource(!showResource)}
              >
                Добавить ресурс
              </button>
              {showResource && (
                <form
                  className="fields"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void action.run(async () => {
                      const r = await api.createResource({
                        protocol: protocol as "http" | "https" | "socks5",
                        host,
                        port: Number(port),
                      });
                      setResources((v) => [...v, r]);
                      setResourceId(r.id);
                      setShowResource(false);
                    });
                  }}
                >
                  <label>
                    Протокол
                    <select
                      value={protocol}
                      onChange={(e) => setProtocol(e.target.value)}
                    >
                      <option>http</option>
                      <option>https</option>
                      <option>socks5</option>
                    </select>
                  </label>
                  <label>
                    Адрес ресурса
                    <input
                      required
                      maxLength={253}
                      value={host}
                      onChange={(e) => setHost(e.target.value)}
                    />
                  </label>
                  <label>
                    Порт
                    <input
                      required
                      type="number"
                      min={1}
                      max={65535}
                      value={port}
                      onChange={(e) => setPort(e.target.value)}
                    />
                  </label>
                  <button
                    className="secondary"
                    disabled={action.busy || !host.trim()}
                  >
                    Сохранить ресурс
                  </button>
                </form>
              )}
            </section>
          )}
          {scopes.includes("accounts:write") && (
            <form
              className="fields subform"
              onSubmit={(e) => {
                e.preventDefault();
                void action.run(() =>
                  update(() => api.editNotes(account, notes)),
                );
              }}
            >
              <label>
                Заметки оператора
                <textarea
                  maxLength={4000}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                />
              </label>
              <button
                className="secondary"
                disabled={action.busy || notes === account.notes}
              >
                Сохранить заметки
              </button>
            </form>
          )}
          <section className="subform">
            <h3>История аккаунта</h3>
            {history.length ? (
              <ul className="history">
                {history.map((h) => (
                  <li key={h.id}>
                    <b>{h.kind}</b>
                    <p>{h.reason}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p>Событий пока нет.</p>
            )}
          </section>
        </>
      )}
    </Dialog>
  );
}
