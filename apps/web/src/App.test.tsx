import { afterEach, expect, test, vi } from "vitest";
import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { Api } from "./api";

const account = {
  id: "6ccd9636-f6bb-4d36-8ac9-70f1f796a3a4",
  display_name: "Учебный автор",
  login: "author",
  city: "Москва",
  lifecycle_state: "active",
  platform: "instagram",
  status: "disconnected",
  version: 4,
  created_at: "2026-10-01T00:00:00Z",
  persona_id: null,
  resource_id: null,
  notes: "",
};
const response = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
function server(
  scopes = ["identity:read", "accounts:read", "accounts:transition"],
) {
  const calls: { path: string; init: RequestInit }[] = [];
  const fetcher = vi.fn(async (input: string, init: RequestInit = {}) => {
    calls.push({ path: input, init });
    if (input === "/auth/config")
      return response({ sso_enabled: false, service_login_enabled: true });
    if (input === "/v1/whoami")
      return response({ organization_id: "org", key_id: "key", scopes });
    if (input.startsWith("/v1/accounts?"))
      return response({
        items: [account],
        limit: 50,
        offset: 0,
        total: 1,
        cities: ["Москва"],
      });
    if (input.endsWith("/history?limit=100")) return response({ items: [] });
    if (input === `/v1/accounts/${account.id}`) return response(account);
    if (input.endsWith("/bulk/preview"))
      return response({
        preview_id: "preview",
        expires_at: new Date(Date.now() + 60000).toISOString(),
        can_apply: true,
        items: [
          {
            account_id: account.id,
            before: "active",
            target: "quarantine",
            outcome: "allowed",
          },
        ],
      });
    if (input.endsWith("/bulk/apply"))
      return response({
        preview_id: "preview",
        applied: 0,
        rejected: 1,
        items: [
          {
            account_id: account.id,
            before: "active",
            target: "quarantine",
            outcome: "rejected",
            error: { code: "E_VERSION_CONFLICT", message: "Stale" },
          },
        ],
      });
    throw new Error(`Unexpected request: ${input}`);
  });
  vi.stubGlobal("fetch", fetcher);
  return { calls, fetcher };
}
async function login(user: ReturnType<typeof userEvent.setup>) {
  await user.type(
    await screen.findByLabelText("API-ключ"),
    "pub_test_synthetic",
  );
  await user.click(screen.getByRole("button", { name: "Войти" }));
  await screen.findByText("@author");
}
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("загружает серверные данные, передаёт фильтры и открывает карточку", async () => {
  const { calls } = server();
  const user = userEvent.setup();
  render(<App />);
  await login(user);
  await user.selectOptions(screen.getByLabelText("Город"), "Москва");
  await waitFor(() =>
    expect(calls.some((c) => c.path.includes("city=%D0%9C"))).toBe(true),
  );
  await user.click(
    await screen.findByRole("button", { name: /Учебный автор/ }),
  );
  expect(
    await within(screen.getByRole("dialog")).findByText("Не подтверждено"),
  ).toBeInTheDocument();
});

test("обязательный серверный preview сбрасывается после смены причины; отказы видны", async () => {
  const { calls } = server();
  const user = userEvent.setup();
  render(<App />);
  await login(user);
  await user.click(screen.getByLabelText("Выбрать Учебный автор"));
  await user.click(screen.getByRole("button", { name: "Массовая операция" }));
  const dialog = within(screen.getByRole("dialog"));
  const apply = dialog.getByRole("button", { name: "Применить изменения" });
  expect(apply).toBeDisabled();
  await user.type(dialog.getByLabelText("Причина изменения"), "Проверка");
  await user.click(dialog.getByRole("button", { name: "Показать dry-run" }));
  await waitFor(() => expect(apply).toBeEnabled());
  expect(calls.some((c) => c.path.endsWith("/bulk/preview"))).toBe(true);
  expect(calls.some((c) => c.path.endsWith("/bulk/apply"))).toBe(false);
  await user.type(dialog.getByLabelText("Причина изменения"), " заново");
  expect(apply).toBeDisabled();
  await user.click(dialog.getByRole("button", { name: "Показать dry-run" }));
  await waitFor(() => expect(apply).toBeEnabled());
  await user.click(apply);
  expect(
    await dialog.findByText("Применено: 0; отклонено: 1"),
  ).toBeInTheDocument();
  expect(dialog.getByText(/Данные изменились/)).toBeInTheDocument();
});

