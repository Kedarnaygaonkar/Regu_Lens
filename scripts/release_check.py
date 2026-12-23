"""Additional fixed prompts for the local eight-document demonstration library."""
import json
import requests
from holdout_check import run_case, FACTS, URL


def cases():
    prompts = [
        ("After opening an account, how quickly must the bank upload KYC records to CKYCR?", 0),
        ("How much time does a bank get to send other rejected complaints to its Internal Ombudsman?", 1),
        ("If no dues remain, when must the card issuer complete a credit card closure request?", 2),
        ("When must a shadow reversal be made after notification of an unauthorised electronic transaction?", 3),
        ("During V-CIP, must every customer smile or blink for the liveness check?", 4),
        ("How long must a card account stay past due before late payment charges apply?", 5),
    ]
    for q, i in prompts:
        yield "single", q, {FACTS[i][0]: FACTS[i][2]}, {}, None
    for left, right in [(0, 2), (3, 1), (5, 7), (1, 4)]:
        a, b = FACTS[left], FACTS[right]
        yield ("multi", f"I need two checks. In {a[0]}, explain {a[1]}. In {b[0]}, explain {b[1]}.",
               {a[0]: a[2], b[0]: b[2]}, {}, None)
    old, new = "Penal Charges in Loan Accounts", "Responsible Business Conduct"
    link = (new, old, "CONSOLIDATES", "2025-11-28")
    yield ("history", f"On the previous day, how did {old} address capitalisation of penal charges?",
           {old: r"no capitali[sz]ation"}, {"as_of": "2025-11-27"}, "none")
    yield ("version", f"Which successor to {old} specifies the transition date for existing loans?",
           {new: r"June 30, 2024"}, {"as_of": "2025-11-28"}, link)
    yield ("negative", "Which Canadian provinces require a permit for a travelling circus?", {}, {}, None)


def main():
    session = requests.Session()

    def get(path):
        response = session.get(URL + path, timeout=30)
        response.raise_for_status()
        return response.json()

    def ask(payload):
        response = session.post(URL + "/ask", json=payload, timeout=60)
        response.raise_for_status()
        return response.json()

    docs = get("/documents")
    if docs["total"] != 8:
        raise ValueError("Expected the eight-document demo library")
    titles = {d["document_id"]: d["title"] for d in docs["documents"]}
    rows = [run_case(ask, case, titles, lambda cid: get("/chunks/" + cid)) for case in cases()]
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    if not all(r["score"]["pass"] for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
