"""Round-local map and risk-aware multi-mouse planner."""
from collections import Counter
import heapq
import math

DIR = {"up": (0,-1), "down": (0,1), "left": (-1,0), "right": (1,0)}

def add(a,b):
    return a[0]+b[0], a[1]+b[1]

def distance(a,b):
    return abs(a[0]-b[0])+abs(a[1]-b[1])

def coords(rows):
    return {tuple(p[:2]) for p in rows}

def estimate_center(spawns, bound):
    # Fit a circle through spawn observations. Nearby mice share a spawn zone,
    # so require a wide arc before trusting the fitted center.
    n=len(spawns)
    if n>=3:
        mx=sum(x for x,y in spawns)/n
        my=sum(y for x,y in spawns)/n
        xx=xy=yy=bx=by=0
        for x,y in spawns:
            u,v=x-mx,y-my
            radius2=(u*u+v*v)/2
            xx+=u*u
            xy+=u*v
            yy+=v*v
            bx+=u*radius2
            by+=v*radius2
        det=xx*yy-xy*xy
        if det>0 and det>.008*(xx+yy)**2 and (xx+yy)/n>(bound*.15)**2:
            return round(mx+(bx*yy-by*xy)/det),round(my+(by*xx-bx*xy)/det)
    return bound//2,bound//2

