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
  metadata?: { scope?: string; origin?: string; references?: string[] };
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
  const [asOf, setAsOf] = useState("");
  const [filterType, setFilterType] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [relType, setRelType] = useState("AMENDS");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [evidenceText, setEvidenceText] = useState("");
  const [saving, setSaving] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [detectMsg, setDetectMsg] = useState("");
  const [resolved, setResolved] = useState<{ scope_notes?: string[]; operative_document?: { title: string; status: string }; is_superseded?: boolean; chain?: Array<{ document_id: string; title: string; status: string }> } | null>(null);
  const [error, setError] = useState("");

  const loadData = async (type: string) => {
    const [d, r] = await Promise.all([
      fetchDocuments({ limit: 100 }).catch(() => ({ documents: [] })),
      fetchAllRelationships(type || undefined).catch(() => ({ relationships: [] })),
    ]);
    return { docs: d.documents || [], rels: r.relationships || [] };
  };

  const refresh = async () => {
    const next = await loadData(filterType);
    setDocs(next.docs);
    setRels(next.rels);
  };

  useEffect(() => {
    let active = true;
    void loadData(filterType).then(next => {
      if (active) { setDocs(next.docs); setRels(next.rels); }
    });
    return () => { active = false; };
  }, [filterType]);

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
      setResolved(null);
      await refresh();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to save relationship");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: string) => {
    await deleteRelationship(id);
    setResolved(null);
    await refresh();
  };

  const handleAutoDetect = async () => {
    setDetecting(true);
    setDetectMsg("");
    try {
      const res = await autoDetectRelationships();
      setDetectMsg(`Scanned ${res.documents_scanned} documents, added ${res.links_processed} link(s), including ${res.reviewed_links ?? 0} from the reviewed catalogue.`);
      setResolved(null);
      await refresh();
    } finally {
      setDetecting(false);
    }
  };

  const handleResolve = async (docId: string) => {
    if (!docId) return setResolved(null);
    const res = await resolveOperativeRule(docId, asOf);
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
          <label className="text-sm">As of <input className="search-input p-1" type="date" value={asOf}
            onChange={e => { setAsOf(e.target.value); setResolved(null); }} /></label>
          <select key={asOf}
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

      {resolved && !resolved.operative_document && <p role="status">No operative document found for this date.</p>}
      {resolved && resolved.operative_document && (
        <div className="glass-card p-4 mb-6" style={{ borderColor: "rgba(16,185,129,0.4)" }}>
          <p className="text-xs font-bold mb-1" style={{ color: "#10b981" }}>
            Operative Rule Resolution {resolved.is_superseded ? "(Original was SUPERSEDED)" : "(Operative on selected date)"}
          </p>
          <p className="text-sm text-white font-semibold">
            Operative: {resolved.operative_document.title} [{resolved.operative_document.status}]
          </p>
          {resolved.scope_notes?.map(note => <p className="text-sm mt-2 text-amber-200" key={note}>{note}</p>)}
          {resolved.chain && resolved.chain.length > 1 && (
            <p className="text-xs mt-1" style={{ color: "#94a3b8" }}>
              Chain: {resolved.chain.map((c) => c.title).join(" → ")}
            </p>
          )}
        </div>
      )}

      {/* Filter bar */}
      <div className="glass-card p-3 mb-4 flex gap-2 flex-wrap">
        {["", ...Object.keys(REL_TYPE_COLORS)].map((t) => (
          <button
            key={t || "all"}
            onClick={() => { setFilterType(t); }}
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
                      {" · "}{r.metadata?.origin === "reviewed" ? "Matched both PDF hashes" :
                        r.metadata?.origin === "identifier" ? "Identifier match · verify wording" : "Recorded relationship"}
                    </p>
                    {r.metadata?.scope && <p className="text-xs mt-2 text-amber-200">{r.metadata.scope}</p>}
                    {r.metadata?.origin === "reviewed" && (
                      <div className="text-xs mt-2 flex flex-wrap gap-3">
                        <span>Reviewed catalogue</span>
                        {r.metadata.references?.filter(url => /^https:\/\/(www\.)?rbi\.org\.in\//i.test(url)).map((url, i) =>
                          <a key={url} className="underline text-cyan-300" href={url} target="_blank" rel="noopener noreferrer">RBI source {i+1}</a>)}
                      </div>
                    )}
                    {r.evidence?.[0] && (
                      <p className="text-xs italic mt-2" style={{ color: "#94a3b8" }}>
                        {r.evidence[0]}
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
