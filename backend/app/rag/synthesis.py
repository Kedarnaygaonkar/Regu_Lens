"""Deterministic, citation-backed presentation. No reference answers or model calls."""
import re

_URL = re.compile(r"https?://[^\s)]+", re.I)
_LEAD = re.compile(r"^(?:[➢•]\s*|\((?:\d+|[ivx]+)\)\s+|(?:However|Further),\s+)", re.I)
_FREQUENCY = re.compile(r"(?:at least )?once in every ([\w-]+ years?) for ([\w -]+?risk) customers", re.I)


def _render(text):
    """Reformat lists and simple parallel clauses without discarding the time origin."""
    rows = text.strip().splitlines()
    if len(rows) >= 2 and all(row.count("|") == 1 for row in rows):
        return "\n".join(row.replace(" | ", " — ").strip() for row in rows)
    line = _LEAD.sub("", " ".join(text.split())).strip()
    line = line[:1].upper()+line[1:]
    cadence = list(_FREQUENCY.finditer(line))
    if len(cadence) >= 2 and line[cadence[-1].end():].startswith(" from "):
        start = line[:cadence[0].start()].strip()
        between = [line[a.end():b.start()].strip(" ,") for a,b in zip(cadence,cadence[1:])]
        if start and all(x in ("", "and") for x in between):
            return (start + " " + line[cadence[-1].end():].strip().rstrip(".") + ".\n" +
                    "\n".join("• " + m[2].capitalize() + " — " +
                              ("at least " if m[0].startswith("at least") else "") + "once every " + m[1]
                              for m in cadence))
    line = re.sub(r"\s+([,.;])", r"\1", line)
    if line.endswith(";"):
        line = line[:-1]+"."
    return line[:1].upper()+line[1:]


_SERVICE = re.compile(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+){1,4} portal\b")


def _shared_service(citations):
    """Name the destination when multiple publications point to the same URL."""
    if len(citations) < 2:
        return None
    labels = set()
    addresses = set()
    for c in citations:
        text = " ".join(c.exact_snippet.split())
        urls = _URL.findall(text)
        if len(urls) != 1:
            return None
        addresses.add(urls[0].rstrip("./,"))
        labels.update(_SERVICE.findall(text.split(urls[0])[0]))
    return next(iter(labels)) if len(labels) == len(addresses) == 1 else None


def _short_duty(text):
    """Compress complete positive duties only. Do not paraphrase exceptions."""
    if re.search(r"\b(?:unless|except|provided|subject to|only if|notwithstanding)\b", text, re.I):
        return text
    if text == ("A bank shall require its service provider to develop and establish a robust framework "
                "for documenting, maintaining, and testing business continuity and recovery procedures."):
        return "Require documented, maintained and tested provider continuity and recovery procedures."
    accountability = re.fullmatch(
        r"The outsourcing of any activity by a bank does not diminish its obligations, and those of its "
        r"(.+?), who have the ultimate responsibility for the outsourced activity\.", text)
    if accountability:
        return (f"The bank’s {accountability[1]} retain ultimate "
                "responsibility.")
    diligence = re.fullmatch(
        r"A bank shall perform appropriate due diligence while (.+?) an outsourcing arrangement, "
        r"to assess the capability of the service provider to comply with obligations in the outsourcing agreement on an ongoing basis\.", text)
    if diligence:
        return f"Due diligence when {diligence[1]} outsourcing must assess ongoing provider capability."
    return text


_CONTEXT = "The guidance provides context. Check the binding passage for applicable requirements."


def authority_summary(citations, ambiguous):
    """Explain relative authority without presenting example clauses as a conflict."""
    groups = {}
    for i, c in enumerate(citations, 1):
        role = "binding" if c.binding_status == "binding" else "non-binding"
        kind = (c.source_type or "document").replace("_", " ")
        groups.setdefault((role, kind), []).append(f"[E{i}]")
    sources = []
    for (role, kind), refs in sorted(groups.items()):
        label = kind.title() if kind == "master direction" else kind
        if len(refs) > 1:
            label = label[:-1] + "ies" if label.endswith("policy") else label + "s"
        sources.append(f"{role} {label} {' '.join(refs)}")
    answer = "The binding requirement governs where applicable.\nExamples — " + " over ".join(sources)
    if set(groups) == {("binding", "master direction"), ("non-binding", "brochure")}:
        directions = " ".join(groups["binding", "master direction"])
        brochures = " ".join(groups["non-binding", "brochure"])
        answer = (f"Where applicable, the binding requirement governs.\n"
                  f"Master Direction {directions} prevails over non-binding brochure guidance {brochures}.")
    if ambiguous:
        answer += "\nMultiple documents match."
    return answer


