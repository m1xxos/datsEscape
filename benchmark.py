"""Reproducible navigation benchmark on procedurally generated mazes."""
import argparse
import math
import random
import statistics
from strategy import BASE_SPEED, DIR, Planner, add, distance


def trial(seed, planner_type=Planner, limit=140, center_error=(0,0), side=31, hazards=False, balls=False):
    rng = random.Random(seed)
    start, exit_cell = (1, 1), (side//2, side//2)
    floor = {start}
    stack = [start]
    while stack:
        p = stack[-1]
        free = []
        for d in DIR.values():
            mid = add(p,d)
            dest = add(mid,d)
            if min(dest)>0 and max(dest)<side-1 and dest not in floor:
                free.append((mid,dest))
        if free:
            mid,dest = rng.choice(free)
            floor.update((mid,dest))
            stack.append(dest)
        else:
            stack.pop()
    for _ in range(round(70*(side/31)**2)):
        x,y = rng.randrange(1,side-1),rng.randrange(1,side-1)
        if ((x-1,y) in floor and (x+1,y) in floor) or ((x,y-1) in floor and (x,y+1) in floor):
            floor.add((x,y))
    # For even-valued centers, carve a single connecting cell if needed.
    floor.add(exit_cell)
    if not any(add(exit_cell,d) in floor for d in DIR.values()):
        floor.add(add(exit_cell,(1,0)))
    coins = set(rng.sample(sorted(floor-{start,exit_cell}),round(32*(side/31)**2)))
    candidates=sorted(floor-{start,exit_cell}-coins)
    hatches={p:0 for p in rng.sample(candidates,len(floor)//38)} if hazards else {}
    supplies=[p for p in candidates if p not in hatches]
    food=set(rng.sample(supplies,len(floor)//23)) if hazards else set()
    caps=set(rng.sample([p for p in supplies if p not in food],len(floor)//70)) if hazards else set()
    rolling=[]
    if balls:
        tracks=[]
        for start_cell in sorted(floor):
            for heading in ("down","right"):
                direction=DIR[heading]
                prior=start_cell[0]-direction[0],start_cell[1]-direction[1]
                if prior in floor:
                    continue
                corridor=[start_cell]
                while add(corridor[-1],direction) in floor:
                    corridor.append(add(corridor[-1],direction))
                if len(corridor)>=7 and start not in corridor and exit_cell not in corridor:
                    tracks.append((corridor,heading))
        for corridor,heading in rng.sample(tracks,min(len(tracks),len(floor)//230)):
            for cell in corridor:
                hatches.pop(cell,None)
            rolling.append([corridor,heading,rng.randrange(len(corridor)),rng.choice((-1,1))])
    opposite={"down":"up","right":"left"}
    planner=planner_type(add(exit_cell,center_error))
    p=start
    cargo=score=arrived=cheese=0
    hp=100
    cap=False
    respawn_at=0
    moves=[]
    trap_events=[]
    for t in range(limit):
        ball_states=[]
        sweep=set()
        for ball in rolling:
            corridor,heading,index,direction=ball
            ball_states.append(dict(position=corridor[index],type="ball",active=True,
                                    facing=heading if direction==1 else opposite[heading]))
            sweep.add(corridor[index])
            for _ in range(6):
                if not 0<=index+direction<len(corridor):
                    direction=-direction
                index+=direction
                sweep.add(corridor[index])
            ball[2:]=index,direction
        if t<respawn_at:
            planner.plan(dict(roundId="bench",turnNo=t,mice=[],moves=moves,trapEvents=trap_events),limit-t)
            moves=[]
            trap_events=[]
            continue
        seen={p}
        fringe={p}
        for _ in range(4):
            fringe={add(q,d) for q in fringe if q in floor for d in DIR.values()}-seen
            seen.update(fringe)
        arena=dict(roundId="bench",turnNo=t,size=(side,side),
                   mice=[dict(id="m",position=p,hp=hp,speed=BASE_SPEED,pocket={"coins":cargo,"cheese":cheese},
                              equipment={"cap":int(cap)})],
                   cells=sorted(seen&floor),walls=sorted(seen-floor),coins=sorted(seen&coins),
                   cheese=sorted(seen&food),caps=sorted(seen&caps),moves=moves,trapEvents=trap_events,
                   traps=[ball for ball in ball_states if ball["position"] in seen])
        move=planner.plan(arena,limit-t)[0]
        if move.get("recall"):
            score-=math.ceil(score*.005)
            respawn_at=t+6
            cargo=cheese=0
            hp=100
            cap=False
            p=start
            moves=[]
            trap_events=[]
            continue
        cmd=move["mice"][0]
        path=[tuple(q) for q in cmd.get("path",[])]
        steps=0
        reason=""
        trap_events=[]
        heal=cmd.get("heal",0)
        if p not in hatches or t<hatches[p]:
            if heal and hp<100:
                assert 0<heal<=cheese
                cheese-=heal
                hp=min(100,hp+50*heal)
        visited=[p]
        for dest in [p,*path]:
            if dest!=p:
                assert distance(p,dest)==1 and len(path)<=BASE_SPEED
                if dest not in floor:
                    reason="wall"
                    break
                steps+=1
                p=dest
                visited.append(p)
            if p in hatches and t>=hatches[p]:
                hatches[p]=t+6
                trap_events=[dict(type="hatch",position=p,mouseId="m")]
                reason="trap"
                if cap:
                    cap=False
                else:
                    hp-=50
                break
        if hp>0 and any(q in sweep for q in visited):
            if cap:
                cap=False
            else:
                hp-=75
            trap_events.append(dict(type="ball",position=next(q for q in visited if q in sweep),mouseId="m"))
            reason="trap"
        moves=[dict(mouseId="m",action="move",steps=steps,position=p,reason=reason,alive=hp>0)]
        if hp<=0:
            score-=math.ceil(score*.005)
            respawn_at=t+6
        else:
            if p in coins and cargo<5:
                cargo+=1
                coins.remove(p)
            if p in food and cheese<2:
                cheese+=1
                food.remove(p)
            if p in caps and not cap:
                cap=True
                caps.remove(p)
            if p!=exit_cell:
                continue
            score+=1+15*cargo
            arrived+=1
        cargo=cheese=0
        hp=100
        cap=False
        p=start
    return score,arrived


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--seeds',type=int,default=10)
    parser.add_argument('--start',type=int,default=0)
    parser.add_argument('--hazards',action='store_true')
    parser.add_argument('--balls',action='store_true')
    parser.add_argument('--side',type=int,default=31)
    parser.add_argument('--turn-limit',type=int,default=140)
    parser.add_argument('--center-error',nargs=2,type=int,default=(0,0),metavar=('DX','DY'))
    args=parser.parse_args()
    if args.side<31 or args.side%2==0: parser.error('--side must be odd and at least 31')
    if args.seeds<1 or args.turn_limit<1: parser.error('--seeds and --turn-limit must be positive')
    outcomes=[trial(seed,limit=args.turn_limit,center_error=args.center_error,side=args.side,hazards=args.hazards,balls=args.balls) for seed in range(args.start,args.start+args.seeds)]
    print('scores:',[score for score,_ in outcomes])
    print('mean:',statistics.mean(score for score,_ in outcomes),'evacuations:',sum(n for _,n in outcomes))
