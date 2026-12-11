import argparse
import getpass
import http.client
import json
import os
import sys
import time
from pathlib import Path
from strategy import Planner

def main():
    parser = argparse.ArgumentParser(description="DatsEscape")
    parser.add_argument("--final",action="store_true",help="финальный сервер")
    parser.add_argument("--center",nargs=2,type=int,metavar=("X","Y"))
    parser.add_argument("--round-turns",type=int,default=900)
    parser.add_argument("--replay",type=Path,default=Path("runs")/f"{time.time_ns()}.jsonl")
    args = parser.parse_args()
    token = os.environ.get("DATS_TOKEN") or getpass.getpass("Токен DatsEscape: ")
    host = "games.datsteam.dev" if args.final else "games-test.datsteam.dev"
    conn = http.client.HTTPSConnection(host,timeout=4)
    last = -10
    def request(method,path,data=None):
        nonlocal last
        time.sleep(max(0,last+.35-time.monotonic()))
        last=time.monotonic()
        conn.request(method,path,body=json.dumps(data) if data else None,
                     headers={"X-Auth-Token":token,"Content-Type":"application/json"})
        response=conn.getresponse()
        raw=response.read()
        if response.status in (401,403): raise SystemExit("Проверьте токен")
        try: return response.status,json.loads(raw)
        except ValueError: return response.status,{}
    bot=Planner(tuple(args.center) if args.center else None)
    args.replay.parent.mkdir(parents=True,exist_ok=True)
    seen=None
    with args.replay.open("x",buffering=1) as log:
        print(host,args.replay,flush=True)
        while True:
            try:
                status,a=request("GET","/api/arena")
                if status!=200 or "turnNo" not in a:
                    print("arena",status,a,file=sys.stderr)
                    time.sleep(2)
                    continue
                deadline=time.monotonic()+max(0,a.get("nextTurnIn",0))
                key=a["roundId"],a["turnNo"]
                if key!=seen:
                    seen=key
                    move,notes=bot.plan(a,args.round_turns-a["turnNo"])
                    status,result=(0,{})
                    if move["mice"] and max(time.monotonic(),last+.35)<deadline:
                        status,result=request("POST","/api/move",move)
                    log.write(json.dumps(dict(arena=a,move=move,notes=notes,status=status,result=result))+"\n")
                    if status!=200 and move["mice"]: print(key,status,result,flush=True)
                time.sleep(max(0,deadline+.015-time.monotonic()))
            except (OSError,http.client.HTTPException) as e:
                conn.close()
                print(type(e).__name__,file=sys.stderr)
                time.sleep(1)

if __name__=="__main__":
    try: main()
    except KeyboardInterrupt: pass