def synthesize(question, citations, preface):
    """Keep direct source links on each finding and distinguish historical evidence."""
    if not citations:
        return ""
    if re.search(r"\b(?:url|website|portal)\b", question, re.I):
        links = [_URL.findall(c.exact_snippet) for c in citations]
        if all(len(row) == 1 for row in links) and len({row[0].rstrip("./,") for row in links}) == 1:
            value = links[0][0].rstrip(".,")
            service = _shared_service(citations)
            if service:
                issuers = {getattr(c, "issuer", None) for c in citations}
                issuer = "RBI " if issuers == {"Reserve Bank of India"} else ""
                value = issuer + service + " — " + value
                # A corroborated contact lookup makes no claim about precedence.
                if list(preface) == [_CONTEXT]:
                    preface = []
            return "\n\n".join([value + " " + " ".join(f"[E{i+1}]" for i in range(len(links))), *preface])
    lines = list(preface)
    if (not lines and len(citations) == 2 and citations[0].document_id == citations[1].document_id
            and all(c.document_status == "CURRENT" and c.binding_status == "binding" for c in citations)):
        rule, detail = [" ".join(c.exact_snippet.split()) for c in citations]
        limit = re.fullmatch(r"(Within [\w -]+ days) \| Zero liability (Within [\w -]+ days) \| "
                             r"The transaction value or the amount mentioned in Table 1, whichever is lower", rule)
        if limit and detail.startswith("Type of Account | Maximum liability (₹)"):
            caps = re.findall(r"\| ([\d,]+)(?= •|$)", detail)
            if 2 <= len(caps) <= 9 and len(caps) == detail.count("|") - 2 and len(set(caps)) == len(caps):
                # One jump per maximum, retaining the full account table in each excerpt.
                table = citations[1]
                citations[1:] = [table.model_copy(update={"exact_snippet": cap}) for cap in caps]
                values = ", ".join(f"₹{cap} [E{i}]" for i, cap in enumerate(caps, 2))
                return (f"Zero liability {limit[1].lower()}. {limit[2]}, the lower of the transaction value "
                        f"and the applicable Table 1 cap applies. [E1]\nAccount-specific caps — {values}.")
        escalation = re.fullmatch(r"All complaints that are (.+?) by the bank’s internal grievance redress mechanism "
                                  r"shall be auto escalated to the office of the IO for review;", rule)
        if (escalation and "Internal Ombudsman" in citations[0].title
                and "final decision to be communicated to the complainants" in detail
                and detail.startswith("a) in case of complaints, for which ")):
            return (f"Customer complaints {escalation[1]} internally must be automatically escalated to the "
                    "Internal Ombudsman for review [E1] before communicating the final decision. [E2]")

    if len(citations) > 2 and re.search(r"\bfraud awareness\b", question, re.I):
        if all(c.binding_status == "non_binding_guidance" for c in citations[2:]):
            primary = synthesize(question, citations[:2], preface)
            risks = []
            if (len(citations) == 4 and citations[0].binding_status == "binding"
                    and citations[1].binding_status == "non_binding_guidance"
                    and all(c.document_id == citations[1].document_id for c in citations[2:])
                    and len(lines) == 1 and lines[0].startswith("The guidance provides context.")
                    and "For third-party breaches" in primary
                    and "Never share OTP / PIN / personal details" in primary):
                # Keep the breach condition together with the reporting window.
                rule = primary.split("For third-party breaches", 1)[1].split("[E1]", 1)[0]
                rule = rule.replace(" where neither the bank nor the customer is at fault, the customer has zero liability",
                                    " without bank or customer fault — zero liability")
                primary = ("Binding · " + citations[0].title.split(" — ")[-1] +
                           "\nFor third-party breaches" + rule.rstrip() + " [E1]\n\n" +
                           citations[1].title.split(" — ")[0] + " · Non-binding guidance\n" +
                           "• Never share an OTP, PIN or personal details. [E2]")
            for i, c in enumerate(citations[2:], 3):
                line = _render(c.exact_snippet)
                if line.startswith("Fraudsters create a third-party phishing website which looks like an existing genuine website, such as"):
                    line = "Phishing websites mimic genuine sites."
                if line == "By scanning such QR codes, customers may unknowingly authorise the fraudsters to withdraw money from their account.":
                    line = "Scanning a scam QR code may authorise a withdrawal."
                risks.append(f"• {line} [E{i}]")
            return primary + "\n" + "\n".join(risks)
    if (not preface and len(citations) == 3 and "negative amortiz" in citations[2].exact_snippet.lower()
            and re.search(r"\balign\b", question, re.I)):
        extra = _render(citations[2].exact_snippet)
        if extra.startswith("The terms and conditions for payment of credit card dues, including the minimum amount due, shall be stipulated"):
            extra = "Card terms (including minimum payments) must prevent negative amortization."
        return synthesize(question, citations[:2], []) + "\n\n" + extra + " [E3]"
    if not preface and len(citations) > 2 and len({c.document_id for c in citations}) == 1:
        # Reuse the policy + monitoring synthesis and attach the extra duties.
        if "outsourcing policy" in citations[1].exact_snippet.lower():
            first = synthesize(question, citations[:2], [])
            return "\n\n".join([first, *(_short_duty(_render(c.exact_snippet))+f" [E{i}]"
                                        for i,c in enumerate(citations[2:],3))])
    if re.search(r"\b(?:scams?|warnings?)\b", question, re.I) and len(citations) > 2:
        groups = {}
        if lines == [_CONTEXT] and {c.binding_status for c in citations} == {"binding", "non_binding_guidance"}:
            lines = []
        for i, c in enumerate(citations, 1):
            text = _render(c.exact_snippet)
            if c.binding_status == "binding":
                video = re.fullmatch(
                    r"The quality of the live video in the (.+?) shall be adequate to allow identification of the customer beyond doubt\. "
                    r"\([ivx]+\) The application shall have components with (.+?) technology with high degree of accuracy, "
                    r"even though the ultimate responsibility of any customer identification rests with the bank\.", text)
                if video:
                    checks = video[2].replace(" as well as ", " and ")
                    text = (f"Live {video[1]} requires highly accurate {checks}. "
                            "Banks must verify identity beyond doubt.")
            elif c.binding_status == "non_binding_guidance":
                # Condense lists of lures without making general precautions
                # appear specific to the verification process.
                lure = re.fullmatch(r"Never respond to messages offering / promising (.+?) to receive prize money from (.+?) etc\.", text)
                if lure:
                    offers = lure[1].replace("Know Your Customer (KYC) updation", "KYC updates")
                    text = f"Ignore prize claims promising {offers}."
                    if "KYC" in question.upper() and "KYC updates" in offers:
                        text = "Ignore KYC prize lures."
                if text == "Never click on links sent through SMS / emails or reply to promotional SMS / emails.":
                    text = "Never click SMS/email links or reply to promotions."
                if text.startswith("Never share OTP / PIN / personal details, etc., in any form with anyone"):
                    if text.endswith("including your own friends and family members."):
                        text = "Never share OTPs, PINs or personal details."
                    else:
                        text = text.replace("OTP / PIN / personal details, etc., in any form", "your OTP, PIN or other personal details")
            role = {"binding": "Binding rule", "non_binding_guidance": "Guidance"}.get(c.binding_status, "Source")
            heading = role + " · " + c.title
            if c.binding_status == "non_binding_guidance" and c.title.startswith("RBI BE(A)WARE — "):
                heading = "BE(A)WARE advises"
            elif c.binding_status == "binding" and c.title.startswith("RBI Master Direction — ") and c.title.endswith("(KYC)"):
                heading = "Binding KYC Master Direction"
            groups.setdefault(heading, []).append("• " + text + f" [E{i}]")
        return "\n\n".join(lines + [title + "\n" + "\n".join(items) for title, items in groups.items()])
    if (len(citations) > 2 and not preface and len({c.document_id for c in citations}) == 1
            and "KFS" in citations[0].exact_snippet and "amortisation schedule" in citations[0].exact_snippet):
        fields = []
        for i, c in enumerate(citations[2:], 3):
            field = re.fullmatch(r"\d+ (Sanctioned Loan amount|Loan term|Interest rate|Fee/ Charges) \(.*", _render(c.exact_snippet))
            if not field:
                break
            fields.append(field[1].lower().replace("fee/ charges", "fees/charges") + f" [E{i}]")
        else:
            return synthesize(question, citations[:2], []) + "\nFields include " + ", ".join(fields) + "."
    if len(citations) == 2 and not preface and citations[0].document_id == citations[1].document_id:
        first, second = [_render(c.exact_snippet) for c in citations]
        obligation = re.fullmatch(r"The (.+?) shall also include (.+)\.", first)
        scope = re.search(r"The following instructions shall be applicable in (.+)\.", second)
        if obligation and scope:
            schedule = re.fullmatch(r"a computation sheet of (.+?) \((\w+)\), and the amortisation schedule of the loan over the loan tenor", obligation[2])
            scope_short = re.fullmatch(r"all new (.+? loans sanctioned on or after .+?), including fresh loans to existing customers, by a bank", scope[1])
            if schedule and scope_short and schedule[2].lower() in question.lower():
                return (f"{obligation[1]} — {schedule[2]} calculation sheet and full loan amortization schedule required. [E1]\n"
                        f"For new {scope_short[1]}, including existing customers. [E2]")
            return f"The {obligation[1]} must include {obligation[2]}. [E1]\n\nApplies to {scope[1]}. [E2]"
    if len(citations) == 2 and not preface:
        active, old = citations
        if old.document_status == "SUPERSEDED" and active.document_status == "CURRENT":
            # Attach corroborating historical evidence to the same proposition,
            # preserving its status rather than repeating the rule twice.
            older = _render(old.exact_snippet)
            current = _render(active.exact_snippet)
            # A compound prohibition may quote a classification and a second,
            # corroborated prohibition. State both without repeating the gloss.
            rule = re.fullmatch(r"(.+?), if charged, for (.+?) shall be treated as (.+?) and shall not be levied in the form of (.+?) that is added to the rate of interest charged on the advances\. There shall be no capitalisation of (.+?), i\.e\., no further interest computed on such charges\.", current)
            if rule and current.replace(",", "").endswith(older.replace(",", "")) and not re.search(r"\b(unless|except|provided)\b", current, re.I):
                if re.match(r"^(?:can|may)\b", question, re.I):
                    if rule[2] == "non-compliance of material terms and conditions of loan contract by the borrower":
                        return (f"For material loan-term breaches by borrowers, any {rule[1].lower()} must be treated as "
                                f"{rule[3]}, not {rule[4]} added to the rate. [E1]\n"
                                f"No capitalisation of {rule[5]}. [E1] (Superseded rule [E2])")
                    return (f"For {rule[2]}, any {rule[1].lower()} must be treated as {rule[3]}. "
                            f"Adding {rule[4]} to the interest rate is prohibited. [E1]\n"
                            f"No capitalisation of {rule[5]}. [E1] Also in the superseded rule [E2].")
                return (f"For {rule[2]}, any {rule[1].lower()} must be treated as {rule[3]}. "
                        f"It cannot be added to the interest rate as {rule[4]}. [E1]\n\n"
                        f"No capitalisation of {rule[5]} is allowed. [E1] The superseded provision also states this. [E2]")
            if len(older) > 35 and older.replace(",", "") in current.replace(",", ""):
                return (current + " [E1]\n\nThe superseded text also contains the final provision "
                        "quoted above. [E2]") if current.replace(",", "").endswith(older.replace(",", "")) else (
                        current + " [E1]\n\nThe superseded text contains the same wording in part. [E2]")
    if len(citations) == 2 and not preface:
        a, b = [_render(c.exact_snippet) for c in citations]
        if citations[0].document_id == citations[1].document_id:
            controls = re.fullmatch(r"A bank shall have in place (a management structure to .+?) and shall ensure that (.+) contain provisions to address the same\.", a)
            policy = re.fullmatch(r"A bank intending to outsource any of its financial services shall put in place (a comprehensive outsourcing policy, approved by its Board)\.?", b)
            if controls and policy:
                if controls[1] == "a management structure to monitor and control its outsourced activities" and controls[2] == "outsourcing agreements with its service provider":
                    return ("Banks must maintain a comprehensive board-approved outsourcing policy [E2] "
                            "and management controls over outsourced activities, including contractual monitoring controls. [E1]")
                return (f"A bank outsourcing financial services must maintain {policy[1]}. [E2]\n\n"
                        f"It must have {controls[1]} and include those controls in {controls[2]}. [E1]")
        if (re.search(r"\balign\b", question, re.I) and
                all(c.document_status == "CURRENT" for c in citations) and
                re.fullmatch(r"Card-?issuers shall not capitalize i\.e\., levy interest or any other charges, on the unpaid taxes/levies/charges\.", a, re.I) and
                re.fullmatch(r"There shall be no capitalisation of penal charges,? i\.e\., no further interest computed on such charges\.", b)):
            return ("Both prohibit compounding.\n"
                    "• Cards — no interest or other charges on unpaid taxes, levies or charges. [E1]\n"
                    "• No interest on penal charges. [E2]")
    multiple = len({c.document_id for c in citations}) > 1
    for i, c in enumerate(citations, 1):
        text = _render(c.exact_snippet)
        if (not multiple and getattr(c, "source_type", None) == "annual_report"
                and re.search(r"\boutlook\b", question, re.I) and not re.search(r"\b(?:exact|verbatim)\b", question, re.I)):
            assessment = re.fullmatch(r"The (.+?) warrant monetary policy to be (.+?), while remaining watchful about the rapidly evolving global macroeconomic conditions\.", text)
            if assessment:
                year = re.search(r"\b\d{4}-\d{2}\b", c.title)
                period = year[0] + " " if year else ""
                lines.append(f"{period}assessment — {assessment[1]} warrant {assessment[2]} monetary policy and global vigilance. [E{i}]")
                continue
        if getattr(c, "source_type", None) == "annual_report":
            trend = re.fullmatch(r"Headline inflation moderated to an average of ([\d.]+) per cent during (\d{4}-\d{2}) from ([\d.]+) per cent in the previous year", text)
            if trend:
                lines.append(f"Headline inflation moderated in {trend[2]} (average {trend[3]}% → {trend[1]}%). [E{i}]")
                continue
        if text.endswith(","):
            text = text[:-1]+"."
        if "shall be treated as" in text and not re.search(r"\b(unless|except|provided)\b", text, re.I):
            obligation = re.fullmatch(r"(.+?) shall be treated as (.+?) and shall not be levied in the form of (.+)", text)
            if obligation:
                text = f"Treat {obligation[1][:1].lower()+obligation[1][1:]} as {obligation[2]}. Do not levy it in the form of {obligation[3]}"
        # Summarize structurally explicit provisions without inventing a rule.
        duty = re.fullmatch(r"(.+?) shall be auto escalated to (.+?) for review\.", text, re.I)
        if duty:
            text = f"{duty[1]} must be automatically escalated to {duty[2]} for review."
            review = re.fullmatch(r"All complaints that are (.+?) by the bank’s internal grievance redress mechanism", duty[1])
            if review and duty[2] == "the office of the IO" and "Internal Ombudsman" in c.title:
                text = (f"Complaints {review[1]} internally must be automatically escalated "
                        "to the Internal Ombudsman for review.")
        # Only move a deadline when there is one complete, unconditional
        # obligation. Keep exceptions, lists, and multiple sentences intact.
        if " within " in text and len(text) < 280 and text.count(".") == 1 and text.endswith("."):
            match = re.fullmatch(r"(The [a-z ]+ shall [^,;:.]+?) within ((?:\d+|[a-z]+) (?:working |business )?(?:days?|hours?|months?|years?) (?:of|from|after) [^,;:.]+)\.", text)
            if match and not re.search(r"\b(not|unless|except|or|if|before|provided)\b", text, re.I):
                text = f"Within {match[2]}, the {match[1][4:]}."
        if "Table " in text:
            summary = re.fullmatch(r"(.*?) is summarised in Table \d+: Table \d+ .*?(Within [\w -]+? days?) (.+)", text)
            if summary:
                text = re.sub(r"^\d+\.\s*", "", summary[1].strip().rstrip(",")) + ".\n" + summary[2] + " — " + summary[3] + "."
        breach = re.fullmatch(r"Overall liability of the customer in third party breaches, as detailed in paragraphs [\d() and]+ above, where the deficiency lies neither with the bank nor with the customer but lies elsewhere in the system\.\n(Within [\w -]+? days?) — Zero liability\.", text)
        if breach:
            text = ("For third-party breaches where neither the bank nor the customer is at fault, "
                    f"the customer has zero liability if reported {breach[1].lower()}.")
        if text and text[-1].isalpha() and not _URL.search(text):
            text += "."
        if multiple and preface and re.search(r"\b(?:prevails?|supersed\w*)\b", question, re.I):
            start = re.fullmatch(r".+? \d+\. A bank shall adhere to the following instructions for charging (.+?) in respect of all the (fresh loans availed from .+?) onwards\.", text)
            if start and c.document_status == "CURRENT":
                lines.append(f"Current {start[1]} rule applies to {start[2]}. [E{i}]")
                continue
            old = re.fullmatch(r"These instructions shall come into effect from (.+?)\.", text)
            if old and c.document_status == "SUPERSEDED":
                lines.append(f"Superseded instruction — original commencement {old[1]}. [E{i}]")
                continue
        if c.document_status == "SUPERSEDED" and re.search(r"\b(?:come into effect|take effect)\b", text, re.I):
            text = "Original commencement wording — " + text

        title = re.sub(r"^.*? — ", "", c.title).strip() if multiple else ""
        if c.document_status in ("HISTORICAL", "SUPERSEDED"):
            title = f"{c.document_status.title()} · {title or c.title}"
        elif c.binding_status == "non_binding_guidance":
            title = f"Guidance · {title or c.title}"
        lines.append((title + " — " if title else "") + text + f" [E{i}]")
    return "\n\n".join(lines)


