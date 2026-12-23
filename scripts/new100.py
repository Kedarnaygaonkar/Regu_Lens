"""Third audit. Run python scripts/new100.py NEW.json --seed 480792."""
from pathlib import Path
import os,random
import confirm100
import audit100 as a
from audit100 import K,O,R,C,S,h
if os.getenv("BASE_APP"):
    h.ROOT=Path(os.environ["BASE_APP"])
    h.URL="http://127.0.0.1:8018"

def cases(rng):
    facts=a.facts+[
        (K,"time allowed to furnish updated information to CKYCR","within seven days"),
        (K,"maximum time for uploading records to CKYCR on account opening","within 10 days of commencement"),
        (K,"interval for periodic updation of medium risk customers","every eight years"),
        (C,"time allowed to close a credit card account after seeking confirmation without consent","seven working days from the date of seeking"),
        (O,"time allowed for reporting appointment of the IO to Reserve Bank","within five working days"),
        (O,"experience required for an IO working in banking areas","minimum seven years"),
        (R,"threshold for customer notification for zero liability in a third party breach","within three working days"),
        (S,"time without a reply after the bank received the complaint","within 30 days after the bank received")]
    previous=a.cases(random.Random(936185)) + confirm100.cases(random.Random(278357))
    exclude={frozenset(x[2].items()) for x in previous if x[0]=="multi"}
    pairs=[(x,y) for i,x in enumerate(facts) for y in facts[i+1:] if x[0]!=y[0] and
           frozenset([(x[0],x[2]),(y[0],y[2])]) not in exclude]
    out=[]
    # Include a dedicated set of appointment reporting comparisons.
    appointment=[pair for pair in pairs if any(t[2]=="within five working days" for t in pair)]
    selected=rng.sample(appointment, min(10,len(appointment)))
    selected+=rng.sample([pair for pair in pairs if pair not in selected],70-len(selected))
    rng.shuffle(selected)
    for x,y in selected:
        if rng.randrange(2):x,y=y,x
        q=rng.choice(["For each source, cite the applicable clause. Under {0}, what is the {1}; under {2}, what is the {3}?",
        "What does {0} say about the {1} compared to {2} on the {3}?",
        "According to {0}, explain the {1} whereas according to {2}, explain the {3}.",
        "State the {1} in {0}, and the {3} in {2}.",
        "Compare {0} on {1} versus {2} on {3}. Give the supporting passages."]).format(*x[:2],*y[:2])
        out.append(("multi",q,{x[0]:x[2],y[0]:y[2]}, {},None))
    for t,q,p in rng.sample(facts,10):
        out.append(("single",f"Can you cite the {q} under {t}?",{t:p},{},None))
    old="Penal Charges in Loan Accounts"
    edge=(R,old,"CONSOLIDATES","2025-11-28")
    # Sample different treatments of the reviewed instrument across dates.
    history=[c for c in previous if c[0]=="historical"]
    for i,(_,q,f,opts,_) in enumerate(rng.sample(history,6)):
        topic=q.split("about ")[-1].rstrip("?")
        out.append(("historical",f"Under {old} as it stood on the selected date, cite the clause about {topic}.",f,{"as_of":f"2024-{i+6:02d}-14"},"none"))
    for _,q,f,opts,_ in rng.sample(history,6):
        topic=q.split("about ")[-1].rstrip("?")
        out.append(("both-versions",f"What do both the old {old} circular and its successor say about {topic}?",{old:f[old],R:f[old]},{"include_superseded":True},edge))
    for i,(_,q,f,opts,_) in enumerate(rng.sample([c for c in previous if c[0]=="successor"],8)):
        topic=q.split("treatment of ")[-1].split("say about ")[-1].split("?")[0].rstrip(".")
        out.append(("successor",f"Which directions replaced {old} for commercial banks? Give a passage regarding {topic}.", f,{"as_of":"2025-11-28" if i%2 else "2026-03-01"},edge))
    assert len({x[1] for x in out})==len(out)==100
    return out
if __name__=="__main__":
    h.real_cases=cases
    h.main()
