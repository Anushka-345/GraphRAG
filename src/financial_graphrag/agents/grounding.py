import re
from decimal import Decimal, InvalidOperation

from financial_graphrag.models import CalculationResult, Evidence

NUMBER = re.compile(
    r"(?<![A-Za-z0-9])(?P<currency>[$€£¥₹])?\s*"
    r"(?P<number>[+-]?\d[\d,]*(?:\.\d+)?)"
    r"(?P<percent>\s*%)?(?![A-Za-z0-9])"
)
CITATION = re.compile(r"\[E\d+\]")


def _number_tokens(text: str) -> list[tuple[Decimal, str | None, bool]]:
    without_citations = CITATION.sub("", text)
    values = []
    for match in NUMBER.finditer(without_citations):
        try:
            number = Decimal(match.group("number").replace(",", ""))
        except InvalidOperation:
            continue
        currency = match.group("currency")
        is_percent = bool(match.group("percent"))
        values.append((number, currency, is_percent))
    return values


def verify_answer(answer: str, evidence: list[Evidence]) -> bool:
    if not answer.strip() or not evidence:
        return False
    by_id = {item.evidence_id: item for item in evidence}
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    for line in lines:
        sentences = re.split(r"(?<=[.!?])\s+(?!\[E\d+\])", line)
        for sentence in sentences:
            if not sentence.strip():
                continue
            citation_ids = [citation[1:-1] for citation in CITATION.findall(sentence)]
            if (
                not citation_ids
                and sentence.lower().startswith("insufficient evidence for a reliable calculation:")
                and not _number_tokens(sentence)
            ):
                continue
            if not citation_ids or any(citation_id not in by_id for citation_id in citation_ids):
                return False
            cited_sources = [by_id[citation_id] for citation_id in dict.fromkeys(citation_ids)]
            supported = []
            for source in cited_sources:
                supported.extend(_number_tokens(source.excerpt))
                supported.extend((fact.value, None, False) for fact in source.facts)
            for number, currency, percent in _number_tokens(sentence):
                if not any(
                    number == source_number
                    and (currency is None or currency == source_currency)
                    and (not percent or source_percent)
                    for source_number, source_currency, source_percent in supported
                ):
                    return False
    return True


def excerpt_answer(evidence: list[Evidence]) -> str:
    if not evidence:
        return "Insufficient evidence was found in the indexed documents to answer this question."
    return "\n".join(f"Source excerpt: {item.excerpt} [{item.evidence_id}]" for item in evidence)


def calculation_answer(calculation: CalculationResult) -> str:
    amount = f"{calculation.value:.2f}%"
    first, last = calculation.periods
    start_value, end_value = calculation.input_values
    citations = " ".join(f"[{evidence_id}]" for evidence_id in calculation.evidence_ids)
    label = (
        "compound annual growth rate" if "years)" in calculation.formula else "percentage change"
    )
    return (
        f"Calculated {calculation.metric} {label} from {first} to {last}: "
        f"{amount}. Inputs: {start_value} ({first}) and {end_value} ({last}). "
        f"Formula: {calculation.formula}. {citations}"
    )
