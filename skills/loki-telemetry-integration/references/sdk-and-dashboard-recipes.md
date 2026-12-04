# SDK Integration, Dashboard & Cloud Recipes

On-demand L1 reference for `loki-telemetry-integration`: Swift SPM and Web SDK wiring, Grafana dashboard provisioning, LogQL query templates, Grafana Cloud environment switching, and troubleshooting.

## 1. Integrate Swift (`LokiKit` — iOS / macOS)

Add `LokiKit` as a local SPM dependency in `Package.swift`:

```swift
dependencies: [
    .package(path: "../LokiKit/sdks/swift")
],
targets: [
    .target(name: "MyApp", dependencies: [
        .product(name: "LokiKit", package: "swift")
    ])
]
```

Initialize `LokiTelemetryService` and emit structured events:

```swift
import LokiKit

let telemetry = LokiTelemetryService(
    endpoint: URL(string: ProcessInfo.processInfo.environment["LOKI_ENDPOINT"]
                ?? "http://localhost:3100/loki/api/v1/push")!,
    appLabels: ["app": "MyApp", "env": "dev"],
    authToken: ProcessInfo.processInfo.environment["LOKI_TOKEN"] // nil locally
)

telemetry.track(name: "recording.started", properties: ["provider": "whisper"])
await telemetry.flush()   // call on background / quit
```

Environment variables read by the Swift client:

- `LOKI_ENDPOINT` — Loki push URL (`http://localhost:3100/loki/api/v1/push` locally).
- `LOKI_TOKEN` — Bearer token (leave unset for local dev).

## 2. Integrate Web (`@leepepe/loki-web` — Browser or Node 18+)

Install from the monorepo path (or `npm link`):

```bash
npm install ../LokiKit/sdks/web
# or via npm link:
# cd ../LokiKit/sdks/web && npm link && cd <your-app> && npm link @leepepe/loki-web
```

Construct `LokiTelemetry` and emit events or logs:

```ts
import { LokiTelemetry } from '@leepepe/loki-web';

const telemetry = new LokiTelemetry({
    endpoint: process.env.LOKI_ENDPOINT
              ?? 'http://localhost:3100/loki/api/v1/push',
    token:    process.env.LOKI_TOKEN,          // omit for local
    labels:   { app: 'MyApp', env: 'dev' },
    maxQueueSize: 1000,
});

telemetry.track('page.view', { path: location.pathname });
telemetry.log('info', 'checkout started', { cartId });
await telemetry.flush();
await telemetry.shutdown();    // on teardown
```

Framework notes:

- **Vite / plain browser**: ESM import works directly; the SDK auto-flushes on `pagehide`.
- **Next.js server routes**: runs in Node 18+ — import at module top.
- **Next.js client components**: add `'use client'` and construct inside a `useEffect` or client provider so it only runs in the browser.

## 3. Add a Grafana Dashboard & LogQL Templates

1. Build the dashboard in Grafana UI (`http://localhost:3010`).
2. **Share → Export → Save to file** (raw JSON, not "Export for sharing externally").
3. Save to `stack/grafana/dashboards/<your-app>.json` (kebab-case) and reload Grafana:

```bash
cd "${LOKI_STACK_DIR:?set LOKI_STACK_DIR to your shared-telemetry checkout}/stack"
docker compose restart grafana
# Grafana also rescans stack/grafana/dashboards/ every 30s.
```

4. Register the app in the repository `README.md` under "Projects Using This Stack" with its `app` label and dashboard path.

Reference LogQL query template (see `stack/grafana/dashboards/financial.json`):

```logql
sum by (method) (rate({app="Financial", event="api.request"} | logfmt [$__auto]))
```

## 4. Local ↔ Grafana Cloud Switch

Use the same SDK code and switch only environment variables:

```bash
# Local (default):
LOKI_ENDPOINT=http://localhost:3100/loki/api/v1/push
# LOKI_TOKEN unset

# Grafana Cloud:
LOKI_ENDPOINT=https://logs-prod-xxx.grafana.net/loki/api/v1/push
LOKI_TOKEN=<instance-id>:<api-key>     # Bearer token with logs:write scope
```

- **Swift**: pass `authToken:` to `LokiTelemetryService(...)`.
- **Web**: pass `token:` to `new LokiTelemetry({...})`.

## 5. Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `connection refused` on push | Stack is not running. Run `cd stack && docker compose ps` then `docker compose up -d`. |
| No logs appear in Grafana | In Explore, query `{app="YourApp"}`. If empty, verify the SDK initialized and `app` label case matches. |
| Error mentioning `allow_structured_metadata` | Already disabled in `stack/loki-config.yaml`; pull latest and restart the stack. |
| Queue growing unbounded / memory climbing | Endpoint unreachable or auth rejected. Verify `LOKI_ENDPOINT`, `LOKI_TOKEN`, `maxQueueSize`, and `curl -s http://localhost:3100/ready`. |
| `401` / `403` against Grafana Cloud | Token format must be `<instanceID>:<apiKey>` and the token must include `logs:write` scope. |
