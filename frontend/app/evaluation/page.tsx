"use client";

import { useState, useEffect } from "react";
import {
  fetchEvaluationCases,
  fetchEvaluationResults,
  getEvaluationExportUrl,
  runEvaluation,
  seedEvaluationCases,
} from "@/lib/api";

interface EvalCase {
  case_id: string;
  question: string;
  question_type: string;
  expected_answer: string;
  requires_supersession_reasoning: boolean;
  requires_multiple_documents: boolean;
}

interface Metrics {
  recall_at_k: number;
  precision_at_k: number;
  mrr: number;
  groundedness: number;
  answer_correctness: number;
  citation_accuracy: number;
  supersession_accuracy: number;
  cross_document_accuracy: number;
  latency_ms: number;
}

type Scores = { metrics: Metrics; count: number; multi: number; versions: number };
type Summary = { regulens?: Scores; naive_rag?: Scores };

function summarize(rows: Array<{ metrics: Metrics; excluded_metrics?: string[] }>): Scores {
  const applicable = (key: keyof Metrics) => rows.filter(row => !row.excluded_metrics?.includes(key)).length;
  return { metrics: aggregateMetrics(rows), count: rows.length,
    multi: applicable("cross_document_accuracy"), versions: applicable("supersession_accuracy") };
}

function aggregateMetrics(rows: Array<{ metrics: Metrics; excluded_metrics?: string[] }>): Metrics {
  const n = rows.length;
  const zero: Metrics = {
    recall_at_k: 0,
    precision_at_k: 0,
    mrr: 0,
    groundedness: 0,
    answer_correctness: 0,
    citation_accuracy: 0,
    supersession_accuracy: 0,
    cross_document_accuracy: 0,
    latency_ms: 0,
  };
  if (n === 0) return zero;
  for (const key of Object.keys(zero) as (keyof Metrics)[]) {
    const applicable = rows.filter(row => !row.excluded_metrics?.includes(key));
    zero[key] = applicable.reduce((sum, row) => sum + row.metrics[key], 0) / (applicable.length || 1);
  }
  return zero;
}

function MetricBar({ label, value }: { label: string; value: number }) {
  const pct = Math.round((value || 0) * 100);
  const color = value >= 0.7 ? "#10b981" : value >= 0.4 ? "#f59e0b" : "#ef4444";
  return (
    <div className="mb-3">
      <div className="flex justify-between text-xs mb-1">
        <span style={{ color: "#94a3b8" }}>{label}</span>
        <span style={{ color }} className="font-bold">{pct}%</span>
      </div>
      <div className="h-2 rounded-full overflow-hidden" style={{ background: "rgba(255,255,255,0.08)" }}>
        <div className="h-full rounded-full transition-all duration-700" style={{ width: `${pct}%`, background: color }} />
      </div>
    </div>
  );
}

const TYPE_COLORS: Record<string, string> = {
  CURRENT_RULE: "#10b981",
  SUPERSESSION: "#ef4444",
  CROSS_DOCUMENT: "#6366f1",
  HISTORICAL: "#8b5cf6",
  SINGLE_DOCUMENT: "#06b6d4",
  CITATION: "#f59e0b",
  TABLE_QUESTION: "#ec4899",
  INSUFFICIENT_EVIDENCE: "#64748b",
  SECTION_RETRIEVAL: "#f97316",
  CONTRADICTION_DRIFT: "#f43f5e",
  GUIDANCE_VS_BINDING: "#eab308",
};

