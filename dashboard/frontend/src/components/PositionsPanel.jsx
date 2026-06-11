export default function PositionsPanel({ positions, onClose }) {
  return (
    <div className="panel flex flex-col h-full">
      <div className="panel-header">
        <span>Positions</span>
        <span className="label num">{positions.length} open</span>
      </div>
      <div className="overflow-auto flex-1 min-h-0">
        <table className="w-full text-sm">
          <thead className="text-xs text-dim sticky top-0 bg-panel">
            <tr className="border-b border-line">
              <th className="text-left font-medium px-4 py-2.5">Ticker</th>
              <th className="text-left font-medium px-2 py-2.5">Side</th>
              <th className="text-right font-medium px-2 py-2.5">Qty</th>
              <th className="text-right font-medium px-2 py-2.5">Entry</th>
              <th className="text-right font-medium px-2 py-2.5">Now</th>
              <th className="text-right font-medium px-2 py-2.5">P&amp;L</th>
              <th className="px-3 py-2.5"></th>
            </tr>
          </thead>
          <tbody>
            {positions.length === 0 && (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-dim">
                  No open positions
                </td>
              </tr>
            )}
            {positions.map((p) => (
              <tr key={p.ticker} className="border-b border-line">
                <td className="px-4 py-3 num">{p.ticker}</td>
                <td className="px-2 py-3">
                  <span className={p.side === "YES" ? "chip-green" : "chip-red"}>
                    {p.side}
                  </span>
                </td>
                <td className="px-2 py-3 text-right num">{p.contracts}</td>
                <td className="px-2 py-3 text-right num text-dim">
                  {p.entry.toFixed(2)}
                </td>
                <td className="px-2 py-3 text-right num">{p.current.toFixed(2)}</td>
                <td
                  className={`px-2 py-3 text-right num ${
                    p.pnl >= 0 ? "text-green" : "text-red"
                  }`}
                >
                  {p.pnl >= 0 ? "+" : ""}
                  {p.pnl.toFixed(2)}
                </td>
                <td className="px-3 py-3 text-right">
                  <button
                    onClick={() => onClose?.(p.ticker)}
                    className="btn-link"
                  >
                    Close
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
