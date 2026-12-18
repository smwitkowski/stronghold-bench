"""Offline test and proof client. No provider, API key or network required."""
import json
from types import SimpleNamespace


class ScriptedClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=self)
        self.round = 0

    def create(self, **request):
        self.round += 1
        if self.round == 1:
            code = """s = state()
count = min(2, max(1, s.get('idle_peasants', 0)))
submit_turn([dict(cmd='recruit', unit='archer', count=0)])"""
        elif self.round == 2:
            code = "submit_turn([dict(cmd='recruit', unit='archer', count=count)])"
        else:
            code = """s = state()
sites = find_sites('woodcutter', limit=1)
orders = [dict(cmd='build', building='woodcutter', x=sites[0]['x'], y=sites[0]['y'])] if sites else []
submit_turn(orders[:s.get('orders_remaining', 1)])"""
        call = SimpleNamespace(id=f"proof_{self.round}", function=SimpleNamespace(
            name="run_python", arguments=json.dumps({"code": code})))
        message = SimpleNamespace(content=None, tool_calls=[call])
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="tool_calls")])
