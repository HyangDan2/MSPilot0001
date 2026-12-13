import { useState } from "react";
import { api } from "../api";
import { errText } from "../format";

/** Admin login (password only). The session cookie is HttpOnly; the
 *  password value is cleared after every submit and never stored. */
export function Login({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password || busy) return;
    setBusy(true);
    setErr("");
    try {
      await api.login(password);
      setPassword("");
      onDone();
    } catch (ex) {
      setPassword("");
      setErr(errText(ex));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <div className="card login-card">
        <h2>▦ MSPilot Quant Server</h2>
        <p className="muted">
          Admin authentication is required. Sign in with the admin password
          set in Settings.
        </p>
        <form onSubmit={submit}>
          <input
            type="password"
            autoFocus
            autoComplete="current-password"
            placeholder="Admin password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {err && <div className="err">{err}</div>}
          <button className="primary" type="submit" disabled={busy || !password}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
        <p className="muted" style={{ marginTop: 10 }}>
          Session is an HttpOnly cookie; nothing is stored in browser storage.
        </p>
      </div>
    </div>
  );
}