class Planner:
    def __init__(self, center=None):
        self.override = center
        self.round = None

    def reset(self, rid):
        self.round = rid
        self.floor, self.walls, self.traps = set(), set(), {}
        self.visits, self.items, self.spawns = Counter(), {}, set()
        self.previous = {}
        self.blocked = set()
        self.last_turn = None

    def plan(self, a, remaining=900):
        if self.round != a["roundId"]:
            self.reset(a["roundId"])
        turn = a["turnNo"]
        mice = a.get("mice") or []
        visible = coords(a.get("cells") or [])
        self.floor.update(visible)
        self.walls.update(coords(a.get("walls") or []))
        for p in visible:
            self.items.pop(p,None)
        for key in ("coins","cheese","boots","belts","armors","caps","bags"):
            for row in a.get(key) or []:
                pos = tuple(row["position"] if key=="bags" else row[:2])
                loot = self.items.setdefault(pos,Counter())
                loot[key] += row[2] if key!="bags" and len(row)>2 else 1
        for e in a.get("trapEvents") or []:
            if e["type"] in ("hatch","teleport"):
                self.traps[tuple(e["position"])] = turn+5
        for m in mice:
            p = tuple(m["position"])
            self.floor.add(p)
            self.visits[p] += 1
            if not self.previous and self.last_turn == turn-1:
                self.spawns.add(p)
        for move in a.get("moves") or []:
            prev = self.previous.get(move["mouseId"])
            if prev and prev[0]==turn-1:
                path = prev[1]
                n = move.get("steps",0)
                if n<len(path) and move.get("reason") in ("wall","border","spawn"):
                    self.blocked.add((tuple(move["position"]),tuple(path[n])))
        self.previous = {}
        self.last_turn = turn
        if not mice:
            return {"roundId":self.round,"turnNo":turn,"mice":[]}, []
        # Assume nonnegative coordinates and a square enclosing the circular maze.
        bound = max(max(p) for p in self.floor | self.walls)
        center = self.override or estimate_center(self.spawns,bound)
        danger = Counter()
        for e in a.get("traps") or []:
            if not e.get("active",True): continue
            p = tuple(e["position"])
            d = DIR.get(e.get("facing"),(0,0))
            danger[p] += 40
            for _ in range(6):
                q = add(p,d)
                if q in self.walls:
                    d = (-d[0],-d[1])
                p = add(p,d)
                danger[p] += 40
        for p,active in self.traps.items():
            if turn>=active: danger[p] += 18
        for enemy in a.get("enemy") or []:
            if enemy.get("dashCooldown",0)>0: continue
            ex,ey = enemy["position"]
            dx,dy = DIR.get(enemy.get("facing"),(0,0))
            reach = enemy.get("speed",5)+4+(3 if (enemy.get("pocket") or {}).get("cheese") else 0)
            for x in range(-reach,reach+1):
                for y in range(-reach+abs(x),reach-abs(x)+1):
                    if x*dx+y*dy>=0: danger[ex+x,ey+y] += 1
        starts = {tuple(m["position"]) for m in mice}
        reserved, goals, commands, notes = set(), set(), [], []
        for m in sorted(mice,key=lambda m: -(m.get("pocket") or {}).get("coins",0)):
            p = tuple(m["position"])
            speed = m.get("speed",5)
            pocket = m.get("pocket") or {}
            coins, cheese = pocket.get("coins",0), pocket.get("cheese",0)
            gear = m.get("equipment") or {}
            cap = 7 if gear.get("belt") else 5
            costs, parents = {p:0}, {}
            queue = [(0,p)]
            choices = []
            while queue and len(costs)<2400:
                cost,q = heapq.heappop(queue)
                if cost!=costs[q]: continue
                loot = self.items.get(q,{})
                gain = 15*min(cap-coins,loot.get("coins",0))
                gain += (6 if cheese==0 else 0)*bool(loot.get("cheese"))
                gain += sum(value for item,slot,value in (("boots","boots",22),("belts","belt",10),("armors","armor",7),("caps","cap",6)) if loot.get(item) and not gear.get(slot))
                gain += 7*bool(loot.get("bags"))
                progress = distance(p,center)-distance(q,center)
                frontier = any(add(q,d) not in self.floor and add(q,d) not in self.walls and (q,add(q,d)) not in self.blocked for d in DIR.values())
                reward = gain + 6*frontier + max(-20,min(24,progress))*(1.4 if coins else .8)
                reason = "добыча" if gain else "разведка"
                if q==center:
                    reward = 1+15*coins + (32 if coins and remaining<25 else 0)
                    reason = "выход"
                if q!=p and q not in goals and (gain or frontier or progress>0 or q==center):
                    spread = min((distance(q,g) for g in goals),default=10)
                    score = (reward-3*self.visits[q]-max(0,5-spread))/(1+cost/speed)
                    choices.append((score,q,reason))
                for d in DIR.values():
                    r = add(q,d)
                    if (q,r) in self.blocked: continue
                    if r not in self.floor:
                        if r not in self.walls and r not in goals and r not in parents:
                            parents[r]=q
                            value=(5+.8*(distance(p,center)-distance(r,center)))/(1+(cost+2)/speed)
                            choices.append((value,r,"разведка"))
                        continue
                    nc = cost+1+danger[r]+min(4,self.visits[r])*.2
                    if nc<costs.get(r,math.inf):
                        costs[r],parents[r]=nc,q
                        heapq.heappush(queue,(nc,r))
            cmd = {"id":m["id"]}
            reason, goal = "осмотр",p
            path = []
            strike = None
            if not m.get("dashCooldown") and not coins:
                dx,dy = DIR.get(m.get("facing"),(0,0))
                for enemy in a.get("enemy") or []:
                    if m["id"] not in (enemy.get("seenBy") or []) or enemy.get("immunityTurns") or (enemy.get("equipment") or {}).get("armor"):
                        continue
                    target=tuple(enemy["position"])
                    stop=(target[0]-dx,target[1]-dy)
                    if stop not in costs or stop in reserved or stop in starts-{p}: continue
                    dot=sum(v*w for v,w in zip((dx,dy),DIR.get(enemy.get("facing"),(0,0))))
                    if enemy.get("hp",100) > {1:50,0:30,-1:20}[dot]: continue
                    route=[]
                    q=stop
                    while q!=p:
                        route.append(q)
                        q=parents[q]
                    reach=speed+3
                    if any(danger[q]>=18 for q in route) or len(route)>reach+3*bool(cheese): continue
                    strike=(enemy["id"],route[::-1],target,len(route)>reach)
                    break
            if cheese and m.get("hp",100)<=50:
                cmd["heal"]=1
                reason="лечение"
            elif strike:
                target_id,path,goal,boost=strike
                cmd.update(target=target_id,path=path+[goal],boost=boost)
                reason="добивание"
            else:
                for _,goal,reason in sorted(choices,reverse=True):
                    path=[]
                    q=goal
                    while q!=p:
                        path.append(q)
                        q=parents[q]
                    path=path[::-1][:speed]
                    while path and path[-1] in (starts-{p})|reserved: path.pop()
                    if path:
                        goals.add(goal)
                        break
                if path:
                    cmd["path"]=path
                else:
                    direction = next((name for name,d in DIR.items() if add(p,d) not in self.floor and add(p,d) not in self.walls and (p,add(p,d)) not in self.blocked),None)
                    if direction:
                        q=add(p,DIR[direction])
                        if q not in reserved:
                            path=[q]
                            cmd["path"]=path
                    if not path:
                        cmd["facing"]=list(DIR)[turn%4]
            reserved.add(path[-1] if path else p)
            self.previous[m["id"]]=(turn,path)
            commands.append(cmd)
            notes.append(dict(id=m["id"],goal=goal,reason=reason,center=center,
                              alternatives=[(round(v,1),q,r) for v,q,r in sorted(choices,reverse=True)[:3]]))
        return {"roundId":self.round,"turnNo":turn,"mice":commands},notes
