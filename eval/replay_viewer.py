"""Capture bridge observations or render an offline episode timeline."""
import argparse
import html
import json
from contextlib import closing
from itertools import chain
from pathlib import Path

from env.container import BridgeContainer

from . import verify
from .replay import _episode, _play_slices


def extract_log_frames(episode_path):
    with closing(verify._iter_log(episode_path)) as rows:
        return _frames_from_rows(rows)


def _frames_from_rows(rows, *, encode=lambda frame: frame):
    starts = []
    outcome = None
    last_frame: dict | None = None
    command_kinds = ("input", "submission", "command")
    frames, pending = [], []
    deferred = {}
    for row in rows:
        kind = row.get("kind")
        if kind == "start":
            starts.append(row)
        elif kind == "match_end":
            outcome = row.get("outcome")
        elif kind in command_kinds or kind in ("event", "timeout", "end_turn"):
            pending.append(row)
        elif kind == "slice":
            number = row["slice"]
            # Earlier batches precede all records since the last slice boundary.
            if deferred and not isinstance(number, (list, dict)):
                pending[:0] = deferred.pop(number, ())
            commands, events, unindexed = [], [], []
            for record in pending:
                # Unnumbered records belong to the next slice in log order.
                target = record.get("slice", number)
                if target != number:
                    if isinstance(target, (list, dict)):
                        # Noncanonical JSON labels support equality but not hashing.
                        unindexed.append(record)
                    else:
                        deferred.setdefault(target, []).append(record)
                elif record["kind"] in command_kinds:
                    commands.append(record)
                else:
                    events.append(record)
            pending = unindexed

            markers = []
            for command in commands:
                args = command.get("args") or {}
                for x, y in (("x", "y"), ("x1", "y1"), ("x2", "y2"), ("target_x", "target_y")):
                    if isinstance(args.get(x), (int, float)) and isinstance(args.get(y), (int, float)):
                        markers.append({"x": args[x], "y": args[y], "player": command.get("player"), "type": command.get("cmd")})
            # Only the last frame can still receive the final match outcome.
            if last_frame is not None:
                frames.append(encode(last_frame))
            last_frame = {"kind": "frame", "slice": number, "tick": row.get("tick"), "players": {}, "units": [], "buildings": [], "commands": commands, "events": events, "markers": markers, "match_over": row.get("match_over")}

    if len(starts) != 1:
        raise ValueError("expected one start record")
    start = starts[0]
    header = {"kind": "header", "scenario": start.get("scenario"), "seed": start.get("seed"), "outcome": outcome, "map_size": 400, "source": "log"}
    if last_frame is not None:
        if outcome is not None:
            last_frame["events"].append({"kind": "match_end", "outcome": outcome})
        frames.append(encode(last_frame))
    return [encode(header), *frames]


def _capture_units(units, view, owner, *, own):
    observed = view.get("units") or []
    for unit in observed:
        hp = unit.get("hp")
        if hp is None and own and str(unit.get("type", "")).lower() == "lord":
            hp = view.get("lord_hp")
        uid = unit["id"]
        units[uid] = [uid, unit.get("owner", owner), unit.get("type"), unit.get("x"), unit.get("y"), hp]

    # Own groups are a fallback; enemy groups supplement or replace individual sightings.
    if own and observed:
        return
    for group in view.get("unit_groups", []):
        kind = group.get("type")
        hp = view.get("lord_hp") if own and str(kind).lower() == "lord" else None
        group_owner = group.get("owner", owner)
        x, y = group.get("x"), group.get("y")
        for uid in group.get("unit_ids", []):
            units[uid] = [uid, group_owner, kind, x, y, hp]


