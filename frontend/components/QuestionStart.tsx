"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
export default function QuestionStart(){
  const router = useRouter();
  const [query,setQuery]=useState("");
  const [error,setError]=useState(false);
  function start(text:string){
    if(!text.trim()) return;
    try {sessionStorage.setItem("regulens.pending",text.trim()); router.push("/ask");}
    catch {setError(true)}
  }
  return <>
    <form className="start" onSubmit={e=>{e.preventDefault();start(query)}}>
      <svg width="21" height="21" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M15 15l6 6"/></svg>
      <input aria-label="Ask a regulatory question" required value={query} onChange={e=>setQuery(e.target.value)} placeholder="Ask about a rule, deadline or circular…"/>
      <button type="submit" className="mint">Ask AI ↗</button>
    </form>
    {error&&<p role="alert">Open Ask AI from the menu to enter your question.</p>}
    <div className="suggest"><span>Try</span>
      {[
        ["KYC updates","Under Know Your Customer, how often is periodic updation required for high, medium and low risk customers?"],
        ["Penal charges","Can banks capitalise penal charges or levy them as penal interest?"],
        ["Ombudsman portal","Cite the RBI Ombudsman portal URL or helpline mentioned in the BE(A)WARE booklet or Internal Ombudsman Master Direction."]
      ].map(([label,q])=><button key={label} onClick={()=>start(q)}>{label}</button>)}
    </div>
  </>
}
