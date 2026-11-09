"""Pure helpers for referee arithmetic, visibility and signed match logs."""
import copy
import hashlib
import hmac
import json


def order_cap(ticks):
    if type(ticks) is not int or ticks < 1 or ticks > 200:
        raise ValueError("ticks must be an integer from 1 to 200")
    return max(2, (12 * ticks + 199) // 200)


def own_half(point, own_keep, enemy_keep):
    """Include the bisector in both halves; callers check every building tile."""
    if own_keep == enemy_keep:
        raise ValueError("keep centres must differ")
    return sum((2 * point[i] - own_keep[i] - enemy_keep[i]) *
               (own_keep[i] - enemy_keep[i]) for i in (0, 1)) >= 0


def first_player(seed, slice_number):
    if slice_number < 0:
        raise ValueError("slice number must be nonnegative")
    return 1 + ((seed + slice_number) % 2)


def sign_entry(key, entry, prev="", seq=0):
    """Return an entry compatible with bridge.server.Log's HMAC format."""
    if any(k in entry for k in ("seq", "prev", "mac")):
        raise ValueError("entry contains chain fields")
    signed = {"seq": seq, "prev": prev, **entry}
    signed["mac"] = hmac.new(key, json.dumps(signed, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    return signed


def verify_chain(key, entries):
    prev = ""
    for seq, entry in enumerate(entries):
        if not isinstance(entry, dict) or entry.get("seq") != seq or entry.get("prev") != prev:
            return False
        mac = entry.get("mac")
        if not isinstance(mac, str):
            return False
        body = {k: v for k, v in entry.items() if k != "mac"}
        expected = hmac.new(key, json.dumps(body, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, expected):
            return False
        prev = mac
    return True


def transcript(entries, player):
    """Filter private entries; omit chain links and other players' entries.

    Public entries must be explicitly marked player=None and must contain no
    private data. A filtered transcript is not independently verifiable.
    """
    return [{k: copy.deepcopy(v) for k, v in e.items() if k not in ("prev", "mac")}
            for e in entries if "player" in e and e["player"] in (None, player)]


def redact_view(state, player, in_view):
    """Redact a synthetic canonical state; in_view(x, y) tests camera tiles.

    State has player-keyed 'players', plus flat 'units' and 'buildings'.
    Camera-visible enemy entities expose only allowlisted fields; off-camera
    enemy units become owner/coordinate minimap dots. No other input is copied.
    """
    result = {"self": copy.deepcopy(state["players"][player]), "units": [], "buildings": [], "minimap": []}
    dots = set()
    for u in state.get("units", []):
        if u["owner"] == player:
            result["units"].append(copy.deepcopy(u))
        elif in_view(u["x"], u["y"]):
            result["units"].append({k: u[k] for k in ("id", "type", "owner", "x", "y", "health") if k in u})
        else:
            dots.add((u["x"] // 4 * 4, u["y"] // 4 * 4, u["owner"]))
    for b in state.get("buildings", []):
        if b["owner"] == player:
            result["buildings"].append(copy.deepcopy(b))
        elif in_view(b["x"], b["y"]):
            result["buildings"].append({k: b[k] for k in ("id", "type", "owner", "x", "y", "health") if k in b})
    result["minimap"] = [list(dot) for dot in sorted(dots)]
    return result


def score_result(p1_score, p2_score):
    """At the cap, draw if the difference is at most 5% of the higher score."""
    if p1_score < 0 or p2_score < 0:
        raise ValueError("scores must be nonnegative")
    if abs(p1_score - p2_score) * 20 <= max(p1_score, p2_score):
        return "draw"
    return "p1" if p1_score > p2_score else "p2"
