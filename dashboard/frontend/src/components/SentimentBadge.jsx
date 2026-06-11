export function sentimentTone(label, score) {
  if (label === "BULLISH" || score >= 60) return "green";
  if (label === "BEARISH" || score <= 40) return "red";
  return "amber";
}

const CHIP = {
  green: "chip-green",
  red: "chip-red",
  amber: "chip-amber",
};

export default function SentimentBadge({ analysis }) {
  if (!analysis) {
    return <span className="chip-neutral">No data</span>;
  }
  const tone = sentimentTone(analysis.sentiment, analysis.score);
  return (
    <span className={CHIP[tone]}>
      <span className="num">{analysis.score}</span>
      <span>{capitalize(analysis.sentiment)}</span>
    </span>
  );
}

function capitalize(s) {
  if (!s) return s;
  return s[0].toUpperCase() + s.slice(1).toLowerCase();
}
