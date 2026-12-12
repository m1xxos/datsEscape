import argparse
from collections import deque
from datetime import datetime
import math
from statistics import median
import getpass
import http.client
import json
import os
import subprocess
import sys
from urllib.request import getproxies, proxy_bypass
import time
from pathlib import Path
from strategy import Planner

class RoundClock:
    def __init__(self):
        self.round_id=None
        self.sample=None
        self.periods=deque(maxlen=12)
        self.end=None

    def observe(self,key,next_deadline):
        round_id,turn=key
        if round_id!=self.round_id:
            self.round_id=round_id
            self.sample=None
            self.periods.clear()
            self.end=None
        if self.sample:
            previous_turn,previous_deadline=self.sample
            gap=turn-previous_turn
            if gap>0:
                period=(next_deadline-previous_deadline)/gap
                if .2<period<5:
                    self.periods.append(period)
        self.sample=turn,next_deadline

    def sync(self,payload,received_at):
        try:
            active=[r for r in payload["rounds"] if r.get("status")=="active"]
            if len(active)!=1:
                return False
            now=datetime.fromisoformat(payload["now"].replace("Z","+00:00"))
            end=datetime.fromisoformat(active[0]["endAt"].replace("Z","+00:00"))
            remaining=(end-now).total_seconds()
        except (KeyError,AttributeError,TypeError,ValueError):
            return False
        if remaining<=0:
            return False
        self.end=received_at+remaining
        return True

    def remaining(self,turn,default_end,next_deadline):
        if self.end is None or len(self.periods)<3:
            return default_end-turn
        return max(1,1+math.floor((self.end-next_deadline)/median(self.periods)))


