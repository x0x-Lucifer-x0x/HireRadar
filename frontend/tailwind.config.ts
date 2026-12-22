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
      fontFamily: { sans: ['"Instrument Sans Variable"', "ui-sans-serif", "system-ui", "sans-serif"] },
      boxShadow: {
        card: "0 1px 2px rgba(18,22,30,0.04)",
        pop: "0 12px 32px -8px rgba(18,22,30,0.18), 0 2px 6px rgba(18,22,30,0.06)",
      },
      borderRadius: { card: "10px" },
    },
  },
  plugins: [],
};
export default config;
