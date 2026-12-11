import { useEffect, useState } from "react";
import { api, type Bar, type Instrument } from "../api";
import { CandleChart } from "../components/CandleChart";

export function Market() {
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [selected, setSelected] = useState("005930");
  const [interval, setInterval] = useState("1d");
  const [bars, setBars] = useState<Bar[]>([]);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.instruments().then(setInstruments).catch((e) => setErr(String(e)));
  }, []);

  useEffect(() => {
    setBars([]);
    api.bars(selected, interval, 500)
      .then((r) => setBars(r.bars))
      .catch((e) => setErr(String(e)));
  }, [selected, interval]);

  const inst = instruments.find((i) => i.instrument_id === selected);
  const last = bars[bars.length - 1];
  const prev = bars[bars.length - 2];
  const chg = last && prev ? ((last.close - prev.close) / prev.close) * 100 : 0;

  return (
    <div className="page">
      {err && <p className="err">{err}</p>}
      <div className="row">
        <select value={selected} onChange={(e) => setSelected(e.target.value)}>
          {instruments.map((i) => (
            <option key={i.instrument_id} value={i.instrument_id}>
              {i.instrument_id} {i.name}
            </option>
          ))}
        </select>
        {["1m", "5m", "1d"].map((iv) => (
          <button key={iv} className={interval === iv ? "primary" : ""} onClick={() => setInterval(iv)}>
            {iv}
          </button>
        ))}
        <span className="badge mock">Mock</span>
        {inst && <span className="muted">{inst.name} · {inst.market} · {inst.sector}</span>}
        {last && (
          <span>
            {last.close.toLocaleString("ko-KR")} <span className={chg >= 0 ? "up" : "down"}>{chg >= 0 ? "▲" : "▼"} {chg.toFixed(2)}%</span>
            <span className="muted"> · as of {last.bar_start.slice(0, 10)}</span>
          </span>
        )}
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        {bars.length === 0 ? (
          <p className="muted">No bars yet — collect data first (Data Manager → Collect).</p>
        ) : (
          <>
            <CandleChart bars={bars} height={360} />
            <p className="muted">Candles + volume · MA20 (amber) / MA60 (purple) · {bars.length} bars · data: Mock</p>
          </>
        )}
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Recent bars</h3>
        <table>
          <thead><tr><th>Bar start (UTC)</th><th className="num">Open</th><th className="num">High</th><th className="num">Low</th><th className="num">Close</th><th className="num">Volume</th></tr></thead>
          <tbody>
            {bars.slice(-10).reverse().map((b) => (
              <tr key={b.bar_start}>
                <td>{b.bar_start.slice(0, 19).replace("T", " ")}</td>
                <td className="num">{b.open.toLocaleString()}</td>
                <td className="num">{b.high.toLocaleString()}</td>
                <td className="num">{b.low.toLocaleString()}</td>
                <td className="num">{b.close.toLocaleString()}</td>
                <td className="num">{b.volume.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
