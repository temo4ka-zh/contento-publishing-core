import { useEffect, useState } from "react";
import {
  Api,
  ApiError,
  type Account,
  type AccountPage,
  type Identity,
} from "./api";
import { AccountDetail } from "./AccountDetail";
import { NewAccount } from "./NewAccount";
import { BulkDialog } from "./BulkDialog";
import { ErrorNotice, states, useAction } from "./ui";
import "./style.css";

type Session = { api: Api; identity: Identity };
type LoginConfig = { sso_enabled: boolean; service_login_enabled: boolean };
function Login({
  enter,
  config,
}: {
  enter: (session: Session) => void;
  config: LoginConfig;
}) {
  const [key, setKey] = useState("");
  const action = useAction();
  return (
    <main className="login">
      <section className="login-card fields">
        <div className="kicker">Contento · Publishing Core</div>
        <h1>Вход в рабочее пространство</h1>
        <p>
          После входа выберите workspace в Contento. Доступ к панели выдаёт
          администратор.
        </p>
        {config.sso_enabled ? (
          <a className="primary" href="/auth/contento/login">
            Войти через Contento
          </a>
        ) : (
          <p>Вход через Contento ещё не настроен.</p>
        )}
        {new URLSearchParams(window.location.search).has("login_error") && (
          <p role="alert">
            Не удалось завершить вход. Проверьте допуск к выбранному workspace
            или начните вход заново.
          </p>
        )}
      </section>
      {config.service_login_enabled && (
        <form
          className="login-card fields"
          onSubmit={(e) => {
            e.preventDefault();
            void action.run(async () => {
              const api = new Api(key.trim());
              setKey("");
              const identity = await api.whoami();
              if (!identity.scopes.includes("accounts:read"))
                throw new ApiError("E_FORBIDDEN", 403);
              enter({ api, identity });
            });
          }}
        >
          <div className="kicker">Contento · Publishing Core</div>
          <h1>Служебный вход</h1>
          <p>
            Учебная панель управления аккаунтами. Используйте выданный
            администратором ключ доступа.
          </p>
          <label>
            API-ключ
            <input
              type="password"
              required
              autoComplete="off"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
          </label>
          <ErrorNotice error={action.error} />
          <button className="primary" disabled={action.busy || !key.trim()}>
            Войти
          </button>
          <p className="hint">
            Ключ хранится только в памяти страницы. После перезагрузки
            потребуется повторный вход. Служебный ключ не заменяет
            пользовательский вход через Contento.
          </p>
        </form>
      )}
    </main>
  );
}

