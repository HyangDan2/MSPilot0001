# API Configuration Guide — MSPilot0001

> Status: prepared for the **Final API Configuration Gate** (after the R1.0 RC).
> Provider adapters are implemented against the official specifications, but
> **live behaviour is UNVERIFIED** until real credentials exist and the Live
> Integration Gate has run. Nothing in this document is a claim that any
> provider connection has been tested live.

## 1. Purpose and gate timing

MSPilot0001 is Mock-first: every feature works end-to-end on the built-in Mock provider with no credentials at all. Real providers are configured **once, at the Final API Configuration Gate**, after the R1.0 release candidate is accepted. Before that gate:

- Do not enter real credentials anywhere.
- Do not request credentials from the PO in chat, issues, or reports.
- `live_verified` stays `false` for every provider.

At the gate, the PO personally obtains credentials from each provider (§4–§7) and enters them **only** in the MSPilot Settings UI (§8), where they are stored in the server-side encrypted vault. Credentials must never appear in chat, GitHub, logs, screenshots, or reports.

### Hard rule: no order execution, ever

MSPilot uses **quotation / market-data / disclosure APIs only**. It contains no real-account order execution, and configuring a provider must not be treated as enabling trading. Where a provider issues one credential that technically could also place orders (KIS, Kiwoom), MSPilot simply never calls order endpoints. Prefer paper (모의투자) credentials first (§4.5, §5.5); if real-environment credentials are used for quotations, the account ID field in Settings is optional and not needed for quotation features — leave it empty unless a future work order says otherwise.

## 2. Summary

| Provider | Credentials | Required? | Cost | Paper env |
|---|---|---|---|---|
| KIS — 한국투자증권 Open API (KIS Developers) | App Key + App Secret (per environment); account ID optional | Optional (one of KIS/Kiwoom suffices for quotations) | No separate API fee reported; brokerage account required (UNVERIFIED, §4.4) | Yes, separate keys |
| Kiwoom — 키움증권 REST API | App Key + Secret Key (per account/environment); IP registration | Optional (alternative to KIS) | No separate API fee confirmed in official terms; account required (UNVERIFIED, §5.4) | Yes, separate keys |
| KRX — 한국거래소 Data Marketplace OPEN API | Single auth key (인증키) + per-service usage approval | Optional; recommended for official daily data | Free tier reported (UNVERIFIED, §6.4) | No (daily data only) |
| OpenDART — 금융감독원 전자공시 Open API | Single 40-character auth key (인증키) | Optional; needed for live disclosures/financials | Free | No |

No provider is mandatory. With none configured, MSPilot remains fully functional on Mock data, clearly labelled as Mock. Each provider unlocks only its own data domain (§3); configuring one does not substitute for another except KIS ↔ Kiwoom, which overlap on quotations.

## 3. What each provider unlocks

| Capability | Mock | KIS | Kiwoom | KRX | OpenDART |
|---|---|---|---|---|---|
| Instrument master / listing info | Synthetic | Live | Live | Live (종목기본정보) | — |
| Daily bars (OHLCV history) | Synthetic | Live | Live | Live (일별매매정보, end-of-day) | — |
| Intraday / minute bars | Synthetic | Live | Live | — | — |
| Current price / order book snapshot | Synthetic | Live | Live | — (no intraday) | — |
| Indices (KOSPI/KOSDAQ series) | Synthetic | Live | Live | Live (일별시세정보) | — |
| Investor flow (투자자별 매매) | Synthetic | Live (where spec provides) | Live (where spec provides) | Limited / UNVERIFIED | — |
| Disclosures (공시) | Synthetic | — | — | — | Live |
| Financial statements | Synthetic | — | — | — | Live |
| Corporate actions | Synthetic | Partial / UNVERIFIED | Partial / UNVERIFIED | Partial / UNVERIFIED | Partial (via filings) |

