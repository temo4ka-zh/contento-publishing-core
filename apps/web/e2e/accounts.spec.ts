import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { randomUUID } from "node:crypto";

const cwd = fileURLToPath(new URL("../../../", import.meta.url));
let fixture: { organization: string; admin: string; reader: string };
const name = `Учебный автор ${randomUUID().slice(0, 8)}`;
async function login(page: Page, token = fixture.admin) {
  await page.goto("/");
  await page.getByLabel("API-ключ").fill(token);
  await page.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Аккаунты", exact: true }),
  ).toBeVisible();
}
test.beforeAll(() => {
  fixture = JSON.parse(
    execFileSync(
      "docker",
      [
        "compose",
        "exec",
        "-T",
        "gateway",
        "python",
        "-m",
        "tests.ui_fixture",
        "create",
      ],
      { cwd, encoding: "utf8" },
    ),
  );
});
test.afterAll(() => {
  if (fixture)
    execFileSync(
      "docker",
      [
        "compose",
        "exec",
        "-T",
        "gateway",
        "python",
        "-m",
        "tests.ui_fixture",
        "remove",
        "--organization",
        fixture.organization,
      ],
      { cwd, stdio: "pipe" },
    );
});

test("создание → валидатор → подтверждение → ресурс → массовое изменение → повторный вход", async ({
  page,
}) => {
  await login(page);
  await page
    .getByRole("button", { name: "Создать аккаунт", exact: true })
    .click();
  let dialog = page.getByRole("dialog");
  await dialog
    .getByRole("button", { name: "Новая персона", exact: true })
    .click();
  await dialog.getByLabel("Имя персоны").fill("Учебная персона");
  await dialog.getByLabel("Город персоны").fill("Москва");
  await dialog.getByLabel("Код страны").fill("RU");
  await dialog.getByLabel("Часовой пояс").fill("Europe/Moscow");
  await dialog.getByLabel("Язык и регион").fill("ru-RU");
  await dialog
    .getByRole("button", { name: "Сохранить персону", exact: true })
    .click();
  await expect(
    dialog.getByRole("option", { name: "Учебная персона · Москва" }),
  ).toBeAttached();
  await dialog.getByLabel("Название аккаунта").fill(name);
  await dialog
    .getByLabel("ID существующего аккаунта")
    .fill(`synthetic-${randomUUID()}`);
  await dialog.getByRole("button", { name: "Сохранить аккаунт" }).click();
  dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name })).toBeVisible();
  await expect(
    dialog.getByText("Проверка неполная", { exact: true }),
  ).toBeVisible();
  await dialog.getByLabel("Причина действия").fill("Учебная приёмка");
  await dialog
    .getByRole("button", { name: "Подтвердить персону", exact: true })
    .click();
  await expect(dialog.getByText("Да, поля зафиксированы")).toBeVisible();
  await dialog
    .getByRole("button", { name: "Добавить ресурс", exact: true })
    .click();
  await dialog
    .getByLabel("Адрес ресурса")
    .fill(`proxy-${randomUUID()}.example`);
  await dialog.getByRole("button", { name: "Сохранить ресурс" }).click();
  await expect(
    dialog.getByRole("button", { name: "Назначить ресурс", exact: true }),
  ).toBeEnabled();
  await dialog
    .getByRole("button", { name: "Назначить ресурс", exact: true })
    .click();
  await expect(dialog.getByText(/proxy-.*\.example/)).toBeVisible();
  await dialog
    .getByLabel("Заметки оператора")
    .fill("Сохранение проверено через браузер");
  await dialog.getByRole("button", { name: "Сохранить заметки" }).click();
  await expect(
    dialog.getByRole("button", { name: "Сохранить заметки" }),
  ).toBeDisabled();
  await dialog.getByRole("button", { name: "Закрыть", exact: true }).click();
  await page.getByLabel("Город", { exact: true }).selectOption("Москва");
  await page
    .getByRole("checkbox", { name: `Выбрать ${name}`, exact: true })
    .check();
  await page.getByRole("button", { name: "Массовая операция" }).click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("Новое состояние").selectOption("warmup");
  await dialog
    .getByLabel("Причина изменения")
    .fill("Учебный переход состояния");
  await expect(
    dialog.getByRole("button", { name: "Применить изменения" }),
  ).toBeDisabled();
  await dialog.getByRole("button", { name: "Показать dry-run" }).click();
  await expect(dialog.getByText("Допустимо: 1 из 1")).toBeVisible();
  await dialog.getByRole("button", { name: "Применить изменения" }).click();
  await expect(dialog.getByText("Применено: 1; отклонено: 0")).toBeVisible();
  await dialog
    .getByRole("button", { name: "Закрыть", exact: true })
    .last()
    .click();
  await page.reload();
  await expect(page.getByLabel("API-ключ")).toHaveValue("");
  expect(
    await page.evaluate(() => [localStorage.length, sessionStorage.length]),
  ).toEqual([0, 0]);
  await login(page);
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row).toContainText("Прогрев");
  await expect(row).toContainText("Москва");
  await expect(row).toContainText("Назначен");
  await page.getByRole("button", { name: new RegExp(name) }).click();
  await expect(page.getByLabel("Заметки оператора")).toHaveValue(
    "Сохранение проверено через браузер",
  );
});

