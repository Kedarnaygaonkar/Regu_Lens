"use client";

import { useState, useEffect } from "react";
import {
  autoDetectRelationships,
  createRelationship,
  deleteRelationship,
  fetchAllRelationships,
  fetchDocuments,
  resolveOperativeRule,
} from "@/lib/api";

interface Doc {
  document_id: string;
  title: string;
  doc_title?: string;
  status: string;
  source_type?: string;
  binding_status?: string;
}

interface RelItem {
  relationship_id: string;
  source_document_id: string;
  target_document_id: string;
  relationship_type: string;
  confidence: number;
  effective_from?: string;
  evidence?: string[];
  source_info?: { document_id: string; title: string; status: string };
  target_info?: { document_id: string; title: string; status: string };
}

const REL_TYPE_COLORS: Record<string, string> = {
  SUPERSEDES: "#ef4444",
  AMENDS: "#f59e0b",
  PARTIALLY_AMENDS: "#f97316",
  CONSOLIDATES: "#8b5cf6",
  REPLACES: "#ec4899",
  CLARIFIES: "#06b6d4",
  REFERENCES: "#64748b",
};

export default function RelationshipsPage() {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [rels, setRels] = useState<RelItem[]>([]);
  const [filterType, setFilterType] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [relType, setRelType] = useState("AMENDS");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [evidenceText, setEvidenceText] = useState("");
  const [saving, setSaving] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [detectMsg, setDetectMsg] = useState("");
  const [resolved, setResolved] = useState<{ operative_document?: { title: string; status: string }; is_superseded?: boolean; chain?: Array<{ document_id: string; title: string; status: string }> } | null>(null);
  const [error, setError] = useState("");

  const loadData = async (type = filterType) => {
    const [d, r] = await Promise.all([
      fetchDocuments({ limit: 100 }).catch(() => ({ documents: [] })),
      fetchAllRelationships(type || undefined).catch(() => ({ relationships: [] })),
    ]);
    setDocs(d.documents || []);
    setRels(r.relationships || []);
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sourceId || !targetId) {
      setError("Please select both source and target documents.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      await createRelationship({
        source_document_id: sourceId,
        target_document_id: targetId,
        relationship_type: relType,
        effective_from: effectiveFrom || undefined,
        evidence: evidenceText.trim() ? [evidenceText.trim()] : [],
        confidence: 1.0,
      });
      setEvidenceText("");
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to save relationship");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: string) => {
    await deleteRelationship(id);
    await loadData();
  };

  const handleAutoDetect = async () => {
    setDetecting(true);
    setDetectMsg("");
    try {
      const res = await autoDetectRelationships();
      setDetectMsg(`Scanned ${res.documents_scanned} documents, processed ${res.links_processed} cross-document link(s).`);
      await loadData();
    } finally {
      setDetecting(false);
    }
  };

  const handleResolve = async (docId: string) => {
    if (!docId) return;
    const res = await resolveOperativeRule(docId);
    setResolved(res);
  };

  return (
    <div className="p-8">
      <div className="mb-8">
        <h1 className="text-3xl font-black mb-2">
          <span className="gradient-text">Supersession & Relationships</span>
        </h1>
        <p style={{ color: "#94a3b8" }}>
          Track <code>AMENDS</code>, <code>SUPERSEDES</code>, and <code>CLARIFIES</code> links with <code>effective_from</code> dates across RBI instruments.
        </p>
      </div>

      {/* Create link form */}
      <form onSubmit={handleCreate} className="glass-card p-6 mb-6 space-y-4">
        <h2 className="font-bold text-white">Add Relationship Link</h2>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="block text-xs font-semibold mb-1" style={{ color: "#94a3b8" }}>
              Source (Newer / Clarifying Document)
            </label>
            <select className="search-input w-full px-3 py-2 text-sm" value={sourceId} onChange={(e) => setSourceId(e.target.value)}>
              <option value="">Select source…</option>
              {docs.map((d) => (
                <option key={d.document_id} value={d.document_id}>
                  {d.doc_title || d.title}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-semibold mb-1" style={{ color: "#94a3b8" }}>
              Target (Older / Referenced Document)
            </label>
            <select className="search-input w-full px-3 py-2 text-sm" value={targetId} onChange={(e) => setTargetId(e.target.value)}>
              <option value="">Select target…</option>
              {docs.map((d) => (
                <option key={d.document_id} value={d.document_id}>
                  {d.doc_title || d.title}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="grid grid-cols-3 gap-4">
          <div>
            <label className="block text-xs font-semibold mb-1" style={{ color: "#94a3b8" }}>Relationship Type</label>
            <select className="search-input w-full px-3 py-2 text-sm" value={relType} onChange={(e) => setRelType(e.target.value)}>
              {["AMENDS", "SUPERSEDES", "CLARIFIES", "PARTIALLY_AMENDS", "CONSOLIDATES", "REPLACES", "REFERENCES"].map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-semibold mb-1" style={{ color: "#94a3b8" }}>Effective From</label>
            <input type="date" className="search-input w-full px-3 py-2 text-sm" value={effectiveFrom} onChange={(e) => setEffectiveFrom(e.target.value)} />
          </div>
          <div className="flex items-end">
            <button type="submit" className="btn-primary w-full py-2" disabled={saving}>
              {saving ? "Saving…" : "+ Add Link"}
            </button>
          </div>
        </div>
        <input
          className="search-input w-full px-3 py-2 text-sm"
          value={evidenceText}
          onChange={(e) => setEvidenceText(e.target.value)}
          placeholder="Optional evidence quote (e.g. 'In supersession of Master Direction dated...')"
        />
        {error && <p className="text-xs text-red-400">{error}</p>}
      </form>

      {/* Auto-detect & Operative Rule Resolver */}
      <div className="glass-card p-5 mb-6 flex items-center gap-3 flex-wrap">
        <button className="btn-secondary" onClick={handleAutoDetect} disabled={detecting}>
          {detecting ? "Scanning References…" : "Auto-Detect Cross-Doc Links"}
        </button>
        {detectMsg && <span className="text-xs text-cyan-300">{detectMsg}</span>}
        <div className="ml-auto flex items-center gap-2">
          <select
            className="search-input px-3 py-1.5 text-xs"
            onChange={(e) => handleResolve(e.target.value)}
            defaultValue=""
          >
            <option value="">Resolve operative rule for…</option>
            {docs.map((d) => (
              <option key={d.document_id} value={d.document_id}>
                {(d.doc_title || d.title).substring(0, 45)}
              </option>
            ))}
          </select>
        </div>
      </div>

      {resolved && resolved.operative_document && (
        <div className="glass-card p-4 mb-6" style={{ borderColor: "rgba(16,185,129,0.4)" }}>
          <p className="text-xs font-bold mb-1" style={{ color: "#10b981" }}>
            Operative Rule Resolution {resolved.is_superseded ? "(Original was SUPERSEDED)" : "(Currently operative)"}
          </p>
          <p className="text-sm text-white font-semibold">
            Operative: {resolved.operative_document.title} [{resolved.operative_document.status}]
          </p>
          {resolved.chain && resolved.chain.length > 1 && (
            <p className="text-xs mt-1" style={{ color: "#94a3b8" }}>
              Chain: {resolved.chain.map((c) => c.title).join(" → ")}
            </p>
          )}
        </div>
      )}

      {/* Filter bar */}
      <div className="glass-card p-3 mb-4 flex gap-2 flex-wrap">
        {["", "SUPERSEDES", "AMENDS", "CLARIFIES", "CONSOLIDATES"].map((t) => (
          <button
            key={t || "all"}
            onClick={() => { setFilterType(t); loadData(t); }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold ${
              filterType === t ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30" : "text-gray-400 hover:text-white"
            }`}
          >
            {t || "All Links"}
          </button>
        ))}
        <span className="ml-auto text-xs self-center" style={{ color: "#64748b" }}>
          {rels.length} links
        </span>
      </div>

      {/* Relationships list */}
      <div className="space-y-3">
        {rels.length === 0 ? (
          <div className="glass-card p-12 text-center">
            <p className="text-4xl mb-2">◇</p>
            <p style={{ color: "#64748b" }}>No relationships recorded yet. Add one above.</p>
          </div>
        ) : (
          rels.map((r) => {
            const color = REL_TYPE_COLORS[r.relationship_type] || "#64748b";
            return (
              <div key={r.relationship_id} className="glass-card p-5" style={{ borderColor: `${color}40` }}>
                <div className="flex items-center justify-between gap-4 flex-wrap">
                  <div className="flex-1">
                    <div className="flex items-center gap-2 flex-wrap text-sm">
                      <a href={`/documents/${r.source_document_id}`} className="font-bold text-white hover:underline">
                        {r.source_info?.title || r.source_document_id}
                      </a>
                      <span className="badge" style={{ color, background: `${color}18`, borderColor: `${color}40` }}>
                        {r.relationship_type}
                      </span>
                      <a href={`/documents/${r.target_document_id}`} className="font-bold text-cyan-300 hover:underline">
                        {r.target_info?.title || r.target_document_id}
                      </a>
                    </div>
                    <p className="text-xs mt-1" style={{ color: "#64748b" }}>
                      {r.effective_from
                        ? `effective_from: ${new Date(r.effective_from).toLocaleDateString("en-IN")}`
                        : "effective_from: unspecified"}
                      {" · "}confidence: {(r.confidence * 100).toFixed(0)}%
                    </p>
                    {r.evidence?.[0] && (
                      <p className="text-xs italic mt-2" style={{ color: "#94a3b8" }}>
                        &ldquo;{r.evidence[0]}&rdquo;
                      </p>
                    )}
                  </div>
                  <button
                    onClick={() => handleDelete(r.relationship_id)}
                    className="btn-secondary text-xs"
                    style={{ color: "#ef4444", borderColor: "rgba(239,68,68,0.35)" }}
                  >
                    Remove
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
