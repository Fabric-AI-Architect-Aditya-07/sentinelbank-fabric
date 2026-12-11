"""
Re-rank rule alerts with the ML model and compare it with the rules-only queue
(ADR-005), with no Fabric needed.

Steps: build Silver in memory (same checks as build_silver.py), run the rules,
build transaction features, train on days up to --train-until, then score
every alert. Only alerts after the cutoff are used for the comparison, so the
model is never scored on days it was trained on.

The rules-only queues it must beat sort the same alerts by total amount and by
transaction count. With --check, exit code 1 if the model's average precision
is not above both.

Output (git-ignored):
    data/alerts/ranked_alerts.csv.gz    alerts with ml_score and rank, highest first per day
    data/alerts/rerank_metrics.csv      ML vs rules-only queues on the held-out days
    data/alerts/model.json              fitted model (features, scaling, coefficients)
    data/alerts/coefficients.csv        feature pull on the score, for explanations

Usage (PowerShell):
    python scripts/rerank_alerts.py
    python scripts/rerank_alerts.py --train-until 2022-09-05 --check
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from build_silver import DEFAULT_IBM, build_silver  # noqa: E402
from sentinelbank.features import transaction_features  # noqa: E402
from sentinelbank.fx import implied_usd_rates  # noqa: E402
from sentinelbank.rerank import LogisticModel, label_alerts, ranking_metrics, score_alerts  # noqa: E402
from sentinelbank.rules import run_rules  # noqa: E402

DEFAULT_OUT = "data/alerts"
DEFAULT_TRAIN_UNTIL = "2022-09-06"
QUEUES = {   # name -> column the queue is sorted by, highest first
    "ml_score": "ml_score",
    "rules_by_amount": "total_amount_usd",
    "rules_by_txn_count": "txn_count",
}


def rank_alerts(fact: pd.DataFrame, train_until: str, l2: float = 1.0) -> tuple[pd.DataFrame, pd.DataFrame, LogisticModel]:
    """Returns (ranked alerts, alert-transaction links, fitted model)."""
    rates = implied_usd_rates(fact)
    alerts, links = run_rules(fact, rates)
    X = transaction_features(fact, rates)

    by_id = fact.assign(transaction_id=fact["transaction_id"].astype("string")).set_index("transaction_id")
    cutoff = pd.Timestamp(train_until)
    train = (pd.to_datetime(by_id["event_date"]) <= cutoff).reindex(X.index).to_numpy()
    labels = by_id["is_suspicious"].fillna(False).astype(bool).reindex(X.index)

    model = LogisticModel(l2=l2).fit(X[train], labels[train])
    ranked = score_alerts(alerts, links, model.predict_proba(X))
    ranked["is_suspicious"] = label_alerts(alerts, links, fact).to_numpy()
    ranked["is_holdout"] = pd.to_datetime(ranked["alert_date"]) > cutoff
    ranked = ranked.sort_values(["alert_date", "ml_score", "alert_id"], ascending=[True, False, True], ignore_index=True)
    ranked["ml_rank_in_day"] = ranked.groupby("alert_date").cumcount() + 1
    return ranked, links, model


def rerank(fact: pd.DataFrame, train_until: str, l2: float = 1.0) -> tuple[pd.DataFrame, pd.DataFrame, LogisticModel]:
    """Returns (ranked alerts, metrics per queue on held-out alerts, fitted model)."""
    ranked, _, model = rank_alerts(fact, train_until, l2)
    holdout = ranked[ranked["is_holdout"]].sort_values("alert_id", ignore_index=True)   # fixed order for ties
    if not holdout["is_suspicious"].any():
        raise ValueError(f"No suspicious alerts after {train_until}; move --train-until earlier")
    metrics = pd.DataFrame([
        {"queue": name, **ranking_metrics(holdout[col], holdout["is_suspicious"])}
        for name, col in QUEUES.items()
    ])
    return ranked, metrics, model


def main(argv: list[str] | None = None) -> pd.DataFrame:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ibm", default=DEFAULT_IBM, help="IBM AML transactions CSV ('' to skip)")
    parser.add_argument("--paysim", default=None, help="PaySim CSV (optional)")
    parser.add_argument("--train-until", default=DEFAULT_TRAIN_UNTIL, help="Last training day, YYYY-MM-DD")
    parser.add_argument("--l2", type=float, default=1.0, help="L2 penalty (default 1.0)")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output folder")
    parser.add_argument("--check", action="store_true", help="Exit 1 unless the model beats both rules-only queues")
    args = parser.parse_args(argv)

    fact, _ = build_silver(args.ibm or None, args.paysim)
    ranked, metrics, model = rerank(fact, args.train_until, args.l2)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ranked.to_csv(out / "ranked_alerts.csv.gz", index=False, date_format="%Y-%m-%d")
    metrics.to_csv(out / "rerank_metrics.csv", index=False)
    (out / "model.json").write_text(model.to_json() + "\n", encoding="utf-8")
    model.coefficients().rename_axis("feature").reset_index().to_csv(out / "coefficients.csv", index=False)

    shown = metrics[["queue", "alerts", "suspicious_alerts", "average_precision", "precision_at_50", "recall_at_100"]]
    print(f"Held-out alerts (after {args.train_until}):")
    print(shown.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print(f"Written to {out}")

    if args.check:
        ap = metrics.set_index("queue")["average_precision"]
        beaten = [q for q in QUEUES if q != "ml_score" and ap["ml_score"] <= ap[q]]
        if beaten:
            print(f"ML re-ranking does not beat: {', '.join(beaten)}", file=sys.stderr)
            sys.exit(1)
        print("ML re-ranking beats the rules-only queues")
    return metrics


if __name__ == "__main__":
    main()
