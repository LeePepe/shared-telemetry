---
name: loki-telemetry-integration
description: Integrate a repo with the shared local Loki + Grafana telemetry stack — start the stack, wire up the Swift or Web SDK, add a Grafana dashboard, and follow label conventions.
metadata:
  author: LeePepe
  version: "0.1.0"
---

# Loki Telemetry Integration

Wire a new app (Swift, React, Node, or plain browser) into the shared
local Loki + Grafana stack, or switch the same code to Grafana Cloud
without code changes.

## 1. When to use

Trigger this skill when:

- A user wants logs, metrics, or events from a new app surfaced in Grafana.
- A user mentions Loki, Grafana, or "the telemetry stack".
- A user is adding telemetry to a Swift (iOS/macOS) project or a React / Next.js / Node 18+ project.
- A user asks to add a Grafana dashboard or switch between local Loki and Grafana Cloud.

## 2. Prerequisites & Stack Quickstart

Prerequisites:

- Docker Desktop running.
- The repository checked out locally; set `LOKI_STACK_DIR` to your checkout path.
- Ports `3100` (Loki) and `3010` (Grafana) available, or customized via `stack/.env`.

Start the stack:

```bash
cd "${LOKI_STACK_DIR:?set LOKI_STACK_DIR to your shared-telemetry checkout}/stack"
cp -n .env.example .env            # first run only
docker compose up -d
curl -s http://localhost:3100/ready
# -> "ready"
```

Endpoints:

- **Grafana UI**: `http://localhost:3010` (`admin` / `telemetry`)
- **Loki push URL**: `http://localhost:3100/loki/api/v1/push`

## 3. Label Conventions

Keep dashboards consistent and low-cardinality across projects.

Required labels (must be passed at SDK initialization):

- `app` — PascalCase project name, e.g. `Financial`, `VoxPocket`.
- `env` — one of `dev`, `staging`, `prod`.

Optional labels:

- `version` — semver string.
- `component` — subsystem, e.g. `api`, `worker`, `ui`.
- `user_hash` — hashed user identifier (NEVER raw PII or user content).

Reserved labels — do **NOT** pass in `labels` at init (set automatically by SDK calls):

- `event` — set by `track(name, ...)` / the event name.
- `level` — set by `log(level, ...)`.

Example initialization labels:

```json
{ "app": "Financial", "env": "dev" }
```

## 4. When-to-Read Reference Routing

Read [references/sdk-and-dashboard-recipes.md](references/sdk-and-dashboard-recipes.md) when you need:

- **Swift (`LokiKit`) integration**: `Package.swift` local SPM dependency, `LokiTelemetryService` initialization, and `flush()` lifecycle.
- **Web (`@leepepe/loki-web`) integration**: local install / `npm link`, `LokiTelemetry` initialization, and Vite / Next.js SSR vs. `'use client'` rules.
- **Grafana dashboards & LogQL**: raw JSON export to `stack/grafana/dashboards/<your-app>.json`, container restart, and `rate({...} | logfmt [$__auto])` queries.
- **Local ↔ Grafana Cloud switch & Troubleshooting**: `LOKI_ENDPOINT` / `LOKI_TOKEN` Bearer `<instance-id>:<api-key>` configuration and common push/query failure fixes.

## 5. Verification Checklist

Before declaring integration complete, run all three checks:

1. **Stack is ready**:

```bash
curl -s http://localhost:3100/ready
# -> ready
```

2. **App pushes events** — emit one test event, then query Loki:

```bash
curl -G 'http://localhost:3100/loki/api/v1/query' \
  --data-urlencode 'query={app="<YourApp>"}' | head
# -> non-empty "values" array
```

3. **Dashboard is provisioned** (when requested): `stack/grafana/dashboards/<your-app>.json` exists and renders in Grafana UI after `docker compose restart grafana`.
