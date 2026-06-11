import { useEffect, useRef, useState } from "react";

const SUGGESTIONS = [
  "What's the policy?",
  "Analyze NVDA",
  "Buy BTC",
  "Show positions",
];

export default function OpenClawChat({ onSend }) {
  const [messages, setMessages] = useState([
    {
      role: "assistant",
      text:
        "Hi — I'm OpenClaw, your sandboxed trading copilot. Ask me to analyze a ticker, place a trade, or explain the policy. Every action I take is checked against the policy first.",
      time: new Date().toISOString(),
    },
  ]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const scrollRef = useRef(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({
      top: scrollRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [messages]);

  const send = async (text) => {
    const msg = (text ?? input).trim();
    if (!msg || busy) return;
    setInput("");
    setMessages((m) => [
      ...m,
      { role: "user", text: msg, time: new Date().toISOString() },
    ]);
    setBusy(true);
    try {
      const res = await onSend(msg, messages);
      setMessages((m) => [
        ...m,
        { role: "assistant", text: res.reply, time: res.time },
      ]);
    } catch (e) {
      setMessages((m) => [
        ...m,
        {
          role: "assistant",
          text: `Error: ${e.message || "unknown"}`,
          time: new Date().toISOString(),
          error: true,
        },
      ]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel flex flex-col h-full">
      <div className="panel-header">
        <div className="flex items-center gap-2">
          <span className="live-dot" />
          <span>Chat with OpenClaw</span>
        </div>
        <span className="text-xs text-dim font-normal">Sandboxed copilot</span>
      </div>

      <div ref={scrollRef} className="flex-1 min-h-0 overflow-auto p-3 space-y-3">
        {messages.map((m, i) => (
          <Bubble key={i} m={m} />
        ))}
        {busy && (
          <Bubble
            m={{
              role: "assistant",
              text: "Thinking…",
              time: new Date().toISOString(),
            }}
            dim
          />
        )}
      </div>

      <div className="px-3 py-2 border-t border-line flex flex-wrap gap-1.5">
        {SUGGESTIONS.map((s) => (
          <button
            key={s}
            onClick={() => send(s)}
            className="chip-neutral hover:text-text"
            disabled={busy}
          >
            {s}
          </button>
        ))}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
        className="border-t border-line p-3 flex items-center gap-2"
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask OpenClaw anything…"
          className="input flex-1"
          disabled={busy}
        />
        <button disabled={busy || !input.trim()} type="submit" className="btn-primary btn-sm">
          Send
        </button>
      </form>
    </div>
  );
}

function Bubble({ m, dim = false }) {
  const isUser = m.role === "user";
  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      <div
        className={`max-w-[88%] rounded-lg px-3.5 py-2.5 text-sm whitespace-pre-wrap leading-relaxed ${
          isUser
            ? "bg-blue/15 text-text"
            : m.error
            ? "bg-redSoft text-red"
            : "bg-panel2 text-text border border-line"
        } ${dim ? "opacity-60" : ""}`}
      >
        <div
          className={`text-xs mb-1 ${
            isUser ? "text-blue" : m.error ? "text-red" : "text-dim"
          }`}
        >
          {isUser ? "You" : "OpenClaw"}{" "}
          <span className="text-dim/70">
            ·{" "}
            {new Date(m.time).toLocaleTimeString([], {
              hour: "2-digit",
              minute: "2-digit",
            })}
          </span>
        </div>
        <div>{m.text}</div>
      </div>
    </div>
  );
}