"Live" means "the adapter targets this capability against the official spec"; it does **not** mean live-verified. Exact field coverage per capability is confirmed only at the Live Integration Gate. Anything not listed stays on Mock or is shown as unavailable — MSPilot never silently substitutes Mock data for a configured live provider.

## 4. KIS — 한국투자증권 Open API (KIS Developers)

Official portal: https://apiportal.koreainvestment.com/

### 4.1 Credentials

- **App Key** and **App Secret** — required pair, issued per account and
per environment (paper keys ≠ real keys).
- **Account ID** (계좌번호 앞 8자리 + 상품코드 2자리) — **optional** in
MSPilot; not needed for quotations. Leave empty.
- Access tokens are obtained by the server from the key pair; the PO never
handles tokens.

### 4.2 Issuance procedure

Menu names below are as reported by secondary walkthroughs of the portal (UNVERIFIED against the live portal; confirm on screen at the gate):

1. Open a 한국투자증권 brokerage account and register an ID, if not done.
2. For paper first (recommended): apply for 모의투자 (paper trading) via
the KIS homepage/MTS (트레이딩 → 모의투자) so a paper account exists before applying for API keys. (UNVERIFIED menu path.)
3. Go to the KIS Developers portal above and choose **API신청**
(API application).
4. Complete identity verification (certificate login + mobile phone
verification) and agree to the terms/privacy notices.
5. **Select the account the keys will be bound to** — choose the
**모의투자 (paper) account** for the first configuration. Selecting a real account issues real-environment keys.
6. On completion, App Key and App Secret are issued immediately; retrieve
them from the 신청정보 (application info) screen (values may be copy-button only, not displayed — UNVERIFIED).
7. Paste them directly into the MSPilot Settings UI (§8). Do not save them
in files, notes, or chat.

Reported validity: 1 year from application, renewable from 30 days before expiry; renewal re-issues the key pair (UNVERIFIED — secondary source).

### 4.3 Permissions / scopes

KIS does not appear to offer a quotation-only scope separate from trading for the same key pair (UNVERIFIED). Therefore:

- Request/accept only the standard Open API service for the chosen account;
do not apply for additional products (overseas, futures/options) that MSPilot does not use.
- **Explicitly not requested/used:** order placement, order amendment/
cancellation, balance-driven trading automation. MSPilot never calls order endpoints regardless of what the key could do.
- Paper keys are the strongest safeguard: even a hypothetical misuse could
only touch the paper account.

### 4.4 Costs and account requirements

- A 한국투자증권 account is required to apply.
- Secondary sources quoting KIS notices report **no separate API usage
fee** for the default throughput, and paper trading is free; trading commissions (irrelevant to MSPilot, which never orders) would follow the account's normal rates. Treat "free" as UNVERIFIED until confirmed on the portal at application time.
- Corporate use of quotation data may require a separate market-data
contract (e.g. with Koscom); personal use for one's own investment purposes is the reported free scope (UNVERIFIED).

### 4.5 Paper vs real environment

- Separate hosts and separate key pairs (reported in secondary sources;
confirm in the official spec at the gate — UNVERIFIED):
  - Real: `openapi.koreainvestment.com:9443`
  - Paper (모의투자): `openapivts.koreainvestment.com:29443`
- In Settings, select the environment that matches the keys. A paper key
against the real host (or vice versa) fails authentication.
- Paper may not support every quotation TR; gaps are recorded at the Live
Integration Gate, not worked around silently.

### 4.6 Rate limits

UNVERIFIED (secondary sources quoting a 2026-04-20 KIS notice): default throughput ≈ **18 requests/second per real account key** and **1 request/second for paper**; exceeding it returns a throttling error (reported code `EGW00201`) rather than a charge. Token re-issuance is reported limited to once per minute. MSPilot's client-side limiter must be set at or below the confirmed values at the gate; do not raise limits based on this document alone.

### 4.7 Data terms

