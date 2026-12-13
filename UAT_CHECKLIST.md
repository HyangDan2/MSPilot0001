# UAT_CHECKLIST.md — MSPilot0001 R1.0 PO UAT

Single integrated UAT after the Live Integration Gate (R15–R16).
No formal R1.0 RELEASE before PO approval of this checklist.
Mock results are never real-market performance; profitability and
predictive power remain UNVERIFIED unless separately proven on live data.

## Preconditions

- [ ] R1.0 RC installed from the release bundle (DEPLOYMENT_GUIDE.md §9)
      on the target machine (Pi 5 ARM64 or x86_64), health check green.
- [ ] G11 browser evidence attached (docs/G11_LOCAL_CLOSURE.md) —
      desktop + mobile screenshots, Playwright output.
- [ ] Provider credentials entered by PO in Settings UI only
      (API_CONFIGURATION_GUIDE.md); connection tests recorded.
- [ ] Live Integration Gate report attached (auth, capability, real data,
      pagination, rate limit, PIT/normalization, Mock/Live isolation).

## Functional acceptance (per screen)

- [ ] Overview: Mock/Live badge correct; server/provider/job status true.
- [ ] Market: chart zoom/pan/crosshair; bars match provider data kind.
- [ ] Screener: filters/sort work; alpha candidates show score,
      calibrated probability (or null), net EV, abstention reason.
- [ ] Strategy: 24-strategy catalog; withheld strategies state reasons.
- [ ] Research: indicators/statistics/regime values spot-checked.
- [ ] Alpha: model registry, calibration/Brier, coverage; no
      uncalibrated score labelled as probability.
- [ ] Backtest: portfolio run + comparison on fixed dataset; costs,
      caps, barrier sensitivity visible; undefined metrics null.
- [ ] Paper Trading: virtual account lifecycle, emergency stop,
      restart recovery; **no real order path exists**.
- [ ] Data Manager: collection jobs, coverage, quality issues,
      snapshots + SHA-256 verify, retention.
- [ ] Job Manager: progress, cancel, SSE live updates, failure states.
- [ ] Settings: provider enable/disable, masked credentials,
      replace/delete, rate limits, Mock/Live switch refusal when
      live unconfigured, admin password gate.

## Data & safety acceptance

- [ ] Mock and Live data never mixed; every result labelled by
      provider/data_kind/dataset/revision.
- [ ] Credentials absent from logs, API responses, screenshots, git.
- [ ] Non-loopback bind refused without admin password; TLS via proxy
      if exposed.
- [ ] Backup → restore drill completed; rollback path verified.
- [ ] Known limitations reviewed (KNOWN_LIMITATIONS.md) and accepted
      or converted to follow-up work orders.

## Verdict

- [ ] PO UAT: PASS / PASS with residuals / FAIL (record date + residuals)
- [ ] R1.0 RELEASE declaration authorized by PO (only after PASS)
