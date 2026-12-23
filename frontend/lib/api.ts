// API client for ReguLens backend

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export async function fetchHealth() {
  const res = await fetch(`${API_BASE}/health`, { cache: "no-store" });
  return res.json();
}

export async function fetchDocuments(params?: {
  status?: string;
  issuer?: string;
  source_type?: string;
  binding_status?: string;
  skip?: number;
  limit?: number;
}) {
  const url = new URL(`${API_BASE}/documents`);
  if (params?.status) url.searchParams.set("status", params.status);
  if (params?.issuer) url.searchParams.set("issuer", params.issuer);
  if (params?.source_type) url.searchParams.set("source_type", params.source_type);
  if (params?.binding_status) url.searchParams.set("binding_status", params.binding_status);
  if (params?.skip !== undefined) url.searchParams.set("skip", String(params.skip));
  if (params?.limit !== undefined) url.searchParams.set("limit", String(params.limit));
  const res = await fetch(url.toString(), { cache: "no-store" });
  return res.json();
}

export async function fetchDocument(id: string) {
  const res = await fetch(`${API_BASE}/documents/${id}`, { cache: "no-store" });
  if (!res.ok) return null;
  return res.json();
}

export async function fetchDocumentSections(id: string) {
  const res = await fetch(`${API_BASE}/documents/${id}/sections`, { cache: "no-store" });
  return res.json();
}

export async function fetchDocumentRelationships(id: string) {
  const res = await fetch(`${API_BASE}/documents/${id}/relationships`, { cache: "no-store" });
  return res.json();
}

export async function fetchAllRelationships(relationshipType?: string) {
  const url = new URL(`${API_BASE}/relationships`);
  if (relationshipType) url.searchParams.set("relationship_type", relationshipType);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return res.json();
}

export async function createRelationship(payload: {
  source_document_id: string;
  target_document_id: string;
  relationship_type: string;
  confidence?: number;
  effective_from?: string;
  evidence?: string[];
  affected_sections?: string[];
}) {
  const res = await fetch(`${API_BASE}/relationships`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to create relationship" }));
    throw new Error(err.detail || "Failed to create relationship");
  }
  return res.json();
}

export async function deleteRelationship(relationshipId: string) {
  const res = await fetch(`${API_BASE}/relationships/${relationshipId}`, { method: "DELETE" });
  return res.json();
}

export async function resolveOperativeRule(documentId: string) {
  const res = await fetch(`${API_BASE}/relationships/resolve/${documentId}`, { cache: "no-store" });
  return res.json();
}

export async function autoDetectRelationships() {
  const res = await fetch(`${API_BASE}/relationships/auto-detect`, { method: "POST" });
  return res.json();
}

export async function compareDocuments(sourceId: string, targetId: string) {
  const url = new URL(`${API_BASE}/relationships/compare`);
  url.searchParams.set("source_id", sourceId);
  url.searchParams.set("target_id", targetId);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return res.json();
}

export async function search(query: string, topK = 10, includeSuperseded = false, sourceType?: string) {
  const filters: Record<string, string> = {};
  if (sourceType) filters.source_type = sourceType;
  const res = await fetch(`${API_BASE}/search`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, top_k: topK, include_superseded: includeSuperseded, filters }),
  });
  return res.json();
}

export async function ask(
  question: string,
  topK = 10,
  includeSuperseded = false,
  documentId?: string
) {
  const res = await fetch(`${API_BASE}/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      top_k: topK,
      include_superseded: includeSuperseded,
      use_cross_document_reasoning: !documentId,
      ...(documentId ? { document_id: documentId } : {}),
    }),
  });
  return res.json();
}

export async function uploadDocument(formData: FormData) {
  const res = await fetch(`${API_BASE}/documents/upload`, {
    method: "POST",
    body: formData,
  });
  return res.json();
}

export async function fetchDriftReport(persist = false) {
  const res = await fetch(`${API_BASE}/detection/drift?persist=${persist}`, { cache: "no-store" });
  return res.json();
}

export async function fetchDuplicates() {
  const res = await fetch(`${API_BASE}/detection/duplicates`, { cache: "no-store" });
  return res.json();
}

export async function runDuplicateDetection() {
  const res = await fetch(`${API_BASE}/detection/duplicates/run`, { method: "POST" });
  return res.json();
}

export function getAuditExportUrl(format: "markdown" | "json") {
  return `${API_BASE}/detection/export?format=${format}`;
}

export async function fetchEvaluationCases() {
  const res = await fetch(`${API_BASE}/evaluation/cases`, { cache: "no-store" });
  return res.json();
}

export async function fetchEvaluationResults(systemName?: string) {
  const url = new URL(`${API_BASE}/evaluation/results`);
  if (systemName) url.searchParams.set("system_name", systemName);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return res.json();
}

export async function runEvaluation(system: string) {
  const res = await fetch(`${API_BASE}/evaluation/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ system }),
  });
  return res.json();
}

export async function seedEvaluationCases() {
  const res = await fetch(`${API_BASE}/evaluation/cases/seed`, { method: "POST" });
  return res.json();
}

export function getEvaluationExportUrl(format: "markdown" | "json") {
  return `${API_BASE}/evaluation/export?format=${format}`;
}