Reported portal wording (UNVERIFIED): quotation data may be used only by the account-holding individual for their own investment purposes and must not be provided to third parties. For MSPilot this means: private local server, single user, no redistribution, no public dashboard of KIS data, no committing collected data to a public repository. Confirm the current terms text during application and record any stricter clause in the gate report.

### 4.8 Rotation / revocation

- Renewal in the portal re-issues the pair (see §4.2); after renewing,
update Settings immediately — the old pair should be assumed invalid.
- To revoke: use the portal's service termination / key management
function, then delete the credential in Settings. Exact menu names UNVERIFIED; if not found, contact KIS support and treat the key as live until confirmed revoked.

### 4.9 If not configured

Quotations fall back to Kiwoom if configured, otherwise Mock. KRX still provides official end-of-day data; OpenDART is unaffected.

## 5. Kiwoom — 키움증권 REST API

Official portal host: `openapi.kiwoom.com` (note: not "apiportal"). Official terms (오픈 API 서비스 이용약관, revised 2026-06-01, effective 2026-07-02): https://download.kiwoom.com/deploy/AG001/pdf/AG001_110.pdf

### 5.1 Credentials

- **App Key** and **Secret Key** — required pair, issued per registered
account and per environment (paper ≠ real).
- **Registered source IP** — Kiwoom binds usage to pre-registered IPs
(reported; see §5.2). The MSPilot server's outbound IP must be registered; a changed IP breaks authentication until updated.
- **Account ID** — optional in MSPilot, not needed for quotations.

### 5.2 Issuance procedure

As reported by secondary walkthroughs (UNVERIFIED against the live portal; confirm on screen):

1. Open a 키움증권 account (domestic-stock trading account) if needed;
for paper first, apply for 모의투자 separately beforehand.
2. Log in at the portal host above with Kiwoom credentials/certificate.
3. **API 사용신청 → API 신청/해지**: agree to the Open API terms and
apply; status should show 등록 (registered).
4. **계좌 App Key 관리**: register the MSPilot server's public IP
(reported maximum 10 IPs — UNVERIFIED).
5. Register the account the keys will be bound to (choose the paper
account first). Skipping this reportedly yields "인증된 계좌가 없습니다" (no authenticated account).
6. Download the App Key / Secret Key. **Reported as downloadable only
once** — paste directly into Settings (§8); if lost, re-issue via renewal rather than searching for a copy.
7. Paper keys are issued separately through the paper (모의투자) path.

### 5.3 Permissions / scopes

As with KIS, no quotation-only scope is confirmed (UNVERIFIED); the same key pair could technically reach order APIs. MSPilot never calls them. Apply only for the standard REST API service; do not request overseas/ derivatives products MSPilot does not use. The official terms (Art. 5) require the customer to protect the app/secret keys, not lend or disclose them to third parties, and to use quotation data only for their own programs/personal work, never providing it to third parties.

### 5.4 Costs and account requirements

- A 키움증권 account is required.
- The official terms (Art. 10) address **trading commissions** only; no
separate API usage fee is stated in the terms text retrieved. Whether any fee applies is therefore UNVERIFIED — confirm on the portal. MSPilot never trades, so commissions should never arise.
- Paper trading is reported free for all customers (UNVERIFIED).

### 5.5 Paper vs real environment

Reported hosts (UNVERIFIED; confirm in official spec at the gate):

- Real: `https://api.kiwoom.com`
- Paper: `https://mockapi.kiwoom.com`

Keys are environment-specific; using a real key on the paper host (or vice versa) reportedly returns error `8031` (investment-type mismatch). A token issued for one IP used from another reportedly returns `8010`. Paper is reported to support KRX only (no NXT) — UNVERIFIED.

### 5.6 Rate limits

