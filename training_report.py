"""Summarize server observations without counting disappearances as evacuations."""
import argparse
from collections import Counter
import json
import math
from itertools import chain, groupby
import re
from pathlib import Path


def read_frames(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def summarize_frames(records):
    statuses, outcomes, actions = Counter(), Counter(), Counter()
    frames = steps = missed = gained = peak = 0
    previous = None
    deaths = Counter()
    combat_commands = Counter()
    lost_cargo = 0
    event_lines = 0
    round_score = {}
    seen_events = set()
    explored=set()
    closest_loaded=None
    closest_scout=None
    route_turns=Counter()
    for frame in records:
        a=frame["arena"]
        cargo={m["id"]:(m.get("pocket") or {}).get("coins",0) for m in a.get("mice") or []}
        peak=max(peak,sum(cargo.values()))
        explored.update((a["roundId"],*p) for p in a.get("cells") or [])
        size=a.get("size")
        if size:
            center=tuple((n-1)//2 for n in size)
            for m in a.get("mice") or []:
                distance=math.dist(center,m["position"])
                if closest_scout is None or distance<closest_scout["distance"]:
                    closest_scout=dict(distance=distance,position=m["position"],turn=a["turnNo"])
                if cargo[m["id"]] and (closest_loaded is None or distance<closest_loaded["distance"]):
                    closest_loaded=dict(distance=distance,position=m["position"],
                                        coins=cargo[m["id"]],turn=a["turnNo"])
        notes=frame.get("notes") or []
        if any(note.get("routeEntrance") is not None for note in notes):
            route_turns["approaching"]+=1
        if any(note.get("routeRemaining") is not None for note in notes):
            route_turns["on_known_route"]+=1
        moves=a.get("moves") or []
        ball_hits={e.get("mouseId") for e in a.get("trapEvents") or [] if e.get("type")=="ball"}
        for m in moves:
            if m.get("alive") is False and m.get("reason") in ("trap","dead"):
                cause="ball" if m["mouseId"] in ball_hits else m["reason"]
                deaths[cause]+=1
                if previous and previous[:2]==(a["roundId"],a["turnNo"]-1):
                    lost_cargo+=previous[2].get(m["mouseId"],0)
        events=frame.get("events") or []
        event_lines+=len(events)
        for event in events:
            message=event.get("message","")
            identity=(event.get("time"),message)
            if identity in seen_events:
                continue
            seen_events.add(identity)
            total=re.search(r"\+\d+ points \(total (\d+)\)",message)
            penalty=re.search(r"points penalty -(\d+)",message)
            round_id=a["roundId"]
            if total:
                round_score[round_id]=int(total[1])
            elif penalty and round_id in round_score:
                round_score[round_id]-=int(penalty[1])
        if previous and previous[0]==a["roundId"]:
            gap=a["turnNo"]-previous[1]
            if gap>0: missed+=gap-1
            if gap==1:
                gained+=sum(max(0,v-previous[2][k]) for k,v in cargo.items() if k in previous[2])
        previous=a["roundId"],a["turnNo"],cargo
        statuses[str(frame["status"])]+=1
        if frame["status"]==200 and (frame.get("result") or {}).get("code",0)==0:
            combat_commands.update(note["reason"] for note in frame.get("notes") or []
                                   if note.get("reason") in ("добивание","открывающий удар","подготовка рывка","сближение"))
        for m in moves:
            steps+=m.get("steps",0)
            outcomes[m.get("reason") or "completed"]+=1
            actions[m.get("action","unknown")]+=1
        frames+=1
    return dict(frames=frames,missing_turns=missed,status=statuses,observed_steps=steps,
                observed_coin_increases=gained,peak_squad_cargo=peak,confirmed_deaths=deaths,
                explored_cells=len(explored),closest_scout=closest_scout,closest_loaded=closest_loaded,
                route_turns=route_turns,
                last_observed_coins_on_death=lost_cargo,event_lines=event_lines,
                score_from_logged_events=round_score,outcomes=outcomes,actions=actions,
                accepted_combat_commands=combat_commands)


def summarize(path):
    return summarize_frames(read_frames(path))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("files",type=Path,nargs="+")
    parser.add_argument("--by-round",action="store_true",help="объединить хронологические записи по раундам")
    args=parser.parse_args()
    if args.by_round:
        records=chain.from_iterable(read_frames(path) for path in args.files)
        for round_id,group in groupby(records,key=lambda frame:frame["arena"]["roundId"]):
            print(round_id,json.dumps(summarize_frames(group),ensure_ascii=False))
    else:
        for path in args.files:
            print(path.name,json.dumps(summarize(path),ensure_ascii=False))
