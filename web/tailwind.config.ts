import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#0a0e17",
        panel: "#111827",
        surface: "#1a2234",
        accent: "#38bdf8",
      },
    },
  },
  plugins: [],
};

export default config;
