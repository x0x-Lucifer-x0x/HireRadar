import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        paper: "#F6F7F9",
        surface: "#FFFFFF",
        line: "#E4E7EC",
        ink: "#12161E",
        muted: "#5B6472",
        faint: "#8A93A1",
        pine: { DEFAULT: "#0E6B57", dark: "#0A5444", soft: "#E3F2EE" },
        amber: { DEFAULT: "#B45309", soft: "#FEF3C7" },
        rose: { DEFAULT: "#B42318", soft: "#FEE4E2" },
        sky: { DEFAULT: "#1D4ED8", soft: "#E6EEFF" },
      },
      fontFamily: {
        sans: [
          '"Instrument Sans Variable"',
          "ui-sans-serif",
          "system-ui",
          "sans-serif",
        ],
      },
      boxShadow: {
        card: "0 1px 2px rgba(18,22,30,0.04)",
        pop: "0 12px 32px -8px rgba(18,22,30,0.18), 0 2px 6px rgba(18,22,30,0.06)",
      },
      borderRadius: { card: "10px" },
      keyframes: {
        "card-in": {
          from: { opacity: "0", transform: "translateY(8px) scale(0.99)" },
          to: { opacity: "1", transform: "none" },
        },
        pop: {
          "0%": { transform: "scale(1)" },
          "40%": { transform: "scale(1.25)" },
          "100%": { transform: "scale(1)" },
        },
        "new-pulse": {
          "0%": { boxShadow: "0 0 0 0 rgba(14,107,87,0.45)" },
          "100%": { boxShadow: "0 0 0 8px rgba(14,107,87,0)" },
        },
        "fade-in": { from: { opacity: "0" }, to: { opacity: "1" } },
      },
      animation: {
        "card-in": "card-in 320ms cubic-bezier(0.22,1,0.36,1) both",
        pop: "pop 260ms ease-out",
        "new-pulse": "new-pulse 1.2s ease-out 2",
        "fade-in": "fade-in 200ms ease-out both",
      },
    },
  },
  plugins: [],
};
export default config;
