"""Walk through a synthetic, loopback-only publication contract, one checkpoint at a time."""

import argparse
import json
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

PREFIX = "/v1/integrations/contento"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["success", "reject", "unknown", "revoked"])
    parser.add_argument("--base", default="http://127.0.0.1:8091")
    parser.add_argument("--non-interactive", action="store_true")
    args = parser.parse_args()
    url = urlsplit(args.base)
    if (
        url.scheme != "http"
        or url.hostname not in {"127.0.0.1", "localhost", "::1"}
        or url.username
        or url.password
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
    ):
        parser.error("Only a local HTTP mock origin is accepted")

    def checkpoint(label, result):
        print("\n" + label)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not args.non_interactive:
            input("Проверьте результат. Enter — продолжить; Ctrl+C — остановиться: ")

    with httpx.Client(base_url=args.base, timeout=10, trust_env=False) as client:
        health = client.get("/health")
        health.raise_for_status()
        if health.json() != {"mode": "synthetic", "external_calls": 0}:
            raise RuntimeError("Target is not the synthetic contract lab")
        fixture = client.get("/__mock/fixture").json()
        client.headers["Authorization"] = "Bearer " + fixture["api_token"]

        def post(path, body=None, *, status=200, key=None):
            response = client.post(path, json=body, headers={"Idempotency-Key": key or uuid4().hex})
            if response.status_code != status:
                raise RuntimeError(f"{path}: expected {status}, received {response.status_code}")
            return response.json()

        before = client.get("/__mock/state").json()
        post(
            "/__mock/scenario",
            {"result": args.scenario if args.scenario != "revoked" else "success"},
        )
        request = fixture["request"]
        reference = request["reference"]
        reference["contento_publication_id"] = "manual-" + uuid4().hex
        row = post(PREFIX + "/admissions", request, status=201)
        admission_path = PREFIX + "/admissions/" + row["id"]
        checkpoint("1. Допуск при старте: один резерв, phase=reserved.", row)
        if args.scenario == "revoked":
            post("/__mock/scenario", {"eligible": False})
            denied = post(
                admission_path + "/dispatch", {"expected_version": row["version"]}, status=409
            )
            checkpoint("2. Допуск потерян: повторная проверка отклоняет отправку.", denied)
            row = post(
                admission_path + "/revoke",
                {"expected_version": row["version"], "reason": "manual acceptance"},
            )
            checkpoint("3. Отзыв до отправки: phase=revoked, budget_state=released.", row)
        else:
            row = post(admission_path + "/dispatch", {"expected_version": row["version"]})
            checkpoint("2. Повторная проверка: dispatch_authorized, бюджет всё ещё один.", row)
            post("/__mock/publish/" + row["id"])
            checkpoint(
                "3. Только имитация отправки. Уведомление пока не доставлено, резерв сохранён.",
                client.get(admission_path).json(),
            )

            def deliver():
                result_path = (
                    "/internal/publishing-core/v1/workspaces/"
                    + reference["contento_workspace_id"]
                    + "/publications/"
                    + reference["contento_publication_id"]
                    + "/result"
                )
                response = client.get(result_path)
                response.raise_for_status()
                delivery = response.json()
                event = json.loads(delivery["body"])
                response = client.post(
                    PREFIX + "/results",
                    content=delivery["body"].encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "X-Contento-Key-Id": delivery["key_id"],
                        "X-Contento-Sent-At": delivery["sent_at"],
                        "X-Contento-Signature": delivery["signature"],
                        "Idempotency-Key": event["event_id"],
                    },
                )
                response.raise_for_status()
                return response.json()

            checkpoint(
                "4. Восстановление сохранённого результата и подписанная доставка.", deliver()
            )
            checkpoint("Состояние допуска после результата.", client.get(admission_path).json())
            if args.scenario == "unknown":
                post("/__mock/resolve/" + row["id"])
                checkpoint(
                    "5. Сверка уточняет факт без второй отправки; новая ревизия результата.",
                    deliver(),
                )
                checkpoint(
                    "Теперь подтверждённый результат: budget_state=committed.",
                    client.get(admission_path).json(),
                )
            checkpoint("6. Повтор уведомления: status=duplicate.", deliver())

        after = client.get("/__mock/state").json()
        checkpoint(
            "Итог только этого запуска. Реальных внешних вызовов нет.",
            {
                "simulated_sends": after["simulated_sends"] - before["simulated_sends"],
                "simulated_posts": after["simulated_posts"] - before["simulated_posts"],
                "external_calls": after["external_calls"],
            },
        )
        print(
            "Это просмотр мока, не проверка живого публикатора. Результат ручной приёмки сообщите отдельно."
        )


if __name__ == "__main__":
    main()
