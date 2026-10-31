# Scope and working agreements

This repository is phase 0 / lane A for authorized publishing infrastructure.
Do not implement account registration, anti-detection, synthetic engagement, social adapters, UI or content ingestion here without an explicit new scope request. Do not copy private Quicon course files into this repository.

Keep Core/API/infra modular; tenant scope comes from authenticated keys. Every future mutation must define scopes, audit, idempotency and failure behavior. Do not put external network side effects inside the database idempotency transaction.

Never commit `.env`, API tokens or `secrets/`. Do not print secrets to tool output. Keep migrations immutable after publication. Test on a disposable database; never reset user data or run `down -v` casually.

Before editing/integrating Contento, inspect its current remote branch/full SHA, local changes and deployment version. This standalone foundation does not certify Contento compatibility.

Validation: `ruff check .`, `ruff format --check .`, `docker compose --profile test run --rm test`. Keep docs/verification.md honest about checks actually performed.
