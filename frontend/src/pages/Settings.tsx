import { useEffect, useState } from "react";
import { api, type ProviderSettings } from "../api";
import { useApp } from "../context";
import { useLoad } from "../hooks";
import { errText, fmtTs } from "../format";
import { Card, Empty, ErrorBox, KindBadge, Kv, Loading, StateBadge } from "../components/ui";
import { Seg, useConvention } from "../components/viz";
import { setConvention, upDown } from "../visualization/core/theme";

const MOCK_SCENARIOS = [
  "normal", "bull", "bear", "sideways", "high_volatility", "gap",
  "volume_surge", "halt", "listing_delisting", "missing_duplicate",
  "revision", "timeout", "auth_failure", "rate_limit", "pagination_failure",
];

/** Settings (Stage 06): provider enable/capabilities/credentials,
 *  paper-live mode, rate limits, connection test, active provider,
 *  mock scenario/seed, admin password, auth status.
 *  Credentials are sent to the server only; inputs are cleared after
 *  submit and nothing secret is kept in browser storage. */
export function SettingsPage() {
  const { settings, refreshSettings, logout } = useApp();
  const convention = useConvention();
  const local = useLoad(() => api.settings());
  const data = local.data ?? settings;

  const [activeSel, setActiveSel] = useState("");
  const [scenario, setScenario] = useState("");
  const [seed, setSeed] = useState("");
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  useEffect(() => {
    if (data) {
      setActiveSel((s) => s || data.active_provider);
      setScenario((s) => s || data.mock.scenario);
      setSeed((s) => s || String(data.mock.seed));
    }
  }, [data]);

  const reloadAll = async () => {
    await Promise.all([local.reload(), refreshSettings()]);
  };

  const act = async (label: string, fn: () => Promise<string>) => {
    setBusy(label);
    setErr("");
    setMsg("");
    try {
      setMsg(await fn());
      await reloadAll();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };

  if (local.loading && !data) return <div className="page"><Loading /></div>;
  if (!data) {
    return (
      <div className="page">
        <ErrorBox error={local.error || "Settings unavailable."} onRetry={() => void local.reload()} />
      </div>
    );
  }

  const applyActive = () =>
    act("active", async () => {
      const r = await api.setActiveProvider(activeSel);
      return `Active provider is now ${r.active_provider} (${r.data_kind}).`;
    });

  const applyMock = () =>
    act("mock", async () => {
      const r = await api.setMock(scenario, Number(seed) || 0);
      return `Mock scenario "${r.scenario}" seed ${r.seed} saved. New collections use it.`;
    });

  const applyPassword = async () => {
    if (newPw !== confirmPw) {
      setErr("New password and confirmation do not match.");
      return;
    }
    if (newPw.length < 4) {
      setErr("New password is too short.");
      return;
    }
    const current = currentPw;
    const next = newPw;
    setCurrentPw("");
    setNewPw("");
    setConfirmPw("");
    await act("password", async () => {
      await api.setAdminPassword(data.auth_required ? current || undefined : undefined, next);
      return "Admin password saved. Authentication is now required; you may be asked to sign in again.";
    });
  };

  return (
    <div className="page stack" data-testid="page-settings">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Settings</strong>
        <KindBadge kind={data.data_kind} provider={data.active_provider} />
        <span className="badge gray">v{data.version}</span>
        <span className="muted">
          Server {data.server.host}:{data.server.port} · live providers are
          UNVERIFIED until the Final API Configuration Gate.
        </span>
        <span className="spacer" />
        <button onClick={() => void reloadAll()}>Refresh</button>
      </div>
      <ErrorBox error={local.error} onRetry={() => void local.reload()} />
      <ErrorBox error={err} />
      {msg && <div className="ok-box">{msg}</div>}

      <div className="grid c2">
        <Card title="Active provider" sub="Mock / Live switch">
          <div className="row">
            <select value={activeSel} onChange={(e) => setActiveSel(e.target.value)}>
              {data.providers.map((p) => (
                <option key={p.provider} value={p.provider}>
                  {p.provider} ({p.data_kind})
                  {p.enabled ? "" : " — disabled"}
                  {p.data_kind === "live" && !p.configured ? " — not configured" : ""}
                </option>
              ))}
            </select>
            <button className="primary" disabled={busy !== "" || activeSel === data.active_provider} onClick={() => void applyActive()}>
              {busy === "active" ? "Applying…" : "Apply"}
            </button>
          </div>
          <p className="muted">
            Current: <strong>{data.active_provider}</strong> ({data.data_kind}).
            Switching to a disabled or unconfigured live provider is rejected
            by the server. The toolbar badge always shows the active kind.
          </p>
        </Card>

        <Card title="Mock scenario" sub="synthetic data generator">
          <div className="row">
            <select value={scenario} onChange={(e) => setScenario(e.target.value)}>
              {MOCK_SCENARIOS.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
              {!MOCK_SCENARIOS.includes(scenario) && scenario && (
                <option value={scenario}>{scenario} (current)</option>
              )}
            </select>
            <label>
              Seed{" "}
              <input value={seed} onChange={(e) => setSeed(e.target.value)} inputMode="numeric" style={{ width: 80 }} />
            </label>
            <button className="primary" disabled={busy !== ""} onClick={() => void applyMock()}>
              {busy === "mock" ? "Saving…" : "Save"}
            </button>
          </div>
          <p className="muted">
            Current: {data.mock.scenario} · seed {data.mock.seed}. Applies to
            new mock collections; already-stored bars are unchanged.
          </p>
        </Card>

        <Card title="Admin authentication">
          <Kv
            items={[
              ["Auth required", data.auth_required ? "yes" : "no"],
              ["Signed in", data.authenticated ? "yes" : "no"],
            ]}
          />
          <div className="row" style={{ marginTop: 8 }}>
            {data.auth_required && (
              <input
                type="password"
                autoComplete="current-password"
                placeholder="Current password"
                value={currentPw}
                onChange={(e) => setCurrentPw(e.target.value)}
                style={{ width: 150 }}
              />
            )}
            <input
              type="password"
              autoComplete="new-password"
              placeholder={data.auth_required ? "New password" : "Set admin password"}
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              style={{ width: 150 }}
            />
            <input
              type="password"
              autoComplete="new-password"
              placeholder="Confirm new password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
              style={{ width: 150 }}
            />
            <button className="primary" disabled={busy !== "" || !newPw} onClick={() => void applyPassword()}>
              {busy === "password" ? "Saving…" : data.auth_required ? "Change password" : "Set password"}
            </button>
            {data.auth_required && data.authenticated && (
              <button disabled={busy !== ""} onClick={() => void logout()}>
                Logout
              </button>
            )}
          </div>
          <p className="muted">
            Password fields are cleared after submit and never stored in the
            browser. Session cookie is HttpOnly.
          </p>
        </Card>
      </div>

      <Card title="Display" sub="this browser only">
        <div className="row">
          <span className="muted">Up / down colours</span>
          <Seg
            label="up and down colour convention"
            value={convention}
            onChange={(c) => setConvention(c)}
            options={[
              { value: "kr", label: "Korean (up red)" },
              { value: "intl", label: "International (up green)" },
            ]}
          />
          <span className="badge" style={{ background: upDown(convention).up, color: "#fff" }}>▲ up</span>
          <span className="badge" style={{ background: upDown(convention).down, color: "#fff" }}>▼ down</span>
        </div>
        <p className="muted">Theme: HD²LAB light. Applies to every chart immediately; stored in this browser only (not a secret).</p>
      </Card>

      <Card title="Capability matrix" sub="as reported by each provider">
        <CapabilityMatrix providers={data.providers} />
      </Card>

      <div className="stack" data-testid="provider-accordion">
        {data.providers.map((p) => (
          <ProviderCard
            key={p.provider}
            provider={p}
            isActive={p.provider === data.active_provider}
            onChanged={reloadAll}
          />
        ))}
      </div>

      <Card title="Security">
        <p className="muted" style={{ margin: 0 }}>
          Provider credentials are stored server-side in encrypted storage
          (credential source shown per provider: vault / env / none) and are
          only ever displayed masked. They are never written to
          localStorage/sessionStorage, never echoed back by the API, and
          password inputs are cleared after every submit. Connection tests
          run only when you press the button. Live trading is not part of
          this system — paper accounts are virtual, and live data providers
          remain UNVERIFIED until credentials pass the Final API
          Configuration Gate.
        </p>
      </Card>
    </div>
  );
}

function ProviderCard({
  provider: p,
  isActive,
  onChanged,
}: {
  provider: ProviderSettings;
  isActive: boolean;
  onChanged: () => Promise<void>;
}) {
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [clear, setClear] = useState<Record<string, boolean>>({});
  const [rateDraft, setRateDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [test, setTest] = useState<any>(null);

  const act = async (label: string, fn: () => Promise<string | void>) => {
    setBusy(label);
    setErr("");
    setMsg("");
    try {
      const m = await fn();
      if (m) setMsg(m);
      await onChanged();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };

  const saveCredentials = () =>
    act("credentials", async () => {
      const fields: Record<string, string> = {};
      for (const f of p.fields) {
        const v = inputs[f.field] ?? "";
        if (v !== "") fields[f.field] = v;
        else if (clear[f.field]) fields[f.field] = ""; // empty string deletes
      }
      if (Object.keys(fields).length === 0) {
        throw new Error("Type a new value or tick Clear for a field first.");
      }
      // Clear the inputs before sending: secret values never linger in
      // the form after submit, success or failure.
      setInputs({});
      setClear({});
      await api.saveCredentials(p.provider, fields);
      return `Credentials for ${p.provider} saved (server-side, masked).`;
    });

  const deleteCredentials = () => {
    if (!window.confirm(`Delete all stored credentials for ${p.provider}?`)) return;
    void act("delete-credentials", async () => {
      await api.deleteCredentials(p.provider);
      setInputs({});
      setClear({});
      return `Credentials for ${p.provider} deleted.`;
    });
  };

  const runTest = async () => {
    setBusy("test");
    setErr("");
    setMsg("");
    setTest(null);
    try {
      const r = await api.testProvider(p.provider);
      setTest(r);
      if (!r.ok) setErr(`Connection test failed: ${r.state} — ${r.message}`);
      await onChanged();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };

  const rateValue = rateDraft ?? (p.rate_limit_rps === null ? "" : String(p.rate_limit_rps));

  return (
    <details className="diag provider-acc" open={isActive} data-testid={`provider-${p.provider}`}>
      <summary>
        <span className="row" style={{ display: "inline-flex" }}>
          <strong>{p.provider}</strong>
          {isActive && <span className="badge blue">active</span>}
          <KindBadge kind={p.data_kind} />
          <StateBadge state={p.health?.state} />
          <span className="muted">
            {p.enabled ? "enabled" : "disabled"} · {p.configured ? "configured" : "not configured"} · {p.live_verified ? "live verified" : "UNVERIFIED"} · credentials {p.credential_source}
          </span>
        </span>
      </summary>
      <Kv
        items={[
          ["Enabled", p.enabled ? "yes" : "no"],
          ["Configured", p.configured ? "yes" : "no"],
          ["Credential source", p.credential_source],
          ["Health", `${p.health?.state ?? "—"}${p.health?.message ? ` — ${p.health.message}` : ""}`],
          ["Live verified", p.live_verified ? "yes" : "no (UNVERIFIED)"],
          ...(p.paper_mode !== null
            ? [["Mode", p.paper_mode ? "paper (모의투자)" : "live (실전)"] as [string, string]]
            : []),
          [
            "Rate limit",
            `${p.rate_limit_rps !== null ? `${p.rate_limit_rps} rps (override)` : "default"}${
              p.rate_limit_default !== null ? ` · default ${p.rate_limit_default} rps` : ""
            }`,
          ],
        ]}
      />

      <div className="row" style={{ marginTop: 8 }}>
        <label>
          <input
            type="checkbox"
            checked={p.enabled}
            disabled={busy !== ""}
            onChange={(e) =>
              void act("enabled", async () => {
                await api.updateProvider(p.provider, { enabled: e.target.checked });
                return `${p.provider} ${e.target.checked ? "enabled" : "disabled"}.`;
              })
            }
          />
          Enabled
        </label>
        {p.paper_mode !== null && (
          <label>
            <input
              type="checkbox"
              checked={p.paper_mode}
              disabled={busy !== ""}
              onChange={(e) =>
                void act("paper", async () => {
                  await api.updateProvider(p.provider, { paper_mode: e.target.checked });
                  return `${p.provider} mode: ${e.target.checked ? "paper" : "live"}.`;
                })
              }
            />
            Paper mode (모의투자)
          </label>
        )}
        <button disabled={busy !== ""} onClick={() => void runTest()}>
          {busy === "test" ? "Testing…" : "Test connection"}
        </button>
      </div>
      {test && (
        <div className={test.ok ? "ok-box" : "error-box"}>
          Test {test.ok ? "OK" : "FAILED"} · {test.state} · {test.message} ·{" "}
          {fmtTs(test.checked_at)} · live_verified: {String(test.live_verified)}
        </div>
      )}

      <div className="row" style={{ marginTop: 8 }}>
        <label>
          Rate-limit override (rps){" "}
          <input
            value={rateValue}
            onChange={(e) => setRateDraft(e.target.value)}
            inputMode="decimal"
            placeholder={p.rate_limit_default !== null ? `default ${p.rate_limit_default}` : "none"}
            style={{ width: 110 }}
          />
        </label>
        <button
          disabled={busy !== "" || rateDraft === null}
          onClick={() =>
            void act("rate", async () => {
              const v = rateDraft === "" ? null : Number(rateDraft);
              if (v !== null && !(v > 0)) throw new Error("Rate limit must be a positive number, or empty to clear.");
              await api.updateProvider(p.provider, { rate_limit_rps: v });
              setRateDraft(null);
              return v === null
                ? `${p.provider} rate-limit override cleared.`
                : `${p.provider} rate limit set to ${v} rps.`;
            })
          }
        >
          Apply rate limit
        </button>
        <span className="muted">Empty = clear override.</span>
      </div>

      {p.fields.length > 0 ? (
        <>
          <h3 style={{ marginTop: 12 }}>Credentials</h3>
          {p.fields.map((f) => (
            <div className="cred-row" key={f.field}>
              <span>
                {f.label}
                <span className="muted"> ({f.field})</span>
              </span>
              <span className="row">
                <span className="masked">{f.set ? (f.masked ?? "••••") : "not set"}</span>
                <input
                  type={f.secret ? "password" : "text"}
                  autoComplete="off"
                  placeholder={f.set ? "type to replace" : "type to set"}
                  value={inputs[f.field] ?? ""}
                  onChange={(e) => setInputs((s) => ({ ...s, [f.field]: e.target.value }))}
                  style={{ width: 170 }}
                />
              </span>
              {f.set ? (
                <label>
                  <input
                    type="checkbox"
                    checked={!!clear[f.field]}
                    onChange={(e) => setClear((s) => ({ ...s, [f.field]: e.target.checked }))}
                  />
                  Clear
                </label>
              ) : (
                <span />
              )}
            </div>
          ))}
          <div className="row" style={{ marginTop: 8 }}>
            <button className="primary" disabled={busy !== ""} onClick={() => void saveCredentials()}>
              {busy === "credentials" ? "Saving…" : "Save credentials"}
            </button>
            <button className="danger" disabled={busy !== ""} onClick={deleteCredentials}>
              Delete all credentials
            </button>
            <span className="muted">Only typed fields are sent; values are cleared after save.</span>
          </div>
        </>
      ) : (
        <p className="muted" style={{ marginTop: 10 }}>
          No credential fields for this provider
          {p.provider === "mock" ? " — scenario/seed are configured above." : "."}
        </p>
      )}

      <h3 style={{ marginTop: 12 }}>Capabilities ({p.capabilities.filter((c) => c.supported).length}/{p.capabilities.length} supported)</h3>
      {p.capabilities.length === 0 ? (
        <Empty text="No capability matrix reported." />
      ) : (
        <div className="table-wrap" style={{ maxHeight: 220 }}>
          <table>
            <thead>
              <tr><th>Capability</th><th>Supported</th><th>Intervals</th><th>Notes</th></tr>
            </thead>
            <tbody>
              {p.capabilities.map((c) => (
                <tr key={c.capability}>
                  <td>{c.capability}</td>
                  <td>{c.supported ? "✓" : "—"}</td>
                  <td>{Array.isArray(c.intervals) ? c.intervals.join(", ") : (c.intervals ?? "—")}</td>
                  <td className="wrap">{c.notes ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {msg && <div className="ok-box">{msg}</div>}
      <ErrorBox error={err} />
    </details>
  );
}

function CapabilityMatrix({ providers }: { providers: ProviderSettings[] }) {
  const caps = [...new Set(providers.flatMap((p) => p.capabilities.map((c) => c.capability)))];
  if (!caps.length) return <Empty text="No capability matrix reported." />;
  return (
    <div className="table-wrap" style={{ maxHeight: 320 }}>
      <table data-testid="capability-matrix">
        <thead>
          <tr>
            <th>Capability</th>
            {providers.map((p) => (
              <th key={p.provider}>{p.provider}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {caps.map((cap) => (
            <tr key={cap}>
              <td>{cap}</td>
              {providers.map((p) => {
                const c = p.capabilities.find((x) => x.capability === cap);
                return (
                  <td key={p.provider} title={c?.notes ?? "not reported"}>
                    {c ? (c.supported ? `✓${Array.isArray(c.intervals) && c.intervals.length ? ` ${c.intervals.join(",")}` : ""}` : "✗") : "·"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted">✓ supported (intervals) · ✗ unsupported · · not reported</p>
    </div>
  );
}
