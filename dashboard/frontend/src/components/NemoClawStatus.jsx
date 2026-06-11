import { useMemo } from "react";

function timeAgo(iso) {
  const ms = Date.now() - new Date(iso).getTime();
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h`;
  return `${Math.floor(h / 24)}d`;
}

export default function NemoClawStatus({
  status,
  logs,
  onTestBlock,
  compact = false,
}) {
  const grouped = useMemo(() => {
    if (!status) return { network: [], filesystem: [], trade: [] };
    return {
      network: status.rules.filter((r) => r.kind === "network"),
      filesystem: status.rules.filter((r) => r.kind === "filesystem"),
      trade: status.rules.filter((r) => r.kind === "trade"),
    };
  }, [status]);

  return (
    <div className="panel flex flex-col h-full">
      <div className="panel-header gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="live-dot shrink-0" />
          <span className="shrink-0">OpenClaw</span>
          <span className="text-dim text-xs font-normal truncate hidden sm:inline">
            {status?.policy || "—"}
          </span>
        </div>
        <button onClick={onTestBlock} className="btn-ghost btn-sm shrink-0">
          Simulate block
        </button>
      </div>

      <div className="panel-body grid grid-cols-3 gap-2 border-b border-line">
        <Counter
          label="Allowed today"
          value={status?.allowed_today ?? 0}
          tone="green"
        />
        <Counter
          label="Blocked today"
          value={status?.blocked_today ?? 0}
          tone="red"
        />
        <Counter
          label="Uptime"
          value={status ? fmtUptime(status.uptime_seconds) : "—"}
          tone="amber"
        />
      </div>

      {!compact && (
        <div className="border-b border-line p-4 grid grid-cols-1 md:grid-cols-3 gap-4">
          <RuleColumn title="Network" rules={grouped.network} />
          <RuleColumn title="Filesystem" rules={grouped.filesystem} />
          <RuleColumn title="Trade" rules={grouped.trade} />
        </div>
      )}

      <div className="px-4 py-2.5 border-b border-line flex items-center justify-between text-xs text-dim">
        <span>Audit feed</span>
        <span className="live-dot" />
      </div>

      <div className="overflow-auto flex-1 min-h-0">
        <table className="w-full text-sm">
          <tbody>
            {logs.map((e) => (
              <tr key={e.id} className="border-b border-line align-top">
                <td className="px-3 py-2 w-[52px] text-dim num text-xs">
                  {timeAgo(e.time)}
                </td>
                <td className="px-2 py-2 w-[72px]">
                  <span className={e.allowed ? "chip-green" : "chip-red"}>
                    {e.allowed ? "Allow" : "Block"}
                  </span>
                </td>
                <td className="px-2 py-2">
                  <div className="text-text text-sm">{e.target}</div>
                  <div className="text-xs text-dim num">{e.action}</div>
                </td>
              </tr>
            ))}
            {logs.length === 0 && (
              <tr>
                <td colSpan={3} className="px-3 py-8 text-center text-dim">
                  No audit entries yet
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Counter({ label, value, tone }) {
  const c =
    tone === "green" ? "text-green" : tone === "red" ? "text-red" : "text-amber";
  return (
    <div className="border border-line rounded-lg p-3 bg-panel2/60">
      <div className="text-xs text-dim">{label}</div>
      <div className={`text-2xl font-semibold num mt-0.5 ${c}`}>{value}</div>
    </div>
  );
}

function RuleColumn({ title, rules }) {
  return (
    <div>
      <div className="text-xs text-dim mb-2 font-medium">{title}</div>
      <ul className="space-y-1.5">
        {rules.map((r, i) => {
          const deny = r.rule.startsWith("DENY");
          return (
            <li key={i} className="text-xs flex items-start gap-2">
              <span className={deny ? "chip-red" : "chip-green"}>
                {deny ? "Deny" : "Allow"}
              </span>
              <span className="text-text/90 break-all flex-1">{r.value}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function fmtUptime(s) {
  if (s == null) return "—";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}
