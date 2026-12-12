import unittest
from strategy import Planner,distance

class GameTest(unittest.TestCase):
    def arena(self):
        return dict(roundId="demo",turnNo=3,cells=[[x,1] for x in range(12)],
                    walls=[[x,y] for x in range(12) for y in (0,2)],
                    mice=[dict(id="a",position=[1,1],speed=5,hp=100)],
                    coins=[[4,1,3]],nextTurnIn=1.5)

    def test_delivery(self):
        bot=Planner((10,1))
        a=self.arena()
        cmd,_=bot.plan(a)
        self.assertEqual(cmd["mice"][0]["path"][-1],(4,1))
        a.update(turnNo=4,coins=[])
        a["mice"][0].update(position=[4,1],pocket={"coins":5})
        for turn in (4,5):
            a["turnNo"]=turn
            move,_=bot.plan(a)
            path=move["mice"][0]["path"]
            self.assertLessEqual(len(path),5)
            p=a["mice"][0]["position"]
            for q in path:
                self.assertEqual(distance(p,q),1)
                p=q
            a["mice"][0]["position"]=p
        self.assertEqual(p,(10,1))

    def test_squad(self):
        a=self.arena()
        a["mice"] += [dict(id="b",position=[2,1],speed=5,hp=39,pocket={"cheese":1})]
        move,_=Planner((10,1)).plan(a)
        self.assertEqual(move["mice"][1],{"id":"b","heal":1})
        self.assertNotEqual(move["mice"][0]["path"][-1],(2,1))

    def test_dash(self):
        a=self.arena()
        a["mice"][0]["facing"]="right"
        a["enemy"]=[dict(id="rival",position=[3,1],hp=45,facing="right",seenBy=["a"])]
        move,_=Planner((10,1)).plan(a)
        cmd=move["mice"][0]
        self.assertEqual(cmd["target"],"rival")
        self.assertEqual(cmd["path"],[(2,1),(3,1)])

    def test_reset(self):
        bot=Planner()
        bot.plan(self.arena())
        cmd,_=bot.plan(dict(roundId="next",turnNo=1))
        self.assertEqual(cmd["mice"],[])
        self.assertFalse(bot.floor)

    def test_group_hit_and_armor(self):
        a=self.arena()
        a["cells"].append([3,0])
        a["mice"][0]["facing"]="right"
        a["mice"].append(dict(id="b",position=[3,0],facing="down",hp=100,speed=5))
        enemy=dict(id="rival",position=[3,1],hp=80,facing="right",seenBy=["a","b"])
        a["enemy"]=[enemy]
        move,_=Planner((10,1)).plan(a)
        self.assertEqual([cmd.get("target") for cmd in move["mice"]],["rival","rival"])
        enemy["equipment"]={"armor":1}
        move,_=Planner((10,1)).plan(a)
        self.assertFalse(any("target" in cmd for cmd in move["mice"]))

    def test_restore_trap_from_server_result(self):
        a=self.arena()
        bot=Planner()
        bot.restore(dict(arena=a,status=200,move=dict(mice=[dict(id="a",path=[[2,1],[3,1]])])))
        a.update(turnNo=4,moves=[dict(mouseId="a",steps=1,reason="teleport",position=[8,1])])
        bot.observe(a)
        self.assertEqual(bot.traps,{(2,1):9})
        a.update(turnNo=5,moves=[dict(mouseId="a",reason="trap",steps=1,position=[7,1])],
                 trapEvents=[dict(type="ball",mouseId="a",position=[7,1])])
        bot.observe(a)
        self.assertNotIn((7,1),bot.traps)

    def test_rim_center(self):
        from strategy import estimate_center
        self.assertEqual(estimate_center({(100,50),(20,90)},100),(50,50))

    def test_ball_crossing_on_courier_path(self):
        a=self.arena()
        a["cells"]=[[x,1] for x in range(1,11)]
        a["traps"]=[dict(position=[5,0],type="ball",active=True,facing="down")]
        a["mice"][0]["pocket"]={"coins":5}
        cmd=Planner((9,1)).plan(a)[0]["mice"][0]
        self.assertNotIn((5,1),cmd.get("path",[]))

    def test_benchmark_failed_delivery(self):
        from benchmark import trial
        self.assertGreater(trial(4)[0],15)

    def test_stranded_recall_keeps_cargo(self):
        for coins,expected in [(0,True),(1,False)]:
            a=self.arena()
            a["mice"][0]["pocket"]={"coins":coins}
            b=Planner((150,150))
            for t in range(26):
                a["turnNo"]=t
                move,_=b.plan(a,300)
            self.assertEqual(bool(move.get("recall")),expected)

    def test_round_geometry_transfer(self):
        bot=Planner()
        bot.reset("previous")
        bot.spawns={(877,587),(737,115),(125,162)}
        bot.floor.update(bot.spawns)
        bot.reset("next")
        self.assertFalse(bot.floor)
        bot.spawns.add((125,162))
        self.assertEqual(bot.current_center(162),(455,455))
        bot.spawns={(10,10)}
        self.assertEqual(bot.current_center(20),(10,10))

    def test_ball_memory_and_disconfirmation(self):
        a=self.arena()
        a["cells"]=[[x,1] for x in range(25)]
        a["traps"]=[dict(type="ball",position=[1,1],facing="right",active=True)]
        b=Planner()
        b.observe(a)
        a.update(turnNo=4,cells=[[0,1]],traps=[])
        b.observe(a)
        self.assertIn(((7,1),(1,0)),b.ball_tracks)
        a.update(turnNo=5,cells=[[13,1]])
        b.observe(a)
        self.assertFalse(b.ball_tracks)

    def test_exit_search_skips_disproved_cell(self):
        bot=Planner()
        a=self.arena()
        bot.observe(a)
        bot.visits[(5,1)]=1
        self.assertIn(bot.exit_target((5,1)),[(4,1),(6,1)])

    def test_courier_heals_above_fifty(self):
        a=self.arena()
        a["mice"][0].update(hp=75,pocket={"cheese":1,"coins":4})
        move,_=Planner((50,50)).plan(a)
        self.assertEqual(move["mice"][0].get("heal"),1)

    def test_bag_contents_expire_in_fog(self):
        a=self.arena()
        a["bags"]=[{"position":[8,1],"coins":3,"cap":1}]
        bot=Planner()
        bot.observe(a)
        self.assertEqual(bot.items[(8,1)]["coins"],3)
        self.assertEqual(bot.items[(8,1)]["caps"],1)
        self.assertEqual(bot.items[(8,1)]["bags"],0)
        a.update(turnNo=34,cells=[],bags=[])
        bot.observe(a)
        self.assertEqual(bot.items[(8,1)],{"caps":1})
        self.assertEqual(bot.items[(4,1)]["coins"],3)
        a["turnNo"]=84
        bot.observe(a)
        self.assertNotIn((8,1),bot.items)

    def test_critical_courier_routes_to_nearby_cheese(self):
        a=self.arena()
        a["cheese"]=[[3,1]]
        a["mice"][0].update(hp=25,pocket={"cheese":0,"coins":5})
        move,_=Planner((50,50)).plan(a)
        self.assertEqual(move["mice"][0]["path"][-1],(3,1))

    def test_move_cannot_end_on_visible_enemy(self):
        a=self.arena()
        a["enemy"]=[dict(id="rival",position=[4,1],hp=100,facing="left",seenBy=["a"])]
        move,_=Planner((50,50)).plan(a)
        self.assertNotEqual((move["mice"][0].get("path") or [None])[-1],(4,1))

    def test_move_leaves_repeated_stop(self):
        a=self.arena()
        bot=Planner((50,50))
        for turn in range(10):
            a["turnNo"]=turn
            a["mice"][0]["position"]=[4,1] if turn%2==0 else [1,1]
            bot.observe(a)
        a["turnNo"]=10
        action=bot.plan(a)[0]["mice"][0]
        self.assertEqual(action["path"][-1],(6,1))

    def test_scouts_cover_different_corridors(self):
        cells={(x,0) for x in range(-12,13)} | {(0,y) for y in range(-12,13)}
        a=dict(roundId="cross",turnNo=1,cells=sorted(cells),walls=[],
               mice=[dict(id="a",position=(0,1),hp=100,speed=5),
                     dict(id="b",position=(0,2),hp=100,speed=5)])
        commands=Planner((30,30)).plan(a)[0]["mice"]
        self.assertTrue(all(c.get("path") for c in commands))
        self.assertFalse(set(commands[0]["path"]) & set(commands[1]["path"]))

    def test_map_dimensions_anchor_first_turn(self):
        a=self.arena()
        a["size"]=[911,911]
        bot=Planner()
        move,notes=bot.plan(a)
        self.assertEqual(notes[0]["center"],(455,455))
        del a["size"]
        a["turnNo"]+=1
        self.assertEqual(bot.plan(a)[1][0]["center"],(455,455))
        self.assertEqual(Planner((20,30)).plan(a)[1][0]["center"],(20,30))

    def test_injured_courier_prefers_traveled_route(self):
        a=self.arena()
        a["coins"]=[]
        a["mice"][0].update(position=[4,1],hp=25,pocket={"coins":4})
        a["cells"] += [[4,0],[4,-1],[5,-1],[6,-1]]
        a["walls"]=[p for p in a["walls"] if p!=[4,0]]
        bot=Planner((50,1))
        bot.observe(a)
        bot.safe_steps.update((x,1) for x in range(5,12))
        path=bot.plan(a)[0]["mice"][0]["path"]
        self.assertEqual(path[0],(5,1))

    def test_ball_lane_extends_only_along_known_corridor(self):
        a=self.arena()
        a["cells"]=[[x,1] for x in range(20) if x!=12]
        a["walls"].append([12,1])
        a["traps"]=[dict(type="ball",position=[1,1],facing="right",active=True)]
        b=Planner()
        b.observe(a)
        self.assertIn((11,1),b.ball_lanes)
        self.assertNotIn((13,1),b.ball_lanes)
        self.assertNotIn((11,1),b.ball_forecast(a["turnNo"]))

    def test_courier_uses_two_cheese_to_survive_ball_hit(self):
        a=self.arena()
        a["mice"][0].update(hp=25,pocket={"cheese":2,"coins":4})
        move,_=Planner((50,50)).plan(a)
        self.assertEqual(move["mice"][0]["heal"],2)

    def test_one_cheese_courier_leaves_visible_sweep_before_healing(self):
        a=self.arena()
        a["mice"][0].update(hp=25,pocket={"cheese":1,"coins":4})
        a["traps"]=[dict(type="ball",position=[1,1],facing="right")]
        a["walls"].remove([1,2])
        a["cells"].append([1,2])
        bot=Planner((50,50),combat=True,cohesion=True)
        move,_=bot.plan(a)
        self.assertEqual(move["mice"][0]["path"],[(1,2)])
        a.update(turnNo=4,traps=[])
        a["mice"][0]["position"]=[1,2]
        self.assertEqual(bot.plan(a)[0]["mice"][0]["heal"],1)

    def test_ball_escape_does_not_enter_known_hatch(self):
        a=self.arena()
        a["mice"][0].update(hp=25,pocket={"cheese":1,"coins":4})
        a["traps"]=[dict(type="ball",position=[0,1],facing="right")]
        a["walls"].remove([1,2])
        a["cells"].append([1,2])
        bot=Planner((50,50))
        bot.observe(a)
        bot.traps[(1,2)]=3
        a["turnNo"]=4
        self.assertEqual(bot.plan(a)[0]["mice"][0]["heal"],1)

    def test_hidden_hit_near_center_requires_consecutive_observations(self):
        for gap in (1,2):
            a=self.arena()
            a.update(cells=[[428,421],[428,420],[427,420]],walls=[],coins=[])
            a["mice"][0].update(position=[428,421],speed=10,pocket={"cheese":1,"coins":7})
            bot=Planner((411,411))
            bot.observe(a)
            a["turnNo"]+=gap
            a["mice"][0]["hp"]=25
            cmd=bot.plan(a)[0]["mice"][0]
            if gap==1:
                self.assertEqual(cmd["path"],[(428,420),(427,420)])
            else:
                self.assertEqual(cmd["heal"],1)

    def test_respawn_sample_excludes_group_movement(self):
        a=self.arena()
        a["mice"]=[dict(id=str(i),position=[i+1,1],hp=100,facing="up") for i in range(5)]
        bot=Planner()
        bot.observe(a)
        a["turnNo"]+=1
        for mouse in a["mice"]:
            mouse["position"][0]+=3
        bot.observe(a)
        self.assertEqual(bot.spawns,{(3,1)})

    def test_carriers_share_remote_exit_goal(self):
        a=self.arena()
        a["coins"]=[]
        a["mice"][0]["pocket"]={"coins":5}
        a["mice"].append(dict(id="b",position=[2,1],speed=5,hp=100,pocket={"coins":5}))
        move,notes=Planner((10,1)).plan(a)
        self.assertEqual([n["goal"] for n in notes],[(10,1),(10,1)])
        self.assertEqual(len({c["path"][-1] for c in move["mice"]}),2)

    def test_exit_distances_respect_directed_spawn_boundary(self):
        a=self.arena()
        b=Planner((7,1))
        b.observe(a)
        b.blocked.add(((5,1),(6,1)))
        distances=b.distances_to_exit((7,1))
        self.assertNotIn((5,1),distances)
        self.assertEqual(distances[(6,1)],1)

    def test_round_clock_updates_budget_and_resets(self):
        from bot import RoundClock

        clock=RoundClock()
        for turn,deadline in enumerate((101.0,102.2,103.4,104.6),start=5):
            clock.observe(("round-1",turn),deadline)
        self.assertTrue(clock.sync({"now":"2026-12-11T00:00:00.000000000Z",
                                     "rounds":[{"status":"active","endAt":"2026-12-11T00:00:12Z"}]},104))
        self.assertEqual(clock.remaining(8,900,104.6),10)
        clock.observe(("round-2",0),120)
        self.assertEqual(clock.remaining(0,900,120),900)

    def test_hidden_ball_may_reverse_through_last_position(self):
        a=self.arena()
        a["cells"]=[[x,1] for x in range(25)]
        a["traps"]=[dict(type="ball",position=[8,1],facing="left",active=True)]
        b=Planner()
        b.observe(a)
        a.update(turnNo=4,cells=[[0,1]],traps=[])
        b.observe(a)
        forecast=b.ball_forecast(4)
        self.assertEqual(forecast[(9,1)],24)
        self.assertEqual(forecast[(2,1)],32)
        a["turnNo"]=5
        b.observe(a)
        self.assertNotIn((9,1),b.ball_forecast(5))

    def test_scout_checks_nearby_unopened_bag(self):
        a=self.arena()
        a.update(coins=[],bags=[{"position":[1,1]}])
        a["mice"][0]["position"]=[2,1]
        bot=Planner((50,1))
        cmd,_=bot.plan(a)
        self.assertEqual(cmd["mice"][0]["path"],[(1,1)])
        a["turnNo"]+=1
        a["mice"][0]["position"]=[1,1]
        bot.observe(a)
        a["turnNo"]+=1
        a["mice"][0]["position"]=[2,1]
        cmd,_=bot.plan(a)
        self.assertNotEqual(cmd["mice"][0]["path"][-1],(1,1))

    def test_delivery_search_can_reach_beyond_local_search(self):
        side=71
        a=self.arena()
        a["cells"]=[[x,y] for x in range(side) for y in range(side)]
        a["walls"]=[]
        a["coins"]=[]
        a["mice"][0].update(position=[0,0],pocket={"coins":5})
        move,notes=Planner((70,70)).plan(a)
        self.assertEqual(notes[0]["reason"],"выход")
        self.assertEqual(len(move["mice"][0]["path"]),5)

    def test_outer_arena_prefers_inward_frontier(self):
        x,y=426,800
        floor={(x,n) for n in range(y-4,y+2)} | {(n,y) for n in range(x-18,x+2)}
        walls={(a+i,b+j) for a,b in floor for i,j in ((-1,0),(1,0),(0,1),(0,-1))
               if (a+i,b+j) not in floor}
        walls.difference_update({(x,y-5),(x-19,y)})
        a=dict(roundId="rim",turnNo=3,size=(823,823),cells=sorted(floor),walls=sorted(walls),
               mice=[dict(id="scout",position=[x,y],speed=5,hp=100)])
        action=Planner().plan(a)[0]["mice"][0]
        self.assertEqual(action["path"][0],(x,y-1))

    def test_lead_scout_probes_center_before_collecting_loot(self):
        center=(411,411)
        floor={(x,411) for x in range(405,411)}
        floor.update({(405,410),(405,409),(405,412)})
        walls={(x+dx,y+dy) for x,y in floor for dx,dy in ((-1,0),(1,0),(0,-1),(0,1))
               if (x+dx,y+dy) not in floor and (x+dx,y+dy)!=center}
        arena=dict(roundId="rim",turnNo=3,size=(823,823),cells=sorted(floor),
                   walls=sorted(walls),coins=[(405,410)],
                   mice=[dict(id=str(i),position=position,speed=8,hp=100)
                         for i,position in enumerate(((406,411),(405,409),(405,412)))])
        for visible in (False,True):
            with self.subTest(visible=visible):
                arena["cells"]=sorted(floor | ({center} if visible else set()))
                move,notes=Planner().plan(arena)
                self.assertEqual(notes[0]["reason"],"выход")
                self.assertEqual(move["mice"][0]["path"][-1],center)

    def test_courier_uses_reachable_exit_before_loot_detour(self):
        arena=self.arena()
        arena["size"]=[823,823]
        arena["mice"][0]["pocket"]={"coins":1}
        arena["coins"]=[[2,1]]*4
        move,notes=Planner((4,1)).plan(arena)
        self.assertEqual(notes[0]["reason"],"выход")
        self.assertEqual(move["mice"][0]["path"][-1],(4,1))

    def test_last_turn_exit_beats_healing(self):
        a=self.arena()
        a["mice"][0].update(hp=25,pocket={"cheese":1,"coins":4})
        move,notes=Planner((5,1),combat=True,cohesion=True).plan(a,remaining=1)
        self.assertEqual(move["mice"][0]["path"][-1],(5,1))
        self.assertEqual(notes[0]["reason"],"выход")

    def test_injured_courier_only_skips_heal_on_verified_approach(self):
        for verified in (False,True):
            a=self.arena()
            a["mice"][0].update(hp=25,pocket={"cheese":1,"coins":4})
            bot=Planner((4,1))
            bot.observe(a)
            if verified:
                bot.safe_steps.update([(2,1),(3,1)])
            a["turnNo"]+=1
            cmd=bot.plan(a,remaining=30)[0]["mice"][0]
            if verified:
                self.assertEqual(cmd["path"][-1],(4,1))
            else:
                self.assertEqual(cmd["heal"],1)

    def test_finish_respects_traps_and_squad_reservations(self):
        a=self.arena()
        a["mice"][0].update(hp=25,pocket={"cheese":1,"coins":4})
        a["trapEvents"]=[dict(type="hatch",position=[3,1])]
        bot=Planner((4,1))
        bot.observe(a)
        a.update(turnNo=10,trapEvents=[])
        self.assertEqual(bot.plan(a,remaining=1)[0]["mice"][0]["heal"],1)
        a["mice"].append(dict(id="b",position=[6,1],hp=25,pocket={"cheese":1,"coins":2}))
        move,_=Planner((4,1)).plan(a,remaining=1)
        self.assertEqual(move["mice"][0]["path"][-1],(4,1))
        self.assertEqual(move["mice"][1]["heal"],1)

    def test_collision_memory_records_and_expires_endpoint(self):
        a=self.arena()
        bot=Planner((50,1))
        action=bot.plan(a)[0]["mice"][0]
        self.assertEqual(action["path"][-1],(4,1))
        a.update(turnNo=4,moves=[dict(mouseId="a",steps=2,position=[3,1],reason="collision")])
        a["mice"][0]["position"]=[3,1]
        bot.observe(a)
        self.assertEqual(bot.contested,{(4,1):7})
        a.update(turnNo=8,moves=[])
        bot.observe(a)
        self.assertFalse(bot.contested)

    def test_lethal_dash_prioritizes_enemy_carrying_coins(self):
        a=self.arena()
        a["mice"][0]["facing"]="right"
        a["enemy"]=[
            dict(id="empty",position=[4,1],hp=20,facing="right",seenBy=["a"]),
            dict(id="laden",position=[6,1],hp=20,facing="right",seenBy=["a"],pocket={"coins":4}),
        ]
        move,_=Planner((50,1)).plan(a)
        self.assertEqual(move["mice"][0]["target"],"laden")

    def test_carrier_turns_to_survive_adjacent_rear_strike(self):
        a=self.arena()
        a["mice"][0].update(position=[4,1],hp=30,facing="right",pocket={"coins":3})
        a["enemy"]=[dict(id="rival",position=[2,1],hp=100,facing="right")]
        action=Planner((10,1)).plan(a)[0]["mice"][0]
        self.assertEqual(action,{"id":"a","facing":"left"})
        a["enemy"][0]["dashCooldown"]=1
        action=Planner((10,1)).plan(a)[0]["mice"][0]
        self.assertTrue(action.get("path"))

    def test_scout_penalizes_repeating_intermediate_steps(self):
        from collections import deque

        a=self.arena()
        a["coins"]=[]
        a["mice"][0]["position"]=[5,1]
        bot=Planner((50,1))
        bot.observe(a)
        bot.recent_steps["a"]=deque([(x,1) for x in range(6,12)]*4,maxlen=65)
        action=bot.plan(a)[0]["mice"][0]
        self.assertEqual(action["path"][0],(4,1))

    def test_detour_rejoins_route_without_crossing_ball(self):
        a=self.arena()
        a["cells"] += [[2,0],[3,0],[4,0]]
        a["walls"]=[p for p in a["walls"] if p not in [[2,0],[3,0],[4,0]]]
        bot=Planner()
        bot.observe(a)
        desired=[(2,1),(3,1),(4,1),(5,1)]
        path=bot.rejoin_route((1,1),desired,5,{(3,1)},set())
        self.assertEqual(path,[(2,1),(2,0),(3,0),(4,0),(4,1)])

    def test_carrier_can_finish_enemy_when_delivery_is_out_of_range(self):
        a=self.arena()
        a["mice"][0].update(facing="right",pocket={"coins":3})
        a["enemy"]=[dict(id="rival",position=[3,1],hp=20,facing="right",seenBy=["a"])]
        late=Planner((150,150)).plan(a,remaining=10)[0]["mice"][0]
        early=Planner((150,150)).plan(a,remaining=300)[0]["mice"][0]
        self.assertEqual(late.get("target"),"rival")
        self.assertNotIn("target",early)

    def test_scout_never_probes_outside_known_map(self):
        a=dict(roundId="edge",turnNo=1,size=[8,8],cells=[[0,0]],walls=[[1,0],[0,1]],
               mice=[dict(id="a",position=[0,0],hp=100,speed=5)])
        command=Planner().plan(a)[0]["mice"][0]
        self.assertNotIn("path",command)

    def test_teleport_before_first_step_is_learned(self):
        a=self.arena()
        bot=Planner((50,1))
        bot.plan(a)
        a.update(turnNo=4,moves=[dict(mouseId="a",steps=0,reason="teleport",position=[8,1])])
        a["mice"][0]["position"]=[8,1]
        bot.observe(a)
        self.assertIn((1,1),bot.traps)
        self.assertNotIn((8,1),bot.traps)

    def test_inactive_hatch_is_not_recorded_as_safe_floor(self):
        a=self.arena()
        bot=Planner((50,1))
        bot.observe(a)
        bot.traps[(2,1)]=8
        bot.previous={"a":(3,[(2,1),(3,1)])}
        a.update(turnNo=4,moves=[dict(mouseId="a",action="move",steps=2,position=[3,1])])
        bot.observe(a)
        self.assertNotIn((2,1),bot.safe_steps)
        self.assertIn((3,1),bot.safe_steps)

    def test_respawn_keeps_map_but_clears_old_goals(self):
        a=self.arena()
        bot=Planner((50,1))
        bot.plan(a)
        self.assertIn("a",bot.targets)
        self.assertIn((9,1),bot.floor)
        bot.observe(dict(roundId=a["roundId"],turnNo=4,mice=[]))
        a.update(turnNo=9,cells=[],walls=[])
        a["mice"][0]["position"]=[2,1]
        bot.observe(a)
        self.assertNotIn("a",bot.targets)
        self.assertEqual(list(bot.recent_positions["a"]),[(2,1)])
        self.assertIn((9,1),bot.floor)

    def test_combat_mode_can_open_with_safe_rear_strike(self):
        a=self.arena()
        a["mice"][0]["facing"]="right"
        enemy=dict(id="rival",position=[3,1],hp=100,facing="right",dashCooldown=2,seenBy=["a"])
        a["enemy"]=[enemy]
        action=Planner((50,1),combat=True).plan(a)[0]["mice"][0]
        self.assertEqual(action.get("target"),"rival")
        self.assertNotIn("target",Planner((50,1)).plan(a)[0]["mice"][0])
        enemy["pocket"]={"cheese":1}
        self.assertNotIn("target",Planner((50,1),combat=True).plan(a)[0]["mice"][0])

    def test_combat_mode_can_face_a_recovering_enemy(self):
        a=self.arena()
        a["mice"][0]["facing"]="up"
        enemy=dict(id="rival",position=[3,1],hp=100,facing="right",dashCooldown=3)
        a["enemy"]=[enemy]
        move,_=Planner((50,1),combat=True).plan(a)
        self.assertEqual(move["mice"][0],{"id":"a","facing":"right"})
        enemy["dashCooldown"]=0
        move,_=Planner((50,1),combat=True).plan(a)
        self.assertNotEqual(move["mice"][0],{"id":"a","facing":"right"})

    def test_equipped_carrier_avoids_active_teleporter(self):
        a=self.arena()
        a["coins"]=[]
        a["mice"][0].update(pocket={"coins":5},equipment={"cap":1})
        bot=Planner((10,1))
        bot.observe(a)
        bot.traps[(2,1)]=3
        bot.teleports.add((2,1))
        move,_=bot.plan(a)
        self.assertNotIn((2,1),move["mice"][0].get("path",[]))

    def test_zero_step_collision_tries_another_start(self):
        a=self.arena()
        a["mice"][0]["position"]=[2,1]
        bot=Planner((50,1))
        bot.plan(a)
        a.update(turnNo=4,moves=[dict(mouseId="a",steps=0,position=[2,1],reason="collision")])
        action=bot.plan(a)[0]["mice"][0]
        self.assertNotEqual((action.get("path") or [None])[0],(3,1))

    def test_remembers_coins_in_visible_bag_after_confirmed_death(self):
        a=self.arena()
        a["mice"][0]["pocket"]={"coins":4}
        bot=Planner()
        bot.observe(a)
        a.update(turnNo=4,mice=[],bags=[{"position":[2,1]}],
                 moves=[dict(mouseId="a",position=[2,1],alive=False,reason="trap")])
        bot.observe(a)
        self.assertEqual(bot.dropped_cargo[(2,1)],(4,10))
        a.update(turnNo=5,bags=[],moves=[])
        bot.observe(a)
        self.assertFalse(bot.dropped_cargo)

    def test_combat_scout_forgets_hidden_opponents_after_two_turns(self):
        a=self.arena()
        a["enemy"]=[dict(id="rival",position=[3,1],hp=30,facing="right",dashCooldown=4)]
        b=Planner(combat=True)
        b.observe(a)
        a.update(turnNo=5,enemy=[])
        b.observe(a)
        self.assertIn("rival",b.recent_enemies)
        a["turnNo"]=6
        b.observe(a)
        self.assertFalse(b.recent_enemies)

    def test_seven_mouse_spawn_and_eight_turn_immunity(self):
        a=self.arena()
        a["mice"]=[dict(id=str(i),position=[i+1,1],hp=100,speed=5,facing="right") for i in range(7)]
        a["enemy"]=[dict(id="rival",position=[8,1],hp=20,facing="right",
                         immunityTurns=8,seenBy=[m["id"] for m in a["mice"]])]
        bot=Planner((50,1),combat=True)
        move,_=bot.plan(a)
        self.assertEqual(len(move["mice"]),7)
        self.assertEqual(bot.spawns,{(4,1)})
        self.assertTrue(all("target" not in action for action in move["mice"]))

    def test_long_spawn_immunity_is_preserved_against_empty_target(self):
        a=self.arena()
        a["mice"][0].update(facing="right",immunityTurns=7)
        enemy=dict(id="rival",position=[3,1],hp=20,facing="right",seenBy=["a"])
        a["enemy"]=[enemy]
        action=Planner((50,1)).plan(a)[0]["mice"][0]
        self.assertNotIn("target",action)
        enemy["pocket"]={"coins":3}
        action=Planner((50,1)).plan(a)[0]["mice"][0]
        self.assertEqual(action.get("target"),"rival")

    def test_base_eight_speed_can_dash_eleven_steps(self):
        a=self.arena()
        a["cells"]=[[x,1] for x in range(20)]
        a["mice"][0].update(position=[1,1],speed=8,facing="right")
        a["enemy"]=[dict(id="rival",position=[13,1],hp=20,facing="right",seenBy=["a"])]
        action=Planner((50,1)).plan(a)[0]["mice"][0]
        self.assertEqual(action.get("target"),"rival")
        self.assertEqual(len(action["path"]),12)

    def test_observed_ball_cell_excludes_stationary_trap(self):
        a=self.arena()
        a["traps"]=[dict(position=[2,1],type="ball",facing="right",active=True)]
        bot=Planner()
        bot.observe(a)
        self.assertIn((2,1),bot.safe_steps)
        self.assertNotIn((3,1),bot.safe_steps)

    def test_generic_trap_result_on_observed_ball_cell_does_not_invent_hatch(self):
        a=self.arena()
        bot=Planner()
        bot.observe(a)
        bot.traps[(2,1)]=6
        bot.previous["a"]=(a["turnNo"],[(2,1)])
        a.update(turnNo=a["turnNo"]+1,traps=[dict(type="ball",position=[2,1],facing="right")],
                 moves=[dict(mouseId="a",action="move",reason="trap",steps=1,position=[2,1])])
        bot.observe(a)
        self.assertNotIn((2,1),bot.traps)
        self.assertIn((2,1),bot.safe_steps)

    def test_injured_full_courier_measures_cheese_detour_in_steps(self):
        floor=[(x,10) for x in range(1,33)]
        walls=[(x,y) for x in range(1,33) for y in (9,11)]
        arena=dict(roundId="supplies",turnNo=3,cells=floor,walls=walls,
                   cheese=[(28,10)],mice=[dict(id="m",hp=20,speed=8,position=(5,10),
                                               pocket={"coins":5,"cheese":0})])
        move,notes=Planner((0,10)).plan(arena)
        self.assertEqual(notes[0]["goal"],(28,10))
        self.assertEqual(move["mice"][0]["path"][0],(6,10))

    def test_bag_remembers_leftover_coins_until_another_mouse_stops(self):
        a=self.arena()
        a.update(coins=[],bags=[dict(position=[1,1],coins=2)])
        bot=Planner()
        bot.observe(a)
        a["mice"][0]["position"]=[2,1]
        a.update(turnNo=4,bags=[dict(position=[1,1],coins=0)])
        bot.observe(a)
        self.assertEqual(bot.items[1,1]["coins"],2)
        a.update(turnNo=5,enemy=[dict(position=[1,1])])
        bot.observe(a)
        self.assertEqual(bot.items[1,1]["coins"],0)

    def test_move_does_not_stop_on_trap_about_to_reactivate(self):
        arena=self.arena()
        bot=Planner((50,1))
        bot.observe(arena)
        arena.update(turnNo=4)
        bot.traps[(4,1)]=5
        move,_=bot.plan(arena)
        self.assertNotEqual(move["mice"][0]["path"][-1],(4,1))

    def test_followup_squad_joins_connected_rim_route(self):
        arena=dict(roundId="rim",turnNo=5,size=(823,823),walls=[],
                   cells=[(x,411) for x in range(90,401)]+[(100,412),(411,411)],
                   mice=[dict(id="new",hp=100,speed=8,position=(100,412))])
        planner=Planner(reuse_route=True)
        planner.observe(dict(arena,turnNo=1,mice=[dict(id="old",position=(400,411))]))
        planner.safe_steps.update({(400,411),(411,411)})
        planner.observe(dict(arena,turnNo=4,mice=[]))
        _,notes=planner.plan(arena)
        self.assertEqual(planner.expeditions,2)
        self.assertEqual(notes[0]["routeEntrance"],None)
        arena.update(turnNo=6,cells=arena["cells"]+[(100,415)],
                     mice=[dict(id="new",hp=100,speed=8,position=(100,415))])
        _,notes=planner.plan(arena)
        self.assertEqual(notes[0]["routeEntrance"],(100,412))
        arena.update(turnNo=7,cells=arena["cells"]+[(730,411)],
                     mice=[dict(id="new",hp=100,speed=8,position=(730,411))])
        _,notes=planner.plan(arena)
        self.assertIsNone(notes[0]["routeEntrance"])

    def test_followup_squad_advances_along_already_mapped_corridor(self):
        floor=[(x,411) for x in range(90,401)]
        walls=[(x,y) for x,_ in floor for y in (410,412)]+[(89,411),(401,411)]
        arena=dict(roundId="rim",turnNo=3,size=(823,823),walls=walls,cells=floor,
                   mice=[dict(id="new",hp=100,speed=8,position=(100,411))])
        planner=Planner(reuse_route=True)
        planner.observe(dict(arena,turnNo=1,mice=[dict(id="old",position=(400,411))]))
        planner.safe_steps.add((400,411))
        planner.observe(dict(arena,turnNo=2,mice=[]))
        move,notes=planner.plan(arena)
        self.assertEqual(notes[0]["routeRemaining"],300)
        self.assertEqual(move["mice"][0]["path"],[(x,411) for x in range(101,109)])

    def test_stranded_injured_mouse_waits_for_nearby_cheese_before_recall(self):
        arena=dict(roundId="rim",turnNo=3,size=(823,823),cells=[(101,411),(102,411)],
                   mice=[dict(id="m",hp=50,speed=8,position=(101,411))])
        planner=Planner(reuse_route=True)
        planner.plan(arena)
        arena.update(turnNo=17,cheese=[(102,411)])
        self.assertFalse(planner.plan(arena)[0].get("recall"))
        arena.update(turnNo=18,cheese=[])
        self.assertTrue(planner.plan(arena)[0]["recall"])

    def test_respawn_prefers_nearby_approach_over_deeper_distant_route(self):
        floor=[(x,411) for x in range(90,401)]+[(x,411) for x in range(440,750)]
        arena=dict(roundId="rim",turnNo=3,size=(823,823),walls=[],cells=floor,
                   mice=[dict(id="new",hp=100,speed=8,position=(730,415))])
        planner=Planner(reuse_route=True)
        planner.observe(dict(arena,turnNo=1,mice=[dict(id="old",position=(400,411))]))
        planner.safe_steps.update({(400,411),(440,411)})
        planner.observe(dict(arena,turnNo=2,mice=[]))
        _,notes=planner.plan(arena)
        self.assertEqual(notes[0]["routeEntrance"],(730,411))

    def test_respawn_is_detected_when_api_skips_empty_snapshot(self):
        arena=self.arena()
        planner=Planner(reuse_route=True)
        planner.observe(arena)
        arena.update(turnNo=9,mice=[dict(id="new",position=[1,1],hp=100)])
        planner.observe(arena)
        self.assertEqual(planner.expeditions,2)
        arena.update(turnNo=10)
        planner.observe(arena)
        self.assertEqual(planner.expeditions,2)
