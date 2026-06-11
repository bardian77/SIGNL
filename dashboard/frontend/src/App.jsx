import { useMemo, useState } from "react";
import { useMarketData } from "./hooks/useMarketData.js";
import Watchlist from "./components/Watchlist.jsx";
import MarketCard from "./components/MarketCard.jsx";
import NewsPanel from "./components/NewsPanel.jsx";
import PositionsPanel from "./components/PositionsPanel.jsx";
import TradeHistory from "./components/TradeHistory.jsx";
import NemoClawStatus from "./components/NemoClawStatus.jsx";
import OpenClawChat from "./components/OpenClawChat.jsx";
import AutoTradeToast from "./components/AutoTradeToast.jsx";

const TABS = [
  { id: "openclaw", label: "OpenClaw" },
  { id: "chat", label: "Chat" },
  { id: "positions", label: "Positions" },
  { id: "history", label: "History" },
];

export default function App() {
  const data = useMarketData(30000);
  const [tab, setTab] = useState("openclaw");

  const selectedMarket = useMemo(
    () => data.watchlist.find((m) => m.ticker === data.selectedTicker) || null,
    [data.watchlist, data.selectedTicker]
  );
  const selectedAnalysis = data.analysis[data.selectedTicker];
  const selectedNews = data.news[data.selectedTicker];

  return (
    <div className="min-h-screen md:h-screen flex flex-col md:overflow-hidden">
      <AutoTradeToast
        event={data.autoToast}
        onDismiss={data.dismissAutoToast}
      />
      <TopBar
        balance={data.balance}
        lastUpdated={data.lastUpdated}
        nemoStatus={data.nemoStatus}
        onRefresh={data.fetchAll}
        loading={data.loading}
      />

      {data.error && (
        <div className="bg-redSoft border-y border-redDim/50 text-red px-4 py-2 text-sm shrink-0">
          Backend error: {data.error} — is FastAPI running on :8000?
        </div>
      )}

      <div className="flex-1 grid grid-cols-12 auto-rows-min md:auto-rows-fr gap-4 p-4 md:min-h-0 md:overflow-hidden">
        <aside className="col-span-12 md:col-span-6 xl:col-span-3 min-h-[420px] md:min-h-0 md:h-full overflow-hidden">
          <Watchlist
            markets={data.watchlist}
            selectedTicker={data.selectedTicker}
            onSelect={data.setSelectedTicker}
            onAdd={data.addMarket}
            onRemove={data.removeMarket}
            onSetMode={data.setMode}
          />
        </aside>

        <main className="col-span-12 md:col-span-6 xl:col-span-3 min-h-[520px] md:min-h-0 md:h-full overflow-hidden">
          <MarketCard
            market={selectedMarket}
            analysis={selectedAnalysis}
            onTrade={data.trade}
            onAnalyzeNow={data.fetchAnalysis}
            onRemove={data.removeMarket}
          />
        </main>

        <section className="col-span-12 md:col-span-6 xl:col-span-3 min-h-[520px] md:min-h-0 md:h-full overflow-hidden">
          <NewsPanel
            news={selectedNews}
            ticker={data.selectedTicker}
            onRefresh={() => data.fetchNews(data.selectedTicker)}
          />
        </section>

        <section className="col-span-12 md:col-span-6 xl:col-span-3 min-h-[520px] md:min-h-0 md:h-full overflow-hidden flex flex-col">
          <div className="flex items-center gap-1 mb-3 bg-panel border border-line rounded-lg p-1 shrink-0">
            {TABS.map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`flex-1 ${tab === t.id ? "tab-active" : "tab"}`}
              >
                {t.label}
              </button>
            ))}
          </div>
          <div className="flex-1 min-h-0">
            {tab === "openclaw" && (
              <NemoClawStatus
                status={data.nemoStatus}
                logs={data.nemoLogs}
                onTestBlock={data.triggerTestBlock}
                compact
              />
            )}
            {tab === "chat" && <OpenClawChat onSend={data.sendChat} />}
            {tab === "positions" && (
              <PositionsPanel positions={data.positions} />
            )}
            {tab === "history" && <TradeHistory trades={data.trades} />}
          </div>
        </section>
      </div>

      <BottomBar nemoStatus={data.nemoStatus} balance={data.balance} />
    </div>
  );
}

