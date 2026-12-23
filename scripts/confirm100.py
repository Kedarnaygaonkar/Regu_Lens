"""Second audit. Run python scripts/confirm100.py NEW.json --seed 278357."""
from pathlib import Path
import os,random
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
    previous=a.cases(random.Random(936185))
    exclude={frozenset(x[2].items()) for x in previous if x[0]=="multi"}
    pairs=[(x,y) for i,x in enumerate(facts) for y in facts[i+1:] if x[0]!=y[0] and
           frozenset([(x[0],x[2]),(y[0],y[2])]) not in exclude]
    out=[]
    for x,y in rng.sample(pairs,70):
        if rng.randrange(2):x,y=y,x
        q=rng.choice(["I need two citations. In {0}, what is the {1}; in {2}, what is the {3}?",
        "Contrast {0} on {1} against {2} on {3}.",
        "Give both answers with sources. What is the {1} under {0}, and what is the {3} under {2}?",
        "According to {0}, give the {1} while according to {2}, give the {3}.",
        "Find the {1} in {0} versus the {3} in {2}."]).format(*x[:2],*y[:2])
        out.append(("multi",q,{x[0]:x[2],y[0]:y[2]}, {},None))
    for t,q,p in facts[-8:]+[facts[6],facts[15]]:
        out.append(("single",f"Under {t}, give a citation showing the {q}.",{t:p},{},None))
    old="Penal Charges in Loan Accounts"
    edge=(R,old,"CONSOLIDATES","2025-11-28")
    shared=[("the intent of levying charges and credit discipline","inculcate a sense of credit discipline"),
      ("communicating charges in reminders sent to borrowers","applicable penal charges shall be communicated"),
      ("what must be communicated for each instance of levy","instance of levy of penal charges"),
      ("how reasonable the quantum must be relative to non-compliance","reasonable and commensurate"),
      ("discrimination within a particular loan or product category","without being discriminatory"),
      ("penal charges or similar charges on loans regardless of name","similar charges on loans")]
    for i,(q,p) in enumerate(shared):
        out.append(("historical",f"According to the original {old} circular, what was stated about {q}?",{old:p},{"as_of":f"2025-{i+3:02d}-11"},"none"))
        out.append(("both-versions",f"Show both the {old} circular and its successor on {q} for commercial banks.",{old:p,R:p},{"include_superseded":True},edge))
    for i,(q,p) in enumerate([("a Committee with delegated powers approving the policy","Committee to which powers have been delegated"),
        ("different charges in the same product category depending on loan amount","depending upon the amount of loan"),
        ("upfront disclosure in the loan agreement and KFS","upfront in the loan agreement"),
        ("website display under Interest rates and Service Charges","Interest rates and Service Charges"),
        ("cash credit, overdraft and co-lending portfolios","cash credit, overdraft"),
        ("foreign currency loans excluded from these instructions","other foreign currency loans"),
        ("the credit risk premium on the devolved amount","credit risk premium"),
        ("penalty on a funded facility for non-repayment by the due date","non-repayment by the borrower")]):
        out.append(("successor",f"What does the successor to {old} say about {q}? Identify the version link.",{R:p},{"as_of":"2025-11-28" if i%2 else "2026-01-31"},edge))
    assert len({x[1] for x in out})==len(out)==100
    return out
if __name__=="__main__":
    h.real_cases=cases
    h.main()
