"""Score independently annotated, de-identified pilot results (one JSON object per line)."""

import argparse
import json
import sys
from pathlib import Path


def strings(row, field):
    value = row[field]
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value):
        raise ValueError(f"{field} must be a list of nonempty evidence IDs")
    if len(value) != len(set(value)):
        raise ValueError(f"{field} contains duplicate IDs")
    return value


def evaluate(rows):
    recalls = []
    matched_citations = citations = approved = changed = matched_fields = fields = 0
    seen = set()
    for number, row in enumerate(rows, 1):
        try:
            if not isinstance(row["id"], str) or not row["id"] or row["id"] in seen:
                raise ValueError("case ID must be nonempty and unique")
            seen.add(row["id"])
            if row["kind"] == "qa":
                relevant = set(strings(row, "relevant"))
                retrieved = strings(row, "retrieved")[:5]
                if relevant:
                    recalls.append(len(relevant.intersection(retrieved)) / len(relevant))
                grades = row["citation_correct"]
                if not isinstance(grades, list) or any(type(x) is not bool for x in grades):
                    raise ValueError("citation_correct requires one reviewer boolean per citation")
                matched_citations += sum(grades)
                citations += len(grades)
            elif row["kind"] == "voucher":
                expected, extracted, reviewed = (row[k] for k in ("expected", "extracted", "reviewed"))
                if not all(isinstance(d, dict) for d in (expected, extracted, reviewed)) or not expected:
                    raise ValueError(
                        "expected, extracted and reviewed must be objects with labeled key fields"
                    )
                fields += len(expected)
                matched_fields += sum(k in extracted and extracted[k] == v for k, v in expected.items())
                approved += 1
                changed += extracted != reviewed
            else:
                raise ValueError("unknown kind")
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"record {number}: {exc}") from exc
    if not seen:
        raise ValueError("empty evaluation set")

    def metric(total, denominator):
        return {"value": total / denominator if denominator else None, "denominator": denominator}

    return {
        "recall_at_5": metric(sum(recalls), len(recalls)),
        "citation_accuracy": metric(matched_citations, citations),
        "key_field_accuracy": metric(matched_fields, fields),
        "manual_change_rate": metric(changed, approved),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args()
    try:
        with args.dataset.open(encoding="utf-8") as src:
            result = evaluate(json.loads(line) for line in src if line.strip())
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
