import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "GeoLocate AI — Find Street (Piloto Teresina, PI)",
  description:
    "Geolocalização visual em nível de rua e edifício com DINOv2, SigLIP, FAISS, PostGIS e Qwen3-VL.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pt-BR" className="dark">
      <body className="min-h-screen bg-canvas text-slate-100 antialiased">{children}</body>
    </html>
  );
}
