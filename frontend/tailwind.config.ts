import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        paper: "#F5F6F4",
        ink: "#14171C",
        line: "#DEDFDA",
        signal: {
          DEFAULT: "#2F6F5E",
          soft: "#DCEAE6",
          dim: "#1F4B3F",
        },
        warn: {
          DEFAULT: "#C97A2B",
          soft: "#F3E3CE",
        },
        alert: {
          DEFAULT: "#B44B3F",
          soft: "#F1DAD6",
        },
      },
      fontFamily: {
        display: ["var(--font-display)", "sans-serif"],
        body: ["var(--font-body)", "sans-serif"],
        mono: ["var(--font-mono)", "monospace"],
      },
      keyframes: {
        rise: {
          "0%": { transform: "scaleY(0.15)", opacity: "0.4" },
          "100%": { transform: "scaleY(1)", opacity: "1" },
        },
        fadeUp: {
          "0%": { opacity: "0", transform: "translateY(6px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
      },
      animation: {
        rise: "rise 0.5s cubic-bezier(0.22, 1, 0.36, 1) both",
        fadeUp: "fadeUp 0.4s ease-out both",
      },
    },
  },
  plugins: [],
};
export default config;