test("ключ только для чтения не получает управление, невалидный ключ отклоняется", async ({
  page,
}) => {
  await login(page, fixture.reader);
  await expect(
    page.getByRole("button", { name: "Создать аккаунт", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Массовая операция" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Выйти" }).click();
  await page.getByLabel("API-ключ").fill("pub_invalid_synthetic");
  await page.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("ключ недействителен");
});

test('частичный пакет показывает исходный отказ и конфликт после предпросмотра', async ({ page, request }) => {
  const headers = { Authorization: `Bearer ${fixture.admin}` };
  async function mutate(path: string, data: unknown) {
    const r = await request.post(path, { headers: { ...headers, 'Idempotency-Key': randomUUID() }, data });
    expect(r.ok()).toBeTruthy();
    return r.json();
  }
  const records = [];
  for (const label of ['Допустимый', 'Отклонённый', 'Изменённый']) {
    records.push(await mutate('/v1/accounts', { platform: 'instagram', display_name: `${label} ${randomUUID().slice(0, 8)}` }));
  }
  records[1] = await mutate(`/v1/accounts/${records[1].id}/transitions`, {
    expected_version: records[1].version, target: 'retire', reason: 'Подготовка учебной проверки',
  });
  await login(page);
  for (const a of records) await page.getByRole('checkbox', { name: `Выбрать ${a.display_name}`, exact: true }).check();
  await page.getByRole('button', { name: 'Массовая операция' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Новое состояние').selectOption('retire');
  await dialog.getByLabel('Причина изменения').fill('Проверка частичного применения');
  await dialog.getByRole('button', { name: 'Показать dry-run' }).click();
  await expect(dialog.getByText('Допустимо: 2 из 3')).toBeVisible();
  const concurrent = await request.patch(`/v1/accounts/${records[2].id}`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { expected_version: records[2].version, notes: 'Изменено после предпросмотра' },
  });
  expect(concurrent.ok()).toBeTruthy();
  await dialog.getByRole('button', { name: 'Применить изменения' }).click();
  await expect(dialog.getByText('Применено: 1; отклонено: 2')).toBeVisible();
  await expect(dialog.getByText('Такой переход из текущего состояния не разрешён.')).toBeVisible();
  await expect(dialog.getByText(/Данные изменились/)).toBeVisible();
  const history = await request.get(`/v1/accounts/${records[2].id}/history`, { headers });
  expect((await history.json()).items.some((e: { kind: string }) => e.kind === 'bulk.rejected')).toBe(true);
});
