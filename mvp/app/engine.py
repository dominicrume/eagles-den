"""
ADAM FX Signal Engine v0.3 — Multi-indicator, multi-instrument.
Indicators: SMC (OB, BOS, Liquidity Sweep) + FVG + Fibonacci + S&R + Price Action + MA + RSI
"""
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .sizing import compute_position_size
from .indicators.smc import (
    detect_order_blocks, detect_bos, detect_liquidity_sweep, detect_premium_discount,
)
from .indicators.fibonacci import detect_fib_confluence, detect_near_sr, find_swing_points
from .indicators.price_action import detect_engulfing, detect_pin_bar, detect_doji
from .data_providers.yfinance_provider import instrument_type, PIP_MAP


# ── Classic indicators ────────────────────────────────────────────────────────

def sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window).mean()


def ema(series: pd.Series, window: int) -> pd.Series:
    return series.ewm(span=window, adjust=False).mean()


def rsi(series: pd.Series, window: int = 14) -> pd.Series:
    delta  = series.diff()
    ma_up  = delta.clip(lower=0).ewm(alpha=1/window, min_periods=window, adjust=False).mean()
    ma_dn  = (-delta).clip(lower=0).ewm(alpha=1/window, min_periods=window, adjust=False).mean()
    result = pd.Series(float("nan"), index=series.index)
    valid  = ma_up.notna() & ma_dn.notna()
    result[valid & (ma_dn == 0) & (ma_up > 0)]  = 100.0
    result[valid & (ma_up == 0) & (ma_dn > 0)]  = 0.0
    result[valid & (ma_up == 0) & (ma_dn == 0)] = 50.0
    normal = valid & (ma_dn > 0) & (ma_up > 0)
    result[normal] = 100 - (100 / (1 + ma_up[normal] / ma_dn[normal]))
    return result


def bollinger_bands(series: pd.Series, window: int = 20, num_std: float = 2):
    mid = series.rolling(window).mean()
    std = series.rolling(window).std()
    return mid, mid + num_std * std, mid - num_std * std


def atr(df: pd.DataFrame, window: int = 14) -> pd.Series:
    high, low, prev_close = df["high"], df["low"], df["close"].shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low  - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1/window, min_periods=window, adjust=False).mean()


def detect_fvg(df: pd.DataFrame) -> pd.Series:
    """3-bar Fair Value Gap using wicks."""
    highs = df["high"].values
    lows  = df["low"].values
    res   = [False] * len(df)
    for i in range(len(df) - 2):
        if lows[i+2] > highs[i] or highs[i+2] < lows[i]:
            res[i+2] = True
    return pd.Series(res, index=df.index)


# ── Engine ────────────────────────────────────────────────────────────────────