The official terms (Art. 11) state that call limits exist and are posted on the portal notices, without fixing numbers in the terms. Secondary reporting of Kiwoom FAQ/notices (UNVERIFIED, and subject to change): per-TR limits around **5 requests/second per token** for many quotation/ chart TRs, with some TRs temporarily reduced to 3/second from 2025/2026 notices, and account TRs at 1/second. Treat all numbers as UNVERIFIED; read the current per-TR limits in the portal API guide at the gate and configure MSPilot's limiter conservatively below them.

### 5.7 Data terms

Official terms Art. 5(3): quotation information may be used only for programs the customer directly uses / personal work, and must not be provided to third parties. Same practical consequences as §4.7: private local use only, no redistribution or public display. Corporate use reportedly requires a separate data contract (UNVERIFIED).

### 5.8 Rotation / revocation

- Re-issue/renewal via the portal's App Key management (reported;
UNVERIFIED menu names). Because download is one-time, rotation means issuing a new pair and updating Settings in the same sitting.
- Revoke via API 신청/해지 (apply/terminate) and/or removing the
registered account/IP, then delete the credential in Settings. If in doubt, contact Kiwoom support; assume the key is live until confirmed revoked.

### 5.9 If not configured

Quotations fall back to KIS if configured, otherwise Mock. No other capability is affected.

## 6. KRX — 한국거래소 Data Marketplace OPEN API

Official terms: https://openapi.krx.co.kr/contents/OPP/INFO/OPPINFO002.jsp Service list (주식 category example): https://openapi.krx.co.kr/contents/OPP/USES/service/OPPUSES002_S1.cmd

### 6.1 Credentials

- **Single auth key (인증키)**, sent as the `AUTH_KEY` header (reported;
adapter already implements per spec).
- **Per-service usage approval**: the key alone is not enough — each API
service MSPilot uses must be individually applied for and approved (활용신청). A valid key without service approval reportedly returns 401 "Unauthorized API Call", distinct from an invalid key.
- No account ID, no brokerage account.

### 6.2 Issuance procedure

Per the official terms and secondary walkthroughs:

1. Register as a Data Marketplace member (individual: identity
verification or social login — UNVERIFIED detail) and log in.
2. Agree to the OPEN API terms and apply for an auth key (인증키 신청);
wait for administrator approval. Approval duration UNVERIFIED.
3. In the service list, find each API MSPilot needs and submit a usage
application (API 활용신청) per service, selecting period and purpose (e.g. 개인연구 / personal research). Wait for approval per service.
4. Enter the key in Settings (§8) only after approvals complete;
otherwise the connection test will show an auth error that is really a pending-approval state (see §9).

Services MSPilot is expected to request (confirm against the adapter at the gate): 유가증권/코스닥 일별매매정보 (daily trading info), 유가증권/코스닥 종목기본정보 (instrument basics), KOSPI/KOSDAQ 시리즈 일별시세정보 (index daily prices). Request only these; do not apply for derivatives/bond/commodity services MSPilot does not use.

### 6.3 Permissions / scopes

Scope = the set of approved services. There are no trading permissions in this API at all — it is end-of-day statistical data. Request the minimum list in §6.2.

### 6.4 Costs

Secondary sources describe the OPEN API as free; the official terms text retrieved does not state a fee. Cost = **UNVERIFIED (reported free)**. Separately, KRX sells paid data products outside this API; MSPilot does not use them. Confirm any fee notice during application.

### 6.5 Paper vs real

Not applicable. KRX OPEN API provides **end-of-day (T+1 style) daily data only** — no intraday prices, order book, or executions. Same-day queries before data publication return empty; that is expected behaviour, not an error.

### 6.6 Rate limits and validity (official terms)

From the official terms (effective 2025-12-26):

- **10,000 requests per day per key** (00:00–24:00); exceeding it may
suspend the service (Art. 8(4)).
- Usage period **1 year** from key issuance, extendable in 1-year units
on request before expiry (Art. 5(3)).
- A key unused for **12 months** may be deleted without prior notice
(Art. 8(5)).
- Service is in principle 24/7 (Art. 5(5)); KRX may restrict scope, hours,
or call counts (Art. 8(1)).

