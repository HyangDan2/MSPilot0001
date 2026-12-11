export function Settings() {
  return (
    <div className="page">
      <div className="card">
        <h3>Settings</h3>
        <dl className="kv">
          <dt>Default provider</dt><dd>mock (B0.1)</dd>
          <dt>Collection schedule</dt><dd>Weekdays 16:00 KST (after KRX close)</dd>
          <dt>Data directory</dt><dd>MSP_DATA_DIR (default ./data, outside the repo)</dd>
          <dt>Backtest defaults</dt><dd>Fee 0.015% / side · slippage 5 bp · seed 42</dd>
          <dt>Retention (1m bars)</dt><dd>Open PO question — decide at TASK-02 / B0.2</dd>
          <dt>Real providers</dt><dd>Interface + config only in B0.1; B0.2 needs a PO decision</dd>
        </dl>
        <p className="muted">
          Settings are environment-driven (see .env.example). No credentials are stored in
          this repository. Changing a schedule requires editing the server environment and
          restarting the service.
        </p>
      </div>
    </div>
  );
}