def capture_frames(episode_path, out_frames_path, *, key=None, container_factory=None):
    entries, start, slices = _episode(episode_path, key)
    timeline = _frames_from_rows(entries)
    timeline[0]["source"] = "capture"
    frames = {f["slice"]: f for f in timeline[1:]}
    factory = container_factory or BridgeContainer
    with factory(start["scenario_name"], start["seed"]) as container:
        def capture(entry, states):
            frame = frames[entry["slice"]]
            units, buildings = {}, {}
            for seat, state in states.items():
                frame["players"][seat] = {k: state.get(k) for k in ("gold", "population", "popularity", "idle_peasants", "stock", "lord_hp")}
                enemy = state.get("enemy") or {}
                _capture_units(units, state, seat, own=True)
                _capture_units(units, enemy, 3 - int(seat), own=False)
                for building in state.get("buildings", []) + enemy.get("buildings", []):
                    buildings[building["id"]] = [building["id"], building.get("owner", seat), building.get("type"), building.get("x"), building.get("y")]
            frame["units"], frame["buildings"] = list(units.values()), list(buildings.values())
        _play_slices(entries, start, slices, container, capture)
    # Encode before opening so a bad frame cannot truncate an existing capture.
    encoder = json.JSONEncoder(separators=(",", ":"))
    lines = [encoder.encode(row) + "\n" for row in timeline]
    with Path(out_frames_path).open("w", encoding="utf-8") as output:
        output.writelines(lines)
    return timeline


def _viewer_json(path):
    encoder = json.JSONEncoder(ensure_ascii=True, separators=(",", ":"))
    with closing(verify._iter_log(path)) as rows:
        try:
            first = next(rows)
        except StopIteration:
            raise ValueError("empty replay") from None
        if isinstance(first, dict) and first.get("kind") == "header":
            # Captures already contain complete frames. Keep only their encoded text.
            return "[" + ",".join(map(encoder.encode, chain((first,), rows))) + "]"
        frames = _frames_from_rows(chain((first,), rows), encode=encoder.encode)
        return "[" + ",".join(frames) + "]"