class SignalEngine:
    def __init__(self):
        self.rules = {
            "bb_window": 20, "bb_std": 2,
            "rsi_window": 14,
            "ma_fast": 8, "ma_slow": 50,
            "atr_window": 14,
            "atr_sl_mult": 1.5,      # SL = entry +/- 1.5xATR
            "crypto_sl_pct": 0.025,  # 2.5% SL for crypto
        }

    # ── Data ─────────────────────────────────────────────────────────────────

    def _sample_path(self) -> Path:
        return Path(__file__).resolve().parents[1] / "data" / "sample_eurusd_1h.csv"

    def load_sample(self) -> pd.DataFrame:
        return (
            pd.read_csv(self._sample_path(), parse_dates=["time"])
            .sort_values("time").reset_index(drop=True)
        )

    # ── Evaluate ─────────────────────────────────────────────────────────────

    def evaluate(self, df: pd.DataFrame, symbol: str = "GBPUSD") -> pd.DataFrame:
        df = df.copy()
        close = df["close"]

        # Classic
        df["ema_fast"]  = ema(close, self.rules["ma_fast"])
        df["sma_slow"]  = sma(close, self.rules["ma_slow"])
        df["rsi_val"]   = rsi(close, self.rules["rsi_window"])
        df["atr_val"]   = atr(df, self.rules["atr_window"])
        df["bb_mid"], df["bb_upper"], df["bb_lower"] = bollinger_bands(
            close, self.rules["bb_window"], self.rules["bb_std"]
        )
        df["fvg"] = detect_fvg(df)

        # SMC
        df["order_block"]  = detect_order_blocks(df)
        df["bos"]          = detect_bos(df)
        df["liq_sweep"]    = detect_liquidity_sweep(df)
        df["pd_zone"]      = detect_premium_discount(df)

        # Fibonacci + S&R
        df["fib_conf"]  = detect_fib_confluence(df)
        df["near_sr"]   = detect_near_sr(df)

        # Price Action
        df["engulfing"] = detect_engulfing(df)
        df["pin_bar"]   = detect_pin_bar(df)
        df["doji"]      = detect_doji(df)

        return df

    # ── Score ─────────────────────────────────────────────────────────────────

    def _determine_direction(self, row: pd.Series) -> str | None:
        """Primary direction from SMC, fallback to MA cross."""
        bos = row.get("bos", 0)
        ob  = row.get("order_block", "none")
        ema_f = row.get("ema_fast", float("nan"))
        sma_s = row.get("sma_slow", float("nan"))

        # Primary: Break of Structure
        if bos == 1:
            return "LONG"
        if bos == -1:
            return "SHORT"

        # Secondary: Order Block
        if ob == "bullish_ob":
            return "LONG"
        if ob == "bearish_ob":
            return "SHORT"

        # Fallback: MA cross
        if not (np.isnan(ema_f) or np.isnan(sma_s)):
            return "LONG" if ema_f > sma_s else "SHORT"

        return None

    def _compute_confidence(self, row: pd.Series, direction: str) -> tuple[float, dict, list]:
        """
        Score the signal for the given direction.
        Returns (confidence_score, breakdown_dict, reasons_list).
        """
        score = 0
        bk    = dict(smc_ob=0, bos=0, liq_sweep=0, fvg=0, fib=0, sr=0, price_action=0, ma=0, rsi=0)
        reasons: list[str] = []
        is_long = direction == "LONG"

        # SMC Order Block — 20 pts
        ob = row.get("order_block", "none")
        if (is_long and ob == "bullish_ob") or (not is_long and ob == "bearish_ob"):
            bk["smc_ob"] = 20
            score += 20
            reasons.append(f"{'Bullish' if is_long else 'Bearish'} Order Block — institutional footprint")

        # Break of Structure — 15 pts
        bos = row.get("bos", 0)
        if (is_long and bos == 1) or (not is_long and bos == -1):
            bk["bos"] = 15
            score += 15
            reasons.append(f"{'Bullish' if is_long else 'Bearish'} Break of Structure confirmed")

        # Liquidity Sweep — 10 pts
        ls = row.get("liq_sweep", 0)
        if (is_long and ls == 1) or (not is_long and ls == -1):
            bk["liq_sweep"] = 10
            score += 10
            reasons.append(f"{'Bullish' if is_long else 'Bearish'} liquidity sweep — stop hunt detected")

        # FVG — 10 pts
        if row.get("fvg", False):
            bk["fvg"] = 10
            score += 10
            reasons.append("Fair Value Gap — order flow imbalance")

        # Fibonacci confluence — 15 pts
        if row.get("fib_conf", False):
            bk["fib"] = 15
            score += 15
            reasons.append("Price at key Fibonacci level (38.2%-78.6%)")

        # Near S&R — 10 pts
        if row.get("near_sr", False):
            bk["sr"] = 10
            score += 10
            reasons.append("Price testing key Support / Resistance level")

        # Price Action — 10 pts
        eng = row.get("engulfing", 0)
        pin = row.get("pin_bar", 0)
        if (is_long and (eng == 1 or pin == 1)) or (not is_long and (eng == -1 or pin == -1)):
            bk["price_action"] = 10
            score += 10
            pattern = "Engulfing candle" if eng != 0 else "Pin bar"
            reasons.append(f"{pattern} — {'bullish' if is_long else 'bearish'} price action confirmation")

        # MA Alignment — 5 pts
        ema_f = row.get("ema_fast", float("nan"))
        sma_s = row.get("sma_slow", float("nan"))
        if not (np.isnan(ema_f) or np.isnan(sma_s)):
            if (is_long and ema_f > sma_s) or (not is_long and ema_f < sma_s):
                bk["ma"] = 5
                score += 5
                reasons.append("EMA(8) " + ("above" if is_long else "below") + " SMA(50) — trend aligned")

        # RSI zone — 5 pts
        rsi_v = row.get("rsi_val", float("nan"))
        if not np.isnan(rsi_v):
            if is_long and 40 < rsi_v < 70:
                bk["rsi"] = 5
                score += 5
                reasons.append(f"RSI {rsi_v:.0f} — bullish momentum zone")
            elif not is_long and 30 < rsi_v < 60:
                bk["rsi"] = 5
                score += 5
                reasons.append(f"RSI {rsi_v:.0f} — bearish momentum zone")

        return min(100.0, float(score)), bk, reasons

    # ── Generate signal ───────────────────────────────────────────────────────

    def generate_signal_from_row(self, row: pd.Series, df_window: pd.DataFrame | None = None,
                                  symbol: str = "GBPUSD", timeframe: str = "1H",
                                  account_equity: float = 10_000.0,
                                  demo_force: bool = False) -> dict:
        direction = self._determine_direction(row)
        conf = 0.0
        bk = {k: 0 for k in ("smc_ob", "bos", "liq_sweep", "fvg", "fib", "sr", "price_action", "ma", "rsi")}
        reasons: list[str] = []

        if direction:
            conf, bk, reasons = self._compute_confidence(row, direction)

        threshold = 30 if demo_force else 60
        components = {
            "FVG": bool(row.get("fvg", False)),
            "SMC_OB": bool(row.get("order_block", "none") != "none"),
            "BOS": bool(row.get("bos", 0) != 0),
            "LiqSweep": bool(row.get("liq_sweep", 0) != 0),
            "Fibonacci": bool(row.get("fib_conf", False)),
            "SR": bool(row.get("near_sr", False)),
            "PriceAction": bool(row.get("engulfing", 0) != 0 or row.get("pin_bar", 0) != 0),
            "MA": True, "RSI": True, "BB": True,
        }

        no_signal = {
            "id": None,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "symbol": symbol, "timeframe": timeframe, "direction": None,
            "entry_price": None, "sl_price": None, "tp_prices": [],
            "position_size_lots": 0.0, "risk_dollars": 0.0,
            "confidence_score": conf, "confidence_breakdown": bk,
            "signal_reasons": reasons, "strategy_components": components,
            "reason": f"low_confidence ({conf:.1f}/100)",
        }

        if not direction or conf < threshold:
            return no_signal

        entry = float(row["close"])
        atr_v = float(row.get("atr_val", float("nan")))
        is_crypto = instrument_type(symbol) == "crypto"

        if is_crypto:
            sl_pct = self.rules["crypto_sl_pct"]
            sl = round(entry * (1 - sl_pct) if direction == "LONG" else entry * (1 + sl_pct), 8)
        else:
            if np.isnan(atr_v) or atr_v == 0:
                atr_v = entry * 0.003   # fallback 0.3%
            sl_dist = atr_v * self.rules["atr_sl_mult"]
            sl = round(entry - sl_dist if direction == "LONG" else entry + sl_dist, 5)

        if sl == entry:
            sl = round(entry * 0.997 if direction == "LONG" else entry * 1.003, 5)

        position = compute_position_size(
            account_equity=account_equity, entry_price=entry,
            stop_price=sl, symbol=symbol,
        )

        rr = 2.0
        sl_dist_actual = abs(entry - sl)
        tp = round(
            entry + sl_dist_actual * rr if direction == "LONG"
            else entry - sl_dist_actual * rr,
            8 if is_crypto else 5,
        )

        # Premium/Discount context
        pd_zone = row.get("pd_zone", "equilibrium")
        if direction == "LONG" and pd_zone == "premium":
            reasons.append("Caution: entering LONG in premium zone")
        if direction == "SHORT" and pd_zone == "discount":
            reasons.append("Caution: entering SHORT in discount zone")

        sig = {
            "id": str(uuid.uuid4()),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "symbol": symbol, "timeframe": timeframe,
            "direction": direction,
            "entry_price": entry, "sl_price": sl, "tp_prices": [tp],
            "position_size_lots": position["lots"],
            "risk_dollars": position["risk_dollars"],
            "confidence_score": conf, "confidence_breakdown": bk,
            "signal_reasons": reasons, "strategy_components": components,
            "smc_zone": pd_zone,
            "fib_levels": {},
            "atr": round(atr_v, 6) if not np.isnan(atr_v) else None,
            "provenance": {"engine_version": "0.3"},
        }

        # Add Fibonacci levels to signal
        try:
            if df_window is not None and not df_window.empty:
                swings = find_swing_points(df_window)
                sig["fib_levels"] = {
                    str(k): round(v, 8 if is_crypto else 5)
                    for k, v in swings.fib_levels.items()
                    if k in (0.382, 0.5, 0.618, 0.786)
                }
        except Exception:
            pass

        self._add_chart(sig, df_window)
        return sig

    # ── Chart ─────────────────────────────────────────────────────────────────

    def _add_chart(self, sig: dict, df_window: pd.DataFrame | None):
        if df_window is None or df_window.empty:
            return
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            import matplotlib.patches as mpatches  # noqa: F401

            charts_dir = Path(__file__).resolve().parent / "static" / "charts"
            charts_dir.mkdir(parents=True, exist_ok=True)

            fig, axes = plt.subplots(2, 1, figsize=(10, 5), gridspec_kw={"height_ratios": [3, 1]})
            ax, ax2 = axes
            fig.patch.set_facecolor("#0d1117")
            for a in axes:
                a.set_facecolor("#161b22")
                a.tick_params(colors="#8b949e", labelsize=8)
                for spine in a.spines.values():
                    spine.set_edgecolor("#30363d")

            times = df_window["time"] if "time" in df_window.columns else df_window.index

            # Price chart
            ax.plot(times, df_window["close"], lw=1, color="#58a6ff", label="Close")
            if "bb_upper" in df_window.columns:
                ax.plot(times, df_window["bb_upper"], lw=0.5, color="#6e7681", ls="--", alpha=0.6)
                ax.plot(times, df_window["bb_lower"], lw=0.5, color="#6e7681", ls="--", alpha=0.6)
                ax.fill_between(times, df_window["bb_lower"], df_window["bb_upper"],
                                alpha=0.05, color="#58a6ff")

            color = "#3fb950" if sig["direction"] == "LONG" else "#f85149"
            ax.axhline(sig["entry_price"], color="#58a6ff", ls="--", lw=1,
                       label=f"Entry {sig['entry_price']}")
            ax.axhline(sig["sl_price"], color="#f85149", ls="--", lw=1,
                       label=f"SL {sig['sl_price']}")
            for tp in sig["tp_prices"]:
                ax.axhline(tp, color="#3fb950", ls="--", lw=1, alpha=0.8, label=f"TP {tp}")

            # Fib levels
            for ratio, price in sig.get("fib_levels", {}).items():
                ax.axhline(price, color="#ffd60a", ls=":", lw=0.6, alpha=0.5)

            ax.set_title(
                f"{sig['symbol']} {sig['timeframe']}  .  {sig['direction']}  .  "
                f"{sig['confidence_score']:.0f}/100",
                color=color, fontsize=10, fontweight="bold", pad=6,
            )
            ax.legend(loc="upper left", fontsize=7, facecolor="#161b22",
                      labelcolor="#e6edf3", edgecolor="#30363d")

            # RSI subplot
            if "rsi_val" in df_window.columns:
                ax2.plot(times, df_window["rsi_val"], lw=1, color="#d29922")
                ax2.axhline(70, color="#f85149", ls="--", lw=0.6, alpha=0.6)
                ax2.axhline(30, color="#3fb950", ls="--", lw=0.6, alpha=0.6)
                ax2.axhline(50, color="#6e7681", ls="--", lw=0.4, alpha=0.4)
                ax2.set_ylabel("RSI", fontsize=7, color="#8b949e")
                ax2.set_ylim(0, 100)

            step = max(1, len(df_window) // 6)
            ax.set_xticks(times.iloc[::step] if hasattr(times, "iloc") else times[::step])
            fig.autofmt_xdate(rotation=30, ha="right")
            fig.tight_layout(pad=0.8)

            chart_path = charts_dir / f"{sig['id']}.png"
            fig.savefig(chart_path, bbox_inches="tight", dpi=110, facecolor="#0d1117")
            plt.close(fig)
            sig["chart_url"] = f"/static/charts/{sig['id']}.png"
        except Exception:
            pass

    # ── Scan ──────────────────────────────────────────────────────────────────

    def _scan(self, df: pd.DataFrame, symbol: str, timeframe: str,
              account_equity: float, demo_force: bool) -> dict | None:
        df = self.evaluate(df, symbol)
        latest_diag = None
        for i in range(len(df) - 1, -1, -1):
            row    = df.iloc[i]
            window = df.iloc[max(0, i - 79): i + 1].copy()
            sig    = self.generate_signal_from_row(
                row, df_window=window, symbol=symbol, timeframe=timeframe,
                account_equity=account_equity, demo_force=demo_force,
            )
            if latest_diag is None:
                latest_diag = sig
            if sig and sig.get("direction") is not None:
                return sig
        return latest_diag

    def run_on_sample(self, account_equity: float = 10_000.0,
                      demo_force: bool = False) -> dict | None:
        return self._scan(self.load_sample(), "GBPUSD", "1H", account_equity, demo_force)

    def run_on_live(self, data_provider, symbol: str, timeframe: str,
                    account_equity: float = 10_000.0, demo_force: bool = False) -> dict | None:
        df = data_provider.latest_ohlc(symbol, timeframe, lookback=200)
        if df is None or df.empty:
            return None
        return self._scan(df, symbol, timeframe, account_equity, demo_force)
