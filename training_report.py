"""Summarize server observations without counting disappearances as evacuations."""
import argparse
from collections import Counter
import json
from pathlib import Path


def summarize(path):
    statuses, outcomes, actions = Counter(), Counter(), Counter()
    frames = steps = missed = gained = peak = 0
    previous = None
    with path.open() as stream:
        for line in stream:
            frame=json.loads(line)
            a=frame["arena"]
            cargo={m["id"]:(m.get("pocket") or {}).get("coins",0) for m in a.get("mice") or []}
            peak=max(peak,sum(cargo.values()))
            if previous and previous[0]==a["roundId"]:
                gap=a["turnNo"]-previous[1]
                if gap>0: missed+=gap-1
                if gap==1:
                    gained+=sum(max(0,v-previous[2][k]) for k,v in cargo.items() if k in previous[2])
            previous=a["roundId"],a["turnNo"],cargo
            statuses[str(frame["status"])]+=1
            for m in a.get("moves") or []:
                steps+=m.get("steps",0)
                outcomes[m.get("reason") or "completed"]+=1
                actions[m.get("action","unknown")]+=1
            frames+=1
    return dict(frames=frames,missing_turns=missed,status=statuses,observed_steps=steps,
                observed_coin_increases=gained,peak_squad_cargo=peak,outcomes=outcomes,actions=actions)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("files",type=Path,nargs="+")
    for path in parser.parse_args().files:
        print(path.name,json.dumps(summarize(path),ensure_ascii=False))
