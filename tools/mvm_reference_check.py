#!/usr/bin/env python3
"""Offline checks of scenario-specific reference generation and bridge discovery."""
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import mvm_llm_bot as bot

ROOT = Path(__file__).resolve().parent.parent
for name in ("mvm-rush-v1", "mvm-ltn-v4", "mvm-ltn-peace-v4", "mvm-ltn-std-v1"):
    config = json.loads((ROOT / "bridge/scenarios" / (name + ".json")).read_text())
    seat = bot.LLMBot(1, "test")
    seat.set_scenario(name)
    assert ("At the tick cap, the match is a draw." in seat.system) == config["mvm"].get("draw_at_cap", False)
    assert seat.reference_sha256 == hashlib.sha256(seat.system.encode()).hexdigest()
    assert seat.model_settings()["reference_version"] == seat.reference_sha256[:12]
    assert "{{SCENARIO_CAP_RULE}}" not in seat.system
    if config["mvm"].get("draw_at_cap", False):
        assert "skirmish scores" not in seat.system
        assert seat.reference_version != "9e75f01f8241"
    else:
        assert "skirmish scores excluding market sales decide" in seat.system
    print(f"{name} reference_version={seat.reference_version}")
for name in ("../mvm-ltn-v4", "missing"):
    try:
        bot.scenario_reference(name)
    except (ValueError, FileNotFoundError):
        pass
    else:
        raise AssertionError("invalid scenario accepted")
with patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"ok":true,"scenario":"mvm-ltn-v4"}')):
    assert bot.bridge_scenario(SimpleNamespace(url="http://offline")) == "mvm-ltn-v4"
with patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"ok":false}')):
    try:
        bot.bridge_scenario(SimpleNamespace(url="http://offline"))
    except RuntimeError:
        pass
    else:
        raise AssertionError("failed health accepted")
print("MVM-REFERENCE PASS")
