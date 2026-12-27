from decimal import Decimal

from conftest import evidence, fact

from financial_graphrag.calculations import calculate_from_evidence


def test_percentage_change_uses_sourced_period_values():
    first = fact("revenue-2023", "revenue", "100", "2023")
    last = fact("revenue-2024", "revenue", "110", "2024")
    sources = [evidence("E1", [first]), evidence("E2", [last])]

    calculation, error = calculate_from_evidence(
        "Calculate revenue percentage change from 2023 to 2024 for TESTCO.",
        sources,
    )

    assert error is None
    assert calculation.value == Decimal("10.00")
    assert calculation.input_values == [Decimal("100"), Decimal("110")]
    assert calculation.evidence_ids == ["E1", "E2"]


def test_cagr_is_deterministic_and_requires_positive_period_values():
    first = fact("revenue-2022", "revenue", "100", "2022")
    last = fact("revenue-2024", "revenue", "121", "2024")

    calculation, error = calculate_from_evidence(
        "What is revenue CAGR for TESTCO?",
        [evidence("E1", [first]), evidence("E2", [last])],
    )

    assert error is None
    assert calculation.value == Decimal("10.00")


def test_conflicting_values_for_same_period_are_not_calculated():
    facts = [
        fact("revenue-2023-a", "revenue", "100", "2023"),
        fact("revenue-2023-b", "revenue", "101", "2023"),
        fact("revenue-2024", "revenue", "110", "2024"),
    ]

    calculation, error = calculate_from_evidence(
        "Calculate revenue percentage change from 2023 to 2024.",
        [evidence("E1", facts), evidence("E2", [])],
    )

    assert calculation is None
    assert "Sources disagree" in error


def test_zero_starting_value_is_not_calculated():
    sources = [
        evidence("E1", [fact("revenue-2023", "revenue", "0", "2023")]),
        evidence("E2", [fact("revenue-2024", "revenue", "10", "2024")]),
    ]

    calculation, error = calculate_from_evidence(
        "Calculate revenue percentage change from 2023 to 2024.", sources
    )

    assert calculation is None
    assert "zero starting value" in error


def test_inconsistent_units_are_not_calculated():
    first = fact("revenue-2023", "revenue", "100", "2023")
    last = fact("revenue-2024", "revenue", "110", "2024")
    first.unit = "USD"
    last.unit = "EUR"

    calculation, error = calculate_from_evidence(
        "Calculate revenue percentage change from 2023 to 2024.",
        [evidence("E1", [first]), evidence("E2", [last])],
    )

    assert calculation is None
    assert "inconsistent" in error


def test_cagr_rejects_quarterly_periods():
    sources = [
        evidence("E1", [fact("revenue-2023-q1", "revenue", "100", "2023-Q1")]),
        evidence("E2", [fact("revenue-2024-q1", "revenue", "110", "2024-Q1")]),
    ]

    calculation, error = calculate_from_evidence("What is revenue CAGR for TESTCO?", sources)

    assert calculation is None
    assert "annual periods" in error
