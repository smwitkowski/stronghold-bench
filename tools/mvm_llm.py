"""Two-player OpenAI-compatible tool runner. Never contacts a model in --dry-run."""
import argparse
import concurrent.futures
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sdk"))
from crusader import Game, CrusaderError
from mvm_bots import RushBot, EconomyBot

# A bounded tool set prevents models from calling SDK internals or advancing independently.
TOOLS = {
    "state": {},
    "find_sites": {"building": "string"},
    "build": {"building": "string", "x": "integer", "y": "integer"},
    "recruit": {"unit": "string", "count": "integer"},
    "attack": {"unit_ids": "array", "target_id": "integer"},
    "set_tax": {"level": "integer"},
    "set_rations": {"level": "string"},
    "end_turn": {},
}


def schemas():
    result = []
    for name, fields in TOOLS.items():
        properties = {key: ({"type": typ, "items": {"type": "integer"}} if typ == "array" else {"type": typ}) for key, typ in fields.items()}
        result.append({"type": "function", "function": {"name": name, "description": "SDK " + name,
                       "parameters": {"type": "object", "properties": properties, "required": list(fields), "additionalProperties": False}}})
    return result


def estimate(slices, prompt_tokens=3000, output_tokens=250, input_per_million=None, output_per_million=None,
             requests_per_turn=4, history_growth=750):
    """Estimate two players, including repeated input and growing tool history within each turn."""
    turns = 2 * slices
    requests = turns * requests_per_turn
    input_tokens = turns * (requests_per_turn * prompt_tokens + history_growth * requests_per_turn * (requests_per_turn - 1) // 2)
    output_total = requests * output_tokens
    cost = None if input_per_million is None or output_per_million is None else (
        input_tokens * input_per_million + output_total * output_per_million) / 1_000_000
    return {"requests": requests, "input_tokens": input_tokens, "output_tokens": output_total,
            "cost_usd": cost, "assumption": "two players; history grows within each turn and resets between slices; no caching"}


def model_turn(game, url, key, model):
    messages = [{"role": "system", "content": "Play Stronghold using tools. Finish this slice by calling end_turn. Do not use more than 12 orders."}]
    for _ in range(24):
        payload = {"model": model, "messages": messages, "tools": schemas(), "tool_choice": "required"}
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as response:
            message = json.load(response)["choices"][0]["message"]
        messages.append(message)
        for call in message.get("tool_calls", []):
            name = call["function"]["name"]
            try:
                if name not in TOOLS:
                    raise ValueError("unknown tool")
                args = json.loads(call["function"]["arguments"])
                if set(args) != set(TOOLS[name]):
                    raise ValueError("invalid arguments")
                result = getattr(game, name)(**args)
            except (CrusaderError, ValueError, TypeError) as exc:
                result = {"error": str(exc)}
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
            if name == "end_turn" and not (isinstance(result, dict) and "error" in result):
                return result
    return game.end_turn()


class MockGame:
    def __init__(self):
        self.calls = []
    def state(self):
        self.calls.append("state")
        return {"buildings": [], "units": [], "idle_peasants": 2}
    def find_sites(self, building, limit=5):
        self.calls.append("find_sites")
        return [{"x": 1, "y": 2}]
    def build(self, *args): self.calls.append("build")
    def set_tax(self, *args): self.calls.append("set_tax")
    def end_turn(self): self.calls.append("end_turn"); return {"slice": 0}


def dry_run():
    games = [MockGame(), MockGame()]
    for bot, game in zip((RushBot(), EconomyBot()), games):
        bot.step(game)
        game.end_turn()
    assert games[0].calls == ["state", "find_sites", "build", "end_turn"]
    assert games[1].calls == ["state", "set_tax", "end_turn"]
    example = estimate(2, input_per_million=2, output_per_million=10)
    assert example["requests"] == 16 and example["input_tokens"] == 66000
    assert example["output_tokens"] == 4000 and abs(example["cost_usd"] - 0.172) < 1e-9
    print("MVM-LLM-DRY PASS scripted SDK stand-ins differ; no network; estimate checked")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--slices", type=int, default=72)
    parser.add_argument("--prompt-tokens", type=int, default=3000)
    parser.add_argument("--output-tokens", type=int, default=250, help="output tokens per model request")
    parser.add_argument("--requests-per-turn", type=int, default=4, help="model requests per player per slice")
    parser.add_argument("--history-growth", type=int, default=750, help="additional input tokens per subsequent request")
    parser.add_argument("--input-price", type=float, help="USD per million input tokens")
    parser.add_argument("--output-price", type=float, help="USD per million output tokens")
    args = parser.parse_args()
    if (args.slices < 1 or args.requests_per_turn < 1 or
            min(args.prompt_tokens, args.output_tokens, args.history_growth) < 0 or
            any(x is not None and x < 0 for x in (args.input_price, args.output_price)) or
            (args.input_price is None) != (args.output_price is None)):
        parser.error("slices and requests must be positive, token counts and prices non-negative, and prices supplied together")
    print(json.dumps(estimate(args.slices, args.prompt_tokens, args.output_tokens, args.input_price, args.output_price,
                              args.requests_per_turn, args.history_growth)))
    if args.dry_run:
        dry_run()
        return
    # All endpoint credentials and model names are supplied by the environment, never CLI arguments.
    url = os.environ["MVM_MODEL_API_URL"]
    games = [Game(os.environ["MVM_GAME_URL"], os.environ[f"BENCH_P{i}_TOKEN"]) for i in (1, 2)]
    models = [os.environ[f"MVM_P{i}_MODEL"] for i in (1, 2)]
    keys = [os.environ[f"MVM_P{i}_API_KEY"] for i in (1, 2)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        for _ in range(args.slices):
            futures = [pool.submit(model_turn, game, url, key, model) for game, key, model in zip(games, keys, models)]
            results = [future.result() for future in futures]
            if any(r.get("game_over") or r.get("match_over") for r in results if isinstance(r, dict)):
                break


if __name__ == "__main__":
    main()
