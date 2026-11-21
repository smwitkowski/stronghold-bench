#!/usr/bin/env python3
"""Offline R10 rules, compatibility, reference and schedule checks."""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
import mvm_result_engine as engine
import mvm_llm_bot
import mvm_league
import mvm_cap_report


def old_source(path):
    return subprocess.check_output(["git", "show", "44119c8:" + path], cwd=ROOT, text=True)


def rules():
    old = {}; exec(compile(old_source("bridge/mvm_result_engine.py"), "old_engine", "exec"), old)
    alive = {1: True, 2: True}
    full = {1: 150000, 2: 150000}
    for a, b, winner in [(150000, 150000, None), (150000, 142500, None), (150000, 142499, 1), (142499, 150000, 2)]:
        outcome = engine.decide(alive, 10, 10, cap_rule="lord_health", health={1:a, 2:b}, full_health=full)
        assert outcome == {"reason": "lord health", "winner": winner, "tiebreak": "lord_health"}
    outcome = engine.decide(alive, 10, 10, cap_rule="lord_health", health={1:80, 2:150}, full_health={1:100, 2:200})
    assert outcome['winner'] is None
    outcome = engine.decide(alive, 10, 10, cap_rule="lord_health", health={1:81, 2:150}, full_health={1:100, 2:200})
    assert outcome['winner'] == 1
    assert engine.decide(alive, 9, 10, cap_rule="lord_health") is None
    assert engine.decide({1:False,2:True}, 10, 10, cap_rule="lord_health")["winner"] == 2
    assert engine.decide({1:False,2:False}, 10, 10, cap_rule="lord_health")["winner"] is None
    for live in (alive, {1:False,2:True}, {1:False,2:False}):
        for tick in (9, 10):
            for draw in (True, False):
                kw = dict(draw_at_cap=draw)
                assert engine.decide(live,tick,10,{1:100,2:90},**kw) == old['decide'](live,tick,10,{1:100,2:90},**kw)
    for draw in (True, False):
        reads = []
        real = SimpleNamespace(units=lambda pid: reads.append('units') or [], lord_alive=lambda *a, **k: reads.append('alive') or True,
             skirmish_score=lambda pid, player: reads.append(('score', player)) or {'score': 100 if player == 1 else 90})
        game = SimpleNamespace(pid=1,lord_uid=10,enemy_lords={2:20},tick=10,budget=10)
        a = engine.from_game(game,real,draw_at_cap=draw); ar = reads[:]; reads.clear()
        b = old['from_game'](game,real,draw_at_cap=draw)
        assert a == b and ar == reads


def server_compatibility():
    import ast
    import types
    def function(source, name):
        tree = ast.parse(source)
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
        node.decorator_list = []
        module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
        return module
    old_engine = types.ModuleType('mvm_result_engine')
    exec(compile(old_source('bridge/mvm_result_engine.py'), 'old_engine', 'exec'), old_engine.__dict__)
    old_server = function(old_source('bridge/server.py'), '_match_result')
    new_server = function((ROOT/'bridge/server.py').read_text(), '_match_result')
    original_engine = sys.modules['mvm_result_engine']
    original_real = sys.modules.get('real_game')
    try:
        for draw in (True, False):
            outputs = []
            for module, result_engine in ((old_server,old_engine),(new_server,original_engine)):
                reads = []
                real = types.ModuleType('real_game')
                real.units = lambda pid: reads.append('units') or []
                real.lord_alive = lambda *a,**kw: reads.append('alive') or True
                real.skirmish_score = lambda pid,player: reads.append(('score',player)) or {'score': 100 if player == 1 else 90}
                sys.modules['real_game'] = real
                sys.modules['mvm_result_engine'] = result_engine
                ns = {'game': SimpleNamespace(pid=1,tick=10,budget=10), 'scenario': {'mvm': {'draw_at_cap':draw}}}
                exec(compile(module,'server_method','exec'),ns)
                outcome = ns['_match_result'](SimpleNamespace(lord_uids={1:10,2:20}))
                outputs.append((outcome,reads))
            assert outputs[0] == outputs[1], outputs
    finally:
        sys.modules['mvm_result_engine'] = original_engine
        if original_real is None: sys.modules.pop('real_game',None)
        else: sys.modules['real_game'] = original_real


def references():
    source = old_source('tools/mvm_llm_bot.py')
    old = {'__file__': str(ROOT/'tools/mvm_llm_bot.py'), '__name__':'old_llm'}
    exec(compile(source, old['__file__'], 'exec'), old)
    scenario_paths = subprocess.check_output(['git','ls-tree','-r','--name-only','44119c8','bridge/scenarios'],cwd=ROOT,text=True).splitlines()
    for path in scenario_paths:
        if path.endswith('.json'):
            name = Path(path).stem
            try: before = old['scenario_reference'](name)
            except (ValueError, KeyError):
                try: mvm_llm_bot.scenario_reference(name)
                except (ValueError, KeyError): continue
                raise AssertionError((name, 'previously invalid scenario now renders'))
            assert before == mvm_llm_bot.scenario_reference(name), name
    path = ROOT/'bridge/scenarios'
    v1, v2, smoke = (json.loads((path/f'{name}.json').read_text()) for name in ('mvm-ltn-std-v1','mvm-ltn-std-v2','mvm-ltn-std-v2-smoke'))
    for field in ('cap_rule','view_version','task_line'): v2['mvm'].pop(field)
    assert v2['mvm']['draw_at_cap'] is False and v1['mvm']['draw_at_cap'] is True
    v2['mvm']['draw_at_cap'] = True
    assert v2 == v1
    v2 = json.loads((path/'mvm-ltn-std-v2.json').read_text())
    smoke['tick_budget'] = v2['tick_budget']
    assert smoke == v2
    text = mvm_llm_bot.scenario_reference('mvm-ltn-std-v2')
    assert 'You may build an economy, fortifications including walls, and armies. Choose how to win under the stated rules.' in text
    assert 'starting health' in text and '5 percentage points' in text and 'camera' in text


