"""
llm_consensus.py — 5-LLM parallel analysis engine.

Roles:
  TRAIN    — GPT-4o (OpenAI), Gemini (Google)    → weigh heavily in scoring
  TEST     — Claude (Anthropic), Azure OpenAI     → cross-validate
  VALIDATE — Grok (xAI)                           → final sanity check

API keys required (add to .env):
  ANTHROPIC_API_KEY        → Claude (Anthropic)
  OPENAI_API_KEY           → GPT-4o (OpenAI)
  GEMINI_API_KEY           → Gemini (Google)
  GROK_API_KEY             → Grok (xAI)
  AZURE_OPENAI_API_KEY     → Azure OpenAI
  AZURE_OPENAI_ENDPOINT    → e.g. https://your-resource.openai.azure.com
  AZURE_OPENAI_DEPLOYMENT  → e.g. gpt-4o

Each LLM receives the same structured prompt with live indicator data.
Returns a consensus dict with majority vote, confidence, individual summaries.
All API calls are made in parallel via concurrent.futures.
"""

from __future__ import annotations

import json
import os
import concurrent.futures
from typing import Any

import httpx

TIMEOUT = 30  # seconds per LLM call

# ── Prompt factory ─────────────────────────────────────────────────────────────

def _build_prompt(symbol: str, interval: str, analysis: dict) -> str:
    snap = analysis.get("indicators_snapshot", {})
    a    = analysis
    asset_class = a.get("asset_class", "crypto")

    return f"""You are an elite {asset_class} trading analyst — quantitative, data-driven, rigorous.
Analyze the following LIVE market data for {symbol} on the {interval} timeframe.

═══ LIVE MARKET DATA ═══
Symbol:        {symbol}  ({asset_class})
Timeframe:     {interval}
Current Price: {a.get('price')}
Bull Score:    {a.get('bull_score', 0):.1f} / Bear Score: {a.get('bear_score', 0):.1f}

═══ TECHNICAL INDICATORS (9-indicator engine) ═══
RSI (14):               {snap.get('rsi')} → {snap.get('rsi_zone')}
MACD:                   cross={snap.get('macd_cross')}, bias={snap.get('macd_bias')}
Bollinger Bands:        position={snap.get('bb_position')}, %B={snap.get('bb_pct_b')}
MA Stack (9/21/50/200): bias={snap.get('ma_bias')}
Fair Value Gap (FVG):   {snap.get('fvg_type')}
SMC Zone:               {snap.get('smc_zone')} | Order Block: {snap.get('smc_ob')} | BOS: {snap.get('smc_bos')}
Fibonacci Confluence:   {snap.get('fib_conf')}
Near S/R Level:         {snap.get('near_sr')}
Price Action Pattern:   {snap.get('pa_pattern')}
Volume Spike:           {snap.get('vol_spike')}

═══ YOUR TASK ═══
Provide a RIGOROUS trading verdict based ONLY on the data above.
Only recommend BUY or SELL if you have STRONG, converging evidence.
Default to HOLD if signals are mixed or marginal.

Respond with ONLY valid JSON — no markdown, no extra text:
{{
  "verdict": "BUY" | "SELL" | "HOLD",
  "confidence": <integer 0-100>,
  "summary": "<2-3 sentences on the KEY signals driving your verdict>",
  "key_factors": ["<factor 1>", "<factor 2>", "<factor 3>"],
  "risk_note": "<one sentence on the main risk to this trade>",
  "regime": "TRENDING" | "RANGING" | "VOLATILE" | "BREAKOUT" | "UNKNOWN",
  "catalyst": "<what is the primary technical catalyst — e.g. 'BOS above key resistance + RSI reversal from oversold'>",
  "signal_type": "MOMENTUM" | "REVERSAL" | "BREAKOUT" | "CONTINUATION" | "RANGING",
  "risk_level": "LOW" | "MEDIUM" | "HIGH",
  "invalidation": "<what price action would invalidate this trade immediately>"
}}"""


# ── Individual LLM callers (all via raw httpx, no SDKs needed) ────────────────

def _call_claude(prompt: str) -> dict:
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        return {"skipped": True, "reason": "ANTHROPIC_API_KEY not set"}
    last_err = None
    for model in ("claude-opus-4-6", "claude-sonnet-4-6", "claude-3-5-sonnet-20241022", "claude-3-haiku-20240307"):
        try:
            resp = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": 512,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=TIMEOUT,
            )
            if resp.status_code in (400, 404):
                last_err = f"HTTP {resp.status_code} model={model}: {resp.text[:100]}"
                continue
            resp.raise_for_status()
            text = resp.json()["content"][0]["text"]
            return json.loads(text)
        except (httpx.HTTPStatusError, json.JSONDecodeError, KeyError) as e:
            last_err = str(e)[:100]
            continue
    raise ValueError(f"No Claude model responded: {last_err}")
    resp.raise_for_status()
    text = resp.json()["content"][0]["text"]
    return json.loads(text)


