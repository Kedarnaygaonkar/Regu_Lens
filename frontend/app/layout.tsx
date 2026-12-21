import type { Metadata } from "next";
import "./globals.css";
import { Sidebar } from "@/components/Sidebar";

export const metadata: Metadata = {
  title: "ReguLens — Regulatory Intelligence",
  description:
    "Version-Aware Regulatory Intelligence & Retrieval System for Reserve Bank of India (RBI) Master Directions, circulars, financial literacy brochures, and posters.",
  keywords: ["RBI", "regulatory", "compliance", "RAG", "India", "banking", "KYC"],
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="bg-gray-950 text-gray-100 min-h-screen font-sans antialiased">
        <div className="flex min-h-screen">
          <Sidebar />
          <main className="flex-1 ml-64 min-h-screen overflow-auto">{children}</main>
        </div>
      </body>
    </html>
  );
}
