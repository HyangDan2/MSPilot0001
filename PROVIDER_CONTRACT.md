# PROVIDER_CONTRACT.md — MSPilot0001 Provider Abstraction (Stage 02 B0.2)

All external data sources implement one contract
(`backend/app/providers/contract.py` + `base.py`). Core engines depend
only on common records — never on provider names, auth schemes, or
provider-native response fields. Unsupported capabilities are declared
explicitly and raise `UnsupportedCapability`; they are never faked.

**Live status: UNVERIFIED for every live provider.** No credentials
exist; none may be requested before the Final API Configuration Gate
(WO-MSP-0002 §12). Adapters are real implementations verified against
official-spec fixtures through Mock Transport (request construction,
pagination, parsing, rate limiting, retry/backoff, error
normalization). Live authentication and provider behaviour are verified
only at the Live Integration Gate.

## Contract surface

| Area | Contract |
|---|---|
| Capability discovery | `capabilities()` — full matrix, supported + explicit unsupported, intervals, notes |
| Authentication | adapter-internal; token cache + expiry; `require_configured()` refuses live calls without credentials |
| Instrument discovery | `list_instruments()` (`[]` when unconfigured/unavailable — never another provider's universe) |
| Instrument history | `instrument_history(id)` listing/delisting/transfer events |
| Historical / intraday bars | `fetch_bars(instrument, interval, day)`, `fetch_bars_range(...)` |
| Index bars | `fetch_index_bars(index_code, interval, day)` (`0001` KOSPI, `1001` KOSDAQ) |
| Market session | `market_session(day)`; weekday-rule fallback is labelled approximation |
| Fundamentals / disclosures | `fetch_financials`, `fetch_disclosures` (PIT by filing receipt) |
| Investor flow | `fetch_investor_flow` (individual/foreign/institution net buying) |
| Corporate actions | `fetch_corporate_actions` |
| Rate limit | `rate_limit_policy()` enforced by token-bucket limiter in transport |
| Health check | `health_check()` — no network call when unconfigured |
| Error normalization | `ProviderError` kinds: not_configured, auth, rate_limit, timeout, network, pagination, unsupported, invalid_response, provider_error; `retryable` drives backoff |

Transport (`transport.py`): adapters talk to `HttpTransport`
(production `HttpxTransport`, tests `MockTransport` with spec-shaped
fixtures + failure queues). `ProviderHttpClient` applies the rate
limiter and retry policy (exponential backoff, deterministic jitter,
`Retry-After` honoured).

## Capability matrix

| Capability | Mock | KIS | Kiwoom | KRX | OpenDART |
|---|---|---|---|---|---|
| Instrument master | ✓ synthetic | — (KRX scope) | ✓ ka10099 | ✓ base-info | ✓ corpCode (no market) |
| Instrument history | ✓ synthetic | — | — | — (snapshot diff) | — |
| Historical bars 1d/1w | ✓ | ✓ FHKST03010100 | ✓ ka10081/82 | ✓ bydd_trd (1w aggregated) | — |
| Intraday bars 1m/5m | ✓ | ✓ FHKST03010200/230 (5m aggregated) | ✓ ka10080 native | — | — |
| Index bars | ✓ synthetic | ✓ FHKUP03500100 | ✓ ka20006 | ✓ idx dd_trd | — |
| Market session | ✓ mock holidays | ✓ chk-holiday CTCA0903R | — weekday rule | — weekday rule | — |
| Fundamentals | ✓ synthetic | — | — | — | ✓ fnlttSinglAcntAll |
| Disclosures | ✓ synthetic | — | — | — | ✓ list.json |
| Investor flow | ✓ synthetic | ✓ FHKST01010900 | ✓ ka10059 | — | — |
| Corporate actions | ✓ synthetic | — | — | — | ✓ disclosure-derived (terms unparsed) |

## Per-provider notes

- **KIS** (`kis.py`): OAuth2 `POST /oauth2/tokenP`, token cached to
  expiry; real `openapi.koreainvestment.com:9443`, paper
  `openapivts.koreainvestment.com:29443` (`MSP_KIS_PAPER`). Daily bars
  paginate backwards over the 100-row cap; minute bars paginate by
  hour (today `FHKST03010200`, historical `FHKST03010230`). Raw prices
  requested (`FID_ORG_ADJ_PRC=1`). Rate policy 20 req/s real, 5 req/s
  paper (UNVERIFIED). Investor-flow amounts converted from million KRW.
- **Kiwoom** (`kiwoom.py`): OAuth2 `POST /oauth2/token`
  (`appkey`/`secretkey`), real `api.kiwoom.com`, mock
  `mockapi.kiwoom.com` (`MSP_KIWOOM_PAPER`). POST TRs with `api-id`
  header; continuation via `cont-yn`/`next-key` response headers with
  no-progress guard. Signed price strings parsed. Daily amount
  converted from million KRW. Rate policy 5 req/s (UNVERIFIED).
- **KRX** (`krx.py`): `AUTH_KEY` header, `basDd` parameter, whole-market
  day files cached per (endpoint, day) so universe collection costs one
  call per market-day. Per-service approval is required provider-side
  in addition to the key. Prior-day data publishes next morning;
  `available_ts` = next day 08:00 KST (point-in-time discipline).
  10,000 calls/day documented quota.
- **OpenDART** (`dart.py`): `crtfc_key` query auth; errors are HTTP 200
  with body `status` — always checked (`013` = no data = valid empty,
  `020` = daily limit 20,000). Financials keyed point-in-time by filing
  receipt date (`rcept_dt` via `list.json`), never by period end;
  `thstrm_amount` (period) used, not cumulative. CFS→OFS fallback on
  `013`. Corporate actions are disclosure-derived; terms unparsed.
- **Mock** (`mock.py`): deterministic seed (`MSP_MOCK_SEED`), scenarios
  normal/bull/bear/sideways/high_volatility/gap/volume_surge/halt/
  listing_delisting/missing_duplicate/revision/timeout/auth_failure/
  rate_limit/pagination_failure (`MSP_MOCK_SCENARIO`). Everything is
  labelled `data_kind=mock`; mock results are never real performance.

## Mock / Live isolation

Every bar/record carries `provider` and derived `data_kind`
(`mock`|`live`); storage keys include provider + dataset + revision;
datasets record provider/data_kind provenance; API responses carry
`provider`, `data_kind`, `dataset_id`, `revision` where applicable.
Mock and Live rows never share a dataset.
