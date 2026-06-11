import { useEffect } from "react";

const ACTION_CONFIG = {
  BUY: {
    headline: "Auto-trade executed",
    accent: "border-green/60 bg-greenSoft/70",
    accentText: "text-green",
    icon: "▲",
  },
  CLOSE: {
    headline: "Auto-exit executed",
    accent: "border-amber/60 bg-amberSoft/70",
    accentText: "text-amber",
    icon: "■",
  },
  SKIPPED: {
    headline: "Auto-trade skipped",
    accent: "border-line2 bg-panel2/90",
    accentText: "text-dim",
    icon: "○",
  },
};

export default function AutoTradeToast({ event, onDismiss }) {
  useEffect(() => {
    if (!event) return;
    const id = setTimeout(onDismiss, 9000);
    return () => clearTimeout(id);
  }, [event, onDismiss]);

  if (!event) return null;

  const cfg = ACTION_CONFIG[event.action] || ACTION_CONFIG.BUY;
  const priceDec = (event.price_cents / 100).toFixed(2);

  return (
    <div className="fixed top-4 right-4 z-50 max-w-md animate-[slideIn_240ms_ease-out]">
      <div
        className={`panel border-l-4 ${cfg.accent} shadow-lg shadow-black/40 p-3 pr-4`}
      >
        <div className="flex items-start gap-3">
          <span className={`text-xl ${cfg.accentText} mt-0.5`}>{cfg.icon}</span>
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="chip-green text-[10px]">AUTO</span>
              <span className={`text-sm font-semibold ${cfg.accentText}`}>
                {cfg.headline}
              </span>
            </div>
            <div className="mt-1 text-sm text-text">
              <span className="font-medium">{event.action}</span>{" "}
              <span className="num">{event.contracts}</span>{" "}
              <span className="num text-dim">{event.ticker}</span>{" "}
              <span
                className={
                  event.side === "YES" ? "chip-green" : "chip-red"
                }
              >
                {event.side}
              </span>{" "}
              <span className="text-dim">@</span>{" "}
              <span className="num">{priceDec}</span>
            </div>
            <div className="mt-1 text-xs text-dim">
              Sentiment{" "}
              <span
                className={
                  event.sentiment === "BULLISH"
                    ? "text-green"
                    : event.sentiment === "BEARISH"
                    ? "text-red"
                    : "text-amber"
                }
              >
                {event.sentiment}
              </span>{" "}
              <span className="num">{event.score}</span>
              {event.cost != null && (
                <>
                  <span className="mx-1.5">·</span>
                  Cost{" "}
                  <span className="num text-text">
                    ${event.cost.toFixed(2)}
                  </span>
                </>
              )}
              {event.proceeds != null && (
                <>
                  <span className="mx-1.5">·</span>
                  Proceeds{" "}
                  <span className="num text-text">
                    ${event.proceeds.toFixed(2)}
                  </span>
                </>
              )}
            </div>
            {event.reason && (
              <div className="mt-1.5 text-xs text-text/80 leading-snug line-clamp-2">
                {event.reason}
              </div>
            )}
          </div>
          <button
            onClick={onDismiss}
            className="text-dim hover:text-text text-lg leading-none"
            title="Dismiss"
          >
            ×
          </button>
        </div>
      </div>
      <style>{`
        @keyframes slideIn {
          from { transform: translateX(20px); opacity: 0; }
          to   { transform: translateX(0); opacity: 1; }
        }
      `}</style>
    </div>
  );
}
