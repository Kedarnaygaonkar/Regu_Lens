"use client";

import { useEffect, useState } from "react";
import {
  fetchDriftReport,
  fetchDuplicates,
  getAuditExportUrl,
  runDuplicateDetection,
} from "@/lib/api";

interface EvidenceRef {
  document_id?: string;
  doc_title?: string;
  source_type?: string;
  page?: number;
  snippet?: string;
}

interface DriftFinding {
  finding_id: string;
  finding_type: string;
  severity: string;
  topic: string;
  title: string;
  description: string;
  recommendation: string;
  binding_evidence: EvidenceRef[];
  guidance_evidence: EvidenceRef[];
}

interface DriftReport {
  report_id: string;
  generated_at: string;
  summary: {
    total_documents: number;
    binding_documents: number;
    guidance_documents: number;
    total_findings: number;
    conflicts: number;
    gaps: number;
    stale_guidance: number;
    high_severity: number;
  };
  findings: DriftFinding[];
}

const SEV_COLOR: Record<string, string> = {
  HIGH: "#ef4444",
  MEDIUM: "#f59e0b",
  LOW: "#06b6d4",
};

export default function DetectionPage() {
  const [report, setReport] = useState<DriftReport | null>(null);
  const [dupCount, setDupCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [scanningDups, setScanningDups] = useState(false);

  const loadReport = async () => {
    setLoading(true);
    try {
      const [rep, dups] = await Promise.all([
        fetchDriftReport(true),
        fetchDuplicates().catch(() => ({ total: 0 })),
      ]);
      setReport(rep);
      setDupCount(dups.total || 0);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    Promise.all([fetchDriftReport(false), fetchDuplicates()]).then(([rep, dups]) => {
      if (active) { setReport(rep); setDupCount(dups.total || 0); }
    }).catch(() => { if (active) setReport(null); });
    return () => { active = false; };
  }, []);

  const handleScanDuplicates = async () => {
    setScanningDups(true);
    try {
      await runDuplicateDetection();
      const dups = await fetchDuplicates();
      setDupCount(dups.total || 0);
    } finally {
      setScanningDups(false);
    }
  };

  return (
    <div className="p-8">
      <div className="flex items-start justify-between gap-4 flex-wrap mb-8">
        <div>
          <h1 className="text-3xl font-black mb-2">
            <span className="gradient-text">Guidance vs. Binding-Rule Drift</span>
          </h1>
          <p style={{ color: "#94a3b8" }}>
            Compare non-binding RBI brochures/posters against binding Master Directions & circulars to flag conflicts, gaps, and stale guidance.
          </p>
        </div>
        <div className="flex gap-2">
          <a href={getAuditExportUrl("markdown")} className="btn-secondary" target="_blank" rel="noreferrer">
            Export Audit (MD)
          </a>
          <a href={getAuditExportUrl("json")} className="btn-secondary" target="_blank" rel="noreferrer">
            Export Audit (JSON)
          </a>
        </div>
      </div>

      {/* Controls */}
      <div className="glass-card p-4 mb-6 flex items-center gap-3 flex-wrap">
        <button className="btn-primary" onClick={loadReport} disabled={loading}>
          {loading ? "Analyzing…" : "Run Drift Check"}
        </button>
        <button className="btn-secondary" onClick={handleScanDuplicates} disabled={scanningDups}>
          {scanningDups ? "Scanning…" : `Scan Duplicates (${dupCount} groups)`}
        </button>
        {report && (
          <span className="ml-auto text-xs" style={{ color: "#64748b" }}>
            Report {report.report_id} · {report.summary.binding_documents} binding vs {report.summary.guidance_documents} guidance docs
          </span>
        )}
      </div>

      {/* KPIs */}
      {report && (
        <div className="grid grid-cols-4 gap-4 mb-6">
          {[
            { label: "Total Findings", value: report.summary.total_findings, color: "#6366f1" },
            { label: "Conflicts", value: report.summary.conflicts, color: "#ef4444" },
            { label: "Gaps", value: report.summary.gaps, color: "#f59e0b" },
            { label: "Stale Guidance", value: report.summary.stale_guidance, color: "#06b6d4" },
          ].map((k) => (
            <div key={k.label} className="glass-card p-5">
              <p className="text-xs uppercase mb-1" style={{ color: "#94a3b8" }}>{k.label}</p>
              <p className="text-3xl font-black" style={{ color: k.color }}>{k.value}</p>
            </div>
          ))}
        </div>
      )}

      {/* Findings */}
      <div className="space-y-4">
        {!report || report.findings.length === 0 ? (
          <div className="glass-card p-12 text-center">
            <p className="text-4xl mb-2">△</p>
            <p className="text-white font-semibold mb-1">No drift findings yet</p>
            <p className="text-sm" style={{ color: "#64748b" }}>
              Ingest both binding RBI Master Directions/circulars and non-binding brochures/posters to detect conflicts and gaps.
            </p>
          </div>
        ) : (
          report.findings.map((f) => {
            const col = SEV_COLOR[f.severity] || "#64748b";
            return (
              <div key={f.finding_id} className="glass-card p-6" style={{ borderColor: `${col}40` }}>
                <div className="flex items-center gap-2 mb-2 flex-wrap">
                  <span className="badge" style={{ color: col, background: `${col}18`, borderColor: `${col}40` }}>
                    {f.severity}
                  </span>
                  <span className="badge" style={{ color: "#cbd5e1", borderColor: "rgba(255,255,255,0.18)" }}>
                    {f.finding_type}
                  </span>
                  <h3 className="font-bold text-white text-sm">{f.title}</h3>
                </div>
                <p className="text-sm mb-3" style={{ color: "#cbd5e1" }}>{f.description}</p>
                <p className="text-xs mb-4" style={{ color: "#10b981" }}>
                  <strong>Recommendation:</strong> {f.recommendation}
                </p>

                <div className="grid grid-cols-2 gap-4">
                  <div className="p-3 rounded-lg" style={{ background: "rgba(6, 182, 212, 0.06)", border: "1px solid rgba(6, 182, 212, 0.2)" }}>
                    <p className="text-xs font-bold mb-2" style={{ color: "#06b6d4" }}>Binding Rule Evidence</p>
                    {f.binding_evidence.length === 0 ? (
                      <p className="text-xs" style={{ color: "#64748b" }}>None matched</p>
                    ) : (
                      f.binding_evidence.map((ev, i) => (
                        <div key={i} className="text-xs mb-2">
                          <p className="font-semibold text-white">{ev.doc_title} {ev.page ? `(p.${ev.page})` : ""}</p>
                          <p className="italic" style={{ color: "#94a3b8" }}>&ldquo;{ev.snippet}&rdquo;</p>
                        </div>
                      ))
                    )}
                  </div>
                  <div className="p-3 rounded-lg" style={{ background: "rgba(245, 158, 11, 0.06)", border: "1px solid rgba(245, 158, 11, 0.2)" }}>
                    <p className="text-xs font-bold mb-2" style={{ color: "#f59e0b" }}>Guidance Brochure / Poster Evidence</p>
                    {f.guidance_evidence.length === 0 ? (
                      <p className="text-xs" style={{ color: "#64748b" }}>Missing from guidance material</p>
                    ) : (
                      f.guidance_evidence.map((ev, i) => (
                        <div key={i} className="text-xs mb-2">
                          <p className="font-semibold text-white">{ev.doc_title} {ev.page ? `(p.${ev.page})` : ""}</p>
                          <p className="italic" style={{ color: "#94a3b8" }}>&ldquo;{ev.snippet}&rdquo;</p>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
