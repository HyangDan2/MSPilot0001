# G11 Local Closure Package — Browser E2E (Desktop + Mobile)

Status in the Muse VM: **BLOCKED** (not PASS, not NOT RUN-by-choice).
The VM's sandboxed browser cannot reach a server on the VM's loopback
(`bwrap --unshare-net`), and downloading a stock Chromium is
policy-blocked. Exposing the server publicly to work around this is
not approved. G11 therefore closes in an approved local environment
(PO machine or equivalent) using exactly this procedure.

## Procedure (local machine, ~15 min)

Prerequisites: Python ≥3.12,<3.13 · Node ≥20 · git.

```bash
git clone https://github.com/HyangDan2/MSPilot0001.git
cd MSPilot0001 && git checkout beta

# Backend
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# Frontend production build (served by the backend at /)
cd ../frontend
npm ci
npm run build
npx playwright install chromium   # stock Chromium (local machine only)

# Seed Mock demo data (fresh clone must reseed; data/ is gitignored).
# 111 weekdays of 1m/5m/1d Mock bars; takes roughly 10-18 minutes.
cd ../backend
MSP_DATA_DIR=../data .venv/bin/python scripts/seed_e2e.py

# Run the server (terminal 1)
MSP_DATA_DIR=../data .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# Browser E2E (terminal 2). The committed playwright.config.ts points at
# the VM-only sandboxed launcher; override locally WITHOUT committing:
cd ../frontend
cat > playwright.config.local.ts <<'EOF'
import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  timeout: 60000,
  retries: 0,
  workers: 1,
  use: { baseURL: "http://127.0.0.1:8000" },
});
EOF
npx playwright test --config playwright.config.local.ts
```

## Expected evidence (PASS criteria)

- All Playwright tests pass (desktop 1440×900: overview + Mock badge,
  market chart, all 11 screens render, settings password fields;
  mobile 390×844: overview/market fit, all screens without horizontal
  overflow).
- Screenshots under `frontend/tests/screenshots/`:
  `desktop-{overview,market,screener,strategy,research,alpha,backtest,paper,data,jobs,settings}.png`,
  `mobile-{overview,market}.png`.
- Mock badge visible on every screen; no console errors blocking render.

Send the Playwright output + screenshots back; G11 is then recorded
PASS with that evidence. Until then G11 stays **BLOCKED** in
QA_REPORT.md / RELEASE_MANIFEST.json — browser evidence is never
fabricated and API/unit tests are not a substitute.
