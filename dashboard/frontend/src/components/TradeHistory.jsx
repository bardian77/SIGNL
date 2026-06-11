import { useState } from "react";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "auto", label: "Auto" },
  { id: "manual", label: "Manual" },
];

export default function TradeHistory({ trades }) {
  const [filter, setFilter] = useState("all");
  const filtered = trades.filter((t) =>
    filter === "all" ? true : filter === "auto" ? t.source === "AUTO" : t.source === "MANUAL"
  );

  return (
    <div className="panel flex flex-col h-full">
      <div className="panel-header">
        <span>Trade history</span>
        <div className="flex items-center gap-1">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              onClick={() => setFilter(f.id)}
              className={filter === f.id ? "tab-active" : "tab"}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>
      <div className="overflow-auto flex-1 min-h-0">
        <table className="w-full text-sm">
          <thead className="text-xs text-dim sticky top-0 bg-panel">
            <tr className="border-b border-line">
              <th className="text-left font-medium px-3 py-2.5">Time</th>
              <th className="text-left font-medium px-2 py-2.5">Ticker</th>
              <th className="text-left font-medium px-2 py-2.5">Side</th>
              <th className="text-right font-medium px-2 py-2.5">Qty</th>
              <th className="text-right font-medium px-2 py-2.5">Price</th>
              <th className="text-left font-medium px-2 py-2.5">Source</th>
              <th className="text-left font-medium px-3 py-2.5">Reason</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 && (
              <tr>
                <td colSpan={7} className="px-3 py-8 text-center text-dim">
                  No trades
                </td>
              </tr>
            )}
            {filtered.map((t) => (
              <tr key={t.id} className="border-b border-line align-top">
                <td className="px-3 py-3 text-dim num whitespace-nowrap text-xs">
                  {new Date(t.time).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </td>
                <td className="px-2 py-3 num">{t.ticker}</td>
                <td className="px-2 py-3">
                  <span className={t.side === "YES" ? "chip-green" : "chip-red"}>
                    {t.side}
                  </span>
                </td>
                <td className="px-2 py-3 text-right num">{t.contracts}</td>
                <td className="px-2 py-3 text-right num">{t.price.toFixed(2)}</td>
                <td className="px-2 py-3">
                  <span className={t.source === "AUTO" ? "chip-green" : "chip-amber"}>
                    {t.source === "AUTO" ? "Auto" : "Manual"}
                  </span>
                </td>
                <td className="px-3 py-3 text-dim max-w-[260px] text-xs">
                  {t.reason}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
