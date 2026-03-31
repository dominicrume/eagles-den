#!/usr/bin/env python3
"""
Headless runner for BAYE FX MVP.
Performs: register -> login -> set_flags -> register broker -> run signal (live demo_force) -> execute latest

Usage:
  python3 scripts/headless_runner.py

Env vars (optional):
  BFX_BASE (default http://127.0.0.1:8000)
  BFX_USER (default demo_user)
  BFX_PASS (default password123)
  BFX_BROKER_PROVIDER (default mock)
  BFX_BROKER_KEY (default auto)
  BFX_BROKER_SECRET (default empty)

This script is for local testing only (PoC). It will print JSON responses and exit with non-zero on failures.
"""

import os
import sys
import time
import requests

BASE = os.environ.get('BFX_BASE', 'http://127.0.0.1:8000')
USER = os.environ.get('BFX_USER', 'demo_user')
PASS = os.environ.get('BFX_PASS', 'password123')
BROKER_PROVIDER = os.environ.get('BFX_BROKER_PROVIDER', 'mock')
BROKER_KEY = os.environ.get('BFX_BROKER_KEY', 'auto')
BROKER_SECRET = os.environ.get('BFX_BROKER_SECRET', '')

HEADERS = {'Content-Type': 'application/json'}


def pretty(o):
    import json

    try:
        return json.dumps(o, indent=2, sort_keys=True)
    except Exception:
        return str(o)


def fail(msg, resp=None):
    print('ERROR:', msg)
    if resp is not None:
        try:
            print('RESPONSE:', pretty(resp.json()))
        except Exception:
            print('RESPONSE TEXT:', resp.text)
    sys.exit(2)


def post(path, body, token=None):
    url = BASE.rstrip('/') + path
    h = HEADERS.copy()
    if token:
        h['Authorization'] = 'Bearer ' + token
    r = requests.post(url, json=body, headers=h, timeout=10)
    return r


def main():
    print('BAYE FX headless runner — base=', BASE)

    # 1) register (ignore 200 or 400 if already exists)
    print('\n1) register')
    r = post('/auth/register', {'user_id': USER, 'password': PASS})
    if r.status_code not in (200, 201):
        # some implementations return 200 even if exists; treat 400/409 as non-fatal
        if r.status_code in (400, 409):
            print('register: already exists or bad request, continuing')
        else:
            fail('register failed', r)
    else:
        print('register ok')

    # 2) login
    print('\n2) login')
    r = post('/auth/login', {'user_id': USER, 'password': PASS})
    if r.status_code != 200:
        fail('login failed', r)
    token = r.json().get('access_token')
    if not token:
        fail('no token returned', r)
    print('login ok; token len=', len(token))

    # 3) set flags
    print('\n3) set_flags')
    r = post('/auth/set_flags', {'subscribed': True, 'execution_enabled': True}, token=token)
    if r.status_code != 200:
        fail('set_flags failed', r)
    print('set_flags ok:', pretty(r.json()))

    # 4) register broker
    print('\n4) register broker')
    body = {'provider': BROKER_PROVIDER, 'api_key': BROKER_KEY, 'api_secret': BROKER_SECRET}
    r = post('/brokers/register', body, token=token)
    if r.status_code not in (200, 201):
        fail('broker register failed', r)
    print('broker register ok:', pretty(r.json()))

    # 5) run signal (live/demo_force)
    print('\n5) run signal (live + demo_force)')
    run_body = {'symbol': 'EURUSD', 'timeframe': '1H', 'account_equity': 10000, 'mode': 'live', 'demo_force': True}
    r = post('/signals/run', run_body, token=token)
    if r.status_code != 200:
        fail('signals.run failed', r)
    res = r.json()
    print('signals.run ->', pretty(res))

    sig = res.get('signal')
    if not sig or not sig.get('id'):
        print('No signal produced. Exiting with code 0 (no-trade).')
        sys.exit(0)

    # 6) execute latest
    print('\n6) execute latest')
    r = post('/execute/latest', {}, token=token)
    if r.status_code != 200:
        fail('execute.latest failed', r)
    print('execute result:', pretty(r.json()))

    # optional: fetch chart image if any
    chart_url = sig.get('chart_url')
    if chart_url:
        full = BASE.rstrip('/') + chart_url
        try:
            rr = requests.get(full, timeout=10)
            if rr.status_code == 200:
                fname = f"signal_{sig['id']}.png"
                with open(fname, 'wb') as fh:
                    fh.write(rr.content)
                print('Saved chart to', fname)
            else:
                print('chart fetch status', rr.status_code)
        except Exception as e:
            print('chart fetch failed', e)

    print('\nDone.')


if __name__ == '__main__':
    main()
