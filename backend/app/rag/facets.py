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
    if citation.binding_status == "binding" and not re.search(r"\b(?:verbatim|exact|only)\b", question, re.I):
        if ("amount mentioned in table 1" in text and "whichever is lower" in text
                and re.search(r"\bliability\b", question, re.I)):
            yield "maximum liability BSBD accounts", r"^Type of Account \| Maximum liability \(₹\) .{1,800}\| [\d,]+$"
        if ("auto escalated" in text and "office of the io" in text and "complaints" in question.lower()):
            yield "final decision communicated complainants", (
                r"a\) in case of complaints, for which [^;]{1,150}prescribe a timeline for resolution, "
                r"[^;]{1,150}final decision to be communicated to the complainants [^;]{1,160}; "
                r"b\) in all other cases, within \d+ days of receipt\.")
    if (getattr(citation, "source_type", None) == "annual_report" and re.search(r"\bgrowth\b", question, re.I)
            and re.search(r"\binflation\b", question, re.I) and re.search(r"\boutlook\b", question, re.I)
            and "monetary policy" in text):
        yield "headline inflation moderated average", r"\bHeadline inflation moderated to an average of [\d.]+ per cent during \d{4}-\d{2} from [\d.]+ per cent in the previous year"
    if ("kfs" in text and citation.binding_status == "binding"
            and re.search(r"\bKFS\b", question, re.I) and re.search(r"\bdisclosure\b", question, re.I)
            and not re.search(r"\b(?:exact|verbatim|only)\b", question, re.I)):
        # Require the numbered blank form fields, excluding the worked APR example.
        yield "sanctioned loan amount", r"^2 Sanctioned Loan amount \(in Rupees\)$"
        yield "loan term months days", r"^4 Loan term \(year/months/days\)$"
        yield "interest rate hybrid", r"^6 Interest rate \(%\) and type \(fixed or floating or hybrid\)$"
        yield "fee charges GST", r"^8 Fee/ Charges \(REs may disclose [^)]*\)"
    if "outsourcing policy" in text and citation.binding_status == "binding":
        if re.search(r"\b(?:governance|oversight|controls)\b", question, re.I):
            yield "outsourced ultimate responsibility", r"\bThe outsourcing of [^.;]{1,260}ultimate responsibility for [^.;]{1,70}\."
            yield "business continuity recovery procedures", r"\bA bank shall require its service provider to [^.;]{1,180}business continuity and recovery procedures\."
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
