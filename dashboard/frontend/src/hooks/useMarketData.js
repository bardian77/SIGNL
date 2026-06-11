import { useCallback, useEffect, useRef, useState } from "react";

const BASE = ""; // proxied to FastAPI via Vite

async function j(path, opts) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status} ${res.statusText}: ${body}`);
  }
  return res.json();
}

export function useMarketData(pollMs = 30000) {
  const [watchlist, setWatchlist] = useState([]);
  const [positions, setPositions] = useState([]);
  const [balance, setBalance] = useState(null);
  const [trades, setTrades] = useState([]);
  const [analysis, setAnalysis] = useState({});
  const [news, setNews] = useState({});
  const [nemoStatus, setNemoStatus] = useState(null);
  const [nemoLogs, setNemoLogs] = useState([]);
  const [autoEvents, setAutoEvents] = useState([]);
  const [autoToast, setAutoToast] = useState(null);
  const [selectedTicker, setSelectedTicker] = useState(null);
  const [lastUpdated, setLastUpdated] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  const selectedRef = useRef(selectedTicker);
  selectedRef.current = selectedTicker;
  // Track the highest auto-event id we've shown so we only toast new ones.
  const lastSeenAutoIdRef = useRef(0);

  const fetchAnalysis = useCallback(async (ticker) => {
    if (!ticker) return;
    try {
      const a = await j(`/api/analyze/${encodeURIComponent(ticker)}`);
      setAnalysis((prev) => ({ ...prev, [ticker]: a }));
    } catch (e) {
      console.warn("analyze failed", e);
    }
  }, []);

  const fetchNews = useCallback(async (ticker) => {
    if (!ticker) return;
    try {
      const n = await j(`/api/news/${encodeURIComponent(ticker)}`);
      setNews((prev) => ({ ...prev, [ticker]: n }));
    } catch (e) {
      console.warn("news failed", e);
    }
  }, []);

  const fetchAll = useCallback(async () => {
    try {
      const [wl, pos, bal, hist, st, logs, autos] = await Promise.all([
        j("/api/watchlist"),
        j("/api/positions"),
        j("/api/balance"),
        j("/api/trade-history"),
        j("/api/nemoclaw/status"),
        j("/api/nemoclaw/logs?limit=50"),
        j("/api/auto-events?limit=20"),
      ]);
      setWatchlist(wl.markets);
      setPositions(pos.positions);
      setBalance(bal);
      setTrades(hist.trades);
      setNemoStatus(st);
      setNemoLogs(logs.entries);
      setAutoEvents(autos.events);
      setLastUpdated(new Date());
      setError(null);

      // Surface any auto event newer than the last one we've already shown.
      // Events come back newest-first.
      const newest = autos.events[0];
      if (newest && newest.id > lastSeenAutoIdRef.current) {
        lastSeenAutoIdRef.current = newest.id;
        setAutoToast(newest);
      }

      // Auto-select first market on first load.
      if (!selectedRef.current && wl.markets.length > 0) {
        setSelectedTicker(wl.markets[0].ticker);
      }
      // Refresh analysis + news for the currently-selected ticker.
      if (selectedRef.current) {
        fetchAnalysis(selectedRef.current);
        fetchNews(selectedRef.current);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [fetchAnalysis, fetchNews]);

  useEffect(() => {
    fetchAll();
    const id = setInterval(fetchAll, pollMs);
    return () => clearInterval(id);
  }, [fetchAll, pollMs]);

  // Refetch detail when the selection changes.
  useEffect(() => {
    if (!selectedTicker) return;
    fetchAnalysis(selectedTicker);
    fetchNews(selectedTicker);
  }, [selectedTicker, fetchAnalysis, fetchNews]);

  const addMarket = async (ticker, mode = "AUTO") => {
    await j("/api/add", { method: "POST", body: JSON.stringify({ ticker, mode }) });
    await fetchAll();
  };
  const removeMarket = async (ticker) => {
    await j("/api/remove", { method: "POST", body: JSON.stringify({ ticker }) });
    if (selectedTicker === ticker) setSelectedTicker(null);
    await fetchAll();
  };
  const setMode = async (ticker, mode) => {
    await j("/api/set-mode", { method: "POST", body: JSON.stringify({ ticker, mode }) });
    await fetchAll();
  };
  const trade = async ({ ticker, side, contracts, price }) => {
    const res = await j("/api/trade", {
      method: "POST",
      body: JSON.stringify({ ticker, side, contracts, price }),
    });
    await fetchAll();
    return res;
  };
  const triggerTestBlock = async () => {
    await j("/api/nemoclaw/test-block", { method: "POST" });
    await fetchAll();
  };
  const sendChat = async (message, history) => {
    return j("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message, history }),
    });
  };

  const dismissAutoToast = useCallback(() => setAutoToast(null), []);

  return {
    watchlist,
    positions,
    balance,
    trades,
    analysis,
    news,
    nemoStatus,
    nemoLogs,
    autoEvents,
    autoToast,
    dismissAutoToast,
    selectedTicker,
    setSelectedTicker,
    lastUpdated,
    loading,
    error,
    fetchAll,
    addMarket,
    removeMarket,
    setMode,
    trade,
    triggerTestBlock,
    sendChat,
    fetchAnalysis,
    fetchNews,
  };
}
