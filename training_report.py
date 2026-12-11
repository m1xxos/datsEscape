"""Summarize server observations without counting disappearances as evacuations."""
import argparse
from collections import Counter
import json
import re
from pathlib import Path


def summarize(path):
    statuses, outcomes, actions = Counter(), Counter(), Counter()
    frames = steps = missed = gained = peak = 0
    previous = None
    deaths = Counter()
    lost_cargo = 0
    event_lines = 0
    round_score = {}
    seen_events = set()
    with path.open() as stream:
        for line in stream:
            frame=json.loads(line)
            a=frame["arena"]
            cargo={m["id"]:(m.get("pocket") or {}).get("coins",0) for m in a.get("mice") or []}
            peak=max(peak,sum(cargo.values()))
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
            for m in moves:
                steps+=m.get("steps",0)
                outcomes[m.get("reason") or "completed"]+=1
                actions[m.get("action","unknown")]+=1
            frames+=1
    return dict(frames=frames,missing_turns=missed,status=statuses,observed_steps=steps,
                observed_coin_increases=gained,peak_squad_cargo=peak,confirmed_deaths=deaths,
                last_observed_coins_on_death=lost_cargo,event_lines=event_lines,
                score_from_logged_events=round_score,outcomes=outcomes,actions=actions)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("files",type=Path,nargs="+")
    for path in parser.parse_args().files:
        print(path.name,json.dumps(summarize(path),ensure_ascii=False))