test("чтение без прав изменения и выход очищают клиентскую сессию", async () => {
  server(["identity:read", "accounts:read"]);
  const user = userEvent.setup();
  render(<App />);
  await login(user);
  expect(
    screen.queryByRole("button", { name: "Создать аккаунт" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Массовая операция" }),
  ).not.toBeInTheDocument();
  expect(localStorage.length).toBe(0);
  expect(sessionStorage.length).toBe(0);
  expect(document.cookie).not.toContain("pub_test_synthetic");
  await user.click(screen.getByRole("button", { name: "Выйти" }));
  expect(screen.getByLabelText("API-ключ")).toHaveValue("");
  expect(screen.queryByText("@author")).not.toBeInTheDocument();
});

test("повтор после потери ответа сохраняет ключ идемпотентности", async () => {
  const fetcher = vi
    .fn()
    .mockRejectedValueOnce(new TypeError("Network"))
    .mockResolvedValueOnce(response({ ok: true }));
  vi.stubGlobal("fetch", fetcher);
  const api = new Api("pub_synthetic");
  await expect(
    api.mutate("/v1/accounts/bulk/apply", { preview_id: "synthetic" }),
  ).rejects.toThrow(/Нет ответа/);
  await api.mutate("/v1/accounts/bulk/apply", { preview_id: "synthetic" });
  expect(fetcher.mock.calls[0][1].headers["Idempotency-Key"]).toBe(
    fetcher.mock.calls[1][1].headers["Idempotency-Key"],
  );
  expect(fetcher.mock.calls[0][1].credentials).toBe("omit");
});

test("истёкший preview не разрешает применение", async () => {
  const { fetcher } = server();
  const fallback = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (input, init) =>
    input.endsWith("/bulk/preview")
      ? response({
          preview_id: "expired",
          expires_at: "2000-01-01T00:00:00Z",
          can_apply: true,
          items: [],
        })
      : fallback(input, init),
  );
  const user = userEvent.setup();
  render(<App />);
  await login(user);
  await user.click(screen.getByLabelText("Выбрать Учебный автор"));
  await user.click(screen.getByRole("button", { name: "Массовая операция" }));
  await user.type(screen.getByLabelText("Причина изменения"), "Проверка");
  await user.click(screen.getByRole("button", { name: "Показать dry-run" }));
  await screen.findByText("Предпросмотр истёк. Повторите проверку.");
  expect(
    screen.getByRole("button", { name: "Применить изменения" }),
  ).toBeDisabled();
});

test("восстанавливает вход Contento и показывает workspace без ввода ключа", async () => {
  const fetcher = vi.fn(async (path: string) => {
    if (path === "/auth/config")
      return response({ sso_enabled: true, service_login_enabled: false });
    if (path === "/v1/whoami")
      return response({
        organization_id: "org",
        key_id: null,
        auth_kind: "contento",
        workspace_id: "ws",
        workspace_name: "Компания",
        csrf_token: "csrf-test",
        scopes: ["accounts:read"],
      });
    if (path.startsWith("/v1/accounts?"))
      return response({
        items: [account],
        total: 1,
        cities: [],
        limit: 50,
        offset: 0,
      });
    if (path === "/auth/logout") return response({ logged_out: true });
    throw new Error(path);
  });
  vi.stubGlobal("fetch", fetcher);
  render(<App />);
  await screen.findByText("Компания / Аккаунты");
  expect(screen.queryByLabelText("API-ключ")).not.toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "Сменить workspace" }),
  ).toHaveAttribute("href", "/auth/contento/login");
  await userEvent.click(screen.getByRole("button", { name: "Выйти" }));
  await screen.findByRole("link", { name: "Войти через Contento" });
  expect(fetcher).toHaveBeenCalledWith(
    "/auth/logout",
    expect.objectContaining({
      credentials: "same-origin",
      headers: expect.objectContaining({ "X-CSRF-Token": "csrf-test" }),
    }),
  );
});

test("отзыв сессии убирает данные workspace из интерфейса", async () => {
  let revoked = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path === "/auth/config")
        return response({ sso_enabled: true, service_login_enabled: false });
      if (path === "/v1/whoami")
        return response({
          organization_id: "org",
          auth_kind: "contento",
          scopes: ["accounts:read"],
        });
      if (path.startsWith("/v1/accounts?"))
        return revoked
          ? response({ error: { code: "E_UNAUTHORIZED" } }, 401)
          : response({ items: [account], total: 1, cities: [] });
      throw new Error(path);
    }),
  );
  render(<App />);
  await screen.findByText("@author");
  revoked = true;
  await userEvent.click(
    screen.getByRole("button", { name: "Обновить список" }),
  );
  await screen.findByRole("link", { name: "Войти через Contento" });
  expect(screen.queryByText("@author")).not.toBeInTheDocument();
});

test("клиент cookie-сессии отправляет CSRF, но не Bearer токен", async () => {
  const fetcher = vi.fn(async (path: string, _init?: RequestInit) =>
    response(
      path === "/v1/whoami" ? { scopes: [], csrf_token: "csrf-only" } : {},
    ),
  );
  vi.stubGlobal("fetch", fetcher);
  const api = new Api();
  await api.whoami();
  await api.mutate("/v1/personas", { name: "Example" });
  const init = fetcher.mock.calls[1][1] as RequestInit;
  expect(init.credentials).toBe("same-origin");
  expect(init.headers).toHaveProperty("X-CSRF-Token", "csrf-only");
  expect(init.headers).not.toHaveProperty("Authorization");
});