### 6.7 Data terms (official terms)

- Data obtained **must not be provided to third parties** (Art. 11(2));
violation can revoke approval and stop the service (Art. 11(4)).
- After the usage period ends or the contract terminates, previously
obtained information **must no longer be used** (Art. 11(3)). Practical consequence: keep the key renewed while MSPilot retains KRX-derived history, and if the contract ever ends, purge or stop using stored KRX data per the then-current terms.
- The auth key must not be transferred, gifted, or pledged (Art. 7(5));
manage it with due care (Art. 5(2)).
- Private local storage for personal research is the intended use;
redistribution (including publishing datasets) is prohibited.

### 6.8 Rotation / revocation

- Renewal: request extension before the 1-year expiry (Art. 5(3)).
Whether extension keeps the same key value is UNVERIFIED — if a new key is issued, update Settings immediately.
- Revocation: KRX can suspend/revoke for terms violations (Art. 8, 11).
Voluntary termination procedure UNVERIFIED; use the portal's key management or KRX support, then delete the credential in Settings.

### 6.9 If not configured

Daily bars/master/indices fall back to KIS/Kiwoom if configured, otherwise Mock. Losing KRX mainly loses the official exchange-published daily dataset and its cross-check value against broker data.

## 7. OpenDART — 금융감독원 전자공시 Open API

Official auth-key application page: https://opendart.fss.or.kr/uss/umt/EgovMberInsertView.do Official developer guide (example detail page): https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DE006&apiId=AE00079

### 7.1 Credentials

- **Single 40-character auth key (인증키)**, passed as `crtfc_key`
(official guide). No account, no secret pair, no IP registration for individuals (corporate applicants register a request IP — see §7.2).
- One key per person: the terms prohibit holding two or more IDs/keys
and letting third parties use the key (official application page).

### 7.2 Issuance procedure (official application page)

1. Open the application page above (인증키 신청/관리 → 인증키 신청).
There is no separate sign-up; the key application is the membership.
2. Agree to the Open API terms and privacy notice.
3. Choose **개인 (individual)** — recommended for MSPilot's private use.
Enter email/password, API usage environment and purpose.
4. Submit (등록). **Individuals: issued immediately** after application;
result is also emailed. (Corporate: business-registration documents issued within 1 year + request IP, approval in 1–2 business days.)
5. View the key under 인증키 신청/관리 → 오픈API 이용현황 and paste it
into Settings (§8).

### 7.3 Permissions / scopes

No scope selection: one key covers the OpenDART API set (disclosure search, company outline, financial statements, major-report details, etc.). There are no trading permissions. Apply as an individual for personal research use; do not apply as a corporation unless the PO's use actually changes.

### 7.4 Costs

No fee is stated on the official pages retrieved; OpenDART is a public disclosure service. Cost = **UNVERIFIED (reported free)** — confirm no fee notice appears during application.

### 7.5 Paper vs real

Not applicable; one production environment. Disclosure data is public filing data, available from 2015 onward per the official guide.

### 7.6 Rate limits

- Official guide message table: status `020` = request limit exceeded,
"generally" at **20,000 requests** (per day per key, as reported; the guide notes differently-configured limits may apply).
- Secondary reporting of the official FAQ (UNVERIFIED): the 20,000/day
limit is summed across all APIs for individuals; ≥1,000 requests/minute can block the source IP for 1 hour. MSPilot's scheduler must stay well below both; bulk backfills should be spread across days and cached.
- Note: OpenDART returns HTTP 200 with a `status` field even for key
errors (`010` unregistered key, `011` suspended key, `012` inaccessible IP) — the connection test interprets `status`, not HTTP code (see §9).

### 7.7 Data terms

