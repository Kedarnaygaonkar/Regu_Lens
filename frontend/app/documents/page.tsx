import { fetchDocuments } from "@/lib/api";
import Link from "next/link";

function StatusBadge({ status }: { status: string }) {
  const label = status.replace(/_/g, " ").toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase());
  return <span className={`badge status-${status.toLowerCase()}`}>{label}</span>;
}

function BindingBadge({ binding }: { binding?: string }) {
  if (!binding) return null;
  const isBinding = binding === "binding";
  return (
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
  );
}

export default async function DocumentsPage({
  searchParams,
}: {
  searchParams: Promise<{ status?: string; issuer?: string; source_type?: string }>;
}) {
  const params = await searchParams;
  const data = await fetchDocuments({
    status: params.status,
    issuer: params.issuer,
    source_type: params.source_type,
    limit: 100,
  }).catch(() => ({ documents: [], total: 0 }));
  const docs = data.documents || [];

  return (
    <div className="p-8">
      <div className="flex items-center justify-between mb-8">
        <div>
          <h1 className="text-3xl font-black mb-1">
            <span className="gradient-text">Document Library</span>
          </h1>
          <p style={{ color: "#94a3b8" }}>
            {data.total} RBI rules, circulars, and learning materials available
          </p>
        </div>
        <Link href="/upload" className="btn-primary">+ Add a Document</Link>
      </div>

      {/* Filters */}
      <div className="glass-card p-4 mb-6 flex flex-wrap gap-2 items-center">
        <span className="text-xs uppercase mr-2" style={{ color: "#64748b" }}>Document type:</span>
        {["", "master_direction", "circular", "brochure", "poster"].map((st) => (
          <Link
            key={st || "all-src"}
            href={st ? `/documents?source_type=${st}` : "/documents"}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
              params.source_type === st || (!params.source_type && !st && !params.status)
                ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/30"
                : "text-gray-400 hover:text-white"
            }`}
          >
            {st ? st.replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase()) : "All types"}
          </Link>
        ))}
        <span className="text-xs uppercase ml-4 mr-2" style={{ color: "#64748b" }}>Status:</span>
        {["CURRENT", "AMENDED", "SUPERSEDED"].map((s) => (
          <Link
            key={s}
            href={`/documents?status=${s}`}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
              params.status === s
                ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30"
                : "text-gray-400 hover:text-white"
            }`}
          >
            {s === "CURRENT" ? "Current" : s === "AMENDED" ? "Amended" : "Older / replaced"}
          </Link>
        ))}
      </div>

      {docs.length === 0 ? (
        <div className="glass-card p-16 text-center">
          <p className="text-5xl mb-4">◫</p>
          <p className="text-xl font-bold text-white mb-2">No documents found</p>
          <p style={{ color: "#64748b" }}>
            <Link href="/upload" style={{ color: "#6366f1" }}>Add a document to get started →</Link>
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {docs.map((doc: {
            document_id: string;
            title: string;
            doc_title?: string;
            issuer: string;
            document_type: string;
            source_type?: string;
            binding_status?: string;
            status: string;
            effective_date?: string;
            publication_date?: string;
            version?: string;
            section_count?: number;
            chunk_count?: number;
          }) => (
            <Link
              key={doc.document_id}
              href={`/documents/${doc.document_id}`}
              className="glass-card p-5 flex items-center justify-between hover:scale-[1.005] transition-transform block"
              style={{ textDecoration: "none" }}
            >
              <div className="flex-1">
                <div className="flex items-center gap-2 flex-wrap mb-1">
                  <p className="font-bold text-white">{doc.doc_title || doc.title}</p>
                  <StatusBadge status={doc.status} />
                  <BindingBadge binding={doc.binding_status} />
                </div>
                <p className="text-sm" style={{ color: "#64748b" }}>
                  {doc.issuer} · {doc.source_type || doc.document_type}
                  {doc.version && ` · ${doc.version}`}
                  {(doc.effective_date || doc.publication_date) &&
                    ` · In effect from: ${new Date(doc.effective_date || doc.publication_date!).toLocaleDateString("en-IN")}`}
                </p>
              </div>
              <div className="text-right text-xs ml-6" style={{ color: "#64748b" }}>
                <p>{doc.section_count ?? 0} sections</p>
                <p>{doc.chunk_count ?? 0} text passages</p>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
