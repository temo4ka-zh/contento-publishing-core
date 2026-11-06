import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, type Lifecycle } from "./api";

export const states: Record<Lifecycle, string> = {
  registering: "Регистрация",
  warmup: "Прогрев",
  active: "Активен",
  active_anchor: "Якорный",
  quarantine: "Карантин",
  reanimate: "Восстановление",
  retire: "Выведен",
};
export function ErrorNotice({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <div role="alert" className="error">
      {error instanceof Error
        ? error.message
        : "Не удалось выполнить действие."}
      {error instanceof ApiError && error.requestId && (
        <small>Код обращения: {error.requestId}</small>
      )}
    </div>
  );
}
export function useAction() {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (action: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e);
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  return { busy, error, setError, run };
}
export function Dialog({
  title,
  children,
  close,
  busy = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  busy?: boolean;
}) {
  const root = useRef<HTMLElement>(null);
  const dismiss = useRef(close);
  dismiss.current = close;
  const pending = useRef(busy);
  pending.current = busy;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const elements = () =>
      Array.from(
        root.current?.querySelectorAll<HTMLElement>(
          'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]',
        ) || [],
      );
    elements()[0]?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !pending.current) dismiss.current();
      if (e.key !== "Tab") return;
      const all = elements();
      const first = all[0];
      const last = all[all.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last?.focus();
      }
      if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("keydown", key);
      previous?.focus();
    };
  }, []);
  return (
    <div className="overlay">
      <section
        ref={root}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="dialog-title"
      >
        <button
          className="close"
          aria-label="Закрыть"
          disabled={busy}
          onClick={close}
        >
          ×
        </button>
        <h2 id="dialog-title">{title}</h2>
        {children}
      </section>
    </div>
  );
}
