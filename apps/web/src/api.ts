import type { components } from "./generated/api";

type Schema = components["schemas"];
export type Account = Schema["AccountOut"];
export type Persona = Schema["PersonaOut"];
export type Resource = Schema["ResourceOut"];
export type Identity = Schema["IdentityOut"];
export type Lifecycle = Account["lifecycle_state"];
export type Preview = Schema["BulkPreviewOut"];
export type BatchResult = Schema["BulkApplyOut"];
export type Report = Schema["ConsistencyReport"];
export type AccountPage = Schema["AccountList"];

const errors: Record<string, string> = {
  E_ACCESS_NOT_GRANTED:
    "Администратор должен выдать доступ к этому пользователю и workspace.",
  E_CONTENTO_UNAVAILABLE:
    "Contento не подтвердил доступ. Повторите запрос позже.",
  E_CSRF: "Обновите страницу и повторите действие.",
  E_RESOURCE_REQUIRED: "Сначала назначьте ресурс аккаунту.",
  E_RESOURCE_OWNED: "Ресурс уже закреплён за другим аккаунтом.",
  E_RESOURCE_ASSIGNMENT: "Назначение ресурса изменилось. Обновите карточку.",
  E_PENDING_WORK: "Сначала завершите или отмените ожидающие операции аккаунта.",
  E_ARCHIVED: "Аккаунт архивирован.",
  E_PERSONA_REQUIRED: "Сначала привяжите персону.",
  E_PERSONA_CONFIRMED: "Персона уже подтверждена. Обновите карточку.",

  E_UNAUTHORIZED: "Доступ истёк или ключ недействителен. Войдите заново.",
  E_FORBIDDEN: "Недостаточно прав для этой операции.",
  E_VERSION_CONFLICT:
    "Данные изменились. Обновите карточку и повторите предпросмотр.",
  E_PERSONA_LOCKED: "Персона подтверждена. Изменение её полей запрещено.",
  E_PERSONA_UNCONFIRMED: "Сначала подтвердите персону.",
  E_TRANSITION: "Такой переход из текущего состояния не разрешён.",
  E_ANCHOR_AGE: "Для якорного статуса требуется 21 день без инцидентов.",
  E_ANCHOR_MINIMUM: "В активной сети должны оставаться минимум четыре якоря.",
  E_PREVIEW_REJECTED:
    "Предпросмотр отклонил этот аккаунт. Для новой попытки обновите данные.",
  E_PREVIEW_EXPIRED: "Срок предпросмотра истёк. Выполните его заново.",
  E_PREVIEW_USED: "Этот предпросмотр уже применён. Обновите список.",
  E_NOT_FOUND: "Объект недоступен или не найден.",
  E_ACCOUNT_EXISTS: "Такой аккаунт уже существует.",
  E_VALIDATION: "Проверьте заполненные поля.",
};
export function explain(code: string, message?: string) {
  return errors[code] || message || code;
}
export class ApiError extends Error {
  constructor(
    public code: string,
    public status: number,
    message?: string,
    public requestId?: string,
  ) {
    super(explain(code, message));
  }
}

export class Api {
  // Only memory. A lost mutation response keeps its key so a manual retry is safe.
  private pending = new Map<string, string>();
  private csrf: string | null = null;
  onUnauthorized?: () => void;
  constructor(private token: string | null = null) {}
  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    let response: Response;
    try {
      response = await fetch(path, {
        ...init,
        credentials: this.token ? "omit" : "same-origin",
        cache: "no-store",
        headers: {
          ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
          ...(this.csrf ? { "X-CSRF-Token": this.csrf } : {}),
          ...init.headers,
        },
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError")
        throw error;
      throw new ApiError(
        "E_NETWORK",
        0,
        "Нет ответа сервера. Операция могла выполниться; повтор использует тот же ключ.",
      );
    }
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      if (
        response.status === 401 ||
        body.error?.code === "E_ACCESS_NOT_GRANTED"
      )
        this.onUnauthorized?.();
      throw new ApiError(
        body.error?.code || "E_HTTP",
        response.status,
        body.error?.message || "Сервер не смог выполнить запрос.",
        body.error?.request_id,
      );
    }
    return response.json();
  }
  get<T>(path: string, signal?: AbortSignal) {
    return this.request<T>(path, { signal });
  }
  async mutate<T>(path: string, body: unknown, method = "POST"): Promise<T> {
    const serialized = JSON.stringify(body);
    const identity = `${method}:${path}:${serialized}`;
    const key = this.pending.get(identity) || crypto.randomUUID();
    this.pending.set(identity, key);
    try {
      const result = await this.request<T>(path, {
        method,
        body: serialized,
        headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      });
      this.pending.delete(identity);
      return result;
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status >= 400 &&
        error.status < 500
      )
        this.pending.delete(identity);
      throw error;
    }
  }
  async whoami() {
    const identity = await this.get<Identity>("/v1/whoami");
    this.csrf = identity.csrf_token ?? null;
    return identity;
  }
  async logout() {
    if (!this.token) await this.request("/auth/logout", { method: "POST" });
    this.pending.clear();
    this.csrf = null;
  }
  accounts(query: URLSearchParams, signal?: AbortSignal) {
    return this.get<AccountPage>(`/v1/accounts?${query}`, signal);
  }
  account(id: string) {
    return this.get<Account>(`/v1/accounts/${id}`);
  }
  persona(id: string) {
    return this.get<Persona>(`/v1/personas/${id}`);
  }
  report(id: string) {
    return this.get<Report>(`/v1/personas/${id}/consistency`);
  }
  async all<T>(path: string): Promise<T[]> {
    const items: T[] = [];
    for (let offset = 0; offset <= 10000; offset += 100) {
      const page = await this.get<{ items: T[] }>(
        `${path}?limit=100&offset=${offset}`,
      );
      items.push(...page.items);
      if (page.items.length < 100) return items;
    }
    throw new ApiError(
      "E_PAGE_LIMIT",
      0,
      "Список слишком велик. Требуется дополнительная фильтрация.",
    );
  }
  createAccount(body: Schema["AccountCreate"]) {
    return this.mutate<Account>("/v1/accounts", body);
  }
  createPersona(body: Schema["PersonaCreate"]) {
    return this.mutate<Persona>("/v1/personas", body);
  }
  preview(body: Schema["BulkPreview"]) {
    return this.mutate<Preview>("/v1/accounts/bulk/preview", body);
  }
  apply(preview_id: string) {
    return this.mutate<BatchResult>("/v1/accounts/bulk/apply", {
      preview_id,
    } satisfies Schema["BulkApply"]);
  }
  confirm(a: Account, p: Persona, reason: string) {
    return this.mutate<Account>(`/v1/accounts/${a.id}/confirm-persona`, {
      expected_version: a.version,
      persona_expected_version: p.version,
      reason,
    } satisfies Schema["ConfirmPersona"]);
  }
  assign(a: Account, resource_id: string, reason: string) {
    return this.mutate<Account>(`/v1/accounts/${a.id}/resource`, {
      expected_version: a.version,
      resource_id,
      reason,
    } satisfies Schema["ResourceAssign"]);
  }
  createResource(body: Schema["ResourceCreate"]) {
    return this.mutate<Resource>("/v1/resources", body);
  }
  editNotes(a: Account, notes: string) {
    return this.mutate<Account>(
      `/v1/accounts/${a.id}`,
      {
        expected_version: a.version,
        notes,
      } satisfies Schema["AccountEdit"],
      "PATCH",
    );
  }
}
