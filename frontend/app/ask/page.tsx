"use client";

import { useCallback, useEffect, useState } from "react";
import { ask } from "@/lib/api";

import {Reader} from "@/components/Reader";
import {remember,Bookmark,Pipeline} from "@/components/Notebook";
interface Citation {
  chunk_id?:string;
  document_id: string;
  title: string;
  doc_title?: string;
  source_type?: string;
  binding_status?: string;
  section?: string;
  clause?: string;
  page?: number;
  document_status?: string;
  claim_supported: string;
  exact_snippet?: string;
  text_excerpt?: string;
  confidence?: number;
}

interface SupersessionNote {
  references?: string[];
  description: string;
  source_document_id?: string;
  target_document_id?: string;
  relationship_type?: string;
  effective_from?: string;
}

interface AskResponse {
  retrieved_chunk_ids?:string[];
  question: string;
  answer: string;
  status: string;
  confidence: number;
  abstained: boolean;
  abstention_reason?: string;
  drift_warnings?: string[];
  generation_mode?: string;
  citations: Citation[];
  evidence: Array<{
    chunk_id: string;
    document_id: string;
    document_title: string;
    source_type?: string;
    binding_status?: string;
    section_number?: string;
    section_heading?: string;
    page_start?: number;
    text: string;
    document_status: string;
    score?: number;
  }>;
  supersession_notes: SupersessionNote[];
  evidence_graph?: {
    nodes: Array<{ node_id: string; node_type: string; label: string }>;
    edges: Array<{ from: string; to: string; label: string }>;
  };
  latency_ms: number;
}

function StatusBadge({ status, abstained }: { status: string; abstained?: boolean }) {
  const colorKey = abstained ? "ABSTAINED" : status;
  const display = abstained
    ? "Not answered"
    : status === "INSUFFICIENT_EVIDENCE"
      ? "Not enough evidence"
      : status.replace(/_/g, " ").toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase());
  const colors: Record<string, string> = {
    CURRENT: "#10b981",
    REVIEW_REQUIRED: "#eab308",
    GUIDANCE: "#06b6d4",
    HISTORICAL: "#6366f1",
    CONFLICTING: "#f59e0b",
    INSUFFICIENT_EVIDENCE: "#ef4444",
    "Not answered": "#f59e0b",
    "Not enough evidence": "#ef4444",
  };
  const col = colors[colorKey] || "#64748b";
  return (
    <span className="badge" style={{ color: col, background: `${col}18`, borderColor: `${col}40` }}>
      {display.replace(/_/g, " ")}
    </span>
  );
}

function formatSectionLabel(section?: string, sectionNumber?: string) {
  const value = section?.trim() || (sectionNumber ? `§${sectionNumber}` : "");
  return value.replace(/^§\s*/, "Section ");
}

const EXAMPLE_QUESTIONS = [
  "What is the customer liability for an unauthorised electronic transaction reported within 3 working days?",
  "What must be disclosed in the Key Facts Statement (KFS) and how long is it valid?",
  "Can banks capitalise penal charges or levy them as penal interest?",
  "What are the KYC periodic updation / V-CIP requirements for banks?",
  "What is the SEBI mutual fund TER cap for equity schemes?",
];

