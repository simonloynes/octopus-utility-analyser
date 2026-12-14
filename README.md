# Octopus Utility Analyser

Local SQLite-backed analyser for Octopus Energy CSV exports (electricity import, electricity export, gas import) with EV charging segregation, tariff period tracking, and a pre-flaggable EV calendar.

## Home Assistant OS (Add-on Repository)

1. Update `url` in `repository.yaml` to match your GitHub repository URL and push this repo to GitHub.
2. In Home Assistant: **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and add your GitHub repository URL.
3. Install **Octopus Utility Analyser** and enable **Show in sidebar** (uses Home Assistant Ingress and persists `octopus.db` in `/data`).

## Standalone Docker

```bash
docker compose up -d --build
```

## Local Development

```bash
uv sync
uv run uvicorn app:app --app-dir octopus_utility_analyser --host 127.0.0.1 --port 8000 --reload
uv run pytest
```
