"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

const items = [
  ["/", "Dashboard", "M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z"],
  ["/ask","Ask AI","M3 4h18v13H9l-6 4z M8 9h8 M8 13h5"],
  ["/search","Search","M16 16l5 5 M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0"],
  ["/history","History & saved","M4 4v6h6 M4 10a9 9 0 1 1 1 7 M12 7v5l3 2"],
  ["/documents","Documents","M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6 M9 17h5"],
  ["/upload","Upload","M12 16V3 M6 9l6-6 6 6 M3 15v6h18v-6"],
  ["/graph","Knowledge graph","M9 5a3 3 0 1 0 6 0 3 3 0 1 0-6 0 M2 18a3 3 0 1 0 6 0 3 3 0 1 0-6 0 M16 18a3 3 0 1 0 6 0 3 3 0 1 0-6 0 M10 8l-4 7 M14 8l4 7 M8 18h8"],
  ["/timeline","Timeline","M4 5h16v16H4z M4 10h16 M8 3v4 M16 3v4 M8 14h2 M14 14h2"],
  ["/relationships","Relationships","M9 5H3v5h6z M21 14h-6v5h6z M9 7h6v7 M6 10v7h9"],
  ["/detection","Drift & audit","M12 2l9 4v6q-1 7-9 10-8-3-9-10V6z M8 12l3 3 5-6"],
  ["/evaluation","Evaluation","M4 3v17h17 M8 15v-4 M13 15V5 M18 15V8"],
];

export function Sidebar(){
  const path = usePathname();
  const [open,setOpen] = useState(false);
  return <aside className={"rail "+(open?"expanded":"")} onKeyDown={e=>{if(e.key==="Escape")setOpen(false)}}>
    <div className="brand"><Link href="/" onClick={()=>setOpen(false)}>
      <svg width="34" height="34" viewBox="0 0 36 36" fill="none" aria-hidden="true"><circle cx="16" cy="16" r="13" stroke="currentColor" strokeWidth="3"/><circle cx="16" cy="16" r="8" stroke="currentColor" strokeWidth="1.5"/><path d="M25 25l9 9M9 16h14" stroke="currentColor" strokeWidth="3"/></svg>ReguLens</Link>
      <button aria-controls="primary" aria-expanded={open} onClick={()=>setOpen(!open)}>{open?"Close ✕":"Menu ☰"}</button></div>
    <nav id="primary" aria-label="Main navigation">{items.map(([href,label,d],i)=><div key={href}>
      {[0,4,6].includes(i)&&<small>{i===0?"Workspace":i===4?"Library":"Analysis"}</small>}
      <Link href={href} aria-current={(path===href||path.startsWith(href+"/"))?"page":undefined} onClick={()=>setOpen(false)}>
        <svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round" fill="none" aria-hidden="true"><path d={d}/></svg>{label}
      </Link></div>)}</nav>
    <div className="railFoot">ReguLens <span>v1.1</span><p>Regulatory research</p></div>
  </aside>
}