export default function EvaluationPage() {
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [results, setResults] = useState<Summary>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [seeding, setSeeding] = useState(false);
  const [runSystem, setRunSystem] = useState("both");

  const loadResults = async () => {
    const [rl, nr] = await Promise.allSettled([
      fetchEvaluationResults("regulens"),
      fetchEvaluationResults("naive_rag"),
    ]);
    const res: Summary = {};
    if (rl.status === "fulfilled" && rl.value.results?.length > 0) {
      res.regulens = summarize(rl.value.results);
    }
    if (nr.status === "fulfilled" && nr.value.results?.length > 0) {
      res.naive_rag = summarize(nr.value.results);
    }
    return res;
  };

  useEffect(() => {
    fetchEvaluationCases().then((d) => setCases(d.cases || [])).catch(() => {});
    void loadResults().then(setResults).catch(() => setError("Could not load prior evaluations."));
  }, []);

  const handleSeed = async () => {
    setSeeding(true);
    await seedEvaluationCases();
    const data = await fetchEvaluationCases();
    setCases(data.cases || []);
    setSeeding(false);
  };

  const handleRun = async () => {
    setLoading(true);
    setError("");
    try {
      await runEvaluation(runSystem);
      setResults(await loadResults());
    } catch {
      setError("Evaluation failed. Check the backend logs.");
    } finally {
      setLoading(false);
    }
  };

  const typeCounts = cases.reduce((acc: Record<string, number>, c) => {
    acc[c.question_type] = (acc[c.question_type] || 0) + 1;
    return acc;
  }, {});

  return (
    <div className="p-8">
      {error && <p role="alert" className="text-red-300">{error}</p>}
      <div className="flex items-start justify-between flex-wrap gap-4 mb-8">
        <div>
          <h1 className="text-3xl font-black mb-2">
            <span className="gradient-text">Test Answer Quality</span>
          </h1>
          <p style={{ color: "#94a3b8" }}>
            Compare {cases.length} RBI cases. Reference F1 measures wording overlap. Quote fidelity checks the stored passage. Scores exclude inapplicable cases.
          </p>
        </div>
        <div className="flex gap-2">
          <a href={getEvaluationExportUrl("markdown")} className="btn-secondary" target="_blank" rel="noreferrer">
            Download Results (Markdown)
          </a>
          <a href={getEvaluationExportUrl("json")} className="btn-secondary" target="_blank" rel="noreferrer">
            Download Results (JSON)
          </a>
        </div>
      </div>

      {/* Actions */}
      <div className="glass-card p-5 flex items-center gap-4 mb-6 flex-wrap">
        <button className="btn-secondary" onClick={handleSeed} disabled={seeding}>
          {seeding ? "Adding questions…" : "Load Sample Questions"}
        </button>
        <select
          className="search-input px-4 py-2 text-sm"
          value={runSystem}
          onChange={(e) => setRunSystem(e.target.value)}
        >
          <option value="both">Compare Both Systems</option>
          <option value="regulens">ReguLens Only</option>
          <option value="naive_rag">Basic Search Only</option>
        </select>
        <button className="btn-primary" onClick={handleRun} disabled={loading}>
          {loading ? "Testing…" : "Run Tests"}
        </button>
        <p className="text-xs ml-auto" style={{ color: "#64748b" }}>
          {cases.length} questions ready
        </p>
      </div>

      {/* Metrics comparison */}
      {(results.regulens || results.naive_rag) && (
        <div className="grid grid-cols-2 gap-4 mb-6">
          {results.regulens ? (
            <div className="glass-card p-6">
              <h2 className="font-bold text-white mb-4 flex items-center gap-2">
                <span className="w-3 h-3 rounded-full" style={{ background: "#6366f1" }} />
                ReguLens ({results.regulens.count} cases)
              </h2>
              <MetricBar label="Recall@K" value={results.regulens.metrics.recall_at_k} />
              <MetricBar label="Precision@K" value={results.regulens.metrics.precision_at_k} />
              <MetricBar label="MRR" value={results.regulens.metrics.mrr} />
              <MetricBar label="Quote fidelity" value={results.regulens.metrics.groundedness} />
              <MetricBar label="Reference F1 / abstention" value={results.regulens.metrics.answer_correctness} />
              <MetricBar label="Verified source coverage" value={results.regulens.metrics.citation_accuracy} />
              <MetricBar label={"Multi-source coverage (" + results.regulens.multi + " eligible)"} value={results.regulens.metrics.cross_document_accuracy} />
              <MetricBar label={"Version link coverage (" + results.regulens.versions + " eligible)"} value={results.regulens.metrics.supersession_accuracy} />
              <p className="text-xs mt-2" style={{ color: "#06b6d4" }}>
                Average response time: {results.regulens.metrics.latency_ms.toFixed(1)} ms
              </p>
            </div>
          ) : <div className="glass-card p-6 text-center"><p style={{ color: "#64748b" }}>Run ReguLens evaluation</p></div>}

          {results.naive_rag ? (
            <div className="glass-card p-6">
              <h2 className="font-bold text-white mb-4 flex items-center gap-2">
                <span className="w-3 h-3 rounded-full" style={{ background: "#64748b" }} />
                Basic Search ({results.naive_rag.count} questions)
              </h2>
              <MetricBar label="Recall@K" value={results.naive_rag.metrics.recall_at_k} />
              <MetricBar label="Precision@K" value={results.naive_rag.metrics.precision_at_k} />
              <MetricBar label="MRR" value={results.naive_rag.metrics.mrr} />
              <MetricBar label="Quote fidelity" value={results.naive_rag.metrics.groundedness} />
              <MetricBar label="Reference F1 / abstention" value={results.naive_rag.metrics.answer_correctness} />
              <MetricBar label="Verified source coverage" value={results.naive_rag.metrics.citation_accuracy} />
              <MetricBar label={"Multi-source coverage (" + results.naive_rag.multi + " eligible)"} value={results.naive_rag.metrics.cross_document_accuracy} />
              <MetricBar label={"Version link coverage (" + results.naive_rag.versions + " eligible)"} value={results.naive_rag.metrics.supersession_accuracy} />
              <p className="text-xs mt-2" style={{ color: "#94a3b8" }}>
                Average response time: {results.naive_rag.metrics.latency_ms.toFixed(1)} ms
              </p>
            </div>
          ) : (
            <div className="glass-card p-6 text-center" style={{ opacity: 0.6 }}>
              <p style={{ color: "#64748b" }}>Run the basic search test to compare</p>
            </div>
          )}
        </div>
      )}

      {/* Case breakdown */}
      <div className="glass-card p-6 mb-6">
        <h2 className="font-bold text-white mb-4">Questions by Topic</h2>
        <div className="flex flex-wrap gap-2">
          {Object.entries(typeCounts).map(([type, count]) => (
            <div
              key={type}
              className="px-3 py-2 rounded-lg text-sm"
              style={{
                background: `${TYPE_COLORS[type] || "#64748b"}18`,
                border: `1px solid ${TYPE_COLORS[type] || "#64748b"}30`,
                color: TYPE_COLORS[type] || "#64748b",
              }}
            >
              <span className="font-bold">{count}</span> {type.replace(/_/g, " ")}
            </div>
          ))}
        </div>
      </div>

      {/* Case list */}
      <div className="glass-card p-6">
        <h2 className="font-bold text-white mb-4">Test Questions ({cases.length})</h2>
        <div className="space-y-2">
          {cases.map((c) => (
            <div
              key={c.case_id}
              className="p-4 rounded-lg"
              style={{ background: "rgba(255,255,255,0.03)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <div className="flex items-center gap-2 mb-1">
                <span className="text-xs font-mono" style={{ color: "#6366f1" }}>{c.case_id}</span>
                <span
                  className="text-xs px-2 py-0.5 rounded"
                  style={{
                    background: `${TYPE_COLORS[c.question_type] || "#64748b"}18`,
                    color: TYPE_COLORS[c.question_type] || "#64748b",
                  }}
                >
                  {c.question_type.replace(/_/g, " ")}
                </span>
              </div>
              <p className="text-sm text-white">{c.question}</p>
              <p className="text-xs mt-1 italic" style={{ color: "#64748b" }}>
                Expected answer: {c.expected_answer}
              </p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
