function timeAgo(iso) {
  if (!iso) return "—";
  const ms = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(ms / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
}

function toneFor(label, score) {
  if (label === "BULLISH" || score >= 60) return "green";
  if (label === "BEARISH" || score <= 40) return "red";
  return "amber";
}

const TONE_CHIP = {
  green: "chip-green",
  red: "chip-red",
  amber: "chip-amber",
};

const TONE_HEX = {
  green: "#22c55e",
  red: "#f87171",
  amber: "#fbbf24",
};

export default function NewsPanel({ news, onRefresh, ticker }) {
  const items = news?.headlines || [];

  const summary =
    items.length === 0
      ? { bullish: 0, bearish: 0, neutral: 0 }
      : items.reduce(
          (acc, h) => {
            const t = toneFor(h.sentiment, h.sentiment_score);
            if (t === "green") acc.bullish += 1;
            else if (t === "red") acc.bearish += 1;
            else acc.neutral += 1;
            return acc;
          },
          { bullish: 0, bearish: 0, neutral: 0 }
        );

  return (
    <div className="panel flex flex-col h-full">
      <div className="panel-header">
        <div className="flex items-center gap-2 min-w-0">
          <span className="live-dot" />
          <span>News</span>
          {ticker && (
            <span className="num text-dim text-xs truncate">{ticker}</span>
          )}
        </div>
        <button onClick={onRefresh} className="btn-link">
          Refresh
        </button>
      </div>

      <div className="px-4 py-2 border-b border-line flex items-center justify-between gap-3 flex-wrap text-xs text-dim">
        <span className="flex items-center gap-3 flex-wrap">
          <span className="whitespace-nowrap">{items.length} headlines</span>
          {items.length > 0 && (
            <span className="flex items-center gap-2 whitespace-nowrap">
              <span className="text-green num">{summary.bullish}↑</span>
              <span className="text-amber num">{summary.neutral}·</span>
              <span className="text-red num">{summary.bearish}↓</span>
            </span>
          )}
        </span>
        <span className="whitespace-nowrap">
          {news ? `Updated ${timeAgo(news.fetched_at)}` : "—"}
        </span>
      </div>

      <div className="panel-body space-y-3 overflow-auto flex-1 min-h-0">
        {items.length === 0 && (
          <div className="text-sm text-dim">No headlines yet.</div>
        )}
        {items.map((h, i) => {
          const score =
            typeof h.sentiment_score === "number" ? h.sentiment_score : 50;
          const tone = toneFor(h.sentiment, score);
          return (
            <a
              key={i}
              href={h.url}
              target="_blank"
              rel="noreferrer"
              className="block border border-line rounded-lg p-3 hover:border-line2 bg-panel2/40 hover:bg-panel2 transition-colors"
            >
              <div className="flex items-center justify-between text-xs">
                <span className="text-text font-medium truncate pr-2">
                  {h.source || "Web"}
                </span>
                <span className="text-dim">{timeAgo(h.time)}</span>
              </div>
              <div className="text-sm text-text mt-1.5 leading-snug">
                {h.title}
              </div>
              <div className="mt-2 flex items-center gap-2">
                <SentimentBar score={score} tone={tone} />
                <span className={`${TONE_CHIP[tone]} text-xs`}>
                  <span className="num">{score}</span>
                  <span>{(h.sentiment || "NEUTRAL").toLowerCase()}</span>
                </span>
              </div>
            </a>
          );
        })}
      </div>
    </div>
  );
}

function SentimentBar({ score, tone }) {
  const pct = Math.max(0, Math.min(100, score));
  return (
    <div className="flex-1 h-1 bg-line rounded-full overflow-hidden">
      <div
        className="h-full rounded-full"
        style={{ width: `${pct}%`, background: TONE_HEX[tone] }}
      />
    </div>
  );
}
