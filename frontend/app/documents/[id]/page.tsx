import { fetchDocument, fetchDocumentRelationships, fetchDocumentSections } from "@/lib/api";
import { DocumentAskBox } from "@/components/DocumentAskBox";
import { notFound } from "next/navigation";

import {Reader} from "@/components/Reader";
function StatusBadge({ status }: { status: string }) {
  const label = status.replace(/_/g, " ").toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase());
  return <span className={`badge status-${status.toLowerCase()}`}>{label}</span>;
}

export default async function DocumentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const [doc, sectionsData, lineage] = await Promise.allSettled([
    fetchDocument(id),
    fetchDocumentSections(id),
    fetchDocumentRelationships(id),
  ]);

  if (doc.status === "rejected" || !doc.value) return notFound();
  const document = doc.value;
  const sections = sectionsData.status === "fulfilled" ? sectionsData.value.sections || [] : [];
  const rels = lineage.status === "fulfilled" ? lineage.value : null;
  const title = document.doc_title || document.title;
  const isBinding = document.binding_status === "binding";
  const extractionMethod = document.metadata?.extraction_method;

  return (
    <div className="p-8">
      {/* Header */}
      <div className="glass-card p-6 mb-6">
        <div className="flex items-start justify-between gap-4">
          <div className="flex-1">
            <div className="flex items-center gap-2 flex-wrap mb-2">
              <StatusBadge status={document.status} />
              {document.original_filename?.toLowerCase().endsWith(".pdf") && <Reader source={{document_id:id,title}}/>}
              {document.binding_status && (
                <span
                  className="badge"
                  style={{
                    color: isBinding ? "#06b6d4" : "#f59e0b",
                    background: isBinding ? "rgba(6, 182, 212, 0.1)" : "rgba(245, 158, 11, 0.1)",
                    borderColor: isBinding ? "rgba(6, 182, 212, 0.35)" : "rgba(245, 158, 11, 0.35)",
                  }}
                >
                  {isBinding ? "Binding rule" : "Non-binding guidance"}
                </span>
              )}
              {document.source_type && (
                <span className="badge" style={{ color: "#94a3b8", borderColor: "rgba(148,163,184,0.3)" }}>
                  {document.source_type.replace(/_/g, " ")}
                </span>
              )}
              {extractionMethod && (
                <span className="badge" style={{ color: "#818cf8", borderColor: "rgba(129,140,248,0.3)" }}>
                  {String(extractionMethod).replace(/_/g, " ")}
                </span>
              )}
            </div>
            <h1 className="text-2xl font-black text-white mb-1">{title}</h1>
            <p className="text-sm" style={{ color: "#64748b" }}>
              {document.issuer} · {document.original_filename}
              {document.version && ` · ${document.version}`}
            </p>
            {document.source_url && (
              <a
                href={document.source_url}
                target="_blank"
                rel="noreferrer"
                className="text-xs hover:underline inline-block mt-1"
                style={{ color: "#06b6d4" }}
              >
                Official source: {document.source_url} ↗
              </a>
            )}
          </div>
          <div className="text-right text-sm space-y-1 shrink-0" style={{ color: "#64748b" }}>
            {document.publication_date && (
              <p>Published: {new Date(document.publication_date).toLocaleDateString("en-IN")}</p>
            )}
            {document.effective_date && (
              <p>Effective: {new Date(document.effective_date).toLocaleDateString("en-IN")}</p>
            )}
            <p>{document.section_count} sections · {document.chunk_count} text passages</p>
          </div>
        </div>
        {document.summary && (
          <div className="mt-4 p-4 rounded-lg" style={{ background: "rgba(99, 102, 241, 0.08)", borderLeft: "3px solid #6366f1" }}>
            <p className="text-sm" style={{ color: "#94a3b8" }}>{document.summary}</p>
          </div>
        )}
      </div>

      {/* Questions answered using only this document */}
      <DocumentAskBox documentId={id} title={title} />

      {/* Links to related or newer documents */}
      {rels && (rels.supersedes?.length > 0 || rels.superseded_by?.length > 0) && (
        <div className="glass-card p-6 mb-6">
          <h2 className="text-lg font-bold text-white mb-4">Related Documents and Updates</h2>
          {rels.superseded_by?.length > 0 && (
            <div className="mb-4">
              <p className="text-sm font-semibold mb-2" style={{ color: "#ef4444" }}>
                Newer documents that update or explain this one:
              </p>
              {rels.superseded_by.map((r: { relationship_id: string; relationship_type: string; effective_from?: string; source_info: { document_id: string; title: string } }) => (
                <a
                  key={r.relationship_id}
                  href={`/documents/${r.source_info?.document_id}`}
                  className="citation-card block mb-2"
                  style={{ textDecoration: "none" }}
                >
                  <p className="font-semibold text-white text-sm">{r.source_info?.title}</p>
                  <p className="text-xs mt-1" style={{ color: "#64748b" }}>
                    {r.relationship_type}
                    {r.effective_from && ` · effective from ${new Date(r.effective_from).toLocaleDateString("en-IN")}`}
                  </p>
                </a>
              ))}
            </div>
          )}
          {rels.supersedes?.length > 0 && (
            <div>
              <p className="text-sm font-semibold mb-2" style={{ color: "#10b981" }}>
                Earlier documents this one refers to:
              </p>
              {rels.supersedes.map((r: { relationship_id: string; relationship_type: string; confidence: number; effective_from?: string; target_info: { document_id: string; title: string } }) => (
                <a
                  key={r.relationship_id}
                  href={`/documents/${r.target_info?.document_id}`}
                  className="citation-card block mb-2"
                  style={{ textDecoration: "none" }}
                >
                  <p className="font-semibold text-white text-sm">{r.target_info?.title}</p>
                  <p className="text-xs mt-1" style={{ color: "#64748b" }}>
                    {r.relationship_type.replace(/_/g, " ").toLowerCase()} · Match confidence: {(r.confidence * 100).toFixed(0)}%
                    {r.effective_from && ` · effective from ${new Date(r.effective_from).toLocaleDateString("en-IN")}`}
                  </p>
                </a>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Sections */}
      <div className="glass-card p-6">
        <h2 className="text-lg font-bold text-white mb-4">
          Document Sections ({sections.length})
        </h2>
        {sections.length === 0 ? (
          <p style={{ color: "#64748b" }}>No sections were found in this document.</p>
        ) : (
          <div className="space-y-3">
            {sections.slice(0, 30).map((sec: { section_id: string; section_number?: string; section_title?: string; page_start?: number; page_end?: number; text: string }) => (
              <div
                key={sec.section_id}
                className="p-4 rounded-lg"
                style={{ background: "rgba(99, 102, 241, 0.05)", border: "1px solid rgba(99, 102, 241, 0.12)" }}
              >
                <div className="flex items-center gap-2 mb-2">
                  {sec.section_number && (
                    <span className="text-xs font-bold px-2 py-0.5 rounded" style={{ background: "rgba(99, 102, 241, 0.2)", color: "#818cf8" }}>
                      §{sec.section_number}
                    </span>
                  )}
                  {sec.section_title && (
                    <p className="font-semibold text-white text-sm">{sec.section_title}</p>
                  )}
                  {sec.page_start && (
                    <span className="ml-auto text-xs" style={{ color: "#64748b" }}>
                      p.{sec.page_start}{sec.page_end && sec.page_end !== sec.page_start ? `–${sec.page_end}` : ""}
                    </span>
                  )}
                </div>
                <p className="text-xs" style={{ color: "#94a3b8", lineHeight: "1.7" }}>
                  {sec.text.substring(0, 380)}
                  {sec.text.length > 380 && "…"}
                </p>
              </div>
            ))}
            {sections.length > 30 && (
              <p className="text-sm text-center" style={{ color: "#64748b" }}>
                …and {sections.length - 30} more sections
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