export default function AskPage() {
  const [question, setQuestion] = useState("");
  const [response, setResponse] = useState<AskResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asOf, setAsOf] = useState("");
  const [includeSuperseded, setIncludeSuperseded] = useState(false);
  const [activeTab, setActiveTab] = useState<"citations" | "evidence" | "graph">("citations");

  const [entry,setEntry]=useState<ReturnType<typeof remember>>();
  const [copyLabel,setCopyLabel] = useState("Copy with sources");
  const handleAsk = useCallback(async (q: string) => {
    setCopyLabel("Copy with sources");
    if (!q.trim()) return;
    setLoading(true);
    setError(null);
    setResponse(null);
    setActiveTab("citations");
    try {
      const res = await ask(q, 10, includeSuperseded, undefined, asOf);
      setResponse(res);
      setEntry(remember(res,asOf,includeSuperseded));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to generate answer.");
    } finally {
      setLoading(false);
    }
  }, [asOf, includeSuperseded]);

  useEffect(() => {
    const id = requestAnimationFrame(() => {
      try {
        const replay=sessionStorage.getItem("regulens.replay");
        if(replay){
          sessionStorage.removeItem("regulens.replay");
          const saved=JSON.parse(replay);
          if(!saved.scope){setQuestion(saved.question);setAsOf(saved.asOf);setIncludeSuperseded(saved.history);return}
        }
        const q = sessionStorage.getItem("regulens.pending");
        if (q) {
          sessionStorage.removeItem("regulens.pending");
          setQuestion(q);
          void handleAsk(q);
        }
      } catch { /* Direct questions still work without storage. */ }
    });
    return () => cancelAnimationFrame(id);
  }, [handleAsk]);

  function showSource(n:number) {
    setActiveTab("citations");
    requestAnimationFrame(() => {
      const card = document.getElementById("source-"+n);
      card?.focus({preventScroll:true});
      card?.scrollIntoView({block:"center"});
    });
  }

  return (
    <div className="desk askDesk">
      <div className="mb-8">
        <h1 className="text-3xl font-black mb-2">
          <span className="gradient-text">Ask AI with citations</span>
        </h1>
        <p style={{ color: "#94a3b8" }}>
          Check the cited passage, source status and effective date. Match scores measure relevance.
        </p>
      </div>

      {/* Input */}
      <div className="glass-card p-6 mb-6">
        <textarea
          className="search-input w-full p-4 text-base resize-none mb-4"
          rows={3} disabled={loading} aria-label="Your question"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about RBI KYC, KFS/APR, penal charges, digital fraud liability, or ombudsman rules…"
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) handleAsk(question); }}
        />
        <div className="flex flex-wrap gap-3 items-center justify-between">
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
            Include historical documents
          </label>
          <button
            className="btn-primary px-8 py-3"
            onClick={() => handleAsk(question)}
            disabled={loading || !question.trim()}
          >
            {loading ? "Verifying…" : "Ask →"}
          </button>
        </div>

        <div hidden={!!response} className="mt-4 flex flex-wrap gap-2">
          {EXAMPLE_QUESTIONS.map((q,i) => (
            <button
              key={q} title={q} disabled={loading}
              className="btn-secondary text-xs text-left"
              onClick={() => { setQuestion(q); handleAsk(q); }}
            >
              {["Fraud liability","KFS validity","Penal charges","KYC checks","SEBI scope"][i]}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="glass-card p-5 mb-6 border border-red-500/40 bg-red-500/10 text-red-300 rounded-xl">
          <p className="font-semibold text-sm">{error}</p>
        </div>
      )}

      {loading && (
        <div role="status" className="glass-card p-8 text-center">
          <div className="w-12 h-12 border-2 border-indigo-500 border-t-transparent rounded-full mx-auto mb-4 animate-spin" />
          <p className="text-lg font-semibold text-white mb-1">Finding relevant documents and checking the sources…</p>
        </div>
      )}

      {response && (
        <div className="space-y-4 animate-fade-in-up">
          <Pipeline response={response}/><Bookmark entry={entry}/>
          {/* Drift warnings */}
          {response.drift_warnings && response.drift_warnings.length > 0 && (
            <div className="glass-card p-4" style={{ background: "rgba(245, 158, 11, 0.08)", borderColor: "rgba(245, 158, 11, 0.35)" }}>
              {response.drift_warnings.map((w, i) => (
                <p key={i} className="text-xs font-medium" style={{ color: "#fbbf24" }}>⚠ {w}</p>
              ))}
            </div>
          )}

          {/* Answer card */}
          <div className="glass-card p-6">
            <div className="flex items-center gap-3 flex-wrap mb-4">
              <StatusBadge status={response.status} abstained={response.abstained} />
              <span className="text-xs font-semibold" style={{ color: "#06b6d4" }}>
                Evidence match: {Math.round((response.confidence || 0) * 100)}%
              </span>
              <span className="text-xs" style={{ color: "#64748b" }}>
                {response.latency_ms.toFixed(0)} ms · {response.citations.length} sources
              </span>
            </div>

            {response.generation_mode?.startsWith("local_extractive") && (
              <p className="text-xs mb-4" style={{ color: "#94a3b8" }}>
                This answer uses source excerpts rather than a generated summary. Configure a supported LLM provider in the backend to enable generated answers.
              </p>
            )}

            {response.abstention_reason && (
              <div className="rounded-lg p-3 mb-4 text-xs" style={{ background: "rgba(245, 158, 11, 0.1)", border: "1px solid rgba(245, 158, 11, 0.3)", color: "#fbbf24" }}>
                <strong>Reason for abstaining</strong> {response.abstention_reason}
              </div>
            )}

            <div
              className="rounded-xl p-5"
              style={{ background: "rgba(16, 185, 129, 0.05)", borderLeft: "3px solid #10b981" }}
            >
              <p className="text-sm font-semibold mb-2" style={{ color: "#10b981" }}>
                Answer
                <button className="copy" onClick={async()=>{
                  const refs=response.citations.map((c,i)=>"[E"+(i+1)+"] "+(c.doc_title||c.title)+(c.page?" · p. "+c.page:""));
                  try {
                    await navigator.clipboard.writeText([response.answer,...refs].join("\n"));
                    setCopyLabel("Copied");
                  } catch { setCopyLabel("Copy unavailable") }
                }}>{copyLabel}</button>
              </p>
              <p className="text-white leading-relaxed whitespace-pre-wrap text-base">{response.answer.split(/(\[E\d+\])/g).map((part,i)=>{
                const n=Number(part.slice(2,-1));
                return /^\[E\d+\]$/.test(part)&&response.citations[n-1] ?
                  <button className="refLink" aria-label={"Show source "+n} key={i} onClick={()=>showSource(n)}>{part}</button> : part;
              })}</p>
            </div>
          </div>

          {/* Supersession Notes */}
          {response.supersession_notes?.length > 0 && (
            <div className="glass-card p-5">
              <h3 className="font-bold text-white mb-3">Notes about document updates</h3>
              <div className="space-y-2">
                {response.supersession_notes.map((note, i) => (
                  <div
                    key={i}
                    className="p-3 rounded-lg text-sm"
                    style={{ background: "rgba(245, 158, 11, 0.08)", border: "1px solid rgba(245, 158, 11, 0.2)", color: "#fbbf24" }}
                  >
                    {note.description}
                  {note.references?.filter(url => /^https:\/\/(www\.)?rbi\.org\.in\//i.test(url)).map((url, i) =>
                    <a className="ml-2 underline text-cyan-300" key={url} href={url} target="_blank" rel="noopener noreferrer">RBI source {i+1}</a>)}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Tabs */}
          <div className="glass-card overflow-hidden">
            <div className="flex border-b" style={{ borderColor: "rgba(99, 102, 241, 0.15)" }}>
              {(["citations", "evidence", "graph"] as const).map((tab) => (
                <button
                  key={tab}
                  onClick={() => setActiveTab(tab)}
                  className={`px-6 py-3 text-sm font-semibold transition-all ${
                    activeTab === tab
                      ? "text-indigo-400 border-b-2 border-indigo-500"
                      : "text-gray-400 hover:text-white"
                  }`}
                >
                  {tab === "citations" ? "Sources" : tab === "evidence" ? "Source text" : "Source links"}
                  {tab === "citations" && ` (${response.citations.length})`}
                  {tab === "evidence" && ` (${response.evidence?.length || 0})`}
                </button>
              ))}
            </div>

            <div className="p-5">
              {activeTab === "citations" && (
                <div className="space-y-3">
                  {response.citations.map((cite, i) => {
                    const isBinding = cite.binding_status === "binding";
                    return (
                      <div key={i} id={"source-"+(i+1)} tabIndex={-1} className="citation-card">
                        <div className="flex items-start justify-between gap-3">
                          <div>
                            <div className="flex items-center gap-2 flex-wrap">
                              <a
                                href={`/documents/${cite.document_id}`}
                                className="font-semibold text-sm hover:underline"
                                style={{ color: "#818cf8" }}
                              >
                                {cite.doc_title || cite.title}
                              </a>
                              {cite.document_status && (cite.document_status!=='GUIDANCE'||!cite.binding_status) && <span className="badge">{cite.document_status}</span>}
                              {cite.binding_status && (
                                <span
                                  className="badge"
                                  style={{
                                    color: isBinding ? "#06b6d4" : "#f59e0b",
                                    borderColor: isBinding ? "#06b6d450" : "#f59e0b50",
                                  }}
                                >
                                  {isBinding ? "BINDING" : "GUIDANCE"}
                                </span>
                              )}
                            </div>
                            <p className="text-xs mt-0.5" style={{ color: "#64748b" }}>
                              {cite.source_type || "document"}
                              {cite.section ? ` · ${formatSectionLabel(cite.section)}` : ""}
                              {cite.page ? ` · page ${cite.page}` : ""}
                              {cite.confidence ? ` · match ${Math.round(cite.confidence * 100)}%` : ""}
                            </p>
                          </div>
                          <span className="text-xs font-bold" style={{ color: "#6366f1" }}>
                            [E{i + 1}]
                          </span>
                        </div>
                        <p className="text-xs mt-2" style={{ color: "#94a3b8" }}>
                          {cite.claim_supported !== cite.exact_snippet && <><strong>Claim</strong> {cite.claim_supported}</>}
                        </p>
                        <Reader source={cite}/>
                        {(cite.exact_snippet || cite.text_excerpt) && (
                          <blockquote
                            className="text-xs mt-2 p-2.5 rounded italic"
                            style={{ background: "rgba(0,0,0,0.25)", color: "#e2e8f0", borderLeft: "2px solid #06b6d4" }}
                          >
                            &ldquo;{cite.exact_snippet || cite.text_excerpt}&rdquo;
                          </blockquote>
                        )}
                      </div>
                    );
                  })}
                  {response.citations.length === 0 && (
                    <p className="text-sm" style={{ color: "#64748b" }}>
                      No source documents were found for this question.
                    </p>
                  )}
                </div>
              )}

              {activeTab === "evidence" && (
                <div className="space-y-3">
                  {response.evidence?.map((ev, i) => (
                    <div
                      key={ev.chunk_id}
                      className="p-4 rounded-lg"
                      style={{ background: "rgba(99, 102, 241, 0.05)", border: "1px solid rgba(99, 102, 241, 0.12)" }}
                    >
                      <div className="flex flex-wrap gap-3 items-center justify-between mb-2">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="text-xs font-bold" style={{ color: "#6366f1" }}>#{i + 1}</span>
                          <a href={`/documents/${ev.document_id}`} className="text-sm font-semibold hover:underline" style={{ color: "#818cf8" }}>
                            {ev.document_title}
                          </a>
                          <span className={`badge status-${ev.document_status.toLowerCase()}`}>{ev.document_status}</span>
                        </div>
                        <span className="text-xs" style={{ color: "#64748b" }}>
                          {formatSectionLabel(ev.section_heading, ev.section_number)}
                          {ev.page_start ? ` · p.${ev.page_start}` : ""}
                          {ev.score !== undefined ? ` · score ${ev.score}` : ""}
                        </span>
                      </div>
                      <p className="text-xs leading-relaxed" style={{ color: "#94a3b8" }}>
                        {ev.text}
                      </p>
                    </div>
                  ))}
                </div>
              )}

              {activeTab === "graph" && response.evidence_graph && (
                <div>
                  <p className="text-sm font-semibold mb-3 text-white">
                    Evidence Graph ({response.evidence_graph.nodes.length} nodes, {response.evidence_graph.edges.length} edges)
                  </p>
                  <div className="space-y-2">
                    {response.evidence_graph.nodes.map((node) => (
                      <div
                        key={node.node_id}
                        className="flex items-center gap-3 p-3 rounded-lg"
                        style={{ background: "rgba(255,255,255,0.04)" }}
                      >
                        <span className="text-xs font-bold uppercase px-2 py-0.5 rounded" style={{ color: "#818cf8", background: "rgba(0,0,0,0.25)" }}>
                          {node.node_type}
                        </span>
                        <p className="text-sm" style={{ color: "#cbd5e1" }}>{node.label}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
