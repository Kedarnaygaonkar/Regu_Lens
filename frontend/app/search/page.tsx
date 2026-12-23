"use client";

import { useState } from "react";
import { search } from "@/lib/api";

interface ChunkResult {
  chunk_id: string;
  document_id: string;
  document_title?: string;
  doc_title?: string;
  source_type?: string;
  binding_status?: string;
  section_number?: string;
  section_title?: string;
  section_heading?: string;
  page_start?: number;
  text: string;
  document_status: string;
  hybrid_score?: number;
  vector_score?: number;
}

function StatusBadge({ status }: { status: string }) {
  const label = status.replace(/_/g, " ").toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase());
  return <span className={`badge status-${status.toLowerCase()}`}>{label}</span>;
}

export default function SearchPage() {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ChunkResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [latency, setLatency] = useState(0);
  const [asOf, setAsOf] = useState("");
  const [includeSuperseded, setIncludeSuperseded] = useState(false);
  const [sourceType, setSourceType] = useState("");
  const [searched, setSearched] = useState(false);

  const handleSearch = async (q: string = query) => {
    if (!q.trim()) return;
    setLoading(true);
    setSearched(true);
    try {
      const res = await search(q, 15, includeSuperseded, sourceType || undefined, asOf);
      setResults(res.results || []);
      setLatency(res.latency_ms || 0);
    } catch {
      setResults([]);
    } finally {
      setLoading(false);
    }
  };

  const EXAMPLE_QUERIES = [
    "Key Facts Statement APR validity",
    "penal charges no capitalization",
    "KYC periodic updation V-CIP",
    "unauthorised electronic transaction zero liability",
  ];

  return (
    <div className="p-8">
      <div className="mb-8">
        <h1 className="text-3xl font-black mb-2">
          <span className="gradient-text">Search Documents</span>
        </h1>
        <p style={{ color: "#94a3b8" }}>
          Find matching words and related topics in RBI and SEBI documents.
        </p>
      </div>

      <div className="flex gap-3 mb-4 flex-wrap">
        <input
          className="search-input flex-1 min-w-[260px] px-5 py-3.5 text-base"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Enter a word, topic, or question…"
          onKeyDown={(e) => e.key === "Enter" && handleSearch()}
        />
        <select
          className="search-input px-3 py-2 text-sm"
          value={sourceType}
          onChange={(e) => setSourceType(e.target.value)}
        >
          <option value="">All document types</option>
          <option value="master_direction">Master directions</option>
          <option value="circular">Circulars</option>
          <option value="brochure">Brochures</option>
          <option value="poster">Posters</option>
        </select>
        <label className="flex items-center gap-2 text-sm text-slate-300">
            As of <input type="date" className="search-input px-2 py-1" value={asOf} onChange={e => setAsOf(e.target.value)} />
          </label>
          <label className="flex items-center gap-2 text-sm cursor-pointer" style={{ color: "#94a3b8" }}>
          <input
            type="checkbox"
            checked={includeSuperseded}
            onChange={(e) => setIncludeSuperseded(e.target.checked)}
            className="accent-indigo-500"
          />
          Include older versions
        </label>
        <button className="btn-primary px-8" onClick={() => handleSearch()} disabled={loading}>
          {loading ? "Searching…" : "Search"}
        </button>
      </div>

      {!searched && (
        <div className="mb-8">
          <p className="text-xs uppercase tracking-widest mb-3" style={{ color: "#64748b" }}>
            Try a sample search
          </p>
          <div className="flex flex-wrap gap-2">
            {EXAMPLE_QUERIES.map((q) => (
              <button key={q} className="btn-secondary" onClick={() => { setQuery(q); handleSearch(q); }}>
                {q}
              </button>
            ))}
          </div>
        </div>
      )}

      {searched && !loading && (
        <div>
          <p className="text-sm mb-4" style={{ color: "#64748b" }}>
            Found {results.length} matches · {latency.toFixed(0)} ms
          </p>

          {results.length === 0 ? (
            <div className="glass-card p-12 text-center">
              <p className="text-4xl mb-3">◎</p>
              <p className="text-lg font-bold text-white mb-1">No results found</p>
              <p style={{ color: "#64748b" }}>Try different keywords or adjust filters</p>
            </div>
          ) : (
            <div className="space-y-4">
              {results.map((result, idx) => (
                <div key={result.chunk_id} className="glass-card p-5 animate-fade-in-up">
                  <div className="flex items-start justify-between mb-3">
                    <div className="flex-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <a href={`/documents/${result.document_id}`} className="font-semibold text-sm hover:underline" style={{ color: "#818cf8" }}>
                          {result.doc_title || result.document_title || result.document_id}
                        </a>
                        <StatusBadge status={result.document_status} />
                        {result.binding_status && (
                          <span className="badge" style={{ color: result.binding_status === "binding" ? "#06b6d4" : "#f59e0b", borderColor: "rgba(148,163,184,0.3)" }}>
                            {result.binding_status === "binding" ? "Binding rule" : "Non-binding guidance"}
                          </span>
                        )}
                      </div>
                      <p className="text-xs mt-1" style={{ color: "#64748b" }}>
                        {(result.source_type || "document").replace(/_/g, " ")}
                        {(result.section_heading || result.section_number) ? ` · ${result.section_heading || `§${result.section_number}`}` : ""}
                        {result.page_start ? ` · p.${result.page_start}` : ""}
                      </p>
                    </div>
                    <div className="text-right text-xs ml-4" style={{ color: "#64748b" }}>
                      <p className="font-bold" style={{ color: "#6366f1" }}>
                        {((result.hybrid_score || result.vector_score || 0) * 100).toFixed(1)}
                      </p>
                      <p>Score · result {idx + 1}</p>
                    </div>
                  </div>
                  <p className="text-sm leading-relaxed" style={{ color: "#cbd5e1" }}>
                    {result.text.substring(0, 400)}{result.text.length > 400 && "…"}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