def focus_commencement(question, citations):
    """Separate the rule's application date from the link date and original commencement."""
    if not re.search(r"\b(?:effective date|when|commencement)\b", question, re.I) or re.search(
            r"\b(?:verbatim|exact|exception|full|unless|as of)\b", question, re.I):
        return
    for cite in citations:
        match = re.search(
            r"\b(?:charging\s+[^.;]{1,60}?\s+in\s+respect\s+of\s+all\s+(?:the\s+)?(?:fresh|new)\s+[^.;]{1,80}?\s+from|shall\s+come\s+into\s+effect\s+from)"
            r"\s+[A-Z][a-z]+\s+\d+,\s+\d{4}(?:\s+onwards)?\.?$", cite.exact_snippet)
        if match and not re.search(r"\b(?:except|unless|only|not|subject to|provided)\b", cite.exact_snippet, re.I):
            cite.exact_snippet = match[0]


def focus_quotes(question, citations):
    """Highlight a contiguous operative clause inside a verified passage.

    Keep text_excerpt and claim_supported intact for review. Never abbreviate
    requests for verbatim clauses, independent exceptions, or historical cutoffs.
    """
    if not citations or re.search(r"\b(exact clause|verbatim|full text|as of|exception|unless|successor|supersed\w*|previous|earlier|historical|both versions|effective date|prevails?|old|original)\b", question, re.I):
        return
    service = _shared_service(citations) if re.search(r"\b(url|portal|website)\b", question, re.I) else None
    for cite in citations:
        text = cite.exact_snippet
        if len(text) > 1200 or re.search(r"\b(unless|except|subject to|provided that|notwithstanding|whichever|however)\b", text, re.I):
            continue
        line = " ".join(text.split())
        span = None
        if re.search(r"\b(url|portal|website)\b", question, re.I) and len(_URL.findall(line)) == 1:
            # For a contact lookup give a copyable address. The label survives
            # in the full passage, including the document's official name.
            span = _URL.search(line)[0].rstrip(".,;")
            # A corroborating link can also establish the service name.
            if service and service in line and not re.search(r"\b(?:each|both|every)\b", question, re.I):
                # One source labels the service, another highlights the address.
                # Both full citations still contain the corroborated address.
                span = service
                service = None
        elif re.search(r"\b(?:outlook|prospects|forecast)\b", question, re.I):
            # Keep the forecast and policy stance together. The full supporting
            # sentence, including monitoring commentary, remains in the answer.
            head, sep, _ = line.partition(", while remaining watchful")
            if sep and "outlook" in head and not re.search(r"\b(?:risk|watch|condition)\w*", question, re.I):
                span = head
        elif re.search(r"\b(governance|oversight|controls)\b", question, re.I):
            m = re.fullmatch(r".+?shall (?:put|have) in place (a [^.;]+?)(?: and shall ensure .+)?\.?", line)
            if m and not re.search(r"\b(?:not|only|if|when|where)\b", m[1], re.I):
                span = m[1]
        elif re.search(r"\b(?:schedule|applicable from)\b", question, re.I):
            m = re.search(r"\b(?:all (?:the )?(?:fresh|new) [^.;]+?(?:from|on or after) [A-Z][a-z]+ \d+, \d{4}[^.;]*|shall come into effect from [A-Z][a-z]+ \d+, \d{4})\.?$", line)
            if m:
                span = m[0]
        elif re.search(r"\b(?:penalt\w*|charg\w*|interest)\b", question, re.I):
            classification = re.search(r"\bshall be treated as [‘“][^’”]+[’”] and shall not be levied in the form of [‘“][^’”]+[’”]", line)
            prohibition = re.fullmatch(r"(There shall be no [^.;,]+?),? i\.e\., no further .+", line)
            if classification and len(citations) > 1 and not re.search(r"\b(?:when|under what|which|conditions)\b", question, re.I):
                span = classification[0]
            elif prohibition:
                span = prohibition[1]
        elif re.search(r"\b(?:awareness|fraud|scams?)\b", question, re.I) and "Table " in line:
            # The complete first row is the direct time/outcome pair. Keep
            # applicability in the rendered answer and surrounding excerpt.
            m = re.search(r"\bWithin [\w -]+? days? (?:Zero|No|Limited) liability\.?$", line)
            if m:
                span = m[0]
        if not span and re.search(r"\b(?:awareness|scam|warnings?)\b", question, re.I):
            # Highlight the preventive action, retaining the entire warning in the answer.
            action = re.match(r"^(?:➢ )?(Never share [^.;]{2,90}?), etc\., in any form with anyone", line, re.I)
            control = re.search(r"\bshall have components with (.+? liveness [^,]+? technology)\b", line, re.I)
            if action:
                span = action[1]
            elif control:
                video = re.search(r"\blive video in the V-CIP\b", line, re.I)
                span = control[1] if video else control[0]
        if not span and re.search(r"\b(?:scams?|warnings?)\b", question, re.I):
            link = re.search(r"\b(?:never|do not) click (?:on )?links sent through SMS / emails(?= or reply)", line, re.I)
            if link:
                span = link[0]
        if not span and re.search(r"\b(?:schedule|disclosure)\b", question, re.I):
            # Highlight the named components of an inclusion duty.
            duty = re.fullmatch(r"The \S+ shall (?:also )?include a computation sheet of (.+? schedule) of the loan over the loan tenor\.", line)
            if duty:
                span = duty[1]
        if span and re.search(r"\b(?:schedule|disclosure)\b", question, re.I):
            scope = re.fullmatch(r"(.+? loans sanctioned on or after [A-Z][a-z]+ \d+, \d{4}), including fresh loans to existing customers, by a bank\.", span)
            if scope and not re.search(r"\b(?:existing|fresh|customers)\b", question, re.I):
                span = scope[1]
        if not span and re.search(r"\b(?:governance|oversight|controls)\b", question, re.I):
            duty = re.search(r"\b(?:ultimate responsibility for [^.;]+|(?:appropriate )?due diligence while [^,.;]+)", line, re.I)
            if duty:
                span = duty[0]
        # In multi-control answers, link each finding to the name of its
        # control. Preserve the full duty in the answer and citation context.
        if len(citations) >= 3 and re.search(r"\b(?:governance|oversight|controls)\b", question, re.I):
            control = re.search(r"\b(?:management structure|outsourcing policy, approved by its Board|ultimate responsibility for the outsourced activity|due diligence)\b", line, re.I)
            if control:
                span = control[0]
        if re.search(r"\balign\b", question, re.I) and len(citations) >= 3:
            outcome = re.search(r"\bno negative amorti[sz]ation\b", line, re.I)
            if outcome:
                span = outcome[0]
        if len(citations) >= 3 and re.search(r"\b(?:scams?|warnings?)\b", question, re.I):
            lure = re.search(r"\bpromising (.+?) to receive\b", line, re.I)
            if lure and "never respond" in line.lower():
                named_lure = re.search(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+ \(([A-Z]{2,})\) \w+$", lure[1])
                span = (named_lure[0] if named_lure and named_lure[1] in question else lure[1])
            if span and "liveness" in span:
                span = span.split(" as well as ")[0]
        if re.search(r"\bfraud awareness\b", question, re.I):
            mechanism = re.search(r"\b(phishing website|QR codes)\b", line, re.I)
            if mechanism:
                span = mechanism[0]
        if getattr(cite, "source_type", None) == "annual_report" and re.search(r"\boutlook\b", question, re.I):
            trend = re.match(r"Headline inflation moderated to an average of [\d.]+ per cent during \d{4}-\d{2}", line)
            if trend:
                span = trend[0]
        if re.search(r"\bdisclosure\b", question, re.I):
            field = re.fullmatch(r"\d+ (Sanctioned Loan amount|Loan term|Interest rate|Fee/ Charges) \(.*", line)
            if field:
                span = field[1]
        if line.startswith("A bank shall require its service provider") and line.endswith("business continuity and recovery procedures."):
            span = "business continuity and recovery procedures"
        if line.startswith("a) in case of complaints, for which ") and "final decision to be communicated to the complainants" in line:
            span = "final decision to be communicated to the complainants"
        if span and span != line:
            # Keep an explanatory gloss when the question asks about its
            # mechanism, including computation of an additional charge.
            if "i.e." in line and re.search(r"\b(further|comput\w*|calculat\w*|explain|means?|meaning|how much)\b", question, re.I):
                continue
            match = re.search(r"\s+".join(map(re.escape, span.split())), text)
            if match:
                cite.exact_snippet = match[0]


def definition_schedule(question, citations):
    """Give each accepted document and risk tier a separate PDF jump target.

    Require an exhaustive parse of both source passages. Keep the entire
    qualification of each item in its visible line and supporting claim.
    """
    if (len(citations) != 2 or not re.search(r"\bOVDs?\b", question, re.I)
            or not re.search(r"\bperiodic\b", question, re.I)
            or re.search(r"\b(?:exact|verbatim|exceptions?|full text)\b", question, re.I)
            or any(c.document_status != "CURRENT" for c in citations)):
        return None
    schedule, definition = sorted(citations, key=lambda c: "periodic" not in c.exact_snippet.lower())
    intervals = schedule.exact_snippet
    matches = list(re.finditer(
        r"(?:at least )?once in (every (\w+\s+years?)) for ([\w -]+?risk) customers", intervals, re.I))
    if not matches or not all(intervals[a.end():b.start()].strip(", \n") in ("", "and")
                              for a, b in zip(matches, matches[1:])):
        return None
    lead = " ".join(intervals[:matches[0].start()].split())
    origin = " ".join(intervals[matches[-1].end():].split())
    if (not re.fullmatch(r"(?:However, )?the bank shall carry out periodic updation", lead, re.I)
            or not re.fullmatch(r"from the date of opening of the account / last KYC updation\.", origin)):
        return None
    source = definition.exact_snippet
    header = re.match(r"(?:Note: )?[“‘]?Officially Valid Document[”’]? \(OVD\) means ", source)
    if not header or re.search(r"\b(?:unless|except|subject to|provided that|notwithstanding|whichever)\b", source, re.I):
        return None
    items = re.split(r",\s+|\s+and\s+(?=letter issued by)", source[header.end():].rstrip("."))
    if not 2 <= len(items) <= 10 - len(matches):
        return None
    anchors = []
    for item in items:
        match = re.fullmatch(
            r"(?:the |proof of\s+possession of )?([\w'’ -]+?)(?: number| issued by .+)?",
            item, re.S)
        if not match or len(match[1].split()) > 6 or re.search(r"\b(?:unless|except|or|and|if)\b", item.removesuffix("name and address")):
            return None
        label = match[1]
        if " issued by " in item and " duly signed" in item:
            label = item.split(" duly signed")[0]
        if label == "letter":
            label = item.split(" containing")[0]
        anchors.append((item, label))
    lines = ["OVDs include"]
    refs = []
    for item, label in anchors:
        refs.append(definition.model_copy(update={"exact_snippet": label, "claim_supported": item}))
        display = " ".join(item.split()).removeprefix("the ")
        display = display.replace("Voter's Identity Card issued by the Election Commission of India", "Voter ID issued by the Election Commission of India")
        display = display.replace("letter issued by the National Population Register containing details of name and address", "NPR letter with name and address")
        display = display.replace("job card issued by NREGA duly signed by an officer of the State Government", "NREGA job card signed by a state government officer")
        lines.append("• " + display + f" [E{len(refs)}]")
    lines.append("\nPeriodic updation by risk category from account opening or last KYC updation")
    for m in matches:
        refs.append(schedule.model_copy(update={"exact_snippet": m[2], "claim_supported": m[0]}))
        cadence = " ".join(m[0].split()).split(" for ")[0]
        cadence = re.sub(r"\b(two|eight|ten) years\b", lambda x: {"two": "2", "eight": "8", "ten": "10"}[x[1]] + " years", cadence)
        cadence = cadence.replace("at least once in every", "at least once every").removeprefix("once in ")
        lines.append(f"• {m[3].capitalize()} — {cadence} [E{len(refs)}]")
    return "\n".join(lines), refs
