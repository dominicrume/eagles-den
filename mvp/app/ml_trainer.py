"""
ml_trainer.py — Ensemble win-probability model.

Primary:  CatBoostClassifier (Yandex) — GPU-optional, handles categoricals natively,
          excellent on small datasets, no preprocessing needed.
Fallback: HistGradientBoostingClassifier (sklearn) — if CatBoost not installed.

How it works:
  1. Reads all WIN/LOSS outcomes from signal_outcomes_table.
  2. Engineers 7 features: direction, SL%, TP%, confidence, hour, rr_ratio, candle_bias.
  3. Trains the best available model (needs >= MIN_SAMPLES resolved outcomes).
  4. Saves the model to data/ml_model.pkl.
  5. predict_win_prob() loads the saved model and scores new signals instantly.
"""

import pickle
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT        = Path(__file__).resolve().parents[1]
MODEL_PATH  = ROOT / "data" / "ml_model.pkl"
MIN_SAMPLES = 10


# ── Feature Engineering ────────────────────────────────────────────────────────

def _build_features(
    direction: str,
    entry_price: float,
    target: float,
    stop_loss: float,
    confidence: float,
    opened_at: str,
) -> list[float]:
    """
    Returns a 7-element feature vector:
      [direction_enc, sl_dist_pct, tp_dist_pct, confidence_norm,
       hour_norm, rr_ratio, candle_bias]
    """
    dir_enc = 1.0 if direction.upper() in ("BUY", "LONG") else 0.0

    ep  = float(entry_price) if entry_price else 1.0
    sl  = float(stop_loss)
    tp  = float(target)

    sl_dist = abs(ep - sl) / ep if ep > 0 else 0.0
    tp_dist = abs(tp - ep) / ep if ep > 0 else 0.0
    rr_ratio = tp_dist / sl_dist if sl_dist > 0 else 0.0

    conf     = min(max(float(confidence), 0.0), 100.0) / 100.0
    is_buy   = 1.0 if dir_enc == 1.0 else 0.0  # candle bias proxy

    try:
        hour = datetime.fromisoformat(opened_at).hour / 24.0
    except Exception:
        hour = 0.5

    return [dir_enc, sl_dist, tp_dist, conf, hour, min(rr_ratio, 10.0), is_buy]


# ── Training ───────────────────────────────────────────────────────────────────

def _load_training_data() -> tuple[np.ndarray, np.ndarray] | None:
    from .storage import ENGINE, signal_outcomes_table
    from sqlalchemy.sql import select

    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(signal_outcomes_table).where(
                signal_outcomes_table.c.outcome.in_(["WIN", "LOSS"])
            )
        ).fetchall()

    if len(rows) < MIN_SAMPLES:
        return None

    X, y = [], []
    for r in rows:
        tp = r.tp_price if r.tp_price is not None else r.entry_price
        feats = _build_features(
            direction=r.direction,
            entry_price=r.entry_price,
            target=tp,
            stop_loss=r.sl_price,
            confidence=float(r.confidence or 50.0),
            opened_at=r.opened_at,
        )
        X.append(feats)
        y.append(1.0 if r.outcome == "WIN" else 0.0)

    return np.array(X, dtype=float), np.array(y, dtype=float)


def _try_catboost(X, y, sample_weight):
    """Try to train with CatBoost. Returns (model, algo_name) or raises ImportError."""
    from catboost import CatBoostClassifier
    cb = CatBoostClassifier(
        iterations=500,
        depth=6,
        learning_rate=0.05,
        loss_function="Logloss",
        eval_metric="AUC",
        random_seed=42,
        verbose=False,
        early_stopping_rounds=30,
        use_best_model=True,
        class_weights={0: float(sample_weight[y == 0].mean()), 1: float(sample_weight[y == 1].mean())}
        if len(np.unique(y)) == 2 else None,
    )
    # CatBoost uses eval_set for early stopping; split 10% for validation if enough samples
    if len(X) >= 20:
        split = max(2, int(len(X) * 0.1))
        X_train, y_train = X[:-split], y[:-split]
        X_val, y_val = X[-split:], y[-split:]
        cb.fit(X_train, y_train, eval_set=(X_val, y_val), silent=True)
    else:
        cb.fit(X, y, silent=True)
    return cb, "CatBoost"


