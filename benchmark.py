"""Reproducible navigation benchmark. Models fog, pickup and delivery, not combat."""
import argparse
import random
import statistics
from strategy import DIR, Planner, add, distance


def trial(seed, planner_type=Planner, limit=140, center_error=(0,0), side=31):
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
    planner = planner_type(add(exit_cell,center_error))
    p = start
    cargo = score = arrived = 0
    moves = []
    for t in range(limit):
        seen = {p}
        fringe = {p}
        for _ in range(4):
            fringe = {add(q,d) for q in fringe if q in floor for d in DIR.values()}-seen
            seen.update(fringe)
        arena = dict(roundId='bench',turnNo=t,size=(side,side),mice=[dict(id='m',position=p,hp=100,speed=5,pocket={'coins':cargo})],
                     cells=sorted(seen&floor),walls=sorted(seen-floor),coins=sorted(seen&coins),moves=moves)
        cmd = planner.plan(arena,limit-t)[0]['mice'][0]
        path = cmd.get('path',[])
        steps=0
        for dest in path:
            dest=tuple(dest)
            assert distance(p,dest)==1 and len(path)<=5
            if dest not in floor: break
            steps+=1
            p=dest
        moves=[dict(mouseId='m',steps=steps,position=p,reason='wall' if steps<len(path) else '')]
        if p in coins and cargo<5:
            cargo+=1
            coins.remove(p)
        if p==exit_cell:
            score+=1+15*cargo
            arrived+=1
            cargo,p=0,start
    return score,arrived


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--seeds',type=int,default=10)
    parser.add_argument('--start',type=int,default=0)
    parser.add_argument('--side',type=int,default=31)
    parser.add_argument('--turn-limit',type=int,default=140)
    parser.add_argument('--center-error',nargs=2,type=int,default=(0,0),metavar=('DX','DY'))
    args=parser.parse_args()
    if args.side<31 or args.side%2==0: parser.error('--side must be odd and at least 31')
    if args.seeds<1 or args.turn_limit<1: parser.error('--seeds and --turn-limit must be positive')
    outcomes=[trial(seed,limit=args.turn_limit,center_error=args.center_error,side=args.side) for seed in range(args.start,args.start+args.seeds)]
    print('scores:',[score for score,_ in outcomes])
    print('mean:',statistics.mean(score for score,_ in outcomes),'evacuations:',sum(n for _,n in outcomes))