def _call_gpt4o(prompt: str) -> dict:
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        return {"skipped": True, "reason": "OPENAI_API_KEY not set"}
    resp = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": "gpt-4o",
            "max_tokens": 512,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    text = resp.json()["choices"][0]["message"]["content"]
    return json.loads(text)


def _extract_json(text: str) -> dict:
    """Robustly extract JSON object from text (handles code fences, thinking preamble)."""
    # Try raw parse first
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Strip code fences
    if "```" in text:
        parts = text.split("```")
        for part in parts[1:]:
            cleaned = part.lstrip("json").strip()
            try:
                return json.loads(cleaned)
            except json.JSONDecodeError:
                pass
    # Find first { ... last }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise json.JSONDecodeError("No valid JSON found", text, 0)


def _call_gemini(prompt: str) -> dict:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        return {"skipped": True, "reason": "GEMINI_API_KEY not set"}
    # Try models in order of preference (gemini-2.5-flash is a thinking model — handle multi-part)
    for model in ("gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-lite"):
        try:
            resp = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                headers={"Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"maxOutputTokens": 512},
                },
                timeout=TIMEOUT,
            )
            if resp.status_code in (404, 403, 429):
                continue
            resp.raise_for_status()
            # Thinking models return multiple parts — scan all for valid JSON
            parts = resp.json()["candidates"][0]["content"]["parts"]
            last_exc = None
            for part in parts:
                text = part.get("text", "")
                if not text:
                    continue
                try:
                    return _extract_json(text)
                except (json.JSONDecodeError, ValueError) as e:
                    last_exc = e
                    continue
            if last_exc:
                raise last_exc
        except (httpx.HTTPStatusError, httpx.TimeoutException, KeyError,
                json.JSONDecodeError, ValueError):
            continue
        except Exception:
            continue
    raise ValueError("No Gemini model responded successfully")


def _call_grok(prompt: str) -> dict:
    key = os.getenv("GROK_API_KEY", "")
    if not key:
        return {"skipped": True, "reason": "GROK_API_KEY not set"}
    # Try latest Grok models in order
    for model in ("grok-4-1-fast", "grok-3-mini", "grok-3", "grok-2-latest"):
        try:
            resp = httpx.post(
                "https://api.x.ai/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "max_tokens": 512,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=TIMEOUT,
            )
            if resp.status_code in (400, 404, 422):
                continue
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"]
            return _extract_json(text)
        except (httpx.HTTPStatusError, json.JSONDecodeError, KeyError):
            continue
    raise ValueError("No Grok model responded successfully")


