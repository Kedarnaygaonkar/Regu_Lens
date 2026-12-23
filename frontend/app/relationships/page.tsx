"use client";

import {diffWordsWithSpace} from "diff";
import { useState, useEffect } from "react";
import {
  autoDetectRelationships,
  compareDocuments,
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

interface CompareResult {
  summary_points?: string[];
  source_document: { document_id: string; title: string; status: string; binding_status?: string; extraction_method?: string; section_count: number; chunk_count: number };
  target_document: { document_id: string; title: string; status: string; binding_status?: string; extraction_method?: string; section_count: number; chunk_count: number };
  clause_diffs: Array<{
    topic: string;
    match_type: string;
    old_page?: number;
    new_page?: number;
    old_excerpt: string;
    new_excerpt: string;
    old_figures: string[];
    new_figures: string[];
  }>;
  added_headings: Array<{ section_number?: string; section_title?: string; page?: number }>;
  removed_headings: Array<{ section_number?: string; section_title?: string; page?: number }>;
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

const REL_TYPE_LABELS: Record<string, string> = {
  SUPERSEDES: "Replaces an earlier document",
  AMENDS: "Updates part of an earlier document",
  PARTIALLY_AMENDS: "Updates some sections of an earlier document",
  CONSOLIDATES: "Combines earlier documents",
  REPLACES: "Replaces another document",
  CLARIFIES: "Explains an earlier document",
  REFERENCES: "Refers to another document",
};

const REL_TYPE_SHORT_LABELS: Record<string, string> = {
  SUPERSEDES: "Replaces",
  AMENDS: "Updates",
  PARTIALLY_AMENDS: "Partly updates",
  CONSOLIDATES: "Combines",
  REPLACES: "Replaces",
  CLARIFIES: "Explains",
  REFERENCES: "Refers to",
};

function formatStatus(status: string) {
  return status.replace(/_/g, " ").toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatRelationship(type: string, short = false) {
  return (short ? REL_TYPE_SHORT_LABELS[type] : REL_TYPE_LABELS[type]) || formatStatus(type);
}

function formatBindingStatus(status?: string) {
  if (status === "binding") return "Binding rule";
  if (status === "guidance") return "Non-binding guidance";
  return status ? formatStatus(status) : "Authority not specified";
}

function formatMatchType(matchType: string) {
  if (matchType === "SECTION_HEADING") return "Same section title";
  if (matchType === "CONTENT_OVERLAP") return "Similar content";
  return formatStatus(matchType);
}

function usesOcr(document?: CompareResult["source_document"] | CompareResult["target_document"]) {
  return document?.extraction_method?.toLowerCase().includes("ocr") ?? false;
}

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
  const [comparison, setComparison] = useState<CompareResult | null>(null);
  const [comparing, setComparing] = useState(false);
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

  const handleCompare = async (srcId: string, tgtId: string) => {
    setError("");setComparison(null);setComparing(true);
    try {
      const res = await compareDocuments(srcId, tgtId);
      setComparison(res);
      requestAnimationFrame(()=>document.getElementById("compare-result")?.scrollIntoView());
    } catch {setError("Comparison unavailable for this pair.");
    } finally {
      setComparing(false);
    }
  };

  return (
    <div className="p-8">
      <div className="mb-8">
        <h1 className="text-3xl font-black mb-2">
          <span className="gradient-text">Document Relationships</span>
        </h1>
        <p style={{ color: "#94a3b8" }}>
          Link related rules to show when one document changes, replaces, or explains another.
        </p>
      </div>

      {/* Create link form */}
      <form onSubmit={handleCreate} className="glass-card p-6 mb-6 space-y-4">
        <h2 className="font-bold text-white">Link or compare documents</h2>
        <button type="button" className="smallAction" disabled={!sourceId||!targetId||sourceId===targetId||comparing} onClick={()=>handleCompare(sourceId,targetId)}>Compare without linking</button>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="block text-xs font-semibold mb-1" style={{ color: "#94a3b8" }}>
              Newer document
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
              Older document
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
            <label className="block text-xs font-semibold mb-1" style={{ color: "#94a3b8" }}>How are they related?</label>
            <select className="search-input w-full px-3 py-2 text-sm" value={relType} onChange={(e) => setRelType(e.target.value)}>
              {["AMENDS", "SUPERSEDES", "CLARIFIES", "PARTIALLY_AMENDS", "CONSOLIDATES", "REPLACES", "REFERENCES"].map((t) => (
                <option key={t} value={t}>{formatRelationship(t)}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-semibold mb-1" style={{ color: "#94a3b8" }}>Effective date (if known)</label>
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
          placeholder="Optional: paste a sentence that shows how the documents are related"
        />
        {error && <p className="text-xs text-red-400">{error}</p>}
      </form>

      {/* Auto-detect & Operative Rule Resolver */}
      <div className="glass-card p-5 mb-6 flex items-center gap-3 flex-wrap">
        <button className="btn-secondary" onClick={handleAutoDetect} disabled={detecting}>
          {detecting ? "Looking for links…" : "Find Links Automatically"}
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
            <option value="">Find the active document for…</option>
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
            {resolved.operative_document.title} ({formatStatus(resolved.operative_document.status)})
          </p>
          {resolved.scope_notes?.map(note => <p className="text-sm mt-2 text-amber-200" key={note}>{note}</p>)}
          {resolved.chain && resolved.chain.length > 1 && (
            <p className="text-xs mt-1" style={{ color: "#94a3b8" }}>
              Document history: {resolved.chain.map((c) => c.title).join(" → ")}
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
            {t ? formatRelationship(t, true) : "All Relationships"}
          </button>
        ))}
        <span className="ml-auto text-xs self-center" style={{ color: "#64748b" }}>
          {rels.length} relationships
        </span>
      </div>

      {/* Relationships list */}
      <div className="space-y-3">
        {rels.length === 0 ? (
          <div className="glass-card p-12 text-center">
            <p className="text-4xl mb-2">◇</p>
            <p style={{ color: "#64748b" }}>No document links yet. Add one above or find links automatically.</p>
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
                        {formatRelationship(r.relationship_type, true)}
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
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => handleCompare(r.source_document_id, r.target_document_id)}
                      className="btn-secondary text-xs"
                    >
                      {comparing ? "Comparing…" : "Compare Documents"}
                    </button>
                    <button
                      onClick={() => handleDelete(r.relationship_id)}
                      className="btn-secondary text-xs"
                      style={{ color: "#ef4444", borderColor: "rgba(239,68,68,0.35)" }}
                    >
                      Remove
                    </button>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Side-by-side Old vs New Comparison Panel */}
      {comparison && (
        <div id="compare-result" className="glass-card p-6 mt-6" style={{ borderColor: "rgba(6, 182, 212, 0.4)" }}>
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-bold text-white">Compare Older and Newer Documents</h2>
            <button className="btn-secondary text-xs" onClick={() => setComparison(null)}>Close</button>
            <span><del>Removed</del> · <ins>Added</ins> in paired excerpts</span>
            <button className="smallAction" onClick={()=>window.print()}>Print comparison</button>
          </div>

          {comparison.summary_points && comparison.summary_points.length > 0 && (
            <div className="p-4 rounded-lg mb-5" style={{ background: "rgba(99, 102, 241, 0.08)", borderLeft: "3px solid #6366f1" }}>
              <p className="text-xs font-bold uppercase mb-2" style={{ color: "#818cf8" }}>Summary</p>
              <ul className="space-y-1 text-sm" style={{ color: "#e2e8f0" }}>
                {comparison.summary_points.map((pt, i) => (
                  <li key={i}>• {pt}</li>
                ))}
              </ul>
            </div>
          )}

          {(usesOcr(comparison.source_document) || usesOcr(comparison.target_document)) && (
            <div className="p-4 rounded-lg mb-5" role="note" style={{ background: "rgba(245, 158, 11, 0.1)", border: "1px solid rgba(245, 158, 11, 0.35)" }}>
              <p className="text-sm font-bold mb-1" style={{ color: "#fbbf24" }}>Scanned text may contain errors</p>
              <p className="text-sm" style={{ color: "#e2e8f0" }}>
                At least one document was read from a scan. Text recognition can misread or miss words, so check these excerpts against the original document before relying on them.
              </p>
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-5">
            <div className="p-4 rounded-lg" style={{ background: "rgba(239, 68, 68, 0.06)", border: "1px solid rgba(239, 68, 68, 0.25)" }}>
              <p className="text-xs font-bold uppercase mb-1" style={{ color: "#ef4444" }}>Older document · {formatStatus(comparison.target_document.status)}</p>
              <p className="font-semibold text-white text-sm">{comparison.target_document.title}</p>
              <p className="text-xs mt-1" style={{ color: "#94a3b8" }}>
                {formatBindingStatus(comparison.target_document.binding_status)} · {comparison.target_document.section_count} sections · {comparison.target_document.chunk_count} passages sampled (up to 80)
              </p>
            </div>
            <div className="p-4 rounded-lg" style={{ background: "rgba(16, 185, 129, 0.06)", border: "1px solid rgba(16, 185, 129, 0.25)" }}>
              <p className="text-xs font-bold uppercase mb-1" style={{ color: "#10b981" }}>Newer document · {formatStatus(comparison.source_document.status)}</p>
              <p className="font-semibold text-white text-sm">{comparison.source_document.title}</p>
              <p className="text-xs mt-1" style={{ color: "#94a3b8" }}>
                {formatBindingStatus(comparison.source_document.binding_status)} · {comparison.source_document.section_count} sections · {comparison.source_document.chunk_count} passages sampled (up to 80)
              </p>
            </div>
          </div>

          {comparison.clause_diffs.length === 0 ? (
            <p className="text-sm mb-4" style={{ color: "#94a3b8" }}>
              No similar text was found. The documents may cover different topics; check the section lists below.
            </p>
          ) : (
            <div className="space-y-3 mb-5">
              {comparison.clause_diffs.map((d, i) => (
                <div key={i} className="p-4 rounded-lg" style={{ background: "rgba(255,255,255,0.03)", border: "1px solid rgba(255,255,255,0.08)" }}>
                  <p className="text-sm font-bold text-cyan-300 mb-2">
                    {d.topic} <span className="text-xs font-normal text-gray-400">({formatMatchType(d.match_type)})</span>
                  </p>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
                    <div>
                      <p className="font-semibold text-red-300 mb-1">
                        Older document · page {d.old_page ?? "unknown"} {d.old_figures.length > 0 && `· Figures: ${d.old_figures.join(", ")}`}
                      </p>
                      <p style={{ color: "#cbd5e1" }}><Changes before={d.old_excerpt} after={d.new_excerpt} old/></p>
                    </div>
                    <div>
                      <p className="font-semibold text-emerald-300 mb-1">
                        Newer document · page {d.new_page ?? "unknown"} {d.new_figures.length > 0 && `· Figures: ${d.new_figures.join(", ")}`}
                      </p>
                      <p style={{ color: "#e2e8f0" }}><Changes before={d.old_excerpt} after={d.new_excerpt}/></p>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          {(comparison.added_headings.length > 0 || comparison.removed_headings.length > 0) && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
              <div>
                <p className="font-bold text-red-300 mb-2">Sections found only in the older document ({comparison.removed_headings.length})</p>
                <ul className="space-y-1" style={{ color: "#94a3b8" }}>
                  {comparison.removed_headings.map((h, i) => {
                    const section = [h.section_number && `Section ${h.section_number}`, h.section_title].filter(Boolean).join(": ");
                    return <li key={i}>• {section}{h.page ? ` (page ${h.page})` : ""}</li>;
                  })}
                </ul>
              </div>
              <div>
                <p className="font-bold text-emerald-300 mb-2">Sections found only in the newer document ({comparison.added_headings.length})</p>
                <ul className="space-y-1" style={{ color: "#e2e8f0" }}>
                  {comparison.added_headings.map((h, i) => {
                    const section = [h.section_number && `Section ${h.section_number}`, h.section_title].filter(Boolean).join(": ");
                    return <li key={i}>• {section}{h.page ? ` (page ${h.page})` : ""}</li>;
                  })}
                </ul>
              </div>
            </div>
          )}
          <p className="text-xs mt-4" style={{ color: "#94a3b8" }}>
            This comparison highlights likely matches; it may not capture every change. Check the original documents before relying on a result.
          </p>
        </div>
      )}
    </div>
  );
}

function Changes({before,after,old=false}:{before:string;after:string;old?:boolean}){
 return diffWordsWithSpace(before||"",after||"").map((p,i)=>{
   if(p.added)return old?null:<ins key={i}>{p.value}</ins>;
   if(p.removed)return old?<del key={i}>{p.value}</del>:null;
   return p.value;
 });
}