def main():
    parser = argparse.ArgumentParser(description="DatsEscape")
    parser.add_argument("--final",action="store_true",help="финальный сервер")
    parser.add_argument("--center",nargs=2,type=int,metavar=("X","Y"))
    parser.add_argument("--round-turns",type=int,help="задать длительность раунда в ходах вручную")
    parser.add_argument("--replay",type=Path,default=Path("runs")/f"{time.time_ns()}.jsonl")
    parser.add_argument("--resume",nargs="+",type=Path,help="записи тренировок в хронологическом порядке")
    parser.add_argument("--turns",type=int,help="остановиться после указанного числа записанных ходов")
    parser.add_argument("--combat",action="store_true",help="проверять выгодные открывающие рывки")
    parser.add_argument("--cohesion",action="store_true",help="держать отряд ближе к ведущей мыши")
    parser.add_argument("--reuse-route",action="store_true",help="повторно использовать разведанный проход после респауна")
    parser.add_argument("--events",action="store_true",help="сохранять новые события /api/logs при запасе времени")
    args = parser.parse_args()
    if args.turns is not None and args.turns<1: parser.error("--turns должно быть положительным")
    if args.round_turns is not None and args.round_turns<1: parser.error("--round-turns должно быть положительным")
    token = os.environ.get("DATS_TOKEN")
    token_path = Path(__file__).with_name(".env.dats-token")
    if not token and token_path.is_file():
        token = token_path.read_text(encoding="utf-8").strip()
    if not token:
        token = getpass.getpass("Токен DatsEscape: ")
    host = "games.datsteam.dev" if args.final else "games-test.datsteam.dev"
    conn = http.client.HTTPSConnection(host,timeout=4)
    via_proxy = bool(getproxies().get("https")) and not proxy_bypass(host)
    last = -10
    def request(method,path,data=None,timeout=None):
        nonlocal last
        time.sleep(max(0,last+.35-time.monotonic()))
        last=time.monotonic()
        if timeout is not None:
            conn.timeout=timeout
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
        if via_proxy:
            args = ["curl","--silent","--show-error","--max-time",str(timeout if timeout is not None else 5),"-H","@-",
                    "--write-out","\n%{http_code}",f"https://{host}{path}"]
            if data is not None:
                args.extend(["-H","Content-Type: application/json","--data-binary",json.dumps(data)])
            response = subprocess.run(args,input=f"X-Auth-Token: {token}\n",text=True,
                                      capture_output=True)
            if response.returncode:
                raise OSError(response.stderr.strip())
            raw,status = response.stdout.rsplit("\n",1)
            if status in ("401","403"): raise SystemExit("Проверьте токен")
            try: return int(status),json.loads(raw)
            except ValueError: return int(status),{}
        if timeout is None:
            conn.timeout=4
            if conn.sock is not None:
                conn.sock.settimeout(4)
        conn.request(method,path,body=json.dumps(data) if data else None,
                     headers={"X-Auth-Token":token,"Content-Type":"application/json"})
        response=conn.getresponse()
        raw=response.read()
        if response.status in (401,403): raise SystemExit("Проверьте токен")
        try: return response.status,json.loads(raw)
        except ValueError: return response.status,{}
    bot=Planner(tuple(args.center) if args.center else None,combat=args.combat,cohesion=args.cohesion,reuse_route=args.reuse_route)
    seen=None
    for source in args.resume or []:
        with source.open() as recording:
            for line in recording:
                frame=json.loads(line)
                bot.restore(frame)
                if frame.get("status")==200 and (frame.get("result") or {}).get("code",0)==0:
                    arena=frame["arena"]
                    seen=arena["roundId"],arena["turnNo"]
    args.replay.parent.mkdir(parents=True,exist_ok=True)
    recent_events=set()
    last_log_turn=None
    clock=RoundClock()
    last_schedule_turn=None
    frames=0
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
                    clock.observe(key,deadline)
                    remaining=clock.remaining(key[1],args.round_turns or 900,deadline)
                    move,notes=bot.plan(a,remaining)
                    status,result=(0,{})
                    if (move["mice"] or move.get("recall")) and max(time.monotonic(),last+.35)<deadline:
                        status,result=request("POST","/api/move",move)
                    events=[]
                    due=not last_log_turn or key[0]!=last_log_turn[0] or key[1]-last_log_turn[1]>=20
                    log_budget=deadline-max(time.monotonic(),last+.35)-.1
                    schedule_due=(last_schedule_turn is None or key[0]!=last_schedule_turn[0] or
                                  (clock.end is None and key[1]-last_schedule_turn[1]>=30))
                    if args.round_turns is None and schedule_due and log_budget>.5:
                        last_schedule_turn=key
                        try:
                            code,schedule=request("GET","/api/rounds",timeout=log_budget)
                            if code==200:
                                clock.sync(schedule,time.monotonic())
                        except (OSError,http.client.HTTPException):
                            conn.close()
                    elif args.events and due and log_budget>.5:
                        last_log_turn=key
                        try:
                            log_status,entries=request("GET","/api/logs",timeout=log_budget)
                            if log_status==200 and isinstance(entries,list):
                                current={(e.get("time"),e.get("message")) for e in entries}
                                events=[e for e in entries if (e.get("time"),e.get("message")) not in recent_events]
                                recent_events=current
                        except (OSError,http.client.HTTPException):
                            conn.close()
                    forecast=[[x,y,severity] for (x,y),severity in bot.ball_forecast(a["turnNo"]).items()]
                    log.write(json.dumps(dict(server=host,arena=a,move=move,notes=notes,status=status,result=result,
                                              events=events,ballForecast=forecast,remainingTurns=remaining,combat=args.combat,cohesion=args.cohesion,reuse_route=args.reuse_route))+"\n")
                    frames+=1
                    if frames==args.turns: break
                    if status!=200 and move["mice"]: print(key,status,result,flush=True)
                time.sleep(max(0,deadline+.015-time.monotonic()))
            except (OSError,http.client.HTTPException) as e:
                conn.close()
                print(type(e).__name__,str(e),file=sys.stderr)
                time.sleep(1)

if __name__=="__main__":
    try: main()
    except KeyboardInterrupt: pass
