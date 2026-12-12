"""Round-local map and risk-aware multi-mouse planner."""
from collections import Counter, deque
import heapq
import math
from itertools import combinations

BASE_SPEED = 8
DASH_EXTRA_STEPS = 3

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
    if n>=2:
        # On an origin-aligned square map all rim spawns should have similar
        # distance from (c,c). Their perpendicular bisectors constrain c.
        sums=[x+y for x,y in spawns]
        if max(sums)-min(sums)>max(35,bound*.12):
            avg=sum(sums)/n
            variance=sum((x+y-avg)**2 for x,y in spawns)
            c=round(sum((x+y-avg)*(x*x+y*y) for x,y in spawns)/(2*variance))
            if bound*.45<c<bound:
                return c,c
    return bound//2,bound//2

class Planner:
    def __init__(self, center=None, combat=False, cohesion=False, reuse_route=False):
        self.combat = combat
        self.cohesion = cohesion
        self.reuse_route = reuse_route
        self.override = center
        self.round = None
        self.rim_model = None

    def reset(self, rid):
        if self.round is not None and len(self.spawns)>=3:
            bound=max((max(p) for p in self.floor | self.walls),default=0)
            center=estimate_center(self.spawns,bound)
            radii=[math.dist(center,p) for p in self.spawns]
            # Require independent observations across the circumference.
            angles=sorted(math.atan2(y-center[1],x-center[0]) for x,y in self.spawns)
            gaps=[b-a for a,b in zip(angles,angles[1:]+[angles[0]+math.tau])]
            if max(gaps)<1.25*math.pi and max(radii)-min(radii)<8:
                self.rim_model=center,sum(radii)/len(radii)
        self.round = rid
        self.floor, self.walls, self.traps = set(), set(), {}
        self.map_size = None
        self.teleports = set()
        self.expeditions = 0
        self.visits, self.items, self.spawns = Counter(), {}, set()
        self.previous = {}
        self.blocked = set()
        self.contested = {}
        self.blocked_starts = {}
        self.last_turn = None
        self.last_positions = {}
        self.last_cargo = {}
        self.last_hp = {}
        self.recent_enemies = {}
        self.dropped_cargo = {}
        self.observed = Counter()
        self.targets = {}
        self.stranded = None
        self.safe_steps = set()
        self.item_seen = {}
        self.known_bags = {}
        self.recent_positions = {}
        self.recent_steps = {}
        self.ball_tracks = {}
        self.ball_last_seen = {}
        self.ball_lanes = set()
        self.ball_swept = set()
        self.observed_ball_cells = set()

    def current_center(self,bound):
        if self.override: return self.override
        if self.map_size:
            width,height=self.map_size
            return (width-1)//2,(height-1)//2
        if self.rim_model and self.spawns:
            center,radius=self.rim_model
            if all(abs(math.dist(center,p)-radius)<8 for p in self.spawns):
                return center
        return estimate_center(self.spawns,bound)

    def within_arena(self,point):
        if self.map_size is None:
            return True
        x,y=point
        width,height=self.map_size
        return 0<=x<width and 0<=y<height

    def exit_target(self,center):
        if center not in self.walls and not self.visits[center] and any(add(center,d) not in self.walls for d in DIR.values()):
            return center
        # The API gives ordinary floor coordinates even near the exit. A cell
        # occupied by a live mouse after movement cannot have evacuated it.
        cx,cy=center
        for radius in range(1,17):
            ring=[]
            for dx in range(-radius,radius+1):
                dy=radius-abs(dx)
                ring.append((cx+dx,cy+dy))
                if dy: ring.append((cx+dx,cy-dy))
            candidates=[p for p in ring if self.within_arena(p) and p not in self.walls and not self.visits[p]
                        and (p in self.floor or any(add(p,d) in self.floor for d in DIR.values()))]
            if candidates:
                return min(candidates,key=lambda p:(p not in self.floor,p))
        return center

    def strike_setup(self,mouse,enemies,danger):
        pocket=mouse.get("pocket") or {}
        if (not self.combat or pocket.get("coins") or mouse.get("hp",100)<80
                or mouse.get("dashCooldown") or mouse.get("immunityTurns")):
            return None
        position=tuple(mouse["position"])
        if danger[position]>=18:
            return None
        for enemy in enemies:
            if (enemy.get("immunityTurns") or (enemy.get("equipment") or {}).get("armor")
                    or (enemy.get("pocket") or {}).get("cheese") or enemy.get("dashCooldown",0)<3):
                continue
            target=tuple(enemy["position"])
            reach=distance(position,target)
            if not 1<=reach<=4:
                continue
            for name,(dx,dy) in DIR.items():
                if name==mouse.get("facing") or target!=(position[0]+reach*dx,position[1]+reach*dy):
                    continue
                corridor=[(position[0]+step*dx,position[1]+step*dy) for step in range(1,reach)]
                if any(q not in self.floor or q in self.walls or danger[q]>=18 for q in corridor):
                    continue
                head=DIR.get(enemy.get("facing"),(0,0))
                if (dx,dy)==head or enemy.get("hp",100)<=20:
                    return name
        return None

    def defensive_facing(self,mouse,enemies):
        pocket=mouse.get("pocket") or {}
        hp=mouse.get("hp",100)
        facing=DIR.get(mouse.get("facing"))
        if (not pocket.get("coins") or hp>50 or not facing or mouse.get("immunityTurns")
                or (mouse.get("equipment") or {}).get("armor")):
            return None
        position=tuple(mouse["position"])
        threats=[]
        for enemy in enemies:
            direction=DIR.get(enemy.get("facing"))
            start=tuple(enemy["position"])
            if not direction or enemy.get("dashCooldown") or start==position:
                continue
            dx,dy=direction
            if (position[0]-start[0])*dx+(position[1]-start[1])*dy<0:
                continue
            stop=position[0]-dx,position[1]-dy
            reach=enemy.get("speed",BASE_SPEED)+DASH_EXTRA_STEPS
            if distance(start,stop)>reach:
                continue
            queue=deque([(start,0)])
            seen={start}
            while queue and stop not in seen:
                cell,steps=queue.popleft()
                if steps==reach:
                    continue
                for direction_step in DIR.values():
                    neighbor=add(cell,direction_step)
                    if (neighbor in seen or neighbor not in self.floor or neighbor in self.walls
                            or (cell,neighbor) in self.blocked):
                        continue
                    seen.add(neighbor)
                    queue.append((neighbor,steps+1))
            if stop in seen:
                threats.append(direction)
        def incoming_damage(head):
            return sum({1:50,0:30,-1:20}[dx*head[0]+dy*head[1]] for dx,dy in threats)

        if incoming_damage(facing)<hp:
            return None
        best=min(DIR,key=lambda name:incoming_damage(DIR[name]))
        return best if incoming_damage(DIR[best])<hp else None

    def coordinated_attacks(self, mice, enemies, danger, starts, late_carriers=()):
        """Collect legal approaches, then reserve the cheapest lethal group."""
        groups = []
        for enemy in enemies:
            if enemy.get("immunityTurns"): continue
            target = tuple(enemy["position"])
            candidates = []
            for m in mice:
                pocket = m.get("pocket") or {}
                mid = m["id"]
                if mid not in (enemy.get("seenBy") or []) or m.get("dashCooldown") or (pocket.get("coins") and mid not in late_carriers): continue
                if m.get("hp",100)<=50 and pocket.get("cheese"): continue
                # Attacking ends spawn protection. Use the longer protection
                # to leave contested spawn corridors before taking ordinary duels.
                if (m.get("immunityTurns",0)>=5 and
                        (enemy.get("pocket") or {}).get("coins",0)<3):
                    continue
                facing = DIR.get(m.get("facing"))
                if not facing: continue
                stop = (target[0]-facing[0],target[1]-facing[1])
                p = tuple(m["position"])
                reach = m.get("speed",BASE_SPEED)+DASH_EXTRA_STEPS
                limit = reach+3*bool(pocket.get("cheese"))
                if stop not in self.floor or stop in starts-{p} or distance(p,stop)>limit: continue
                parents={p:None}
                queue=deque([(p,0)])
                while queue and stop not in parents:
                    q,n=queue.popleft()
                    if n>=limit: continue
                    for d in DIR.values():
                        r=add(q,d)
                        if r not in self.floor or r in parents or (q,r) in self.blocked or danger[r]>=18: continue
                        parents[r]=q
                        queue.append((r,n+1))
                if stop not in parents: continue
                path=[]
                q=stop
                while q!=p:
                    path.append(q)
                    q=parents[q]
                path.reverse()
                candidates.append((mid,stop,path,facing,len(path)>reach))
            enemy_hp=enemy.get("hp",100)
            enemy_pocket=enemy.get("pocket") or {}
            armor=bool((enemy.get("equipment") or {}).get("armor"))
            current_facing=DIR.get(enemy.get("facing"),(0,0))

            def damage_against(team,facing):
                blows=[{1:50,0:30,-1:20}[dx*facing[0]+dy*facing[1]]
                       for _,_,_,(dx,dy),_ in team]
                return sum(blows)-(max(blows) if armor else 0)

            hunters={m["id"] for m in mice if m.get("hp",100)>=80 and not m.get("immunityTurns")
                     and not (m.get("pocket") or {}).get("coins")}
            for n in range(1,len(candidates)+1):
                for team in combinations(candidates,n):
                    if len({c[1] for c in team})!=n: continue
                    damage=damage_against(team,current_facing)
                    finishing=damage>=enemy_hp
                    if not finishing:
                        opening=(self.combat and n==1 and damage>=50 and not armor
                                 and not enemy_pocket.get("cheese") and enemy.get("dashCooldown",0)>=2
                                 and team[0][0] in hunters and len(team[0][2])<=3)
                        if not opening:
                            continue
                    minimum_damage=min(damage_against(team,direction) for direction in DIR.values())
                    healable=min(100,enemy_hp+50*enemy_pocket.get("cheese",0))
                    cost=sum(1+len(c[2])*.05+c[4]*.4 for c in team)
                    if not finishing:
                        cost+=6
                    cost-=.2*min(5,enemy_pocket.get("coins",0))
                    if minimum_damage>=healable:
                        cost-=1.1
                    if not enemy.get("dashCooldown"):
                        cost+=.25
                    groups.append((cost,enemy["id"],target,team,finishing))
        attacks,ends,claimed={},set(),set()
        for _,eid,target,team,finishing in sorted(groups,key=lambda row:row[0]):
            if eid in claimed or any(mid in attacks or stop in ends for mid,stop,*_ in team): continue
            claimed.add(eid)
            for mid,stop,path,_,boost in team:
                attacks[mid]=(eid,path,target,boost,finishing)
                ends.add(stop)
        return attacks,ends

    def ball_sweep(self,p,d):
        cells=[p]
        for _ in range(6):
            if add(p,d) in self.walls:
                d=(-d[0],-d[1])
            q=add(p,d)
            if q in self.walls: break
            p=q
            cells.append(p)
        return cells,d

    def ball_forecast(self,turn):
        forecast={}
        for (p,d),seen in self.ball_tracks.items():
            cells,_=self.ball_sweep(p,d)
            severity=40 if seen==turn else 32
            for q in cells:
                forecast[q]=max(forecast.get(q,0),severity)
        # Hidden collisions or walls can reverse a track before its predicted
        # bounce. Keep the last segment as a lower-confidence threat.
        for (p,d),seen in self.ball_last_seen.items():
            if turn-seen!=1:
                continue
            for direction in (d,(-d[0],-d[1])):
                cursor=p
                for _ in range(7):
                    if cursor in self.walls:
                        break
                    forecast[cursor]=max(forecast.get(cursor,0),24)
                    cursor=add(cursor,direction)
        return forecast

    def observe_balls(self,a,visible):
        turn=a["turnNo"]
        tracks={}
        self.ball_last_seen={key:seen for key,seen in self.ball_last_seen.items() if turn-seen<=1}
        gap=turn-self.last_turn if self.last_turn is not None else 0
        if 0<gap<=3:
            for (p,d),seen in self.ball_tracks.items():
                if turn-seen>3: continue
                for _ in range(gap):
                    cells,d=self.ball_sweep(p,d)
                    p=cells[-1]
                if p not in visible: tracks[p,d]=seen
        for ball in a.get("traps") or []:
            p=tuple(ball["position"])
            d=DIR.get(ball.get("facing"))
            if not d or not ball.get("active",True): continue
            tracks[p,d]=turn
            self.ball_last_seen[p,d]=turn
            swept,_=self.ball_sweep(p,d)
            self.ball_swept.update(q for q in swept if q in self.floor)
            self.ball_lanes.add(p)
            # An observed ball position cannot contain a stationary trap.
            self.observed_ball_cells.add(p)
            self.traps.pop(p,None)
            self.teleports.discard(p)
            self.safe_steps.add(p)
            for direction in (d,(-d[0],-d[1])):
                cursor=add(p,direction)
                while cursor in self.floor and cursor not in self.walls:
                    self.ball_lanes.add(cursor)
                    cursor=add(cursor,direction)
        self.ball_tracks=tracks

    def observe(self, a):
        if self.round != a["roundId"]:
            self.reset(a["roundId"])
        turn = a["turnNo"]
        mice = a.get("mice") or []
        size=a.get("size")
        if isinstance(size,(tuple,list)) and len(size)==2 and all(type(n) is int and n>0 for n in size):
            self.map_size=tuple(size)
        visible = coords(a.get("cells") or [])
        self.floor.update(visible)
        self.observed.update(visible)
        self.walls.update(coords(a.get("walls") or []))
        self.observe_balls(a,visible)
        if self.combat:
            self.recent_enemies={eid:(seen,e) for eid,(seen,e) in self.recent_enemies.items()
                                 if turn-seen<=2}
            for enemy in a.get("enemy") or []:
                self.recent_enemies[enemy["id"]]=turn,enemy
        item_groups=("coins","cheese","boots","belts","armors","caps","bags")
        observed_items={
            tuple(row["position"] if key=="bags" else row[:2])
            for key in item_groups for row in a.get(key) or []
        }
        bags={tuple(bag["position"]):bag for bag in a.get("bags") or []}
        occupied={tuple(m["position"]) for m in mice+[*(a.get("enemy") or [])]}
        # A visible unoccupied bag hides its quantities. It still contains
        # the leftovers seen last turn if nobody could have collected them.
        for p in visible | observed_items:
            self.items.pop(p,None)
            self.item_seen.pop(p,None)
        for key in item_groups:
            for row in a.get(key) or []:
                pos = tuple(row["position"] if key=="bags" else row[:2])
                loot = self.items.setdefault(pos,Counter())
                loot[key] += row[2] if key!="bags" and len(row)>2 else 1
                self.item_seen[pos]=turn
        if self.last_turn==turn-1:
            for outcome in a.get("moves") or []:
                pos=tuple(outcome.get("position") or ())
                cargo=self.last_cargo.get(outcome["mouseId"],0)
                if (cargo and outcome.get("alive") is False
                        and outcome.get("reason") in ("trap","dead") and pos in bags):
                    self.dropped_cargo[pos]=cargo,turn+6
        self.dropped_cargo={
            pos:(cargo,until) for pos,(cargo,until) in self.dropped_cargo.items()
            if until>=turn and pos not in occupied and (pos not in visible or pos in bags)
        }
        previous_bags=self.known_bags if self.last_turn==turn-1 else {}
        self.known_bags={}
        for pos,bag in bags.items():
            loot=self.items[pos]
            contents={key:bag[item] for item,key in (("coins","coins"),("cheese","cheese"),("belt","belts"),
                      ("armor","armors"),("cap","caps"),("boots","boots")) if bag.get(item)}
            if not contents and pos not in occupied:
                contents=previous_bags.get(pos,{})
            if contents:
                self.known_bags[pos]=contents
                for key,quantity in contents.items():
                    loot[key]=max(loot[key],quantity)
            if any(k!="bags" and v for k,v in loot.items()):
                loot["bags"]=0
        for p,loot in list(self.items.items()):
            age=turn-self.item_seen[p]
            if age<=30:
                continue
            supplies={key:loot[key] for key in ("cheese","caps") if loot.get(key)}
            if supplies and age<=80:
                self.items[p]=Counter(supplies)
            else:
                del self.items[p]
                del self.item_seen[p]
        for e in a.get("trapEvents") or []:
            if e["type"] in ("hatch","teleport"):
                cell=tuple(e["position"])
                self.traps[cell] = turn+5
                if e["type"]=="teleport":
                    self.teleports.add(cell)
        mouse_ids={m["id"] for m in mice}
        new_expedition=bool(mouse_ids) and mouse_ids.isdisjoint(self.last_positions)
        fresh = (new_expedition and len(mice) in (5,7) and
                 all(m.get("hp")==100 and not m.get("immunityTurns") for m in mice))
        if new_expedition:
            self.expeditions+=1
            self.targets.clear()
            self.recent_positions.clear()
            self.recent_steps.clear()
            self.stranded=None
        if fresh and max(distance(mice[0]["position"],m["position"]) for m in mice)<=max(6,len(mice)+1):
            self.spawns.add(tuple(round(sum(m["position"][i] for m in mice)/len(mice)) for i in (0,1)))
        self.contested={q:until for q,until in self.contested.items() if until>=turn}
        self.blocked_starts={key:until for key,until in self.blocked_starts.items() if until>=turn}
        ball_hits={e["mouseId"] for e in a.get("trapEvents") or [] if e["type"]=="ball" and "mouseId" in e}
        for m in mice:
            p = tuple(m["position"])
            self.floor.add(p)
            self.visits[p] += 1
            trail=self.recent_positions.setdefault(m["id"],deque(maxlen=12))
            trail.append(p)
        for move in a.get("moves") or []:
            prev = self.previous.get(move["mouseId"])
            if prev and prev[0]==turn-1:
                path = prev[1]
                n = move.get("steps",0)
                reason=move.get("reason")
                if reason=="collision" and path:
                    self.contested[tuple(path[-1])]=turn+3
                    if n==0:
                        origin=tuple(move["position"])
                        self.blocked_starts[move["mouseId"],origin,tuple(path[0])]=turn+2
                if move.get("action") in ("dash","move"):
                    safe_count=n-1 if reason in ("trap","teleport") else n
                    traveled=[tuple(q) for q in path[:max(0,safe_count)]]
                    self.safe_steps.update(q for q in traveled if q not in self.traps)
                    trail=self.recent_steps.setdefault(move["mouseId"],deque(maxlen=65))
                    trail.extend(traveled)
                if (reason=="trap" and move["mouseId"] not in ball_hits and
                        tuple(move["position"]) not in self.observed_ball_cells):
                    self.traps[tuple(move["position"])]=turn+5
                if reason=="teleport":
                    entrance=self.last_positions.get(move["mouseId"]) if n==0 else None
                    if 0<n<=len(path):
                        entrance=tuple(path[n-1])
                    if entrance is not None:
                        self.traps[entrance]=turn+5
                        self.teleports.add(entrance)
                if n<len(path) and move.get("reason") in ("wall","border","spawn"):
                    obstacle=tuple(path[n])
                    self.blocked.add((tuple(move["position"]),obstacle))
                    if move["reason"] in ("wall","border"):
                        self.walls.add(obstacle)
        self.safe_steps.difference_update(self.traps)
        self.previous = {}
        self.recent_hits = {m["id"] for m in mice if self.last_turn==turn-1
                            and self.last_hp.get(m["id"],0)-m.get("hp",100)==75}
        self.last_hp = {m["id"]:m.get("hp",100) for m in mice}
        self.last_turn = turn
        self.last_positions = {m["id"]:tuple(m["position"]) for m in mice}
        self.last_cargo = {m["id"]:(m.get("pocket") or {}).get("coins",0) for m in mice}
    def restore(self, frame):
        a=frame["arena"]
        self.observe(a)
        if frame.get("status")==200:
            for cmd in frame["move"]["mice"]:
                path=cmd.get("path",[])
                if cmd.get("target"): path=path[:-1]
                self.previous[cmd["id"]]=(a["turnNo"],path)
        # Keep stationary IDs even when the network missed a turn.
        for m in a.get("mice") or []:
            self.previous.setdefault(m["id"],(a["turnNo"],[]))

    def route_to_exit(self,start,exit_cell,danger,distances):
        if start not in distances:
            return []
        best={start:0}
        parents={}
        queue=[(distances[start],0,start)]
        while queue and len(best)<6000:
            _,negative_cost,position=heapq.heappop(queue)
            cost=-negative_cost
            if cost!=best[position]:
                continue
            if position==exit_cell:
                route=[]
                while position!=start:
                    route.append(position)
                    position=parents[position]
                return route[::-1]
            for direction in DIR.values():
                step=add(position,direction)
                if step not in distances or (position,step) in self.blocked:
                    continue
                new_cost=cost+1+danger[step]
                if new_cost<best.get(step,math.inf):
                    best[step]=new_cost
                    parents[step]=position
                    heapq.heappush(queue,(new_cost+distances[step],-new_cost,step))
        return []

    def rejoin_route(self,start,desired,speed,unsafe,occupied):
        first_block=next((i for i,p in enumerate(desired[:speed]) if p in unsafe),None)
        if first_block is None:
            return desired[:speed]
        waypoints=set(desired[first_block+1:speed+2])-unsafe-occupied
        if not waypoints:
            return desired[:first_block]
        parents={start:None}
        queue=deque([(start,0)])
        while queue:
            p,steps=queue.popleft()
            if p in waypoints:
                path=[]
                while p!=start:
                    path.append(p)
                    p=parents[p]
                return path[::-1]
            if steps==speed:
                continue
            for direction in DIR.values():
                q=add(p,direction)
                if (q not in self.floor or q in self.walls or q in unsafe or
                        (p,q) in self.blocked or q in parents):
                    continue
                parents[q]=p
                queue.append((q,steps+1))
        return desired[:first_block]

    def distances_to_exit(self,exit_cell):
        if exit_cell not in self.floor:
            return {}
        distances={exit_cell:0}
        queue=deque([exit_cell])
        while queue and len(distances)<12000:
            q=queue.popleft()
            for direction in DIR.values():
                predecessor=add(q,direction)
                if (predecessor not in self.floor or predecessor in self.walls or
                        (predecessor,q) in self.blocked or predecessor in distances):
                    continue
                distances[predecessor]=distances[q]+1
                queue.append(predecessor)
        return distances

    def finish_path(self, mid, start, center, speed, turn, unavailable, verified):
        # Weighted routing can prefer a longer path even on the final turn.
        # Search only inside one move and never cut through occupied cells.
        queue=deque([(start,[])])
        seen={start}
        while queue:
            pos,path=queue.popleft()
            for d in DIR.values():
                q=add(pos,d)
                if (q in seen or q not in self.floor or q in self.walls or q in unavailable
                        or (pos,q) in self.blocked or (mid,pos,q) in self.blocked_starts
                        or self.traps.get(q,math.inf)<=turn
                        or distance(q,center)+len(path)+1>speed):
                    continue
                if q==center:
                    return path+[q]
                if verified and q not in self.safe_steps:
                    continue
                seen.add(q)
                queue.append((q,path+[q]))
        return []

    def escape_ball(self, mid, p, speed, center, danger, following, occupied, turn):
        # A visible sweep is a direct threat. After an unseen 75 HP hit near
        # the exit, a short diagonal displacement clears both possible axes.
        visible_hit = any(seen==turn and p in self.ball_sweep(b,d)[0]
                          for (b,d),seen in self.ball_tracks.items())
        hidden_hit = (mid in self.recent_hits and distance(p,center)<=5*speed
                      and not any(distance(p,b)<=6 for b,_ in self.ball_tracks))
        if not (visible_hit or hidden_hit):
            return []
        options=[]
        queue=deque([(p,[])])
        seen={p}
        while queue:
            pos,path=queue.popleft()
            if len(path)>=min(speed,4 if visible_hit else 2):
                continue
            for d in DIR.values():
                q=add(pos,d)
                if (q in seen or q not in self.floor or q in self.walls or q in occupied
                        or q in self.traps or danger[q] or (pos,q) in self.blocked
                        or (mid,pos,q) in self.blocked_starts):
                    continue
                seen.add(q)
                steps=path+[q]
                queue.append((q,steps))
                if q in following or (hidden_hit and not visible_hit and
                        (q[0]==p[0] or q[1]==p[1])):
                    continue
                risk=sum(cell not in self.safe_steps for cell in steps)
                options.append((q!=center,risk,len(steps),distance(q,center),steps))
        return min(options)[-1] if options else []

    def plan(self, a, remaining=900):
        self.observe(a)
        turn=a["turnNo"]
        mice=a.get("mice") or []
        if not mice:
            return {"roundId":self.round,"turnNo":turn,"mice":[]}, []
        # Assume nonnegative coordinates and a square enclosing the circular maze.
        bound = 0 if self.map_size or self.override else max(max(p) for p in self.floor | self.walls)
        anchor = self.current_center(bound)
        center = self.exit_target(anchor)
        carrying=any((m.get("pocket") or {}).get("coins") for m in mice)
        large_arena=self.map_size is not None and min(self.map_size)>=400
        exit_distances=self.distances_to_exit(center) if carrying or large_arena else {}
        # A stranded empty squad delays the full squad respawn.
        nearest=min(distance(m["position"],center) for m in mice)
        empty=not carrying
        if len(mice)<=2 and empty and nearest>100 and remaining>90:
            ids=frozenset(m["id"] for m in mice)
            if self.stranded is None or self.stranded[0]!=ids or nearest<self.stranded[2]-12:
                self.stranded=ids,turn,nearest
            else:
                exhausted=self.reuse_route and all(m.get("hp",100)<=50
                    and not (m.get("pocket") or {}).get("cheese")
                    and not (m.get("equipment") or {}).get("cap")
                    and tuple(m["position"]) not in exit_distances for m in mice)
                nearby_supplies=exhausted and any(
                    (loot.get("cheese") or loot.get("caps") or loot.get("coins"))
                    and turn-self.item_seen.get(cell,turn)<=5
                    and any(distance(m["position"],cell)<=2*m.get("speed",BASE_SPEED) for m in mice)
                    for cell,loot in self.items.items())
                stall_limit=14 if exhausted and not nearby_supplies else 25
                if turn-self.stranded[1]>=stall_limit:
                    self.stranded=None
                    return dict(roundId=self.round,turnNo=turn,mice=[],recall=True),[
                        dict(id=m["id"],reason="отзыв",center=center,goal=center,alternatives=[]) for m in mice]
        else:
            self.stranded=None
        danger = Counter(self.ball_forecast(turn))
        next_ball_path=set()
        for (position, direction), seen in self.ball_tracks.items():
            if seen==turn:
                sweep, heading=self.ball_sweep(position,direction)
                following,_=self.ball_sweep(sweep[-1],heading)
                next_ball_path.update(following)
        for p,active in self.traps.items():
            if turn>=active: danger[p] += 18
        for enemy in a.get("enemy") or []:
            if enemy.get("dashCooldown",0)>0: continue
            ex,ey = enemy["position"]
            dx,dy = DIR.get(enemy.get("facing"),(0,0))
            reach = enemy.get("speed",BASE_SPEED)+DASH_EXTRA_STEPS+1+(3 if (enemy.get("pocket") or {}).get("cheese") else 0)
            for x in range(-reach,reach+1):
                for y in range(-reach+abs(x),reach-abs(x)+1):
                    if x*dx+y*dy>=0: danger[ex+x,ey+y] += 1
        # Isolated gaps beside mapped corridors reveal less than genuine unexplored regions.
        unknown_area={}
        radial_distances={}
        def radial(q):
            if q not in radial_distances:
                radial_distances[q]=math.dist(q,anchor)
            return radial_distances[q]
        def information(q):
            if q not in unknown_area:
                x,y=q
                samples=((x+dx,y+dy) for dx in (-3,0,3) for dy in (-3,0,3))
                unknown_area[q]=sum(self.within_arena(s) and s not in self.floor and s not in self.walls for s in samples)
            return unknown_area[q]
        enemies = a.get("enemy") or []
        sight_cache={}
        def new_view(path,start):
            end=path[-1]
            before=path[-2] if len(path)>1 else start
            direction=(end[0]-before[0],end[1]-before[1])
            key=end,direction
            if key not in sight_cache:
                openings=0
                for d in (direction,(-direction[1],direction[0]),(direction[1],-direction[0])):
                    q=end
                    for _ in range(7):
                        q=add(q,d)
                        if q in self.walls: break
                        if q not in self.floor:
                            openings+=1
                            break
                sight_cache[key]=openings
            return sight_cache[key]

        approach_routes={}
        route_entrances=[]
        if self.reuse_route and large_arena and self.expeditions>1:
            side=min(self.map_size)
            examined=set()
            route_cost=math.inf
            reference=tuple(max(mice,key=lambda m:(m.get("pocket") or {}).get("coins",0))["position"])
            candidates=sorted((cell for cell in self.safe_steps if radial(cell)<side*.30),
                              key=lambda cell:(radial(cell),cell))
            for deepest in candidates:
                if deepest in examined or deepest in self.walls:
                    continue
                routes=exit_distances if deepest in exit_distances else self.distances_to_exit(deepest)
                examined.update(routes)
                outer_radius=max(map(radial,routes))
                if outer_radius<side*.35:
                    continue
                entrances=[cell for cell in routes
                           if radial(cell)>=max(side*.35,outer_radius-side*.06)]
                entrances=[cell for cell in entrances if radial(cell)<=side*.43] or entrances
                if reference in routes:
                    # Prefer a passage the leading mouse has already reached.
                    approach_routes,route_entrances=routes,entrances
                    break
                access=min(distance(reference,cell) for cell in entrances)
                cost=access+radial(deepest)
                if cost<route_cost:
                    route_cost=cost
                    approach_routes,route_entrances=routes,entrances
        enemy_positions = {tuple(enemy["position"]) for enemy in enemies}
        starts = {tuple(m["position"]) for m in mice}
        reserved, goals, commands, notes = set(), set(), [], []
        scout_goals = set()
        scout_steps = Counter()
        # All mice share the same terrain for this turn. Costs and reservations stay individual.
        neighbors_by_cell = {}
        # Permit a finishing strike when even an unobstructed route cannot
        # deliver the cargo, allowing for error in the estimated exit.
        late_carriers = {
            m["id"] for m in mice
            if distance(m["position"],center)>remaining*m.get("speed",BASE_SPEED)+24
        } if remaining<=30 else set()
        lead_scout=None
        if large_arena and len(mice)>=2:
            candidates=[m for m in mice if m.get("hp",100)>75 and not (m.get("pocket") or {}).get("coins")]
            if candidates:
                lead_scout=min(candidates,key=lambda m:radial(tuple(m["position"])))["id"]
        fighters=[m for m in mice if m["id"]!=lead_scout]
        attacks,attack_ends=self.coordinated_attacks(fighters,enemies,danger,starts,late_carriers)
        reserved.update(attack_ends)
        ordered_mice=sorted(mice,key=lambda m: -(m.get("pocket") or {}).get("coins",0))
        formation_anchor=None
        if self.cohesion and len(mice)>=2:
            leader=ordered_mice[0]
            scout=next((m for m in mice if m["id"]==lead_scout),None)
            surveying=self.reuse_route and self.expeditions==1
            leader_coins=(leader.get("pocket") or {}).get("coins",0)
            if scout is not None and (not carrying or (
                    surveying and leader_coins<=2 and
                    radial(tuple(leader["position"]))-radial(tuple(scout["position"]))>=BASE_SPEED)):
                leader=scout
            ordered_mice.remove(leader)
            ordered_mice.insert(0,leader)
        for m in ordered_mice:
            scouting_exit=m["id"]==lead_scout
            entrance=None
            p = tuple(m["position"])
            occupied = (starts-{p}) | enemy_positions
            speed = m.get("speed",BASE_SPEED)
            origin_distance=distance(p,center)
            route_remaining=approach_routes.get(p)
            pocket = m.get("pocket") or {}
            coins, cheese = pocket.get("coins",0), pocket.get("cheese",0)
            gear = m.get("equipment") or {}
            cap = 7 if gear.get("belt") else 5
            hp=m.get("hp",100)
            fragile=hp<=75 and not gear.get("cap")
            critical=hp<=50 and not gear.get("cap")
            near_ball=any(distance(p,ball)<=10 for ball,_ in self.ball_tracks)
            protect_cargo=critical and coins>0 and not cheese
            has_scout=any(other["id"]!=m["id"] and other.get("hp",100)>75 for other in mice)
            unsafe=set()
            if not gear.get("cap"):
                severity=24 if hp<=50 else 32 if hp<=75 else 40
                unsafe={q for q,value in danger.items() if value>=severity}
                if hp<=50:
                    unsafe.update(q for q,activation in self.traps.items() if turn>=activation)
            if coins>=3:
                unsafe.update(q for q in self.teleports if turn>=self.traps[q])
            costs, parents = {p:0}, {}
            queue = [(0,p)]
            choices = []
            wall_alignment = {}
            while queue and len(costs)<(5000 if scouting_exit and not choices else 2400):
                cost,q = heapq.heappop(queue)
                if cost!=costs[q]: continue
                loot = self.items.get(q)
                gain = 0
                if loot:
                    gain = 15*min(cap-coins,loot.get("coins",0))
                    if loot.get("bags") and q in self.dropped_cargo:
                        gain+=10*min(cap-coins,self.dropped_cargo[q][0])
                    age=turn-self.item_seen.get(q,turn)
                    survival_gain=0
                    if not cheese and loot.get("cheese"):
                        value=42 if critical else 26 if fragile else 8
                        survival_gain+=value*max(.15,1-age/(100 if critical else 34))
                    gain += sum(value for item,slot,value in (("boots","boots",22),("belts","belt",10),("armors","armor",7),("caps","cap",6)) if loot.get(item) and not gear.get(slot))
                    if fragile and loot.get("caps"):
                        survival_gain+=19*max(.15,1-age/(100 if critical else 34))
                    if loot.get("bags"):
                        if not self.visits[q]:
                            missing_priority_gear=not gear.get("boots") or not gear.get("cap")
                            gain += 15 if missing_priority_gear or critical else 7
                        else:
                            gain += 2
                    gain = gain*max(.1,1-age/34)+survival_gain
                if q not in neighbors_by_cell:
                    edges=[]
                    openings=0
                    for d in DIR.values():
                        r=add(q,d)
                        if not self.within_arena(r) or r in self.walls or (q,r) in self.blocked:
                            continue
                        known=r in self.floor
                        edges.append((d,r,known))
                        if not known:
                            openings+=1
                    neighbors_by_cell[q]=edges,openings
                edges,openings=neighbors_by_cell[q]
                frontier = openings>0
                shared_exit = q==center and coins and cost>speed
                route_step=(route_remaining is not None and cost<=2*speed
                            and approach_routes.get(q,math.inf)<route_remaining)
                if q!=p and (q not in goals or shared_exit) and (gain or frontier or q==center or route_step):
                    progress = origin_distance-distance(q,center)
                    discovery = (6+2*openings)/(1+.15*self.observed[q]) if frontier else 0
                    reward = gain + discovery + max(-20,min(24,progress))*(1.4 if coins else .8)
                    reason = "добыча" if gain else "разведка"
                    if q==center:
                        reward = 1+15*coins + (32 if coins and remaining<25 else 0)
                        reason = "выход"
                    spread = min((distance(q,g) for g in goals),default=10)
                    score = (reward-min(16,3*self.visits[q])-max(0,5-spread))/(1+cost/speed)
                    if q==center and (coins>=cap or (coins and remaining<25)):
                        score = 1000-cost/speed
                    elif q==center and coins:
                        score = (1+15*coins)/(1+cost/speed)
                    elif q==center and scouting_exit:
                        score = 1000-cost/speed
                    elif not gain and not frontier and self.visits[q]:
                        score -= 3
                    choices.append((score,q,reason))
                for d,r,known in edges:
                    if q==p and (m["id"],p,r) in self.blocked_starts: continue
                    # Route around known active traps before choosing a distant goal.
                    if r in unsafe and r in self.traps and turn>=self.traps[r]: continue
                    if not known:
                        if r not in goals and r not in parents:
                            parents[r]=q
                            value=(7+max(-4,min(20,.8*(origin_distance-distance(r,center)))))/(1+(cost+2)/speed)
                            # A blind step alongside a continuous wall often hits its next tile.
                            flank=(-d[1],d[0])
                            opposite=(-flank[0],-flank[1])
                            wall_line=sum(add(r,side) in self.walls for side in (flank,opposite))
                            wall_alignment[r]=wall_line
                            value /= 1+1.5*wall_line
                            if r==center and scouting_exit:
                                choices.append((1000-(cost+2)/speed,r,"выход"))
                            else:
                                choices.append((value,r,"разведка"))
                        continue
                    risk=0
                    if r not in self.safe_steps:
                        risk=3 if protect_cargo else .8 if fragile or coins else .2
                    if fragile:
                        if r in self.ball_swept:
                            risk+=10 if protect_cargo else 4 if critical or coins else 2
                        elif r in self.ball_lanes:
                            risk+=2 if protect_cargo else .75
                    nc = cost+1+danger[r]+risk+min(4,self.visits[r])*.2
                    if nc<costs.get(r,math.inf):
                        costs[r],parents[r]=nc,q
                        heapq.heappush(queue,(nc,r))
            delivery=[]
            if (coins or scouting_exit) and center not in costs and (center not in goals or exit_distances.get(p,0)>speed):
                delivery=self.route_to_exit(p,center,danger,exit_distances)
                if delivery:
                    cost=sum(1+danger[step] for step in delivery)
                    costs[center]=cost
                    score=(1+15*coins)/(1+cost/speed)
                    if scouting_exit or coins>=cap or remaining<25:
                        score=1000-cost/speed
                    choices.append((score,center,"выход"))
            cmd = {"id":m["id"]}
            reason, goal = "осмотр",p
            path = []
            strike = attacks.get(m["id"])
            direct_cost=costs.get(center,math.inf)
            can_evacuate=center in costs
            if can_evacuate and delivery:
                can_evacuate=len(delivery)<=speed and unsafe.isdisjoint(delivery)
            elif can_evacuate:
                step=center
                for _ in range(speed):
                    if step==p or step in unsafe:
                        break
                    step=parents[step]
                can_evacuate=step==p
            defense=self.defensive_facing(m,enemies)
            if center in costs and coins:
                ranked=[]
                direct_value=(1+15*coins)/(1+direct_cost/speed)
                # Cash out immediately when skipping the exit would require
                # another turn. Loot detours must pay for their full round trip.
                imminent=remaining*speed<=2*direct_cost or (large_arena and can_evacuate)
                for score,q,r in choices:
                    added=min(cap-coins,self.items.get(q,{}).get("coins",0))
                    if r=="выход" and imminent:
                        score=max(score,1000-direct_cost/speed)
                    elif r=="добыча" and added and q in exit_distances and not imminent:
                        total_cost=costs[q]+exit_distances[q]
                        if total_cost>remaining*speed:
                            score=min(score,0)
                        else:
                            loot_value=(1+15*(coins+added))/(1+total_cost/speed)
                            score=max(score*.6,loot_value) if loot_value>=direct_value else min(score,loot_value)
                    ranked.append((score,q,r))
                choices=ranked
            escape=[]
            if coins and critical and hp<=25 and cheese==1:
                escape=self.escape_ball(m["id"],p,speed,center,danger,next_ball_path,
                                        occupied|reserved,turn)
            finish=[]
            if (coins and center==anchor and center in self.floor and origin_distance<=speed
                    and (remaining<=1 or (hp<=50 and (cheese or defense)))):
                unavailable=occupied|reserved|unsafe|{q for q,risk in danger.items() if risk>=24}
                finish=self.finish_path(m["id"],p,center,speed,turn,unavailable,remaining>1)
            if finish:
                path=finish
                goal=center
                cmd["path"]=path
                reason="выход"
                goals.add(center)
            elif escape:
                path=escape
                goal=path[-1]
                cmd["path"]=path
                reason="уход от шара"
            elif cheese and (hp<=50 or (fragile and (coins or near_ball) and not can_evacuate)):
                cmd["heal"]=2 if fragile and coins and hp<=25 and cheese>=2 else 1
                reason="лечение"
            elif defense:
                cmd["facing"]=defense
                reason="защита от рывка"
            elif strike:
                target_id,path,goal,boost,finishing=strike
                cmd.update(target=target_id,path=path+[goal],boost=boost)
                reason="добивание" if finishing else "открывающий удар"
            elif not scouting_exit and (setup:=self.strike_setup(m,enemies,danger)):
                cmd["facing"]=setup
                reason="подготовка рывка"
            else:
                previous_goal = self.targets.get(m["id"])
                if center not in costs:
                    use_radius=self.map_size is not None and radial(p)>min(self.map_size)*.2
                    # Rejoin the known approach from the rim after spawning elsewhere.
                    if approach_routes and p not in approach_routes and use_radius:
                        entrance=min(route_entrances,key=lambda cell:(
                            distance(p,cell),approach_routes[cell],cell))
                    if entrance is not None:
                        # Follow the rim toward the entrance's sector. Direct distance
                        # would reward cutting inward through unexplored corridors.
                        entrance_angle=math.atan2(entrance[1]-anchor[1],entrance[0]-anchor[0])
                        rim_radius=radial(p)
                        entrance_radius=radial(entrance)
                        corridor_radius=min(rim_radius,min(self.map_size)*.43)
                        def entrance_cost(cell):
                            angle=math.atan2(cell[1]-anchor[1],cell[0]-anchor[0])
                            arc=abs(math.remainder(angle-entrance_angle,math.tau))
                            # Transition from following the ring to approaching the
                            # entrance itself once the angular gap is small.
                            ring_weight=min(1,arc/.25)
                            desired_radius=entrance_radius+(corridor_radius-entrance_radius)*ring_weight
                            drift=abs(desired_radius-radial(cell))
                            return arc*corridor_radius+drift
                        start_entrance_cost=entrance_cost(p)
                        # A partial approach cannot justify crossing half the map
                        # along a resource-poor rim when there is time to scout inward.
                        route_length=start_entrance_cost+approach_routes[entrance]
                        detour_limit=math.inf if approach_routes is exit_distances else 2*origin_distance
                        entry_budget=20*speed  # Leave most of the trip for exploration and delivery.
                        if start_entrance_cost>entry_budget or route_length>min(remaining*speed,detour_limit):
                            entrance=None
                    # On long trips, accept a longer approach to a frontier
                    # that opens a new route toward the exit.
                    approach_weight=.4 if origin_distance>40 else .7
                    urgent=coins and remaining*speed<2.2*origin_distance
                    # Rank borders by geographic progress minus approach cost. A nearby
                    # blind wall must not keep pulling a full courier away from the exit.
                    ranked=[]
                    # Near the exit, exhaust local exploration before taking a long
                    # detour for loot. Injured couriers can still seek protection.
                    exploring_exit=(coins>0 and origin_distance<=5*speed and
                                    any(reason=="разведка" for _,_,reason in choices))
                    for score,q,r in choices:
                        if r=="разведка":
                            approach=costs[q] if q in costs else costs[parents[q]]+2
                            if entrance is not None:
                                progress=start_entrance_cost-entrance_cost(q)
                            elif route_remaining is not None and q in approach_routes:
                                progress=route_remaining-approach_routes[q]
                            elif use_radius:
                                progress=1.3*(radial(p)-radial(q))
                            else:
                                progress=origin_distance-distance(q,center)
                            direction_weight=3.0 if urgent or scouting_exit else 2 if coins else 1.4
                            score=direction_weight*progress-approach_weight*approach+2*information(q)-3*self.visits[q]
                            if q not in costs:
                                score-=4*sum(add(q,d) in self.walls for d in DIR.values())
                                score-=4*wall_alignment.get(q,0)
                        elif r=="добыча":
                            supplies=self.items.get(q,{})
                            short_detour=costs[q]<=speed*(4 if critical else 2)
                            protection=(not cheese and supplies.get("cheese")) or (not gear.get("cap") and supplies.get("caps"))
                            if critical and coins and protection and not short_detour and turn-self.item_seen.get(q,turn)<=8:
                                # Dijkstra's cost includes exposure to unknown traps. Count
                                # actual steps before discarding nearby confirmed supplies.
                                cursor=q
                                for _ in range(speed*4):
                                    if cursor==p:
                                        break
                                    cursor=parents[cursor]
                                short_detour=cursor==p
                            if critical and not coins and supplies.get("bags") and not self.visits[q]:
                                protection=True
                            if (exploring_exit and not short_detour and distance(q,center)>origin_distance
                                    and not (critical and protection)):
                                continue
                            if (coins>=cap or urgent or (coins and not short_detour)) and not (short_detour and protection):
                                score=-30
                            else:
                                retreat=max(0,distance(q,center)-origin_distance)
                                score=12+2*score-.5*retreat
                                if (self.reuse_route and large_arena and self.expeditions==1
                                        and not coins and not protection):
                                    score-=12
                                if scouting_exit and not (short_detour and protection):
                                    score=-30
                                if critical and protection and short_detour:
                                    score+=30
                                if coins>=3 and not (short_detour and (protection or supplies.get("coins"))):
                                    score-=18
                        ranked.append((score,q,r))
                    choices=ranked
                if self.combat and not scouting_exit and hp>=80 and not coins and not m.get("immunityTurns"):
                    for seen,enemy in self.recent_enemies.values():
                        age=turn-seen
                        direction=DIR.get(enemy.get("facing"))
                        if (not direction or enemy.get("immunityTurns") or enemy.get("hp",100)>50
                                or enemy.get("dashCooldown",0)<2+age or (enemy.get("pocket") or {}).get("cheese")
                                or (enemy.get("equipment") or {}).get("armor")):
                            continue
                        x,y=enemy["position"]
                        for gap in (2,3):
                            q=x-gap*direction[0],y-gap*direction[1]
                            cost=costs.get(q,math.inf)
                            if q!=p and q not in goals and q not in occupied and cost<=speed*2:
                                choices.append((32-cost-8*age,q,"сближение"))
                ranked=[]
                for score,q,reason in choices:
                    if q==previous_goal and score>0:
                        score*=1.35
                    if formation_anchor is None and not coins and not scouting_exit and reason=="разведка" and scout_goals:
                        separation=min(distance(q,g) for g in scout_goals)
                        spacing=20 if self.map_size and min(self.map_size)>=400 else 12
                        score-=1.5*max(0,spacing-separation)
                    ranked.append((score,q,reason))
                choices=ranked
                trail=Counter(self.recent_positions[m["id"]])
                recent_walk=Counter(self.recent_steps.get(m["id"],[]))
                best_path_score=-math.inf
                best_path=None
                detours={}
                for score,goal,reason in sorted(choices,reverse=True):
                    if score<=best_path_score:
                        break
                    if goal==center and delivery:
                        desired=delivery
                    else:
                        desired=[]
                        q=goal
                        while q!=p:
                            desired.append(q)
                            q=parents[q]
                        desired.reverse()
                    if unsafe:
                        prefix=tuple(desired[:speed+2])
                        if prefix not in detours:
                            detours[prefix]=self.rejoin_route(p,prefix,speed,unsafe,occupied|reserved)
                        path=list(detours[prefix])
                    else:
                        path=desired[:speed]
                    while path:
                        stop=path[-1]
                        reactivates=self.traps.get(stop)==turn+1
                        if stop not in occupied and stop not in reserved and not reactivates:
                            break
                        path.pop()
                    if path:
                        repeats=trail[path[-1]]
                        # Score the actual stop. A blocked or truncated route can
                        # return to the same tile even with different goals.
                        adjusted=score-12*max(0,repeats-1)
                        if path[-1] in next_ball_path and not gear.get("cap") and path[-1]!=center:
                            adjusted-=32 if fragile else 15
                        if formation_anchor is not None and reason=="разведка":
                            radius=max(4,speed)
                            gap=distance(path[-1],formation_anchor)
                            adjusted-=2.0*max(0,gap-radius)
                        if reason=="разведка":
                            adjusted-=1.1*sum(min(4,recent_walk[step]) for step in path)
                            adjusted-=2*(3-new_view(path,p))
                        if path[-1] in self.contested and not (goal==center and path[-1]==center):
                            adjusted-=2.5*(self.contested[path[-1]]-turn+1)
                        if protect_cargo:
                            new_steps=sum(step not in self.safe_steps for step in path)
                            adjusted-=(5 if has_scout else 2)*new_steps
                        if not coins and reason=="разведка":
                            adjusted-=1.25*sum(min(2,scout_steps[step]) for step in path)
                        if adjusted>best_path_score:
                            best_path_score=adjusted
                            best_path=path,goal,reason
                if best_path:
                    path,goal,reason=best_path
                    self.targets[m["id"]]=goal
                    goals.add(goal)
                    if not coins and reason=="разведка":
                        scout_goals.add(goal)
                        scout_steps.update(path)
                else:
                    path=[]
                if path:
                    cmd["path"]=path
                else:
                    direction = next((name for name,d in DIR.items() if self.within_arena(add(p,d)) and add(p,d) not in self.floor and add(p,d) not in self.walls and (p,add(p,d)) not in self.blocked),None)
                    if direction:
                        q=add(p,DIR[direction])
                        if (q not in reserved and q not in occupied and danger[q]<18
                                and (m["id"],p,q) not in self.blocked_starts):
                            path=[q]
                            cmd["path"]=path
                    if not path:
                        cmd["facing"]=list(DIR)[turn%4]
            if self.cohesion and formation_anchor is None and len(mice)>=2:
                formation_anchor=path[-1] if path else p
            reserved.add(path[-1] if path else p)
            self.previous[m["id"]]=(turn,path)
            commands.append(cmd)
            notes.append(dict(id=m["id"],goal=goal,reason=reason,center=anchor,exitCandidate=center,
                              leadScout=m["id"]==lead_scout, routeEntrance=entrance,
                              routeRemaining=approach_routes.get(p),
                              alternatives=[(round(v,1),q,r) for v,q,r in sorted(choices,reverse=True)[:3]]))
        return {"roundId":self.round,"turnNo":turn,"mice":commands},notes
