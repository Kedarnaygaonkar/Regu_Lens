"use client";

import {Reader} from "@/components/Reader";
import {remember,Bookmark,Pipeline} from "@/components/Notebook";
import { useState,useEffect } from "react";
import { ask } from "@/lib/api";

interface Citation {
  document_id: string;
  title: string;
  doc_title?: string;
  source_type?: string;
  binding_status?: string;
  section?: string;
  clause?: string;
  page?: number;
  claim_supported: string;
  exact_snippet?: string;
  confidence?: number;
}

interface AskDocResponse {
  question:string;
  answer: string;
  status: string;
  confidence: number;
  abstained: boolean;
  abstention_reason?: string;
  citations: Citation[];
  latency_ms: number;
}

export function DocumentAskBox({ documentId, title }: { documentId: string; title: string }) {
  const [question, setQuestion] = useState("");
  const [response, setResponse] = useState<AskDocResponse | null>(null);
  const [entry,setEntry]=useState<ReturnType<typeof remember>>();
  useEffect(()=>{
    const frame=requestAnimationFrame(()=>{
      try{
        const saved=JSON.parse(sessionStorage.getItem("regulens.replay")||"null");
        if(saved?.scope===documentId){sessionStorage.removeItem("regulens.replay");setQuestion(saved.question)}
      }catch{}
    });
    return ()=>cancelAnimationFrame(frame);
  },[documentId]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleAsk = async () => {
    if (!question.trim()) return;
    setLoading(true);
    setError("");
    try {
      const res = await ask(question, 8, true, documentId);
      setResponse(res);
      setEntry(remember({...res,document_id_filter:documentId},"",true));
    } catch {
      setError("Failed to query document.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="glass-card p-6 mb-6">
      <h2 className="text-lg font-bold text-white mb-1">Ask About This Document</h2>
      <p className="text-xs mb-4" style={{ color: "#64748b" }}>
        Searches only <strong>{title}</strong>, including older versions. Check its status before relying on the excerpt.
      </p>

      <div className="flex gap-3">
        <input
          className="search-input flex-1 px-4 py-2.5 text-sm"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about a rule, date, responsibility, or amount…"
          onKeyDown={(e) => e.key === "Enter" && handleAsk()}
        />
        <button className="btn-primary px-6" onClick={handleAsk} disabled={loading || !question.trim()}>
          {loading ? "Checking…" : "Ask →"}
        </button>
      </div>

      {error && <p className="text-xs text-red-400 mt-3">{error}</p>}

      {response && (
        <div className="mt-4 space-y-3">
          <Pipeline response={response}/><Bookmark entry={entry}/>
          <div className="flex items-center gap-2 text-xs">
            <span
              className="badge"
              style={{
                color: response.abstained ? "#f59e0b" : "#10b981",
                borderColor: response.abstained ? "#f59e0b60" : "#10b98160",
                background: response.abstained ? "#f59e0b18" : "#10b98118",
              }}
            >
              {response.abstained
                ? "Not answered"
                : response.status.replace(/_/g, " ").toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase())}
            </span>
            <span style={{ color: "#94a3b8" }}>
              Evidence match: {Math.round((response.confidence || 0) * 100)}% · {response.latency_ms.toFixed(0)}ms
            </span>
          </div>

          <div
            className="p-4 rounded-lg text-sm whitespace-pre-wrap"
            style={{ background: "rgba(16, 185, 129, 0.05)", borderLeft: "3px solid #10b981", color: "#e2e8f0" }}
          >
            {response.answer}
          </div>

          {response.abstention_reason && (
            <p className="text-xs" style={{ color: "#fbbf24" }}>
              Why no answer was given: {response.abstention_reason}
            </p>
          )}

          {response.citations?.length > 0 && (
            <div className="space-y-2">
              {response.citations.map((c, i) => (
                <div key={i} className="citation-card">
                  <div className="flex items-center justify-between text-xs mb-1">
                    <span className="font-semibold" style={{ color: "#818cf8" }}>
                      {c.doc_title || c.title}
                      {c.section ? ` · ${c.section}` : ""}
                      {c.page ? ` · p.${c.page}` : ""}
                    </span>
                    <span style={{ color: "#64748b" }}>#{i + 1}</span>
                  </div>
                  <Reader source={c}/>
                  {c.exact_snippet && (
                    <p className="text-xs italic" style={{ color: "#cbd5e1" }}>
                      &ldquo;{c.exact_snippet}&rdquo;
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
