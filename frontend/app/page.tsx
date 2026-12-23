import {Analytics} from "@/components/Explore";
import Link from "next/link";
import { fetchDocuments, fetchHealth } from "@/lib/api";

import QuestionStart from "@/components/QuestionStart";

type Doc = {document_id:string;title:string;issuer:string;status:string;publication_date?:string;source_type?:string};

export default async function Dashboard() {
  const [health, docsData] = await Promise.allSettled([
    fetchHealth(),
    fetchDocuments({ limit: 200 }),
  ]);

  const healthOk = health.status === "fulfilled" && health.value?.status === "healthy";
  const docs = docsData.status === "fulfilled" ? docsData.value : { documents: [], total: 0 };
  const recentDocs = (docs.documents || []).slice(0, 5);

  const statusCounts = (docs.documents || []).reduce(
    (acc: Record<string, number>, doc: { status: string }) => {
      acc[doc.status] = (acc[doc.status] || 0) + 1;
      return acc;
    },
    {}
  );

  const loaded = docsData.status === "fulfilled";
  const count = (name:string) => loaded ? statusCounts[name] || 0 : "—";
  return <div className="desk">
    <header className="dashhead"><h1>Dashboard</h1><div className="service"><i style={{background:healthOk?"#61e1bf":"#ffa578"}}/>{healthOk?"System Online":"API offline"}</div></header>
    <section className="hero">
      <svg aria-hidden="true" viewBox="0 0 420 350" className="contours" fill="none">
        {Array.from({length:36},(_,i)=><ellipse key={i} cx={252+i*1.5} cy={168-i*0.65} rx={57+i*4.5} ry={38+i*3.65} transform={"rotate("+(-53+i*1.4)+" 255 170)"} stroke={i%6===0?"#a2ffe8":"#58bdba"} strokeWidth=".8" opacity={.78-i*.011}/>)}
      </svg>
      <small>RBI research workspace</small>
      <h2>Ask your library.</h2>
      <p>Compare regulations and trace each answer to the original page.</p>
      <QuestionStart/>
    </section>
    <div className="numbers">
      {[[loaded?docs.total:"—","Documents"],[count("CURRENT"),"Current"],[count("GUIDANCE"),"Guidance"],[count("SUPERSEDED"),"Superseded"]].map(([v,label])=><Link key={label} href="/documents"><span>{label}</span><strong>{v}</strong></Link>)}
    </div>
    {loaded&&docs.total>docs.documents.length&&<p>Status totals cover the latest {docs.documents.length} records.</p>}
    {loaded && <Analytics docs={docs.documents||[]}/>}
    <div className="deskGrid">
      <section className="library"><header><h2>Recent documents</h2><Link href="/documents">View all →</Link></header>
        {!loaded?<p role="alert">The library could not be loaded.</p>:!recentDocs.length?<Link href="/upload">Upload the first document →</Link>:
          recentDocs.map((doc:Doc)=><Link key={doc.document_id} href={"/documents/"+doc.document_id} className="book">
            <svg viewBox="0 0 24 24" width="34" height="36" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" fill="none" aria-hidden="true"><path d="M5 2h9l5 5v15H5zM14 2v6h5M9 12h6M9 16h5"/></svg>
            <div><b>{doc.title.replace(/^RBI (?:Master Direction|Circular) — /,"")}</b>
              <p>{doc.source_type?.replaceAll("_"," ")} · {doc.publication_date?new Date(doc.publication_date).toLocaleDateString("en-GB",{day:"numeric",month:"short",year:"numeric",timeZone:"UTC"}):"Undated"}</p>
            </div>
            <span className={"badge status-"+doc.status.toLowerCase()}>{doc.status.replaceAll("_"," ")}</span>
          </Link>)}
      </section>
      <section className="shortcuts"><h2>Quick actions</h2>
        {[["/upload","Upload a document","Add a PDF or text file"],["/search","Search passages","Find a clause or term"],["/relationships","Explore versions","Check effective dates"],["/evaluation","View evaluation","Review test results"]].map(([url,name,desc])=>
          <Link key={url} href={url}><div><b>{name}</b><p>{desc}</p></div><span>↗</span></Link>)}
      </section>
    </div>
  </div>
}