Secondary reporting of the official FAQ (UNVERIFIED): disclosure data is public data under the Public Data Act and may be used/published within limits that do not infringe public interest or others' rights. Even so, MSPilot treats collected data as private local data by default; any future publication requires re-checking the current terms. The key itself must never be shared, and theft/third-party use must be reported to the FSS immediately per the terms (reported; UNVERIFIED article number).

### 7.8 Rotation / revocation

Reported official FAQ guidance (UNVERIFIED): there is no in-place re-issue; to get a new key, withdraw membership (마이페이지 → 탈퇴하기) and re-join, which permanently deletes the old key. Personal information is retained until withdrawal, with re-consent every 2 years; failing to re-consent deletes the membership (and thus the key) — calendar a reminder. After any re-issue, update Settings immediately.

### 7.9 If not configured

Live disclosures and financial statements are unavailable; MSPilot shows Mock disclosure/financial data (labelled) or "not configured" states. Price/quotation features are unaffected.

## 8. Entering credentials in the Settings UI

Generic procedure for every provider (exact labels may differ slightly; follow the on-screen text):

1. Obtain the credential from the provider portal (§4–§7) in the same
sitting. Keep the portal tab open; do not write the value down anywhere else.
2. Open MSPilot → **Settings → Providers** and select the provider.
3. Select the **environment** first where applicable (paper/모의투자 vs
real) — it must match the keys you obtained. Start with paper for KIS/Kiwoom.
4. Paste App Key / App Secret (or the single auth key for KRX/OpenDART).
Leave **Account ID empty** (optional, not needed for quotations).
5. Save. The value is sent to the server and stored in the encrypted
vault; the UI thereafter shows only a masked hint (e.g. last few characters) — a full secret is never displayed again.
6. Run **Connection test** (§9) and record only the resulting state
(never the credential) in the gate report.
7. Close the provider portal tab and clear the clipboard.

Rules:

- Enter credentials **only** via Settings. Never via chat, email, GitHub
issues/PRs, config files committed to git, screenshots, or reports.
- If a value was ever pasted anywhere else, treat it as leaked (§10).
- One provider at a time; test before moving to the next.
- Deleting a credential in Settings removes it from the vault and returns
the provider to `not_configured`; it does not revoke the key at the provider — do both when retiring a key (§4.8, §5.8, §6.8, §7.8).

## 9. Connection-test interpretation

| State | Meaning | Action |
|---|---|---|
| `not_configured` | No credential in the vault | Expected before the gate; Mock remains active |
| `auth_error` | Provider rejected the credential/token | Check environment match (paper vs real), key pair not swapped, Kiwoom IP registration, KRX per-service approval, OpenDART `status` 010/011; re-paste from portal; if still failing, re-issue |
| `rate_limited` | Provider throttling (e.g. KIS throttling error, OpenDART `020`, KRX daily cap) | Wait for the window to reset; lower MSPilot's limiter; do not retry in a tight loop |
| `ok` | A minimal read-only call succeeded | Record state + timestamp in the gate report |

Important: `ok` proves only that authentication and one read call worked at that moment. **`live_verified` remains `false`** until the Live Integration Gate verifies data correctness (fields, units, corporate actions, timezone/session handling) per capability. Do not report a provider as "verified" based on the connection test alone, and do not enable scheduled live collection before that gate unless the PO directs otherwise.

## 10. Security guidance

- **Storage:** server-side encrypted vault only; masked display; secrets
never returned to the browser after save, never logged.
- **Transport of values:** portal → clipboard → Settings, same sitting,
then clear clipboard. No intermediate files or messages.
- **Access:** the MSPilot server is private/local. Do not expose Settings
to the internet; if remote access is ever needed, it requires a separate security review (out of scope here).
- **Least privilege:** paper keys first; minimum KRX services; individual
(not corporate) OpenDART; no overseas/derivatives products; account ID left empty.
- **If leaked** (pasted in chat/issue, committed, screenshot shared):
  1. Revoke/re-issue at the provider immediately (§4.8, §5.8, §6.8,
§7.8) — assume the old value is compromised even if deleted later.
  2. Delete/update the credential in Settings.
  3. Check the provider portal for unexpected usage; for broker keys,