def _try_histgbm(X, y, sample_weight):
    """Train with HistGradientBoosting (sklearn fallback). Returns (model, algo_name)."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    model = HistGradientBoostingClassifier(
        max_iter=300,
        max_depth=6,
        learning_rate=0.05,
        min_samples_leaf=5,
        random_state=42,
        early_stopping=True,
        validation_fraction=0.1 if len(X) >= 20 else None,
        n_iter_no_change=15,
    )
    model.fit(X, y, sample_weight=sample_weight)
    return model, "HistGBM"


def train_model() -> dict:
    """
    Train best available model on all resolved outcomes.
    Tries CatBoost first (more stable on small datasets), falls back to HistGBM.
    Returns: {trained, algorithm, samples, wins, losses, cv_accuracy} or {trained: False, reason}.
    """
    try:
        from sklearn.model_selection import cross_val_score
        from sklearn.utils.class_weight import compute_sample_weight
    except ImportError:
        return {"trained": False, "reason": "scikit-learn not installed"}

    data = _load_training_data()
    if data is None:
        return {"trained": False, "reason": f"need at least {MIN_SAMPLES} resolved outcomes"}

    X, y = data
    sample_weight = compute_sample_weight("balanced", y)

    # Try CatBoost first, fall back to HistGBM
    try:
        model, algo = _try_catboost(X, y, sample_weight)
    except ImportError:
        model, algo = _try_histgbm(X, y, sample_weight)
    except Exception:
        model, algo = _try_histgbm(X, y, sample_weight)

    # Cross-val accuracy
    accuracy = None
    if len(X) >= 15:
        try:
            scores = cross_val_score(model, X, y, cv=min(3, len(X) // 5), scoring="accuracy")
            accuracy = round(float(scores.mean()), 4)
        except Exception:
            pass

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    if MODEL_PATH.exists():
        MODEL_PATH.unlink()
    with open(MODEL_PATH, "wb") as f:
        pickle.dump({"model": model, "algorithm": algo, "version": 3}, f)

    return {
        "trained":     True,
        "algorithm":   algo,
        "samples":     len(X),
        "wins":        int(y.sum()),
        "losses":      int(len(y) - y.sum()),
        "cv_accuracy": accuracy,
    }


# ── Prediction ─────────────────────────────────────────────────────────────────

def predict_win_prob(
    direction: str,
    entry_price: float,
    target: float,
    stop_loss: float,
    confidence: float = 50.0,
) -> float | None:
    """Return win probability [0.0–1.0]. Returns None if model not trained."""
    if not MODEL_PATH.exists():
        return None
    try:
        with open(MODEL_PATH, "rb") as f:
            saved = pickle.load(f)
        model = saved["model"] if isinstance(saved, dict) else saved
    except Exception:
        return None

    feats = _build_features(
        direction=direction,
        entry_price=entry_price,
        target=target,
        stop_loss=stop_loss,
        confidence=confidence,
        opened_at=datetime.now(timezone.utc).isoformat(),
    )
    X = np.array([feats], dtype=float)
    try:
        prob = model.predict_proba(X)[0][1]
        return round(float(prob), 4)
    except Exception:
        return None


def model_info() -> dict:
    """Return info about the saved model."""
    if not MODEL_PATH.exists():
        return {"trained": False}
    stat = MODEL_PATH.stat()
    try:
        with open(MODEL_PATH, "rb") as f:
            saved = pickle.load(f)
        algo = saved.get("algorithm", "Unknown") if isinstance(saved, dict) else "RandomForest (legacy)"
        version = saved.get("version", 1) if isinstance(saved, dict) else 1
    except Exception:
        algo = "Unknown"
        version = 0
    return {
        "trained":      True,
        "algorithm":    algo,
        "version":      version,
        "model_path":   str(MODEL_PATH),
        "size_bytes":   stat.st_size,
        "last_trained": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
    }
