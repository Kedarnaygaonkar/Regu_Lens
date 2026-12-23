"""Follow up broad questions with separate, source-scoped evidence searches."""
import re

from app.retrieval.hybrid_retriever import _enrich_with_document_info


def _facets(question, citation):
    text = " ".join(citation.text_excerpt.lower().split())
    if citation.binding_status == "non_binding_guidance" and "kyc" in text:
        if re.search(r"\b(?:scams?|warnings?|fraud|phishing)\b", question, re.I):
            yield "click links SMS", r"\b(?:never|do not) click (?:on )?links [^.;➢]{0,100}\bSMS\b[^.;➢]{0,100}\."
            yield "share OTP", r"\b(?:never|do not) share OTP [^;➢]{0,100}?(?:anyone[^.;➢]*|personal details)\."
    if (citation.binding_status == "non_binding_guidance" and "otp" in text
            and re.search(r"\bfraud awareness\b", question, re.I)):
        # Retrieve the mechanism from the body, not the table of contents.
        yield "phishing website", r"\bFraudsters create [^.;➢]+phishing website [^.;➢]+etc\."
        yield "scanning QR codes", r"\bBy scanning such QR codes, [^.;➢]{1,240}\."
    if ("capitalize" in text and "unpaid" in text and citation.binding_status == "binding"
            and re.search(r"\b(?:align|compare|contrast)\b", question, re.I)):
        yield "negative amortization", r"\bThe terms and conditions for payment of [^.;]{1,180}no negative amorti[sz]ation\."
    if "outsourcing policy" in text and citation.binding_status == "binding":
        if re.search(r"\b(?:governance|oversight|controls)\b", question, re.I):
            yield "outsourced ultimate responsibility", r"\bThe outsourcing of [^.;]{1,260}ultimate responsibility for [^.;]{1,70}\."
            yield "due diligence outsourcing arrangement", r"\bA bank shall perform [^.;]{0,50}due diligence [^.;]{1,200}outsourcing arrangement[^.;]{0,210}\."


def additional_evidence(question, citations, index_provider, catalog):
    """Use only the same indexed edition. Never expand to other publications."""
    seen = set()
    for citation in citations:
        for query, pattern in _facets(question, citation):
            did = citation.document_id
            if (did, query) in seen:
                continue
            seen.add((did, query))
            index = index_provider()
            if index is None:
                return
            _, rows = index.lookup([did], query, [], 12, True)
            for row in rows:
                if row.get("chunk_type") == "reference":
                    continue
                match = re.search(pattern, " ".join(row["text"].split()), re.I)
                if not match:
                    continue
                if any(match[0] in " ".join(c.text_excerpt.split()) for c in citations):
                    break
                _enrich_with_document_info([row], catalog)
                row["document_status"] = citation.document_status
                row["_focus"] = query
                yield row, match[0]
                break
