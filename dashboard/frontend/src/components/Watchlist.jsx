import { useState } from "react";
import { sentimentTone } from "./SentimentBadge.jsx";

const TONE_TEXT = {
  green: "text-green",
  red: "text-red",
  amber: "text-amber",
};

export default function Watchlist({
  markets,
  selectedTicker,
  onSelect,
  onAdd,
  onSetMode,
}) {
  const [ticker, setTicker] = useState("");
  const [mode, setMode] = useState("AUTO");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const submit = async (e) => {
    e.preventDefault();
    if (!ticker.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      await onAdd(ticker.trim().toUpperCase(), mode);
      setTicker("");
    } catch (e) {
      setErr(e.message || "failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel flex flex-col h-full">
      <div className="panel-header">
        <span>Watchlist</span>
        <span className="label num">{markets.length} markets</span>
      </div>

      <div className="overflow-auto flex-1 min-h-0">
        <ul className="divide-y divide-line">
          {markets.map((m) => {
            const selected = m.ticker === selectedTicker;
            const tone = sentimentTone(m.sentiment, m.sentiment_score);
            return (
              <li
                key={m.ticker}
                onClick={() => onSelect(m.ticker)}
                className={`cursor-pointer transition-colors px-4 py-3 ${
                  selected ? "bg-panel2" : "hover:bg-panel2/60"
                }`}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className={`inline-block w-1.5 h-1.5 rounded-full shrink-0 ${
                      selected ? "bg-green shadow-[0_0_6px_#22c55e]" : "bg-line2"
                    }`}
                  />
                  <span className="num text-text truncate flex-1 min-w-0 text-sm">
                    {m.ticker}
                  </span>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      onSetMode(
                        m.ticker,
                        m.mode === "AUTO" ? "MANUAL" : "AUTO"
                      );
                    }}
                    className={`shrink-0 ${
                      m.mode === "AUTO" ? "chip-green" : "chip-amber"
                    }`}
                    title={`${m.mode} — click to switch`}
                  >
                    {m.mode === "AUTO" ? "Auto" : "Manual"}
                  </button>
                </div>
                <div className="mt-2 flex items-center justify-between gap-3 text-xs">
                  <span className="text-dim">
                    YES{" "}
                    <span className="num text-text">
                      {m.yes_price.toFixed(2)}
                    </span>
                  </span>
                  <span className={`num ${TONE_TEXT[tone]} whitespace-nowrap`}>
                    {m.sentiment_score} {m.sentiment?.toLowerCase()}
                  </span>
                  <span
                    className={`num whitespace-nowrap ${
                      m.pnl == null
                        ? "text-dim"
                        : m.pnl >= 0
                        ? "text-green"
                        : "text-red"
                    }`}
                  >
                    {m.pnl == null
                      ? "—"
                      : `${m.pnl >= 0 ? "+" : ""}${m.pnl.toFixed(2)}`}
                  </span>
                </div>
              </li>
            );
          })}
          {markets.length === 0 && (
            <li className="px-4 py-6 text-sm text-dim text-center">
              No markets yet — add a ticker below
            </li>
          )}
        </ul>
      </div>

      <form
        onSubmit={submit}
        className="border-t border-line p-3 flex items-center gap-2"
      >
        <input
          value={ticker}
          onChange={(e) => setTicker(e.target.value)}
          className="input flex-1 uppercase"
          placeholder="Add a ticker"
        />
        <button
          type="button"
          onClick={() => setMode(mode === "AUTO" ? "MANUAL" : "AUTO")}
          className={mode === "AUTO" ? "chip-green" : "chip-amber"}
          title="toggle mode"
        >
          {mode === "AUTO" ? "Auto" : "Manual"}
        </button>
        <button disabled={busy} className="btn-primary btn-sm" type="submit">
          {busy ? "…" : "Add"}
        </button>
      </form>
      {err && <div className="px-3 pb-2 text-red text-xs">{err}</div>}
    </div>
  );
}
