import { useEffect, useState } from "react";
import {
  type Account,
  type Api,
  type BatchResult,
  type Lifecycle,
  type Preview,
  explain,
} from "./api";
import { Dialog, ErrorNotice, states, useAction } from "./ui";

export function BulkDialog({
  api,
  selected,
  close,
  changed,
}: {
  api: Api;
  selected: Account[];
  close: () => void;
  changed: () => void;
}) {
  const [target, setTarget] = useState<Lifecycle>("quarantine");
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [result, setResult] = useState<BatchResult | null>(null);
  const [now, setNow] = useState(Date.now());
  const action = useAction();
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const invalidate = () => {
    setPreview(null);
    setResult(null);
    action.setError(null);
  };
  const expired = preview && Date.parse(preview.expires_at) <= now;
  const items = result?.items || preview?.items;
  return (
    <Dialog title="Массовая операция" close={close} busy={action.busy}>
      <p>
        Выбрано аккаунтов: {selected.length}. Допустимые изменения применяются,
        отказы сохраняются в аудите.
      </p>
      <div className="fields">
        <label>
          Новое состояние
          <select
            disabled={action.busy || !!result}
            value={target}
            onChange={(e) => {
              setTarget(e.target.value as Lifecycle);
              invalidate();
            }}
          >
            {Object.entries(states).map(([value, name]) => (
              <option key={value} value={value}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Причина изменения
          <textarea
            maxLength={500}
            disabled={action.busy || !!result}
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
              invalidate();
            }}
          />
        </label>
      </div>
      <ErrorNotice error={action.error} />
      {!result && (
        <button
          className="secondary"
          disabled={action.busy || !reason.trim()}
          onClick={() =>
            void action.run(async () => {
              setPreview(null);
              setPreview(
                await api.preview({
                  items: selected.map((a) => ({
                    account_id: a.id,
                    expected_version: a.version,
                  })),
                  target,
                  reason: reason.trim(),
                }),
              );
              setNow(Date.now());
            })
          }
        >
          Показать dry-run
        </button>
      )}
      {items && (
        <div className="preview" role="status">
          <b>
            {result
              ? `Применено: ${result.applied}; отклонено: ${result.rejected}`
              : `Допустимо: ${items.filter((i) => i.outcome === "allowed").length} из ${items.length}`}
          </b>
          <ul>
            {items.map((item) => (
              <li key={item.account_id}>
                <span>
                  {selected.find((a) => a.id === item.account_id)
                    ?.display_name || item.account_id}
                  <br />
                  {item.before ? states[item.before] : "Недоступен"} →{" "}
                  {states[item.target]}
                </span>
                <span>
                  {item.error
                    ? explain(item.error.code, item.error.message)
                    : result
                      ? "Применено"
                      : "Допустимо"}
                </span>
              </li>
            ))}
          </ul>
          {!result && (
            <p>
              {expired
                ? "Предпросмотр истёк. Повторите проверку."
                : "Перед применением сервер ещё раз проверит актуальные данные."}
            </p>
          )}
        </div>
      )}
      <div className="drawer-actions">
        <button className="secondary" disabled={action.busy} onClick={close}>
          {result ? "Закрыть" : "Отмена"}
        </button>
        {!result && (
          <button
            className="primary"
            disabled={action.busy || !preview?.can_apply || !!expired}
            onClick={() =>
              void action.run(async () => {
                const value = await api.apply(preview!.preview_id);
                setResult(value);
                changed();
              })
            }
          >
            Применить изменения
          </button>
        )}
      </div>
    </Dialog>
  );
}
