"""Local evidence audit. Run python scripts/audit100.py RESULT.json --seed 936185."""
import holdout_check as h
import re, json, hashlib, sys
from pathlib import Path
K,O,R,C,S="Know Your Customer","Internal Ombudsman","Responsible Business Conduct","Credit Card and Debit Card","Managing Risks in Outsourcing of Financial Services"
facts=[
(K,"age limit for a utility bill used as proof of address","not more than two months"),
(K,"permitted age of the XML file or QR code generation date for V-CIP","not older than three working days"),
(K,"initial operational period of a small account","initially for a period of 12 months"),
(K,"review time for the entire relaxation provisions for small accounts","after 24 months"),
(K,"periodic updation frequency for high-risk customers","every two years for high"),
(K,"periodic updation frequency for low-risk customers","every 10 years for low"),
(K,"minimum time to keep records of international and domestic transactions","at least five years from the date of transaction"),
(K,"deadline to obtain a declaration about the local address after opening the account","within a period of 30 days of opening"),
(K,"deadline for positive confirmation of a declared address","within two months"),
(K,"time allowed to submit an OVD with current address","within a period of three months"),
(O,"age ceiling for the IO before completing the term","70 years of age"),
(O,"minimum fixed term of the IO or Dy. IO","not less than three years"),
(O,"advance period for starting the fresh appointment process before expiry","at least three months in advance"),
(O,"deadline for appointing a replacement from the date of vacancy","within three months from the date of vacancy"),
(O,"minimum review time for the IO to review complaints","at least 10 days for review"),
(O,"maximum total tenure of the IO including extensions","exceed five years"),
(O,"deadline for communicating a final complaint decision","within a period of 30 days"),
(O,"deadline to inform the Reserve Bank about a vacancy","within 10 working days"),
(R,"minimum hours for public transactions on weekdays","four hours on weekdays"),
(R,"hours for public transactions on Saturdays","two hours on Saturdays"),
(R,"interval for reporting customer care aspects to the Board of Directors","every six months"),
(R,"maximum time for determining customer liability on an unauthorised transaction complaint","90 days"),
(R,"period without customer induced transactions for an inoperative account","over two years"),
(R,"deadline for reversing an unauthorised electronic transaction by shadow reversal","10 working days"),
(C,"deadline for obtaining consent through e-mail or SMS after the credit transaction","within seven days of the credit transaction"),
(C,"deadline for updating CIC status after settlement by a defaulter","within 30 days from the date of settlement"),
(C,"time allowed for a reply from the cardholder before inactive account closure","within a period of 30 days"),
(C,"past due duration before late payment charges apply","more than three days"),
(C,"activation delay from date of issuance that triggers confirmation","more than 30 days from the date of issuance"),
(S,"deadline for notifying RBI after detection of a cyber incident by the service provider","within six hours"),
(S,"maximum time frame fixed for responding to complaints","maximum 30 days")]
def cases(rng):
    out=[]
    for t,q,p in facts[:8]+facts[10:15]+facts[18:20]+facts[24:26]+facts[30:]:
        out.append(("single",f"According to {t}, what is the {q}? Please cite the passage.",{t:p},{},None))
    pairs=[(i,j) for i,x in enumerate(facts) for j,y in enumerate(facts) if i<j and x[0]!=y[0]]
    rng.shuffle(pairs)
    used=set()
    for i,j in pairs:
        if len(out)>=74:break
        if (i,j) in used:continue
        used.add((i,j))
        if rng.randrange(2):i,j=j,i
        a,b=facts[i],facts[j]
        q=rng.choice(["According to {0}, what is the {1}; according to {2}, what is the {3}?",
          "Compare {0} on the {1} with {2} on the {3}. Cite each source.",
          "Give the {1} under {0}, and the {3} under {2}.",
          "Under {0} explain the {1}; under {2} explain the {3}.",
          "What is the {1} in {0} versus the {3} in {2}?"]).format(*a[:2],*b[:2])
        out.append(("multi",q,{a[0]:a[2],b[0]:b[2]}, {},None))
    old="Penal Charges in Loan Accounts"
    edge=(R,old,"CONSOLIDATES","2025-11-28")
    common=[("a penalty for non-compliance being levied as penal interest","shall not be levied in the form"),
      ("computing further interest on the charges","no further interest computed"),
      ("normal compounding procedures in the loan account","normal procedures for compounding"),
      ("introducing any additional component to the interest rate","shall not introduce any additional component"),
      ("higher charges for individual borrowers for purposes other than business","shall not be higher"),
      ("disclosure of the quantum and reason to customers","quantum and reason for penal charges shall be clearly disclosed")]
    for i,(q,p) in enumerate(common):
        out.append(("historical",f"Before consolidation, under {old}, what did the circular say about {q}?",{old:p},{"as_of":f"2025-{i+1:02d}-17"},"none"))
        out.append(("both-versions",f"Compare {old} and its successor for commercial banks regarding {q}. Cite both texts.",{old:p,R:p},{"include_superseded":True},edge))
    for i,(q,p) in enumerate([("exclusions for credit cards and external commercial borrowings","shall not apply to credit cards"),
        ("the rate of interest on unpaid EMI until remediation","contracted rate of interest"),
        ("who defines material terms and conditions under the credit policy","credit policy of the bank"),
        ("using charges as a revenue enhancement tool","not meant to be used as a revenue"),
        ("the prescribed upper limit or cap on charges","no upper limit"),
        ("a reference to the website schedule in the sanction letter","shall not suffice"),
        ("communication of applicable charges when sending reminders","applicable penal charges shall be communicated"),
        ("uniform structure within a product category irrespective of constitution","uniform irrespective")]):
        out.append(("successor",f"Which instrument replaces the {old} circular for commercial banks? Quote its treatment of {q}.",{R:p},{"as_of":"2025-11-28" if i%2 else "2026-02-10"},edge))
    for q in ["How long does NASA keep Mars rover telemetry?","Which GST filing deadline applies to an importer in Peru?","What is the VAT refund time for tourists in Norway?","When must ESA report spacecraft damage?","What is the mortgage registration fee in Chile?","What is the FDA deadline for a new medical device application?"]:
        out.append(("negative",q,{}, {},None))
    assert len({x[1] for x in out})==len(out)==100
    return out
if __name__=="__main__":
    h.real_cases=cases
    h.main()
