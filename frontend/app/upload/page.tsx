"use client";

import { useState } from "react";
import { uploadDocument } from "@/lib/api";

export default function UploadPage() {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [issuer, setIssuer] = useState("Reserve Bank of India");
  const [docType, setDocType] = useState("MASTER_DIRECTION");
  const [sourceType, setSourceType] = useState("master_direction");
  const [status, setStatus] = useState("CURRENT");
  const [sourceUrl, setSourceUrl] = useState("");
  const [pubDate, setPubDate] = useState("");
  const [effectiveDate, setEffectiveDate] = useState("");
  const [version, setVersion] = useState("");
  const [enableOcr, setEnableOcr] = useState(true);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");

  const handleSourceTypeChange = (st: string) => {
    setSourceType(st);
    const map: Record<string, string> = {
      master_direction: "MASTER_DIRECTION",
      circular: "CIRCULAR",
      amendment: "AMENDMENT",
      sebi_circular: "SEBI_CIRCULAR",
      brochure: "BROCHURE",
      poster: "POSTER",
      annual_report: "ANNUAL_REPORT",
      policy: "POLICY_DOCUMENT",
      product_terms: "PRODUCT_TERMS",
    };
    if (map[st]) setDocType(map[st]);
    if (st === "brochure" || st === "poster" || st === "annual_report") {
      setStatus("GUIDANCE");
    } else if (status === "GUIDANCE") {
      setStatus("CURRENT");
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) { setError("Please select a PDF or poster image file"); return; }
    if (!title) { setError("Please enter a document title"); return; }

    setLoading(true);
    setError("");
    setResult(null);

    const formData = new FormData();
    formData.append("file", file);
    formData.append("title", title);
    formData.append("issuer", issuer);
    formData.append("document_type", docType);
    formData.append("source_type", sourceType);
    formData.append("status", status);
    formData.append("enable_ocr", String(enableOcr));
    if (sourceUrl) formData.append("source_url", sourceUrl);
    if (pubDate) formData.append("publication_date", pubDate);
    if (effectiveDate) formData.append("effective_date", effectiveDate);
    if (version) formData.append("version", version);

    try {
      const res = await uploadDocument(formData);
      if (res.detail) {
        setError(String(res.detail));
      } else if (res.errors && res.errors.length > 0) {
        setError(res.errors.join("; "));
      } else {
        setResult(res);
      }
    } catch {
      setError("Upload failed. Check if the backend is running.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="p-8 max-w-2xl">
      <div className="mb-8">
        <h1 className="text-3xl font-black mb-2">
          <span className="gradient-text">Upload RBI Document</span>
        </h1>
        <p style={{ color: "#94a3b8" }}>
          Ingest Master Directions, circulars, financial literacy brochures, or poster images with automatic OCR fallback.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="glass-card p-8 space-y-5">
        <div>
          <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>
            PDF or Poster Image *
          </label>
          <div
            className="border-2 border-dashed rounded-xl p-8 text-center cursor-pointer transition-all"
            style={{ borderColor: file ? "#6366f1" : "rgba(99, 102, 241, 0.3)" }}
            onClick={() => document.getElementById("file-input")?.click()}
          >
            <input
              id="file-input"
              type="file"
              accept=".pdf,.png,.jpg,.jpeg,.webp,.tif,.tiff,.txt"
              className="hidden"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
            />
            {file ? (
              <div>
                <p className="text-2xl mb-2">◫</p>
                <p className="font-semibold text-white">{file.name}</p>
                <p className="text-sm" style={{ color: "#64748b" }}>
                  {(file.size / 1024).toFixed(1)} KB
                </p>
              </div>
            ) : (
              <div>
                <p className="text-4xl mb-3" style={{ color: "#6366f1" }}>⬆</p>
                <p className="font-semibold text-white">Drop PDF or poster image here</p>
                <p className="text-sm mt-1" style={{ color: "#64748b" }}>
                  Supports PDF, PNG, JPG, WEBP, TIF (OCR fallback enabled)
                </p>
              </div>
            )}
          </div>
        </div>

        <div>
          <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Document Title *</label>
          <input
            className="search-input w-full px-4 py-3"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g. RBI Master Direction – Know Your Customer (KYC)"
          />
        </div>

        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Source Type *</label>
            <select
              className="search-input w-full px-4 py-3"
              value={sourceType}
              onChange={(e) => handleSourceTypeChange(e.target.value)}
            >
              <option value="master_direction">master_direction (Binding)</option>
              <option value="circular">circular (Binding)</option>
              <option value="amendment">amendment (Binding)</option>
              <option value="sebi_circular">sebi_circular (Binding)</option>
              <option value="policy">policy (Binding)</option>
              <option value="product_terms">product_terms (Binding)</option>
              <option value="brochure">brochure (Non-binding guidance)</option>
              <option value="poster">poster (Non-binding guidance)</option>
              <option value="annual_report">annual_report (Non-binding guidance)</option>
            </select>
          </div>
          <div>
            <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Status</label>
            <select
              className="search-input w-full px-4 py-3"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              {["CURRENT", "AMENDED", "PARTIALLY_SUPERSEDED", "SUPERSEDED", "GUIDANCE", "HISTORICAL", "UNKNOWN"].map((o) => (
                <option key={o} value={o}>{o}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Issuer</label>
            <input
              className="search-input w-full px-4 py-3"
              value={issuer}
              onChange={(e) => setIssuer(e.target.value)}
            />
          </div>
          <div>
            <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Reference / Version</label>
            <input
              className="search-input w-full px-4 py-3"
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              placeholder="e.g. RBI/2024-25/18"
            />
          </div>
        </div>

        <div>
          <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Official Source URL</label>
          <input
            className="search-input w-full px-4 py-3"
            value={sourceUrl}
            onChange={(e) => setSourceUrl(e.target.value)}
            placeholder="https://www.rbi.org.in/..."
          />
        </div>

        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Publication Date</label>
            <input
              type="date"
              className="search-input w-full px-4 py-3"
              value={pubDate}
              onChange={(e) => setPubDate(e.target.value)}
            />
          </div>
          <div>
            <label className="block text-sm font-semibold mb-2" style={{ color: "#94a3b8" }}>Effective Date</label>
            <input
              type="date"
              className="search-input w-full px-4 py-3"
              value={effectiveDate}
              onChange={(e) => setEffectiveDate(e.target.value)}
            />
          </div>
        </div>

        <label className="flex items-center gap-2 text-sm cursor-pointer" style={{ color: "#94a3b8" }}>
          <input
            type="checkbox"
            checked={enableOcr}
            onChange={(e) => setEnableOcr(e.target.checked)}
            className="accent-indigo-500"
          />
          Enable Tesseract OCR fallback for scanned brochures / posters
        </label>

        {error && (
          <div className="rounded-lg p-4" style={{ background: "rgba(239, 68, 68, 0.1)", border: "1px solid rgba(239, 68, 68, 0.3)" }}>
            <p className="text-sm font-semibold text-red-400">{error}</p>
          </div>
        )}

        <button type="submit" className="btn-primary w-full py-3 text-base" disabled={loading}>
          {loading ? "Extracting & Indexing…" : "Upload & Ingest Document"}
        </button>
      </form>

      {result && (
        <div className="mt-6 glass-card p-6 animate-fade-in-up">
          <div className="flex items-center gap-3 mb-4">
            <span className="text-2xl">✓</span>
            <h2 className="text-lg font-bold text-green-400">
              {result.was_duplicate ? "Duplicate Detected — Skipped" : "Ingestion Complete"}
            </h2>
          </div>
          <div className="grid grid-cols-2 gap-3 text-sm">
            <div>
              <p style={{ color: "#64748b" }}>Source Type / Binding</p>
              <p className="font-semibold text-white">{String(result.source_type)} · {String(result.binding_status)}</p>
            </div>
            <div>
              <p style={{ color: "#64748b" }}>Extraction Method</p>
              <p className="font-semibold text-cyan-400">{String(result.extraction_method)}</p>
            </div>
            <div>
              <p style={{ color: "#64748b" }}>Sections / Chunks</p>
              <p className="font-bold text-indigo-400">{String(result.sections_created)} / {String(result.chunks_created)}</p>
            </div>
            <div>
              <p style={{ color: "#64748b" }}>Elapsed</p>
              <p className="font-bold text-cyan-400">{Number(result.elapsed_seconds).toFixed(2)}s</p>
            </div>
          </div>
          <a href={`/documents/${result.document_id}`} className="btn-secondary mt-4 inline-block">
            View Document →
          </a>
        </div>
      )}
    </div>
  );
}