function TopBar({ balance, lastUpdated, nemoStatus, onRefresh, loading }) {
  const active = nemoStatus?.active;
  const isDemo = balance?.demo;
  return (
    <header className="border-b border-line bg-panel/70 backdrop-blur sticky top-0 z-20">
      <div className="px-4 py-3 flex items-center gap-x-6 gap-y-2 flex-wrap">
        <div className="flex items-center gap-2.5 shrink-0">
          <Logo />
          <span className="text-lg font-semibold tracking-tight">signl</span>
          <span className="kbd hidden sm:inline-flex">Kalshi</span>
          {isDemo && <span className="chip-amber">Demo</span>}
        </div>

        <div className="flex-1 min-w-0" />

        <div className="flex items-center gap-5 shrink-0">
          <KPI
            label="Equity"
            value={balance ? `$${balance.equity.toFixed(2)}` : "—"}
            tone="green"
          />
          <KPI
            label="Cash"
            value={balance ? `$${balance.cash.toFixed(2)}` : "—"}
          />
          <KPI
            label="Held"
            value={balance ? `$${balance.held_value.toFixed(2)}` : "—"}
          />
        </div>

        <div className="hidden lg:block h-8 w-px bg-line shrink-0" />

        <div className="flex items-center gap-2 text-sm shrink-0">
          <span className={`live-dot ${!active && "!bg-red before:!bg-red"}`} />
          <span className={active ? "text-green" : "text-red"}>
            <span className="hidden md:inline">OpenClaw </span>
            {active ? "active" : "down"}
          </span>
        </div>

        <div className="hidden lg:block h-8 w-px bg-line shrink-0" />

        <div className="flex items-center gap-3 shrink-0">
          <div className="text-xs text-dim hidden sm:block">
            {lastUpdated
              ? `Updated ${lastUpdated.toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                })}`
              : loading
              ? "Loading…"
              : "—"}
          </div>
          <button onClick={onRefresh} className="btn-ghost btn-sm">
            Refresh
          </button>
        </div>
      </div>
    </header>
  );
}

function BottomBar({ nemoStatus, balance }) {
  return (
    <footer className="border-t border-line px-4 py-2 flex items-center justify-between flex-wrap gap-x-4 gap-y-1 text-xs text-dim">
      <div className="flex items-center gap-3 flex-wrap">
        <span>signl v0.1</span>
        <span className="hidden sm:inline">Policy: {nemoStatus?.policy || "—"}</span>
        <span className="text-green whitespace-nowrap">
          Allowed <span className="num">{nemoStatus?.allowed_today ?? 0}</span>
        </span>
        <span className="text-red whitespace-nowrap">
          Blocked <span className="num">{nemoStatus?.blocked_today ?? 0}</span>
        </span>
        {balance?.demo && (
          <span className="whitespace-nowrap">
            Wallet <span className="num text-text">${balance.cash.toFixed(2)}</span>
            <span className="mx-1 text-dim">/</span>
            <span className="num">${(balance.starting_cash ?? 500).toFixed(2)}</span>
            <span className="ml-1 text-amber">(demo)</span>
          </span>
        )}
      </div>
      <span className="whitespace-nowrap">Auto-refresh 30s</span>
    </footer>
  );
}

function KPI({ label, value, tone }) {
  const c =
    tone === "green"
      ? "text-green"
      : tone === "red"
      ? "text-red"
      : tone === "amber"
      ? "text-amber"
      : "text-text";
  return (
    <div className="leading-tight text-right">
      <div className="text-xs text-dim">{label}</div>
      <div className={`num text-base font-semibold ${c}`}>{value}</div>
    </div>
  );
}

function Logo() {
  return (
    <svg width="22" height="22" viewBox="0 0 64 64" aria-hidden>
      <rect width="64" height="64" rx="14" fill="#161b22" />
      <path
        d="M10 40 L22 30 L30 36 L42 20 L54 24"
        stroke="#22c55e"
        strokeWidth="4"
        fill="none"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="54" cy="24" r="3" fill="#22c55e" />
    </svg>
  );
}
