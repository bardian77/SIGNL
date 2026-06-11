/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx,ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "#0e1117",
        panel: "#161b22",
        panel2: "#1c2230",
        line: "#252b38",
        line2: "#323a4a",
        muted: "#6b7385",
        text: "#e8eaed",
        dim: "#9aa3b2",
        green: "#22c55e",
        greenDim: "#166534",
        greenSoft: "rgba(34,197,94,0.12)",
        red: "#f87171",
        redDim: "#7f1d1d",
        redSoft: "rgba(248,113,113,0.12)",
        amber: "#fbbf24",
        amberDim: "#854d0e",
        amberSoft: "rgba(251,191,36,0.12)",
        blue: "#60a5fa",
        blueSoft: "rgba(96,165,250,0.12)",
      },
      fontFamily: {
        mono: ['"JetBrains Mono"', "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
        sans: ['"Inter"', "ui-sans-serif", "system-ui", "sans-serif"],
      },
      boxShadow: {
        glow: "0 0 0 1px rgba(34,197,94,0.2), 0 0 24px rgba(34,197,94,0.12)",
        soft: "0 1px 2px rgba(0,0,0,0.3)",
      },
      borderRadius: {
        DEFAULT: "8px",
      },
    },
  },
  plugins: [],
};
