import { useState } from "react";
import { sentimentTone } from "./SentimentBadge.jsx";

export default function MarketCard({
  market,
  analysis,
  onTrade,
  onAnalyzeNow,
  onRemove,
}) {
  const [contracts, setContracts] = useState(10);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);

  if (!market) {
    return (
      <div className="panel h-full grid place-items-center text-dim text-sm">
        Select a market from the watchlist
      </div>
    );
  }

  const sentimentLabel = analysis?.sentiment || market.sentiment;
  const score = analysis?.score ?? market.sentiment_score;
  const action =
    analysis?.action || (score >= 60 ? "Buy YES" : score <= 40 ? "Buy NO" : "Hold");
  const confidence = analysis?.confidence;
  const reasoning = analysis?.reasoning;

  const tone = sentimentTone(sentimentLabel, score);
  const toneColor =
    tone === "green" ? "#22c55e" : tone === "red" ? "#f87171" : "#fbbf24";
  const toneText =
    tone === "green" ? "text-green" : tone === "red" ? "text-red" : "text-amber";
  const toneChip =
    tone === "green" ? "chip-green" : tone === "red" ? "chip-red" : "chip-amber";

  const submitTrade = async (s) => {
    setBusy(true);
    setMsg(null);
    try {
      const price = s === "YES" ? market.yes_price : market.no_price;
      await onTrade({ ticker: market.ticker, side: s, contracts, price });
      setMsg(`Filled ${s} ×${contracts} @ ${price.toFixed(2)}`);
    } catch (e) {
      setMsg(`Blocked · ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel flex flex-col h-full">
      <div className="panel-header">
        <div className="flex items-center gap-2 min-w-0">
          <span className="num text-text shrink-0">{market.ticker}</span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <span className={market.mode === "AUTO" ? "chip-green" : "chip-amber"}>
            {market.mode === "AUTO" ? "Auto" : "Manual"}
          </span>
          <button
            onClick={() => onRemove(market.ticker)}
            className="btn-ghost btn-sm"
            title="Remove from watchlist"
          >
            Remove
          </button>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-auto p-4 space-y-4">
        <div>
          <div className="text-sm text-text leading-snug">{market.title}</div>
          <div className="mt-1 text-xs text-dim">
            Volume <span className="num text-text">{market.volume.toLocaleString()}</span>
            <span className="mx-2">·</span>
            Closes <span className="num text-text">{market.close_date}</span>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-2">
          <PriceTile label="YES" value={market.yes_price} tone="green" />
          <PriceTile label="NO" value={market.no_price} tone="red" />
          <PriceTile
            label="Spread"
            value={market.yes_price - market.no_price}
            tone="amber"
            signed
          />
        </div>

        {/* Big sentiment block — the centerpiece */}
        <div className="panel">
          <div className="panel-header">
            <span>Sentiment</span>
            <button
              onClick={() => onAnalyzeNow(market.ticker)}
              className="btn-link"
            >
              Analyze now
            </button>
          </div>
          <div className="p-4 flex flex-col sm:flex-row sm:items-center gap-4">
            <div className="shrink-0 self-center sm:self-auto">
              <BigGauge score={score} color={toneColor} />
            </div>
            <div className="flex-1 min-w-0">
              <div className={`text-2xl font-semibold ${toneText} break-words`}>
                {capitalize(sentimentLabel)}
              </div>
              <div className="mt-1 text-xs text-dim flex flex-wrap gap-x-2 gap-y-1">
                <span>
                  Confidence{" "}
                  <span className="text-text num">
                    {confidence != null
                      ? `${(confidence * 100).toFixed(0)}%`
                      : "—"}
                  </span>
                </span>
                <span className="text-line2">·</span>
                <span>
                  Score <span className="text-text num">{score}</span>/100
                </span>
              </div>
              <div className="mt-3">
                <span
                  className={`inline-flex flex-wrap items-center gap-2 px-3 py-1.5 rounded-md font-medium ${toneChip}`}
                >
                  <span className="text-dim text-xs">Recommendation</span>
                  <span>{action}</span>
                </span>
              </div>
            </div>
          </div>
          {reasoning && (
            <div className="px-4 pb-4 -mt-1">
              <div className="text-xs text-dim mb-1.5">Why</div>
              <div className="text-sm text-text/90 leading-relaxed border-l-2 border-line2 pl-3">
                {reasoning}
              </div>
            </div>
          )}
        </div>

        {/* Compact manual trade */}
        <div className="panel">
          <div className="panel-header">
            <span>Place a trade</span>
            <span className="text-xs text-dim font-normal">
              Routed through OpenClaw
            </span>
          </div>
          <div className="p-4 space-y-3">
            <div className="flex items-center gap-3 flex-wrap">
              <label className="text-sm text-dim">Contracts</label>
              <input
                type="number"
                min={1}
                value={contracts}
                onChange={(e) => setContracts(parseInt(e.target.value || "0", 10))}
                className="input w-24 text-right"
              />
              <div className="text-xs text-dim ml-auto whitespace-nowrap">
                Est. cost{" "}
                <span className="text-text num">
                  ${(contracts * market.yes_price * 100).toFixed(2)}
                </span>{" "}
                / YES
              </div>
            </div>
            <div className="flex gap-2">
              <button
                disabled={busy}
                onClick={() => submitTrade("YES")}
                className="btn-soft-green flex-1"
              >
                Buy YES <span className="num text-dim">·</span>{" "}
                <span className="num">{market.yes_price.toFixed(2)}</span>
              </button>
              <button
                disabled={busy}
                onClick={() => submitTrade("NO")}
                className="btn-soft-red flex-1"
              >
                Buy NO <span className="num text-dim">·</span>{" "}
                <span className="num">{market.no_price.toFixed(2)}</span>
              </button>
            </div>
            {msg && (
              <div
                className={`text-sm ${
                  msg.startsWith("Blocked") ? "text-red" : "text-green"
                }`}
              >
                {msg}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function PriceTile({ label, value, tone, signed = false }) {
  const text =
    tone === "green" ? "text-green" : tone === "red" ? "text-red" : "text-amber";
  const v = signed
    ? `${value >= 0 ? "+" : ""}${value.toFixed(2)}`
    : value.toFixed(2);
  return (
    <div className="border border-line rounded-lg p-3 bg-panel2/60">
      <div className="text-xs text-dim">{label}</div>
      <div className={`text-2xl font-semibold num mt-0.5 ${text}`}>{v}</div>
    </div>
  );
}

function BigGauge({ score, color }) {
  const s = Math.max(0, Math.min(100, score));
  const r = 46;
  const c = 2 * Math.PI * r;
  const offset = c - (s / 100) * c;
  return (
    <div className="relative w-[124px] h-[124px] shrink-0">
      <svg viewBox="0 0 120 120" className="w-full h-full -rotate-90">
        <circle cx="60" cy="60" r={r} stroke="#252b38" strokeWidth="8" fill="none" />
        <circle
          cx="60"
          cy="60"
          r={r}
          stroke={color}
          strokeWidth="8"
          fill="none"
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={offset}
          style={{ transition: "stroke-dashoffset 700ms ease" }}
        />
      </svg>
      <div className="absolute inset-0 grid place-items-center">
        <div className="text-center">
          <div className="text-3xl font-semibold num leading-none" style={{ color }}>
            {s}
          </div>
          <div className="text-xs text-dim mt-1">/ 100</div>
        </div>
      </div>
    </div>
  );
}

function capitalize(s) {
  if (!s) return s;
  return s[0].toUpperCase() + s.slice(1).toLowerCase();
}
