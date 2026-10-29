"""OpenRouter spend for the key in $OPENROUTER_API_KEY (prints usage only, never the key).
  python3 tools/or_usage.py            # usage so far, USD
  python3 tools/or_usage.py probe M    # one tiny call to model M; prints the model that answered"""
import json
import os
import sys
import urllib.request

H = {"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}", "Content-Type": "application/json"}


def call(path, body=None):
    req = urllib.request.Request(f"https://openrouter.ai/api/v1/{path}", headers=H,
                                 data=json.dumps(body).encode() if body else None)
    return json.load(urllib.request.urlopen(req, timeout=60))


if sys.argv[1:2] == ["probe"]:
    r = call("chat/completions", {"model": sys.argv[2], "max_tokens": 5,
                                  "messages": [{"role": "user", "content": "Say ok."}]})
    print(f"PROBE asked {sys.argv[2]} answered-by {r['model']} provider {r.get('provider')}")
d = call("key")["data"]
print(f"OR-USAGE {d['usage']:.4f} USD", {k: d.get(k) for k in ("usage_daily", "usage_monthly", "limit", "limit_remaining", "limit_reset")})
