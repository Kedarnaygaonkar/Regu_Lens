"""Run one frozen question set with no access to expected answers from the app.

Example: python scripts/holdout_check.py before.json --seed 5841
Repeat with a new output name on the other checkout. Never tune on this set.
Real cases use the local HTTP service. Fictional cases use an isolated in-memory database.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import random
import re
import sys
import tempfile
import time
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8000"
# Each fact requires a complete matching span in a citation from its own source.
FACTS = [
    ("Know Your Customer", "the deadline for uploading KYC records to CKYCR", r"CKYCR within 10 days"),
    ("Internal Ombudsman", "the time for escalation of other rejected complaints to the IO", r"20 days of receipt"),
    ("Credit Card and Debit Card", "the time to honor a paid-up credit card closure request", r"closure.{0,75}seven working days"),
    ("Responsible Business Conduct", "the time allowed for shadow reversal of an unauthorised electronic transaction", r"shadow reversal.{0,150}10 working days"),
    ("Know Your Customer", "whether blinking or smiling is compulsory during a V-CIP liveness check", r"not mandatory for liveness"),
    ("Credit Card and Debit Card", "the past due threshold for late payment charges", r"more than three days"),
    ("Responsible Business Conduct", "the switchover date for penal charges on existing loans", r"June 30, 2024"),
    ("Know Your Customer", "the interval for periodic updation of medium risk customers", r"eight years for medium"),
]


def real_cases(rng):
    cases = []
    for i, (title, subject, fact) in enumerate(FACTS):
        cases.append(("single", f"Under {title}, what does the text say about {subject}?", {title: fact}, {}, None))
    pairs = [(x,y) for x in FACTS for y in FACTS if x[0]<y[0]]
    for x,y in rng.sample(pairs, 8):
        if rng.randrange(2):
            x,y = y,x
        q = rng.choice(["Compare {0} on {1} with {2} on {3}.",
                        "Give both findings: {1} in {0}; {3} in {2}.",
                        "What does {0} say about {1}, and what does {2} say about {3}?"])
        cases.append(("multi",q.format(*x[:2],*y[:2]),{x[0]:x[2],y[0]:y[2]}, {}, None))
    old, new = "Penal Charges in Loan Accounts", "Responsible Business Conduct"
    edge = (new,old,"CONSOLIDATES","2025-11-28")
    cases += [
        ("version","Which directions replaced the Penal Charges in Loan Accounts circular for commercial banks? Give the switchover date for existing loans.",{new:r"June 30, 2024"},{},edge),
        ("version","Show both the old Penal Charges in Loan Accounts circular and its successor on capitalisation of penal charges.",{old:r"no capitali[sz]ation",new:r"no capitali[sz]ation"},{"include_superseded":True},edge),
        ("version","Under the penal charges circular, can a lender add penal interest to its rate of interest?",{old:r"shall not be levied.{0,40}penal interest"},{"as_of":"2025-11-27"},"none"),
        ("version","As of the selected day which instrument supersedes the penal charges circular? Cite the fresh loans start date.",{new:r"April 1, 2024"},{"as_of":"2025-11-28"},edge),
        ("negative","What does the ECB require for euro repo collateral haircuts?",{}, {},None),
        ("negative","What is the GST registration threshold for a bakery in Canada?",{}, {},None),
    ]
    return cases


def score(answer, sources, facts, edge):
    citations = answer["citations"]
    ids = {c["document_id"] for c in citations}
    notes = answer["supersession_notes"]
    good = []
    for title, expression in facts.items():
        if any(title.lower() in sources[c["document_id"]].lower() and
               re.search(expression," ".join(c["exact_snippet"].split()),re.I) for c in citations):
            good.append(title)
    linked = True
    if edge == "none":
        linked = not notes
    elif edge:
        src,dst,kind,day=edge
        linked = any(src in sources.get(n["source_document_id"],"") and dst in sources.get(n["target_document_id"],"")
                     and n["relationship_type"]==kind and str(n["effective_from"]).startswith(day) for n in notes)
    only_expected = all(any(t.lower() in sources[did].lower() for t in facts) for did in ids)
    ok = (not answer["abstained"] and len(good)==len(facts) and linked and only_expected
          if facts else answer["abstained"] and not citations)
    return {"pass":ok, "matched":good,"link_ok":linked,"only_expected":only_expected}


def run_case(call, case, sources, check_chunk):
    category, q, facts, opts, edge = case
    payload = dict(question=q,**opts)
    start = time.perf_counter()
    ans = call(payload)
    ms = (time.perf_counter()-start)*1000
    for c in ans["citations"]:
        raw = check_chunk(c["chunk_id"])
        assert c["document_id"] == raw["document_id"] and c["page"] == raw["page_start"]
        assert c["exact_snippet"] in raw["text"] and c["chunk_id"] in ans["retrieved_chunk_ids"]
    return dict(category=category,payload=payload,expected=facts,edge=edge,
                score=score(ans,sources,facts,edge),ms=round(ms,3),answer=ans["answer"],
                citations=ans["citations"],notes=ans["supersession_notes"],status=ans["status"])


def simulated(rng):
    os.environ.update(STORAGE_BACKEND="mongomock",LLM_PROVIDER="local_extractive",
                      EMBEDDING_PROVIDER="local",CITATION_MIN_SCORE="0.22")
    sys.path.insert(0,str(ROOT/"backend"))
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_sync_db,is_mock_db
    from app.config import get_settings
    with tempfile.TemporaryDirectory() as folder:
        os.environ["UPLOAD_DIR"]=folder
        get_settings.cache_clear()
        db=get_sync_db()
        assert is_mock_db()
        with TestClient(app) as client:
            def post(path,**kwargs):
                res=client.post(path,**kwargs)
                res.raise_for_status()
                return res.json()
            names=rng.sample("Maple Copper Lilac Pearl Tundra Citrus Saffron Fern Poplar Harbor Hazel Comet Moss Atlas Pine Violet Quartz Flint Coral Azure".split(),12)
            sources={}
            cases=[]
            for g,kind in enumerate(["REPLACES","SUPERSEDES","CONSOLIDATES","AMENDS"]):
                topic=rng.choice(["dispatch","storage","inspection","reporting"])
                a,b,c=[x+" "+topic.title()+" Notice" for x in names[g*3:g*3+3]]
                days=rng.sample(range(11,88),3)
                ids=[]
                for t,n,dt in zip([a,b,c],days,["2020-02-01","2023-04-01","2025-09-01"]):
                    text=f"1 General conditions\nThe {topic} deadline for warehouse operators is {n} business days from receipt. Keep the signed receipt in the register."
                    did=post("/documents/upload",data={"title":t,"effective_date":dt},
                             files={"file":("terms.txt",text.encode(),"text/plain")})["document_id"]
                    sources[did]=t
                    ids.append(did)
                for j,rel,day in [(1,kind,"2023-04-01"),(2,"REPLACES","2025-09-01")]:
                    post("/relationships",json=dict(source_document_id=ids[j],target_document_id=ids[j-1],
                          relationship_type=rel,effective_from=day+"T00:00:00"))
                def expect(*ix):
                    return {[a,b,c][k]:rf"\b{days[k]} business days" for k in ix}
                cases.extend([
                  ("fixture-history",f"Before the change, what was the {topic} deadline under {a}?",expect(0),{"as_of":"2023-03-31"},"none"),
                  ("fixture-pair",f"Contrast the {topic} deadline under {a} with {b}. Which notice changed the time limit?",expect(0,1),{"as_of":"2023-04-01","include_superseded":True},(b,a,kind,"2023-04-01")),
                  ("fixture-chain",f"What is the current version that replaces {b} and how many business days are allowed for {topic}?",expect(2),{},(c,b,"REPLACES","2025-09-01")),
                  ("fixture-three",f"Compare {a}, {b} and {c} on the {topic} deadline for warehouse operators.",expect(0,1,2),{"include_superseded":True},(c,b,"REPLACES","2025-09-01"))
                ])
            return [run_case(lambda body:post("/ask",json=body),case,sources,lambda cid:db.chunks.find_one({"chunk_id":cid})) for case in cases]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--seed",type=int,required=True)
    args=parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    rng=random.Random(args.seed)
    cases=real_cases(rng)
    s=requests.Session()
    def api(path,body=None):
        res=s.request("POST" if body else "GET",URL+path,json=body,timeout=90)
        res.raise_for_status()
        return res.json()
    sources={d["document_id"]:d["title"] for d in api("/documents")["documents"]}
    assert len(sources)==8
    records=[]
    for round_id in range(3):
        order=list(range(len(cases)))
        rng.shuffle(order)
        for i in order:
            r=run_case(lambda payload:api("/ask",payload),cases[i],sources,lambda cid:api("/chunks/"+cid))
            records.append(dict(index=i,cycle=round_id,**r))
    synthetic=simulated(rng)
    result=dict(seed=args.seed,script_hash=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                real=records,synthetic=synthetic)
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf8")
    print("Saved",len(records),"HTTP responses and",len(synthetic),"isolated responses.")

if __name__=="__main__":
    main()
