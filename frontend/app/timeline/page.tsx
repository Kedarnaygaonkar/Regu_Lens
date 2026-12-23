import { Timeline, type Doc } from "@/components/Explore";
import { fetchDocuments, fetchAllRelationships } from "@/lib/api";
export default async function Page({
  searchParams,
}: {
  searchParams: Promise<{ doc?: string }>;
}) {
  const docs: Doc[] = [];
  const { doc } = await searchParams;
  let links;
  try {
    links = await fetchAllRelationships();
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
      <h1>Regulatory timeline</h1>
      <Timeline docs={docs} edges={links.relationships} initial={doc || ""} />
    </section>
  );
}