also check the account for unexpected activity via official channels.
  4. Record the incident (without the secret value) in the gate report.
- **Expiry calendar:** KIS ~1 year (UNVERIFIED), KRX 1 year (official),
OpenDART re-consent every 2 years (reported), Kiwoom per portal (UNVERIFIED). Set reminders 30 days ahead; an expired key surfaces as `auth_error`, not data loss.

## 11. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `auth_error` immediately after save (KIS/Kiwoom) | Paper key + real environment (or reverse); key/secret swapped; truncated paste | Match environment in Settings to the account the keys were issued for; re-copy from portal |
| Kiwoom `8010`-style error | Server IP not registered, or IP changed | Register current outbound IP in 계좌 App Key 관리 |
| Kiwoom `8031`-style error | Real/paper mismatch | Align key type and environment (§5.5) |
| KRX 401 with a fresh key | Per-service 활용신청 not yet approved | Wait for approval per service (§6.2); key approval ≠ service approval |
| KRX empty result for today | End-of-day data not yet published | Query the last completed trading day; expected behaviour |
| OpenDART `010` / `011` / `020` | Unregistered key / suspended key / daily limit | Re-check key in 오픈API 이용현황; wait out the limit; slow the scheduler |
| Works, then `auth_error` months later | Key expiry (KIS/KRX ~1 year) or OpenDART re-consent lapse | Renew/re-issue per §4.8/§6.8/§7.8; update Settings |
| `rate_limited` during backfill | Limiter above provider quota, or bulk job too aggressive | Lower concurrency; spread backfill; rely on cache/snapshots |
| Data looks wrong despite `ok` | Field/unit/session mismatch — exactly what the Live Integration Gate exists to catch | Keep `live_verified=false`; file findings; do not silently patch data |

## 12. Sources

Accessed 2026-12-13. Official sources first; secondary sources were used only where official pages were not retrievable, and every claim resting solely on them is marked UNVERIFIED above.

Official:

- KRX OPEN API terms (이용약관, effective 2025-12-26):
https://openapi.krx.co.kr/contents/OPP/INFO/OPPINFO002.jsp
- KRX OPEN API service list — 주식:
https://openapi.krx.co.kr/contents/OPP/USES/service/OPPUSES002_S1.cmd
- OpenDART auth-key application (인증키 신청):
https://opendart.fss.or.kr/uss/umt/EgovMberInsertView.do
- OpenDART developer guide detail (status codes, `crtfc_key`):
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DE006&apiId=AE00079
- Kiwoom Open API terms (오픈 API 서비스 이용약관, effective 2026-07-02):
https://download.kiwoom.com/deploy/AG001/pdf/AG001_110.pdf
- KIS Developers portal: https://apiportal.koreainvestment.com/
(portal pages themselves were not retrievable via search; issuance steps and limits above rest on the secondary sources below and are marked UNVERIFIED)

Secondary (walkthroughs/reporting; verify on the official portal):

- KIS issuance walkthrough: https://wikidocs.net/430900
- KIS key guide: https://algolab.co.kr/blog/kis-api-key-guide-30min
- Broker API fees (KIS no separate fee, rate-limit reporting):
https://algolab.co.kr/blog/broker-api-fees-cost-guide-2026
- Kiwoom REST key guide: https://algolab.co.kr/kiwoom-rest-key-guide
- Broker Open API comparison (Kiwoom limits, data-use clauses):
https://gaejang.com/learn/securities-open-api/
- KRX Open API walkthrough: https://brunch.co.kr/@9eec7057ec5d4d4/123
- KRX/OpenDART free-API overview:
https://gaejang.com/learn/where-to-find-market-data/
- OpenDART usage guide: https://gaejang.com/learn/opendart-api/