def render_viewer_html(frames_or_log_path, output_html_path, *, title=None):
    data = _viewer_json(frames_or_log_path).replace("<", "\\u003c")
    page = _HTML.replace("__TITLE__", html.escape(title or "Stronghold replay")).replace("__DATA__", data)
    Path(output_html_path).write_text(page, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    render = sub.add_parser("render")
    render.add_argument("input")
    render.add_argument("-o", "--output", required=True)
    capture = sub.add_parser("capture")
    capture.add_argument("input")
    capture.add_argument("-o", "--output", required=True)
    capture.add_argument("--html")
    capture.add_argument("--key")
    args = parser.parse_args()
    if args.action == "render":
        render_viewer_html(args.input, args.output)
    else:
        capture_frames(args.input, args.output, key=args.key)
        if args.html:
            render_viewer_html(args.output, args.html)


_HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>__TITLE__</title>
<style>
:root{color-scheme:dark;font:14px system-ui;background:#0c1119;color:#dce5ee}*{box-sizing:border-box}body{margin:0}header{padding:16px 22px;border-bottom:1px solid #273443;display:flex;justify-content:space-between;gap:12px}h1{font-size:19px;margin:0}small,.muted{color:#98a9ba}main{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:16px;padding:16px}.map{position:relative;background:#131e25;border:1px solid #31414c;height:min(67vh,700px);min-height:350px;overflow:hidden}canvas{display:block}#map{width:100%;height:100%;touch-action:none;cursor:grab}#mini{position:absolute;bottom:12px;right:12px;width:140px;height:140px;border:1px solid #76909b;background:#131e25;cursor:crosshair}#tip{position:absolute;display:none;pointer-events:none;background:#080d13;border:1px solid #8295a0;padding:7px;border-radius:4px}.panel{background:#131c27;border:1px solid #273443;border-radius:6px;padding:14px;margin-bottom:12px}h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;margin:0 0 10px}.blue{color:#62b1ff}.red{color:#ff777b}.stats{line-height:1.8}.feed{height:250px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 ui-monospace,monospace}.controls{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:14px}button,select{background:#243342;border:1px solid #405669;border-radius:4px;color:inherit;padding:7px;cursor:pointer}input[type=range]{flex:1;min-width:130px;accent-color:#7db7ed}@media(max-width:800px){main{grid-template-columns:1fr}.map{height:55vh;min-height:300px}aside{display:grid;grid-template-columns:1fr 1fr;gap:8px}.feed-panel{grid-column:1/-1}}
</style></head><body><header><h1>__TITLE__</h1><small id="summary"></small></header><main><section><div class="map"><canvas id="map" aria-label="Replay map"></canvas><canvas id="mini" width="140" height="140" aria-label="Minimap"></canvas><div id="tip"></div></div><div class="controls"><button id="play">Play</button><button id="back" aria-label="Step back">◀</button><button id="forward" aria-label="Step forward">▶</button><input id="scrubber" type="range" min="0" value="0" aria-label="Timeline scrubber"><span id="position"></span><select id="speed" aria-label="Playback speed"><option value="0.5">0.5x</option><option value="1" selected>1x</option><option value="2">2x</option><option value="5">5x</option><option value="10">10x</option></select><button id="reset">Zoom to fit</button></div><p class="muted">Drag to pan · Scroll to zoom · Space to play · Arrow keys to step</p></section><aside><div class="panel"><h2 class="blue">Player 1</h2><div id="p1" class="stats"></div></div><div class="panel"><h2 class="red">Player 2</h2><div id="p2" class="stats"></div></div><div class="panel feed-panel"><h2>Commands &amp; events</h2><div id="feed" class="feed"></div></div></aside></main>
<script id="replay-data" type="application/json">__DATA__</script><script>
const rows=JSON.parse(document.getElementById('replay-data').textContent), header=rows[0], frames=rows.slice(1), $=id=>document.getElementById(id), canvas=$('map'), ctx=canvas.getContext('2d'), mini=$('mini'), mc=mini.getContext('2d');
let index=0, zoom=1, cx=200, cy=200, playing=false, timer=null, drag=null, points=[];
$('summary').textContent=`Seed ${header.seed ?? '—'} · ${header.source==='log'?'Log markers only · no world snapshots':'Captured observations'} · Outcome ${JSON.stringify(header.outcome ?? 'unknown')}`;
$('scrubber').max=Math.max(0,frames.length-1);
function resize(){const r=canvas.getBoundingClientRect(),d=window.devicePixelRatio||1;canvas.width=Math.round(r.width*d);canvas.height=Math.round(r.height*d);ctx.setTransform(d,0,0,d,0,0);draw()}
function transform(x,y){let w=canvas.clientWidth,h=canvas.clientHeight,s=Math.min(w,h)/400*zoom;return [w/2+(x-cx)*s,h/2+(y-cy)*s]}
function world(x,y){let s=Math.min(canvas.clientWidth,canvas.clientHeight)/400*zoom;return [cx+(x-canvas.clientWidth/2)/s,cy+(y-canvas.clientHeight/2)/s]}
function draw(){let w=canvas.clientWidth,h=canvas.clientHeight;ctx.clearRect(0,0,w,h);let [x,y]=transform(0,0),[x2,y2]=transform(400,400);ctx.fillStyle='#253934';ctx.fillRect(x,y,x2-x,y2-y);ctx.strokeStyle='#4c6258';ctx.strokeRect(x,y,x2-x,y2-y);mc.clearRect(0,0,140,140);mc.fillStyle='#253934';mc.fillRect(0,0,140,140);points=[];let f=frames[index];if(!f)return;
for(const [kind,items] of [['building',f.buildings||[]],['unit',f.units||[]],['marker',f.markers||[]]])for(const a of items){let o=kind==='marker'?{x:a.x,y:a.y,owner:a.player,type:a.type}: {id:a[0],owner:a[1],type:a[2],x:a[3],y:a[4],hp:a[5]};if(!Number.isFinite(o.x)||!Number.isFinite(o.y))continue;let [px,py]=transform(o.x,o.y), color=o.owner==1?'#62b1ff':o.owner==2?'#ff777b':'#e8c779';ctx.fillStyle=color;ctx.beginPath();if(kind==='building')ctx.rect(px-4,py-4,8,8);else ctx.arc(px,py,kind==='marker'?5:3,0,Math.PI*2);ctx.fill();mc.fillStyle=color;mc.fillRect(o.x/400*140,o.y/400*140,2,2);points.push({px,py,o,kind})}
let [lx,ly]=world(0,0),[rx,ry]=world(w,h);mc.strokeStyle='#fff';mc.strokeRect(lx/400*140,ly/400*140,(rx-lx)/400*140,(ry-ly)/400*140)}
function show(){let f=frames[index];$('scrubber').value=index;$('position').textContent=f?`Slice ${f.slice} · tick ${f.tick ?? '—'}`:'No frames';for(let p of [1,2]){let st=f?.players?.[p]||{}, units=(f?.units||[]).filter(u=>u[1]==p), lord=units.find(u=>String(u[2]).toLowerCase().includes('lord'));$( 'p'+p).textContent=`Gold: ${st.gold ?? '—'}   |   Population: ${st.population ?? '—'}\nPopularity: ${st.popularity ?? '—'}   |   Units: ${f && header.source==='capture' ? units.length : '—'}\nLord HP: ${lord?.[5] ?? st.lord_hp ?? '—'}`;$( 'p'+p).style.whiteSpace='pre-line'}$('feed').textContent=f?[...(f.commands||[]),...(f.events||[])].map(e=>JSON.stringify(e)).join('\n'): 'No slices';draw()}
function step(n){index=Math.max(0,Math.min(frames.length-1,index+n));show()}
function schedule(){clearInterval(timer);if(playing)timer=setInterval(()=>{if(index>=frames.length-1){playing=false;$('play').textContent='Play';schedule()}else step(1)},1500/Number($('speed').value))}
$('play').onclick=()=>{if(!frames.length)return;playing=!playing;$('play').textContent=playing?'Pause':'Play';schedule()};$('speed').onchange=schedule;$('back').onclick=()=>step(-1);$('forward').onclick=()=>step(1);$('scrubber').oninput=e=>{index=Number(e.target.value);show()};$('reset').onclick=()=>{zoom=1;cx=cy=200;draw()};
canvas.onpointerdown=e=>{drag={x:e.clientX,y:e.clientY,cx,cy};canvas.setPointerCapture(e.pointerId);canvas.style.cursor='grabbing'};canvas.onpointerup=()=>{drag=null;canvas.style.cursor='grab'};canvas.onpointermove=e=>{let r=canvas.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;if(drag){let s=Math.min(canvas.clientWidth,canvas.clientHeight)/400*zoom;cx=drag.cx-(e.clientX-drag.x)/s;cy=drag.cy-(e.clientY-drag.y)/s;draw();return}let hit=points.findLast(p=>Math.hypot(p.px-x,p.py-y)<8),tip=$('tip');tip.style.display=hit?'block':'none';if(hit){tip.style.left=(x+12)+'px';tip.style.top=(y+12)+'px';tip.textContent=`${hit.kind}: ${hit.o.type ?? 'unknown'} · Player ${hit.o.owner ?? '—'} · (${hit.o.x}, ${hit.o.y})${hit.o.hp!=null?' · HP '+hit.o.hp:''}`}};canvas.onpointerleave=()=>$('tip').style.display='none';canvas.onwheel=e=>{e.preventDefault();let r=canvas.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top,before=world(x,y);zoom=Math.max(.5,Math.min(20,zoom*Math.exp(-e.deltaY*.001)));let after=world(x,y);cx+=before[0]-after[0];cy+=before[1]-after[1];draw()};mini.onclick=e=>{let r=mini.getBoundingClientRect();cx=(e.clientX-r.left)/r.width*400;cy=(e.clientY-r.top)/r.height*400;draw()};document.onkeydown=e=>{if(['INPUT','SELECT','BUTTON'].includes(document.activeElement.tagName))return;if(e.code==='Space'){e.preventDefault();$('play').click()}else if(e.key==='ArrowLeft')step(-1);else if(e.key==='ArrowRight')step(1)};window.addEventListener('resize',resize);resize();show();
</script></body></html>'''

if __name__ == '__main__':
    main()
