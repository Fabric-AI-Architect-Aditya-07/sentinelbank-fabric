"""
ML alert re-ranking (ADR-005).

A class-weighted, L2-regularised logistic regression scores each transaction.
An alert's score is the highest score among its linked transactions, and the
alert queue is sorted by that score instead of by amount. Plain numpy keeps
the model small, deterministic and explainable: each coefficient is one
feature's pull on the score, which investigators (and the copilot) can show.

    model = LogisticModel().fit(X_train, y_train)
    ranked = score_alerts(alerts, links, model.predict_proba(X))
    ranking_metrics(ranked["ml_score"], ranked["is_suspicious"])
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

MODEL_VERSION = 1


@dataclass
class LogisticModel:
    """Logistic regression fitted by Newton's method on standardised features."""

    l2: float = 1.0
    balance_classes: bool = True
    max_iter: int = 50
    tol: float = 1e-8
    features: list[str] = field(default_factory=list)
    mean: np.ndarray | None = None
    scale: np.ndarray | None = None
    coef: np.ndarray | None = None      # intercept first

    def fit(self, X: pd.DataFrame, y: pd.Series | np.ndarray) -> "LogisticModel":
        y = np.asarray(y, dtype=float)
        if X.shape[0] != len(y):
            raise ValueError("X and y have different lengths")
        if not (0 < y.sum() < len(y)):
            raise ValueError("Training data needs both classes")

        self.features = list(X.columns)
        values = X.to_numpy(dtype=float)
        self.mean = values.mean(axis=0)
        self.scale = values.std(axis=0)
        self.scale[self.scale == 0] = 1.0
        Z = self._design(values)

        if self.balance_classes:   # each class carries half the total weight
            pos = y.sum()
            w = np.where(y == 1, len(y) / (2 * pos), len(y) / (2 * (len(y) - pos)))
        else:
            w = np.ones_like(y)

        penalty = np.full(Z.shape[1], self.l2)
        penalty[0] = 0.0                    # intercept is not penalised
        beta = np.zeros(Z.shape[1])
        for _ in range(self.max_iter):
            p = _sigmoid(Z @ beta)
            grad = Z.T @ (w * (p - y)) + penalty * beta
            hess = (Z * (w * p * (1 - p))[:, None]).T @ Z + np.diag(penalty)
            step = np.linalg.solve(hess, grad)
            beta -= step
            if np.max(np.abs(step)) < self.tol:
                break
        self.coef = beta
        return self

    def predict_proba(self, X: pd.DataFrame) -> pd.Series:
        """Score per row, indexed like X. With class balancing this is a ranking score, not a calibrated probability."""
        self._check_fitted()
        missing = [f for f in self.features if f not in X.columns]
        if missing:
            raise ValueError(f"Missing features: {missing}")
        values = X[self.features].to_numpy(dtype=float)
        return pd.Series(_sigmoid(self._design(values) @ self.coef), index=X.index, name="score")

    def contributions(self, X: pd.DataFrame) -> pd.DataFrame:
        """
        Each feature's share of the score's log-odds per row: standardised value
        times coefficient. Row sums plus the intercept give the log-odds, so
        these are the model's own reasons for a score.
        """
        self._check_fitted()
        values = X[self.features].to_numpy(dtype=float)
        return pd.DataFrame((values - self.mean) / self.scale * self.coef[1:], index=X.index, columns=self.features)

    def coefficients(self) -> pd.Series:
        """Coefficient per standardised feature, largest pull first."""
        self._check_fitted()
        coef = pd.Series(self.coef[1:], index=self.features, name="coefficient")
        return coef.reindex(coef.abs().sort_values(ascending=False).index)

    def to_json(self) -> str:
        self._check_fitted()
        return json.dumps({
            "model_version": MODEL_VERSION,
            "kind": "logistic_regression",
            "l2": self.l2,
            "balance_classes": self.balance_classes,
            "features": self.features,
            "mean": self.mean.tolist(),
            "scale": self.scale.tolist(),
            "coef": self.coef.tolist(),
        }, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "LogisticModel":
        data = json.loads(text)
        if data.get("model_version") != MODEL_VERSION:
            raise ValueError(f"Unsupported model_version: {data.get('model_version')!r}")
        return cls(
            l2=data["l2"], balance_classes=data["balance_classes"], features=data["features"],
            mean=np.array(data["mean"]), scale=np.array(data["scale"]), coef=np.array(data["coef"]),
        )

    def _design(self, values: np.ndarray) -> np.ndarray:
        return np.column_stack([np.ones(len(values)), (values - self.mean) / self.scale])

    def _check_fitted(self) -> None:
        if self.coef is None:
            raise ValueError("Model is not fitted")


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -35, 35)))


def score_alerts(alerts: pd.DataFrame, links: pd.DataFrame, txn_scores: pd.Series) -> pd.DataFrame:
    """
    Add ml_score (highest linked transaction score) and ml_top_transaction_id
    (the transaction behind it) to each alert. links come from run_rules().
    """
    keys = ["rule_id", "party_key", "alert_date"]
    scored = links.assign(score=links["transaction_id"].map(txn_scores).to_numpy())
    if scored["score"].isna().any():
        raise ValueError("Some linked transactions have no score")
    top = scored.sort_values(["score", "transaction_id"], ascending=[False, True]).drop_duplicates(keys)
    top = top.rename(columns={"score": "ml_score", "transaction_id": "ml_top_transaction_id"})
    out = alerts.merge(top[keys + ["ml_score", "ml_top_transaction_id"]], on=keys, how="left", validate="one_to_one")
    return out


def label_alerts(alerts: pd.DataFrame, links: pd.DataFrame, fact: pd.DataFrame) -> pd.Series:
    """True for alerts linked to at least one suspicious transaction (scoring only)."""
    keys = ["rule_id", "party_key", "alert_date"]
    suspicious = set(fact.loc[fact["is_suspicious"].fillna(False).astype(bool), "transaction_id"])
    per_alert = links.assign(hit=links["transaction_id"].isin(suspicious)).groupby(keys)["hit"].any()
    index = pd.MultiIndex.from_frame(alerts[keys])
    return pd.Series(per_alert.reindex(index).fillna(False).to_numpy(dtype=bool), index=alerts.index, name="is_suspicious")


def ranking_metrics(scores: pd.Series, labels: pd.Series, ks: tuple[int, ...] = (25, 50, 100)) -> dict[str, float | int]:
    """
    How well a queue sorted by score (highest first) puts suspicious alerts on top.

    average_precision  mean of precision at each suspicious alert's rank (1.0 = all on top)
    precision_at_k     share of suspicious alerts in the top k
    recall_at_k        share of all suspicious alerts found in the top k
    Ties are broken by position, so pass alerts in a fixed order.
    """
    labels = pd.Series(np.asarray(labels, dtype=bool))
    order = np.argsort(-np.asarray(scores, dtype=float), kind="stable")
    hits = labels.to_numpy()[order]
    total = int(hits.sum())
    ranks = np.flatnonzero(hits) + 1
    out: dict[str, float | int] = {
        "alerts": int(len(hits)),
        "suspicious_alerts": total,
        "prevalence": total / len(hits) if len(hits) else 0.0,
        "average_precision": float(np.mean(np.arange(1, total + 1) / ranks)) if total else 0.0,
    }
    for k in ks:
        top = hits[:k]
        out[f"precision_at_{k}"] = float(top.mean()) if len(top) else 0.0
        out[f"recall_at_{k}"] = float(top.sum() / total) if total else 0.0
    return out