def schedules():
    names = ('llm:codex/gpt-6.1-sol','llm:codex/gpt-6-luna','llm:codex/gpt-6.1-terra')
    rows = mvm_league.load_schedule(str(ROOT/'tools/schedules/r10-pilot.json'))
    expected = {(seed,a,b) for seed in (1,2,3) for other in names[1:] for a,b in ((names[0],other),(other,names[0]))}
    assert len(rows)==12 and {(r['seed'],r['p1'],r['p2']) for r in rows} == expected
    assert all(r['scenario']=='mvm-ltn-std-v2' and all(mvm_league.known_policy(r[p]) for p in ('p1','p2')) for r in rows)
    assert len({r['match_id'] for r in rows}) == 12
    for seed,a,b in expected:
        pair = [r for r in rows if r['seed']==seed and {r['p1'],r['p2']}=={a,b}]
        assert len(pair)==2 and pair[0]['unit_id']==pair[1]['unit_id']
    lanes = [mvm_league.load_schedule(str(ROOT/f'tools/schedules/r10-pilot-{x}.json')) for x in ('a','b')]
    assert all(len(lane)==6 for lane in lanes) and {r['match_id'] for lane in lanes for r in lane} == {r['match_id'] for r in rows}
    smoke = mvm_league.load_schedule(str(ROOT/'tools/schedules/r10-smoke.json'))
    assert {(r['seed'],r['p1'],r['p2'],r['scenario']) for r in smoke} == {(4,'rush3_g0','castle_assault','mvm-ltn-std-v2-smoke'),(4,'castle2','rush','mvm-ltn-std-v2')}
    smoke = mvm_league.load_schedule(str(ROOT/'tools/schedules/r10-msmoke.json'))
    assert len(smoke)==1 and (smoke[0]['seed'],smoke[0]['p1'],smoke[0]['p2'],smoke[0]['scenario']) == (4,names[0],names[1],'mvm-ltn-std-v2-smoke')


def report():
    import tempfile, gzip
    import mvm_r10_report as r, mvm_behaviour_check as c
    with tempfile.TemporaryDirectory() as tmp:
     root=Path(tmp); logs=root/"logs"; logs.mkdir(); tel=root/"tel"; tel.mkdir()
     rows,buildings=c.make(); units=[[1,"lord",1,0,0,100],[2,"lord",2,0,0,100],[3,"archer",1,0,0,20]]
     data={"buildings":[[0,buildings]],"terrain_layers":[[0,rows]],"economy":[[0,{"1":{"population":10,"gold":20},"2":{"population":11,"gold":21}}]],"frames":[[0,units],[20,[[1,"lord",1,0,0,90],units[1],units[2]]]],"building_hp":[[0,[[1,100,100],[2,100,100]]]]}
     results=[]
     for i,(reason,winner) in enumerate([("lord dead",1),("lord health",2),("lord health",None)]):
      mid=str(i); results.append(dict(match_id=mid,p1="a",p2="b",winner=winner,reason=reason,ticks=100,
                                      **({"orders": {"1": {"refused": 22, "execution_refused": 1}}} if i == 0 else {})))
      entries=[dict(kind="command",player=1,slice=0,cmd="attack",result={"ok":True}),dict(kind="command",player=1,slice=0,cmd="attack",result={"ok":False}),dict(kind="slice",slice=0,ticks_run=100,fingerprint="x",match_over=dict(reason=reason,winner=winner))]
      (logs/(mid+".jsonl")).write_text("".join(json.dumps(e)+"\n" for e in entries))
      with gzip.open(tel/(mid+".telemetry.json.gz"),"wt") as f: json.dump(data,f)
     out=r.build_report(results,tel,logs); assert [x["outcome"] for x in out if x["type"]=="GAME"]==["lord kill","lord-health decision","draw"]
     s=out[1]; assert s["at_4800"] is None and s["at_14400"] is None and s["end"]["execution_refused_so_far"]==1 and s["end"]["military_units"]==1 and s["first_damage_taken_tick"]==20
     assert s["submission_refused_total"] == 22 and s["execution_refused_total"] == 1
     assert out[2]["submission_refused_total"] is None and out[2]["execution_refused_total"] is None
     assert out[4]["submission_refused_total"] is None and out[4]["execution_refused_total"] is None
     for x in out:
      if x["type"]=="TOTALS": assert (x["lord_kills"],x["lord_health_decisions"],x["draws"])==(1,1,1)
     print("R10 REPORT SYNTHETIC PASS")


def main():
    rules(); server_compatibility(); references(); schedules(); report()
    assert mvm_cap_report.leader(.60,.64,mode='relative') == 2
    assert mvm_cap_report.leader(.60,.64,mode='absolute') is None
    assert mvm_cap_report.leader(.60,.70,mode='relative') == mvm_cap_report.leader(.60,.70,mode='absolute') == 2
    subprocess.run([sys.executable,str(ROOT/'tools/codex_relay.py'),'--self-test'],check=True,cwd=ROOT)
    subprocess.run([sys.executable,str(ROOT/'tools/mvm_llm_bot.py')],check=True,cwd=ROOT)
    print('MVM_R10_CHECK PASS')

if __name__ == '__main__': main()
