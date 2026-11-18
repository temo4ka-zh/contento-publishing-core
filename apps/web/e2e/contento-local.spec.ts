import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { randomUUID } from "node:crypto";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const fixturePath = process.env.CONTENTO_LOCAL_FIXTURE;
type Fixture = {
  core_url: string;
  users: { id: string; email: string; password: string }[];
  workspaces: { id: string; name: string }[];
};
const fixture: Fixture | null = fixturePath ? JSON.parse(readFileSync(fixturePath, "utf8")) : null;
test.skip(!fixture, "Run the isolated local stack and set CONTENTO_LOCAL_FIXTURE");
test.describe.configure({ mode: "serial", timeout: 180000 });
test.use({ locale: "ru-RU" });
let accountId: string;
const name = `Приёмка SSO ${randomUUID().slice(0, 8)}`;

async function choose(page: Page, workspace: number) {
  await page.getByRole("combobox", { name: "Workspace", exact: true }).selectOption(fixture!.workspaces[workspace].id);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Подключить аккаунт", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Аккаунты", exact: true })).toBeVisible();
  await expect(page.getByText(`${fixture!.workspaces[workspace].name} / Аккаунты`, { exact: true })).toBeVisible();
}

async function login(page: Page, user: number, workspace: number) {
  await page.goto(fixture!.core_url);
  await page.getByRole("link", { name: "Войти через Contento", exact: true }).click();
  await page.getByRole("link", { name: "Войти в Contento", exact: true }).click();
  await page.getByLabel("Email", { exact: true }).fill(fixture!.users[user].email);
  await page.getByLabel("Пароль", { exact: true }).fill(fixture!.users[user].password);
  await page.getByRole("button", { name: "Войти", exact: true }).click();
  await choose(page, workspace);
}

test("настоящий вход → workspace → карточка/валидатор/ресурс → восстановление → изоляция", async ({ page }) => {
  await login(page, 0, 0);
  await page.getByRole("button", { name: "Создать аккаунт", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Новая персона", exact: true }).click();
  const persona = `Учебный AI-автор ${randomUUID().slice(0, 8)}`;
  await dialog.getByLabel("Имя персоны").fill(persona);
  await dialog.getByLabel("Город персоны").fill("Москва");
  await dialog.getByLabel("Код страны").fill("RU");
  await dialog.getByLabel("Часовой пояс").fill("Europe/Moscow");
  await dialog.getByLabel("Язык и регион").fill("ru-RU");
  await dialog.getByRole("button", { name: "Сохранить персону", exact: true }).click();
  await expect(dialog.getByRole("option", { name: `${persona} · Москва` })).toBeAttached();
  await dialog.getByLabel("Название аккаунта").fill(name);
  await dialog.getByLabel("ID существующего аккаунта").fill(`synthetic-${randomUUID()}`);
  await dialog.getByRole("button", { name: "Сохранить аккаунт" }).click();
  await expect(dialog.getByRole("heading", { name, exact: true })).toBeVisible();
  await expect(dialog.getByText("Проверка неполная", { exact: true })).toBeVisible();
  await dialog.getByLabel("Причина действия").fill("Локальная приёмка интеграции Contento");
  await dialog.getByRole("button", { name: "Подтвердить персону", exact: true }).click();
  await expect(dialog.getByText("Да, поля зафиксированы")).toBeVisible();
  await dialog.getByRole("button", { name: "Добавить ресурс", exact: true }).click();
  await dialog.getByLabel("Адрес ресурса").fill(`demo-${randomUUID()}.example`);
  await dialog.getByRole("button", { name: "Сохранить ресурс" }).click();
  await dialog.getByRole("button", { name: "Назначить ресурс", exact: true }).click();
  await expect(dialog.getByText(/demo-.*\.example/)).toBeVisible();
  await dialog.getByRole("button", { name: "Закрыть", exact: true }).click();
  await page.reload();
  await expect(page.getByRole("row").filter({ hasText: name })).toContainText("Назначен");
  const accounts = await page.request.get(fixture!.core_url + "/v1/accounts?limit=100");
  accountId = (await accounts.json()).items.find((item: { display_name: string }) => item.display_name === name).id;
  await page.screenshot({ path: `${root}.local-integration/acceptance-owner.png`, fullPage: true });
  await page.getByRole("link", { name: "Сменить workspace" }).click();
  await choose(page, 1);
  await expect(page.getByRole("row").filter({ hasText: name })).toHaveCount(0);
  expect((await page.request.get(`${fixture!.core_url}/v1/accounts/${accountId}`)).status()).toBe(404);
  await page.getByRole("button", { name: "Выйти", exact: true }).click();
  await expect(page.getByRole("link", { name: "Войти через Contento" })).toBeVisible();
  expect((await page.request.get(fixture!.core_url + "/v1/whoami")).status()).toBe(401);
});

test("другой пользователь получает только разрешённый workspace и права чтения", async ({ page }) => {
  await login(page, 1, 1);
  await expect(page.getByRole("button", { name: "Создать аккаунт", exact: true })).toHaveCount(0);
  expect((await page.request.get(`${fixture!.core_url}/v1/accounts/${accountId}`)).status()).toBe(404);
  const identity = await (await page.request.get(fixture!.core_url + "/v1/whoami")).json();
  const denied = await page.request.post(fixture!.core_url + "/v1/accounts", {
    headers: { Origin: fixture!.core_url, "X-CSRF-Token": identity.csrf_token, "Idempotency-Key": randomUUID() },
    data: { platform: "instagram", display_name: "Forbidden reader creation" },
  });
  expect(denied.status()).toBe(403);
  await page.getByRole("link", { name: "Сменить workspace" }).click();
  await expect(page.getByRole("option", { name: fixture!.workspaces[0].name, exact: true })).toHaveCount(0);
  await choose(page, 1);
});

test("удаление членства Contento закрывает действующую сессию на следующем запросе", async ({ page }) => {
  await login(page, 1, 1);
  const change = (restore: boolean) => execFileSync(`${root}.venv/bin/python`, ["-c", `
from scripts.local_stack import state, environments
import psycopg
cfg = state()
with psycopg.connect(environments(cfg)[1]['DATABASE_URL']) as db:
    args = (cfg['workspaces'][1]['id'], cfg['users'][1]['id'])
    if ${restore ? "True" : "False"}:
        db.execute("""INSERT INTO "Membership" (id, "workspaceId", "userId", role, "createdAt", "updatedAt") VALUES (%s, %s, %s, 'VIEWER', NOW(), NOW()) ON CONFLICT ("workspaceId", "userId") DO NOTHING""", ("local-restored-reader", *args))
    else:
        db.execute('DELETE FROM "Membership" WHERE "workspaceId"=%s AND "userId"=%s', args)
`], { cwd: root, stdio: "pipe" });
  try {
    change(false);
    expect((await page.request.get(fixture!.core_url + "/v1/accounts")).status()).toBe(401);
    await page.reload();
    await expect(page.getByRole("link", { name: "Войти через Contento" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Аккаунты", exact: true })).toHaveCount(0);
  } finally { change(true); }
});
