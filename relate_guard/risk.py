"""Turn graph features from guard.cypher into a transparent 0-100 risk score."""
from __future__ import annotations

# (feature, points per unit, cap). Kept deliberately simple so a reviewer can audit it.
WEIGHTS = {
    "dependents": (3, 15),       # modules that transitively import this one
    "endpoints": (6, 24),        # HTTP endpoints whose call chain reaches this module
    "incidents": (12, 24),       # past incidents recorded against this module
    "recent_commits": (3, 9),    # churn in the lookback window
}
UNTESTED_MAX = 18                # scaled by the share of functions no test reaches
NO_TESTS_PENALTY = 10            # nothing in the test suite reaches this module at all
HIGH, MEDIUM = 50, 25


def score(features: dict) -> dict:
    breakdown = {}
    for key, (per, cap) in WEIGHTS.items():
        value = features.get(key, 0)
        n = len(value) if isinstance(value, list) else int(value or 0)
        breakdown[key] = min(n * per, cap)
    functions = features.get("functions") or 0
    untested = features.get("untested") or []
    breakdown["untested_share"] = round(UNTESTED_MAX * len(untested) / functions) if functions else 0
    breakdown["no_tests"] = NO_TESTS_PENALTY if not features.get("tests") else 0
    total = sum(breakdown.values())
    level = "HIGH" if total >= HIGH else "MEDIUM" if total >= MEDIUM else "LOW"
    return {"score": total, "level": level, "breakdown": breakdown}


def actions(features: dict) -> list[str]:
    out = []
    tests = features.get("tests") or []
    if tests:
        out.append(f"Run the {len(tests)} test(s) that reach this module before and after the edit.")
    else:
        out.append("No test reaches this module: write one before changing behaviour.")
    if features.get("untested"):
        names = features["untested"]
        more = f" (+{len(names) - 8} more)" if len(names) > 8 else ""
        out.append("Functions no test reaches: " + ", ".join(names[:8]) + more + ".")
    if features.get("incidents"):
        out.append("Read the past incidents first; do not reintroduce their root cause.")
    if features.get("endpoints"):
        out.append("Smoke-check the endpoints: " + ", ".join(features["endpoints"]) + ".")
    if features.get("experts"):
        out.append("Ask for review from: " + ", ".join(features["experts"]) + ".")
    return out