def _call_azure(prompt: str) -> dict:
    key        = os.getenv("AZURE_OPENAI_API_KEY", "")
    endpoint   = os.getenv("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
    if not key or not endpoint or "YOUR-RESOURCE" in endpoint:
        return {"skipped": True, "reason": "Azure OpenAI endpoint not configured (set AZURE_OPENAI_ENDPOINT)"}
    url = f"{endpoint}/openai/deployments/{deployment}/chat/completions?api-version=2024-08-01-preview"
    resp = httpx.post(
        url,
        headers={"api-key": key, "Content-Type": "application/json"},
        json={
            "max_tokens": 512,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    text = resp.json()["choices"][0]["message"]["content"]
    return json.loads(text)


# ── Parallel runner ────────────────────────────────────────────────────────────

_CALLERS = {
    "Claude (Anthropic)": _call_claude,
    "GPT-4o (OpenAI)":    _call_gpt4o,
    "Gemini (Google)":    _call_gemini,
    "Grok (xAI)":         _call_grok,
    "Azure OpenAI":       _call_azure,
}

# Role assignments: TRAIN = builds primary signal, TEST = cross-validates, VALIDATE = final gate
_ROLES: dict[str, str] = {
    "GPT-4o (OpenAI)":    "TRAIN",
    "Gemini (Google)":    "TRAIN",
    "Claude (Anthropic)": "TEST",
    "Azure OpenAI":       "TEST",
    "Grok (xAI)":         "VALIDATE",
}

_ENV_KEYS = {
    "Claude (Anthropic)": "ANTHROPIC_API_KEY",
    "GPT-4o (OpenAI)":    "OPENAI_API_KEY",
    "Gemini (Google)":    "GEMINI_API_KEY",
    "Grok (xAI)":         "GROK_API_KEY",
    "Azure OpenAI":       "AZURE_OPENAI_API_KEY",
}


def _safe_call(name: str, fn, prompt: str) -> tuple[str, dict]:
    try:
        result = fn(prompt)
        result["model"] = name
        result["role"]  = _ROLES.get(name, "")
        if "verdict" not in result and not result.get("skipped"):
            return name, {"model": name, "role": _ROLES.get(name, ""), "error": "missing verdict field", "raw": str(result)[:200]}
        return name, result
    except json.JSONDecodeError as e:
        return name, {"model": name, "role": _ROLES.get(name, ""), "error": f"JSON parse error: {e}"}
    except httpx.HTTPStatusError as e:
        return name, {"model": name, "role": _ROLES.get(name, ""), "error": f"HTTP {e.response.status_code}: {e.response.text[:200]}"}
    except Exception as e:
        return name, {"model": name, "role": _ROLES.get(name, ""), "error": str(e)[:200]}


# ── Consensus calculator ───────────────────────────────────────────────────────

def _calculate_consensus(results: dict[str, dict]) -> dict:
    votes = {"BUY": [], "SELL": [], "HOLD": []}
    active = []

    for name, r in results.items():
        if r.get("skipped") or r.get("error"):
            continue
        verdict = str(r.get("verdict", "HOLD")).upper()
        conf    = int(r.get("confidence", 50))
        if verdict not in votes:
            verdict = "HOLD"
        votes[verdict].append(conf)
        active.append({"model": name, "verdict": verdict, "confidence": conf})

    if not active:
        return {
            "verdict": "HOLD",
            "confidence": 0,
            "agreement": 0,
            "active_models": 0,
            "votes": votes,
        }

    # Weighted vote: sum of confidences per verdict
    weighted = {v: sum(cs) for v, cs in votes.items() if cs}
    winner = max(weighted, key=weighted.get)

    # Agreement % = models that voted for winner / total active
    winner_count = len(votes[winner])
    agreement = round(winner_count / len(active) * 100)

    # Consensus confidence = avg confidence of winning votes
    avg_conf = round(sum(votes[winner]) / len(votes[winner]))

    return {
        "verdict":      winner,
        "confidence":   avg_conf,
        "agreement":    agreement,
        "active_models": len(active),
        "total_models": len(_CALLERS),
        "votes": {v: len(cs) for v, cs in votes.items()},
        "weighted_scores": weighted,
        "model_votes": active,
    }


# ── Public API ─────────────────────────────────────────────────────────────────

def run_consensus(symbol: str, interval: str, analysis: dict) -> dict:
    """
    Query all configured LLMs in parallel and return consensus verdict.

    Returns:
    {
      consensus: {verdict, confidence, agreement, active_models, votes, model_votes},
      individual: {model_name: {verdict, confidence, summary, key_factors, risk_note}},
      prompt_used: str,
    }
    """
    prompt = _build_prompt(symbol, interval, analysis)

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures = {
            pool.submit(_safe_call, name, fn, prompt): name
            for name, fn in _CALLERS.items()
        }
        results = {}
        for future in concurrent.futures.as_completed(futures, timeout=TIMEOUT + 5):
            name, result = future.result()
            results[name] = result

    consensus = _calculate_consensus(results)

    # Aggregate narrative fields across active LLMs
    regimes     = [r.get("regime","UNKNOWN") for r in results.values() if not r.get("error") and not r.get("skipped") and r.get("regime")]
    catalysts   = [r.get("catalyst","")      for r in results.values() if not r.get("error") and not r.get("skipped") and r.get("catalyst")]
    risk_levels = [r.get("risk_level","MEDIUM") for r in results.values() if not r.get("error") and not r.get("skipped") and r.get("risk_level")]
    sig_types   = [r.get("signal_type","")   for r in results.values() if not r.get("error") and not r.get("skipped") and r.get("signal_type")]
    invalidations = [r.get("invalidation","") for r in results.values() if not r.get("error") and not r.get("skipped") and r.get("invalidation")]

    # Majority vote for regime
    from collections import Counter
    regime_vote   = Counter(regimes).most_common(1)[0][0] if regimes else "UNKNOWN"
    risk_vote     = Counter(risk_levels).most_common(1)[0][0] if risk_levels else "MEDIUM"
    sig_type_vote = Counter(sig_types).most_common(1)[0][0] if sig_types else "UNKNOWN"
    # Best catalyst = longest (most detailed)
    best_catalyst = max(catalysts, key=len) if catalysts else None
    best_inv      = max(invalidations, key=len) if invalidations else None

    consensus["regime"]      = regime_vote
    consensus["risk_level"]  = risk_vote
    consensus["signal_type"] = sig_type_vote
    consensus["catalyst"]    = best_catalyst
    consensus["invalidation"] = best_inv

    return {
        "consensus":    consensus,
        "individual":   results,
        "prompt_used":  prompt,
    }


def active_models() -> list[str]:
    """Return names of models that have API keys configured."""
    return [name for name, key in _ENV_KEYS.items() if os.getenv(key)]


def model_roster() -> list[dict]:
    """Return all models with their role and active status."""
    active = set(active_models())
    return [
        {"name": name, "role": _ROLES.get(name, ""), "active": name in active}
        for name in _CALLERS
    ]
