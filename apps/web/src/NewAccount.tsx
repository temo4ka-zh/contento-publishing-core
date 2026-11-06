import { useEffect, useState } from "react";
import { type Account, type Api, type Persona } from "./api";
import { Dialog, ErrorNotice, useAction } from "./ui";

export function NewAccount({
  api,
  scopes,
  close,
  saved,
}: {
  api: Api;
  scopes: string[];
  close: () => void;
  saved: (a: Account) => void;
}) {
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [personaId, setPersonaId] = useState("");
  const [name, setName] = useState("");
  const [login, setLogin] = useState("");
  const [externalId, setExternalId] = useState("");
  const [platform, setPlatform] = useState<Account["platform"]>("instagram");
  const [showPersona, setShowPersona] = useState(false);
  const [personaName, setPersonaName] = useState("");
  const [city, setCity] = useState("");
  const [country, setCountry] = useState("");
  const [timezone, setTimezone] = useState("");
  const [locale, setLocale] = useState("");
  const action = useAction();
  useEffect(() => {
    let alive = true;
    if (scopes.includes("personas:read"))
      api
        .all<Persona>("/v1/personas")
        .then((v) => {
          if (alive) setPersonas(v);
        })
        .catch((e) => {
          if (alive) action.setError(e);
        });
    return () => {
      alive = false;
    };
  }, [api, scopes]);
  return (
    <Dialog title="Создать аккаунт" close={close} busy={action.busy}>
      <p className="hint">
        Создаётся карточка в системе. Регистрация и вход в социальную сеть здесь
        не выполняются.
      </p>
      <ErrorNotice error={action.error} />
      <form
        className="fields"
        onSubmit={(e) => {
          e.preventDefault();
          void action.run(async () => {
            saved(
              await api.createAccount({
                platform,
                display_name: name.trim(),
                login: login.trim() || null,
                external_id: externalId.trim() || null,
                persona_id: personaId || null,
              }),
            );
          });
        }}
      >
        <label>
          Название аккаунта
          <input
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label>
          Платформа
          <select
            value={platform}
            onChange={(e) => setPlatform(e.target.value as Account["platform"])}
          >
            <option value="instagram">Instagram</option>
            <option value="youtube">YouTube</option>
            <option value="tiktok">TikTok</option>
          </select>
        </label>
        <label>
          Логин аккаунта
          <input
            maxLength={200}
            value={login}
            onChange={(e) => setLogin(e.target.value)}
          />
        </label>
        <label>
          ID существующего аккаунта
          <input
            maxLength={200}
            value={externalId}
            onChange={(e) => setExternalId(e.target.value)}
          />
        </label>
        <label>
          Персона
          <select
            value={personaId}
            onChange={(e) => setPersonaId(e.target.value)}
          >
            <option value="">Без персоны</option>
            {personas.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
                {p.city ? ` · ${p.city}` : ""}
              </option>
            ))}
          </select>
        </label>
        <button className="primary" disabled={action.busy || !name.trim()}>
          Сохранить аккаунт
        </button>
      </form>
      {scopes.includes("personas:write") && (
        <button
          className="secondary section-button"
          disabled={action.busy}
          onClick={() => setShowPersona(!showPersona)}
        >
          Новая персона
        </button>
      )}
      {showPersona && (
        <form
          className="fields subform"
          onSubmit={(e) => {
            e.preventDefault();
            void action.run(async () => {
              const p = await api.createPersona({
                name: personaName.trim(),
                description: "",
                is_virtual: true,
                city: city.trim() || null,
                country: country.trim() || null,
                timezone: timezone.trim() || null,
                locale: locale.trim() || null,
              });
              setPersonas((v) => [...v, p]);
              setPersonaId(p.id);
              setShowPersona(false);
            });
          }}
        >
          <h3>Новая персона</h3>
          <label>
            Имя персоны
            <input
              required
              maxLength={200}
              value={personaName}
              onChange={(e) => setPersonaName(e.target.value)}
            />
          </label>
          <label>
            Город персоны
            <input
              maxLength={120}
              value={city}
              onChange={(e) => setCity(e.target.value)}
            />
          </label>
          <label>
            Код страны
            <input
              maxLength={2}
              placeholder="RU"
              value={country}
              onChange={(e) => setCountry(e.target.value)}
            />
          </label>
          <label>
            Часовой пояс
            <input
              placeholder="Europe/Moscow"
              value={timezone}
              onChange={(e) => setTimezone(e.target.value)}
            />
          </label>
          <label>
            Язык и регион
            <input
              placeholder="ru-RU"
              value={locale}
              onChange={(e) => setLocale(e.target.value)}
            />
          </label>
          <p>
            После подтверждения поля персоны будут зафиксированы. Персона
            сохраняется отдельно и останется доступна, даже если создание
            аккаунта отменить.
          </p>
          <button
            className="secondary"
            disabled={action.busy || !personaName.trim()}
          >
            Сохранить персону
          </button>
        </form>
      )}
    </Dialog>
  );
}