function Directory({
  api,
  identity,
  logout,
}: Session & { logout: () => Promise<void> }) {
  const exit = useAction();
  const [page, setPage] = useState<AccountPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [status, setStatus] = useState("");
  const [anchor, setAnchor] = useState("");
  const [city, setCity] = useState("");
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [detail, setDetail] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [bulk, setBulk] = useState<Account[] | null>(null);
  const scopes = identity.scopes;
  const reload = () => {
    setRefresh((v) => v + 1);
    setSelected([]);
  };
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setSelected([]);
    const query = new URLSearchParams({ limit: "50", offset: String(offset) });
    if (status) query.set("lifecycle_state", status);
    if (anchor) query.set("anchor", anchor);
    if (city) query.set("city", city);
    api
      .accounts(query, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setPage(data);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [api, status, anchor, city, offset, refresh]);
  const filter = (change: () => void) => {
    change();
    setOffset(0);
    setSelected([]);
  };
  const accounts = page?.items || [];
  const chosen = accounts.filter((a) => selected.includes(a.id));
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">c</span>
          <span>
            contento<small>publishing core</small>
          </span>
        </div>
        <div className="nav-label">Рабочее пространство</div>
        <nav>
          <div className="nav-active">▦ Аккаунты</div>
        </nav>
        <div className="sidebar-bottom">
          Подключено к серверу<small>Данные сохраняются</small>
        </div>
      </aside>
      <main className="main">
        <header className="topbar">
          <span>
            {identity.workspace_name || "Локальная организация"} / Аккаунты
          </span>
          {identity.auth_kind === "contento" && (
            <a className="secondary" href="/auth/contento/login">
              Сменить workspace
            </a>
          )}
          <button
            className="secondary"
            disabled={exit.busy}
            onClick={() => void exit.run(logout)}
          >
            Выйти
          </button>
        </header>
        <div className="content">
          <div className="page-heading">
            <div>
              <div className="kicker">Управление аккаунтами</div>
              <h1>Аккаунты</h1>
              <p>Карточки, персоны и контролируемые изменения состояний.</p>
            </div>
            <div className="actions">
              {scopes.includes("accounts:write") && (
                <button className="secondary" onClick={() => setCreating(true)}>
                  Создать аккаунт
                </button>
              )}
              {scopes.includes("accounts:transition") && (
                <button
                  className="primary"
                  disabled={loading || !!error || !chosen.length}
                  onClick={() => setBulk(chosen)}
                >
                  Массовая операция
                </button>
              )}
            </div>
          </div>
          <ErrorNotice error={exit.error || error} />
          <section className="directory section-button" aria-busy={loading}>
            <div className="section-heading">
              <div>
                <h2>
                  Все аккаунты <span>{page?.total ?? "—"}</span>
                </h2>
                <p>Найдено по выбранным фильтрам</p>
              </div>
              <button className="secondary" disabled={loading} onClick={reload}>
                Обновить список
              </button>
            </div>
            <div className="filters">
              <label>
                Состояние
                <select
                  aria-label="Состояние"
                  value={status}
                  onChange={(e) => filter(() => setStatus(e.target.value))}
                >
                  <option value="">Все состояния</option>
                  {Object.entries(states).map(([s, title]) => (
                    <option key={s} value={s}>
                      {title}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Якорность
                <select
                  aria-label="Якорность"
                  value={anchor}
                  onChange={(e) => filter(() => setAnchor(e.target.value))}
                >
                  <option value="">Все аккаунты</option>
                  <option value="true">Якорные</option>
                  <option value="false">Обычные</option>
                </select>
              </label>
              <label>
                Город
                <select
                  aria-label="Город"
                  value={city}
                  onChange={(e) => filter(() => setCity(e.target.value))}
                >
                  <option value="">Все города</option>
                  {(page?.cities || []).map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </select>
              </label>
              <button
                className="reset"
                onClick={() =>
                  filter(() => {
                    setStatus("");
                    setAnchor("");
                    setCity("");
                  })
                }
              >
                Сбросить
              </button>
            </div>
            {loading ? (
              <p role="status" className="empty">
                Загрузка…
              </p>
            ) : error ? (
              <p className="empty">Список не обновлён. Повторите запрос.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>
                        <input
                          type="checkbox"
                          aria-label="Выбрать все на странице"
                          checked={
                            !!accounts.length &&
                            selected.length === accounts.length
                          }
                          onChange={(e) =>
                            setSelected(
                              e.target.checked ? accounts.map((a) => a.id) : [],
                            )
                          }
                        />
                      </th>
                      <th>Аккаунт</th>
                      <th>Состояние</th>
                      <th>Тип</th>
                      <th>Город</th>
                      <th>Ресурс</th>
                      <th>Дней в системе</th>
                    </tr>
                  </thead>
                  <tbody>
                    {accounts.map((a, i) => (
                      <tr key={a.id}>
                        <td>
                          <input
                            type="checkbox"
                            aria-label={`Выбрать ${a.display_name}`}
                            checked={selected.includes(a.id)}
                            onChange={(e) =>
                              setSelected((v) =>
                                e.target.checked
                                  ? [...v, a.id]
                                  : v.filter((id) => id !== a.id),
                              )
                            }
                          />
                        </td>
                        <td>
                          <button
                            className="account-button"
                            onClick={() => setDetail(a.id)}
                          >
                            <span className={`avatar avatar-${i % 4}`}>
                              {a.display_name.slice(0, 2)}
                            </span>
                            <span>
                              <b>{a.display_name}</b>
                              <small>
                                {a.login ? `@${a.login}` : a.platform}
                              </small>
                            </span>
                          </button>
                        </td>
                        <td>
                          <span
                            className={`status status-${a.lifecycle_state}`}
                          >
                            {states[a.lifecycle_state]}
                          </span>
                        </td>
                        <td>
                          {a.lifecycle_state === "active_anchor"
                            ? "Якорный"
                            : "Обычный"}
                        </td>
                        <td>{a.city || "—"}</td>
                        <td>{a.resource_id ? "Назначен" : "Не назначен"}</td>
                        <td>
                          {Math.max(
                            0,
                            Math.floor(
                              (Date.now() - Date.parse(a.created_at)) /
                                86400000,
                            ),
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {!accounts.length && (
                  <p className="empty">Нет аккаунтов по выбранным фильтрам.</p>
                )}
              </div>
            )}
            <div className="table-footer">
              <span>
                Выбрано: {chosen.length}. Показано:{" "}
                {loading ? "…" : accounts.length} из {page?.total ?? 0}
              </span>
              <div className="actions">
                <button
                  className="secondary"
                  disabled={loading || !offset}
                  onClick={() => setOffset((v) => Math.max(0, v - 50))}
                >
                  Назад
                </button>
                <button
                  className="secondary"
                  disabled={loading || offset + 50 >= (page?.total || 0)}
                  onClick={() => setOffset((v) => v + 50)}
                >
                  Далее
                </button>
              </div>
            </div>
          </section>
        </div>
      </main>
      {detail && (
        <AccountDetail
          key={detail}
          api={api}
          id={detail}
          scopes={scopes}
          close={() => setDetail(null)}
          changed={reload}
        />
      )}
      {creating && (
        <NewAccount
          api={api}
          scopes={scopes}
          close={() => setCreating(false)}
          saved={(a) => {
            setCreating(false);
            filter(() => {
              setStatus("");
              setAnchor("");
              setCity("");
            });
            reload();
            setDetail(a.id);
          }}
        />
      )}
      {bulk && (
        <BulkDialog
          api={api}
          selected={bulk}
          close={() => setBulk(null)}
          changed={reload}
        />
      )}
    </div>
  );
}

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [config, setConfig] = useState<LoginConfig | null>(null);
  const [error, setError] = useState<unknown>(null);
  const enter = (next: Session) => {
    next.api.onUnauthorized = () => setSession(null);
    setSession(next);
    window.history.replaceState(null, "", window.location.pathname);
  };
  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const response = await fetch("/auth/config", {
          credentials: "same-origin",
          cache: "no-store",
        });
        if (!response.ok)
          throw new Error("Не удалось загрузить настройки входа.");
        const value: LoginConfig = await response.json();
        if (!active) return;
        setConfig(value);
        if (
          value.sso_enabled &&
          !new URLSearchParams(window.location.search).has("login_error")
        ) {
          const api = new Api();
          try {
            const identity = await api.whoami();
            if (active && identity.scopes.includes("accounts:read"))
              enter({ api, identity });
          } catch (error) {
            if (
              active &&
              (!(error instanceof ApiError) || error.status !== 401)
            )
              setError(error);
          }
        }
      } catch (error) {
        if (active) setError(error);
      }
    })();
    return () => {
      active = false;
    };
  }, []);
  if (!config)
    return (
      <main className="login">
        <p>Загрузка настроек входа…</p>
        <ErrorNotice error={error} />
      </main>
    );
  return session ? (
    <Directory
      key={session.identity.organization_id}
      {...session}
      logout={async () => {
        await session.api.logout();
        setSession(null);
      }}
    />
  ) : (
    <>
      <ErrorNotice error={error} />
      <Login enter={enter} config={config} />
    </>
  );
}
