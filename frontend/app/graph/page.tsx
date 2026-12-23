import { Graph, type Doc } from "@/components/Explore";
import { API_BASE, fetchDocuments, fetchAllRelationships } from "@/lib/api";
export default async function Page({
  searchParams,
}: {
  searchParams: Promise<{ doc?: string }>;
}) {
  const docs: Doc[] = [];
  await searchParams;
  let links;
  let topics;
  try {
    links = await fetchAllRelationships();
    topics = await fetch(API_BASE + "/workspace/topics", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null);
    while (true) {
      const batch = await fetchDocuments({ skip: docs.length, limit: 200 });
      docs.push(...batch.documents);
      if (!batch.documents.length || docs.length >= batch.total) break;
    }
  } catch {
    return (
      <section className="desk lab" role="alert">
        Could not load library and relationships.
      </section>
    );
  }
  return (
    <section className="desk lab">
      <h1>Knowledge graph</h1>
      <p>
        {links.relationships.length} recorded links ·{" "}
        {topics
          ? topics.mentions.length +
            " title mentions · " +
            topics.edges.length +
            " shared-topic pairs"
          : "Topic search unavailable"}{" "}
        {topics?.limited ? "(first 500)" : ""}
      </p>
      <Graph
        docs={docs}
        edges={[
          ...links.relationships,
          ...(topics?.mentions || []),
          ...(topics?.edges || []),
        ]}
      />
    </section>
  );
}
