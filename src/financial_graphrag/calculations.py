import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from financial_graphrag.models import CalculationResult, Evidence, FinancialFact

INTENT = re.compile(r"\b(growth|change|percent|percentage|cagr|compound)\b", re.I)
YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
PERIOD_ORDER = re.compile(
    r"^(?P<year>(?:19|20)\d{2})(?:-Q(?P<quarter>[1-4])|Q(?P<quarter2>[1-4])|-(?P<month>\d{2})-\d{2})?$",
    re.I,
)


def _period_sort_key(period: str) -> tuple[int, int, int] | None:
    value = period.strip().upper().replace("FY", "")
    match = PERIOD_ORDER.fullmatch(value)
    if not match:
        return None
    year = int(match.group("year"))
    quarter = int(match.group("quarter") or match.group("quarter2") or 0)
    month = int(match.group("month") or 0)
    return year, quarter, month


def _fact_from_evidence(evidence: list[Evidence]) -> list[tuple[FinancialFact, str]]:
    result = []
    seen: set[str] = set()
    for item in evidence:
        for fact in item.facts:
            if fact.id not in seen:
                seen.add(fact.id)
                result.append((fact, item.evidence_id))
    return result


def calculate_from_evidence(
    question: str, evidence: list[Evidence]
) -> tuple[CalculationResult | None, str | None]:
    if not INTENT.search(question):
        return None, None
    facts = _fact_from_evidence(evidence)
    if not facts:
        return None, "No structured financial facts were found in the retrieved sources."

    query_tokens = set(re.findall(r"[a-z0-9]+", question.lower()))
    metrics = {
        fact.metric for fact, _ in facts if set(fact.metric.split("_")).issubset(query_tokens)
    }
    if len(metrics) != 1:
        return None, "The question does not identify one unambiguous metric in the evidence."
    metric = next(iter(metrics))
    selected = [(fact, evidence_id) for fact, evidence_id in facts if fact.metric == metric]
    entities = {
        (fact.symbol or "").upper() or (fact.company or "").casefold()
        for fact, _ in selected
        if fact.symbol or fact.company
    }
    if len(entities) > 1:
        return (
            None,
            "Retrieved facts refer to multiple companies or tickers; the calculation is ambiguous.",
        )
    if not entities:
        return None, "The retrieved facts do not identify a company or ticker."
    selected = [(fact, evidence_id) for fact, evidence_id in selected if fact.period]
    grouped: dict[str, list[tuple[FinancialFact, str]]] = defaultdict(list)
    for fact, evidence_id in selected:
        grouped[fact.period.strip()].append((fact, evidence_id))
    if len(grouped) < 2:
        return None, "At least two dated values for the same metric are required."

    periods_in_question = YEAR.findall(question)
    if len(set(periods_in_question)) >= 2:
        requested = list(dict.fromkeys(periods_in_question))[-2:]
        chosen_groups = []
        for year in requested:
            matches = [period for period in grouped if year in period]
            if len(matches) != 1:
                return None, f"The evidence does not contain one unambiguous value for {year}."
            chosen_groups.append(matches[0])
        chosen_periods = chosen_groups
    else:
        ordered = sorted(
            (period for period in grouped if _period_sort_key(period) is not None),
            key=lambda period: _period_sort_key(period),
        )
        if len(ordered) < 2:
            return None, "The retrieved periods cannot be ordered reliably for a calculation."
        chosen_periods = [ordered[0], ordered[-1]]

    chosen: list[tuple[FinancialFact, str]] = []
    for period in chosen_periods:
        period_values = grouped[period]
        distinct_values = {fact.value for fact, _ in period_values}
        if len(distinct_values) != 1:
            return None, f"Sources disagree about {metric} for {period}; no value was selected."
        chosen.append(period_values[0])
    units = {fact.unit for fact, _ in chosen}
    if len(units) != 1:
        return None, "The source values use inconsistent or unspecified units."
    first, last = chosen
    start_value, end_value = first[0].value, last[0].value
    if start_value == 0:
        return None, "Percent change cannot be calculated from a zero starting value."

    is_cagr = bool(re.search(r"\b(cagr|compound annual)\b", question, re.I))
    if is_cagr:
        if start_value <= 0 or end_value <= 0:
            return None, "CAGR requires positive starting and ending values."
        start_key, end_key = _period_sort_key(first[0].period), _period_sort_key(last[0].period)
        if not start_key or not end_key or end_key[0] <= start_key[0]:
            return None, "CAGR requires periods with a positive whole-year interval."
        if start_key[1:] != (0, 0) or end_key[1:] != (0, 0):
            return (
                None,
                "CAGR requires annual periods; quarterly/monthly values are not annualized.",
            )
        years = Decimal(end_key[0] - start_key[0])
        try:
            result = ((end_value / start_value).ln() / years).exp() - Decimal(1)
        except (InvalidOperation, OverflowError) as exc:
            raise ValueError("The sourced values are outside the supported Decimal range.") from exc
        formula = "(ending value / starting value) ^ (1 / years) - 1"
        unit = "percentage"
    else:
        result = (end_value - start_value) / start_value
        formula = "(ending value - starting value) / starting value"
        unit = "percentage"
    rounded = (result * Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return (
        CalculationResult(
            metric=metric,
            formula=formula,
            value=rounded,
            unit=unit,
            periods=[first[0].period, last[0].period],
            input_values=[start_value, end_value],
            evidence_ids=list(dict.fromkeys([first[1], last[1]])),
        ),
        None,
    )
