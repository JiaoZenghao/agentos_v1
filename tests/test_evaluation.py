from scripts.evaluate import evaluate


def test_scores_include_denominators_and_missing_fields():
    rows = [
        {
            "id": "q",
            "kind": "qa",
            "relevant": ["a", "g"],
            "retrieved": list("abcdefg"),
            "citation_correct": [True, False],
        },
        {
            "id": "v",
            "kind": "voucher",
            "expected": {"n": "01", "total": "1.00"},
            "extracted": {"total": "1.00"},
            "reviewed": {"n": "01", "total": "1.00"},
        },
    ]
    scores = evaluate(rows)
    assert scores["recall_at_5"] == {"denominator": 1, "value": 0.5}
    assert (
        scores["citation_accuracy"] == scores["key_field_accuracy"] == {"denominator": 2, "value": 0.5}
    )
    assert scores["manual_change_rate"] == {"denominator": 1, "value": 1}
