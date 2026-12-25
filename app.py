"""Piraten Battle Royale - Online-Server (aiohttp + WebSocket)"""
import asyncio, itertools, json, math, os, random, time
from aiohttp import web

WORLD, MAX_PLAYERS, TICK = 6000, 4, 0.05
LOOT = ["balls", "balls", "rockets", "bombs", "cannon", "sail", "hull", "repair"]
C = WORLD / 2
G, humans, ROOMS = {}, {}, {}     # G/humans zeigen immer auf die gerade bearbeitete Lobby
HOST_KEY = os.environ.get("HOST_KEY", "")   # auf Render setzen, nie in den Code schreiben
BOTNAMES = ["Anne", "Jack", "Mary", "Barbossa", "Flint", "Silver", "Kidd", "Bonny", "Drake", "Morgan", "Teach", "Roberts"]
IDS = itertools.count()


def dist(a, b):
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def point():
    return {"x": random.uniform(200, WORLD - 200), "y": random.uniform(200, WORLD - 200)}


def new_ship(pid=None, name=None, near=None, team=None):
    while True:
        p = point()
        if near:        # Partner startet daneben
            p = {k: max(40, min(WORLD - 40, near[k] + random.uniform(-200, 200))) for k in ("x", "y")}
        if all(dist(p, i) > i["r"] + 60 for i in G["islands"]):
            break
    sid = next(IDS)
    name = name or "Bot " + BOTNAMES[sid % len(BOTNAMES)]
    return dict(p, id=sid, team=sid if team is None else team, php=100, scd=0, sw=0, pid=pid, name=name, a=random.uniform(0, 6.28), v=0, hp=300, max=300,
                cannon=1, sail=1, hull=1, balls=40, rockets=2, bombs=2, cd=0,
                cap=None, goal=point(), msg="Such dir eine Insel und loote!")


def new_round():
    islands = []
    while len(islands) < 34:
        i = dict(point(), r=random.randint(110, 200))
        if all(dist(i, o) > i["r"] + o["r"] + 130 for o in islands):
            i["boxes"] = [[i["x"] + random.uniform(-.5, .5) * i["r"],
                           i["y"] + random.uniform(-.5, .5) * i["r"], random.choice(LOOT)] for _ in range(3)]
            islands.append(i)
    G.update(islands=islands, shots=[], loot=[], zone=WORLD * .75, time=0, over=0, winner="", tn={})
    players = [(pid, h) for pid, h in humans.items() if h["ok"]]
    ships = G["ships"] = []
    if not G["duo"]:
        ships += [new_ship(pid, h["name"]) for pid, h in players]
        for _ in range(G["bots"]):
            ships.append(new_ship())
        return
    teams = []                      # je 2 Spieler mit gleicher Teamnummer
    for n in sorted({h["pick"] for _, h in players}):
        group = [p for p in players if p[1]["pick"] == n]
        teams += [group[j:j + 2] for j in range(0, len(group), 2)]
    bots = G["bots"]
    for group in teams:
        first = new_ship(group[0][0], group[0][1]["name"])
        ships.append(first)
        if len(group) == 2:
            ships.append(new_ship(group[1][0], group[1][1]["name"], first, first["team"]))
        else:                       # ohne Partner: ein Bot hilft
            ships.append(new_ship(near=first, team=first["team"]))
            bots -= 1
        for pid, h in group:
            h["t"] = first["team"]
    if len(teams) == 1:
        bots = max(bots, 2)         # es braucht Gegner
    bots = max(0, bots) + max(0, bots) % 2      # immer volle 2er-Teams
    mate = None
    for _ in range(bots):
        s = new_ship(near=mate, team=mate and mate["team"])
        ships.append(s)
        mate = None if mate else s


def fire(s, kind, tx, ty):
    a = math.atan2(ty - s["y"], tx - s["x"])
    if kind == "bomb":
        if s["bombs"] > 0:
            s["bombs"] -= 1
            G["shots"].append(dict(id=next(IDS), k="bomb", x=s["x"] - math.cos(s["a"]) * 45,
                                   y=s["y"] - math.sin(s["a"]) * 45, a=0, v=0,
                                   o=s, life=25, age=0, dmg=40))
        return
    ammo = "balls" if kind == "ball" else "rockets"
    if s["cd"] > 0 or s[ammo] <= 0:
        return
    s[ammo] -= 1
    s["cd"] = .8 if kind == "ball" else 1
    n = s["cannon"] if kind == "ball" else 1
    for j in range(n):
        d = a + (j - (n - 1) / 2) * .12
        G["shots"].append(dict(id=next(IDS), k=kind, x=s["x"] + math.cos(d) * 30, y=s["y"] + math.sin(d) * 30,
                               a=d, v=520 if kind == "ball" else 340, o=s, age=0,
                               life=1.1 if kind == "ball" else 3, dmg=9 if kind == "ball" else 30))


def give_loot(s, k=None):
    k = k or random.choice(LOOT)
    if k in ("balls", "rockets", "bombs"):
        n = 20 if k == "balls" else 3
        s[k] += n
        s["msg"] = f"+{n} " + {"balls": "Kugeln", "rockets": "Raketen", "bombs": "Bomben"}[k]
    elif k in ("cannon", "sail", "hull") and s[k] < 4:
        s[k] += 1
        if k == "hull":
            s["max"] += 105
            s["hp"] += 105
        s["msg"] = {"cannon": "Kanonen", "sail": "Segel", "hull": "Rumpf"}[k] + f" Stufe {s[k]}!"
    else:
        s["hp"] = min(s["max"], s["hp"] + 120)
        s["php"] = 100
        s["msg"] = "Schiff repariert"


def interact(s):
    near = [i for i in G["islands"] if dist(s, i) < i["r"] + 70]
    if not near:
        s["msg"] = "Fahr naeher an eine Insel!"
        return
    i = near[0]
    cap = s["cap"]
    if cap is None:
        a = math.atan2(s["y"] - i["y"], s["x"] - i["x"])
        s["cap"] = {"x": i["x"] + math.cos(a) * (i["r"] - 15), "y": i["y"] + math.sin(a) * (i["r"] - 15), "d": a + math.pi}
        s["v"] = 0
        return
    for b in i["boxes"]:
        if math.hypot(cap["x"] - b[0], cap["y"] - b[1]) < 40:
            i["boxes"].remove(b)
            give_loot(s, b[2])
            return
    if dist(cap, s) < 80:
        s["cap"] = None


def enemies(s):
    return [o for o in G["ships"] if o is not s and o["team"] != s["team"]]


def kill(s):
    G["ships"].remove(s)
    G["loot"].append([s["x"], s["y"]])


def swing(s, tx, ty):
    """Schwerthieb an Land: trifft Gegner, die auch an Land sind."""
    c = s["cap"]
    if s["scd"] > 0:
        return
    s["scd"], s["sw"] = .5, .25
    c["d"] = math.atan2(ty - c["y"], tx - c["x"])
    for o in enemies(s):
        t = o["cap"]
        if not t or o.get("god") or math.hypot(t["x"] - c["x"], t["y"] - c["y"]) > 60:
            continue
        a = math.atan2(t["y"] - c["y"], t["x"] - c["x"])
        if abs((a - c["d"] + math.pi) % (2 * math.pi) - math.pi) > 1.6:
            continue
        o["php"] -= 20
        o["msg"] = f"{s['name']} trifft dich mit dem Schwert!"
        if o["php"] <= 0:
            kill(o)
            s["msg"] = f"{o['name']} besiegt!"


def toward(s, goal, dt):
    """Lenkt wie ein Spieler: liefert Ruder (-1..1) und Gas."""
    want = math.atan2(goal["y"] - s["y"], goal["x"] - s["x"])
    ahead = {"x": s["x"] + math.cos(want) * 130, "y": s["y"] + math.sin(want) * 130}
    for i in G["islands"]:      # um Inseln herumfahren
        if dist(ahead, i) < i["r"] + 35 and dist(goal, i) > i["r"] + 60:
            side = math.atan2(i["y"] - s["y"], i["x"] - s["x"])
            left = math.sin(want - side) >= 0
            want = side + (1.45 if left else -1.45)
            break
    diff = (want - s["a"] + math.pi) % (2 * math.pi) - math.pi
    return max(-1, min(1, diff / (1.8 * dt))), 1


def walk(c, goal):
    dx, dy = goal["x"] - c["x"], goal["y"] - c["y"]
    m = max(abs(dx), abs(dy), 1)
    return dx / m, -dy / m


def aim(s, t, speed):
    """Zielt leicht voraus, mit etwas Streuung wie ein Mensch."""
    lead = dist(s, t) / speed
    v = 0 if t["cap"] else t["v"]
    return (t["x"] + math.cos(t["a"]) * v * lead + random.uniform(-22, 22),
            t["y"] + math.sin(t["a"]) * v * lead + random.uniform(-22, 22))


def think(s, dt):
    """Bot-KI: kaempfen, looten, an Land gehen, beim Partner bleiben."""
    foes = enemies(s)
    t = min(foes, key=lambda o: dist(s, o), default=None)
    d = dist(s, t) if t else 9999
    mate = next((o for o in G["ships"] if o is not s and o["team"] == s["team"]), None)
    centre = {"x": C, "y": C}
    c = s["cap"]
    if c:
        here = min(G["islands"], key=lambda i: dist(c, i))
        pirates = [o["cap"] | {"o": o} for o in foes if o["cap"] and dist(o["cap"], here) <= here["r"]]
        if pirates:
            p = min(pirates, key=lambda p: dist(c, p))
            if dist(c, p) < 55:
                if random.random() < 9 * dt:    # Reaktionszeit
                    swing(s, p["x"], p["y"])
                return (0, 0) if dist(c, p) < 40 else walk(c, p)
            return walk(c, p)
        danger = any(not o["cap"] and dist(s, o) < 420 for o in foes) or dist(s, centre) > G["zone"] - 80
        if here["boxes"] and not danger:
            b = min(here["boxes"], key=lambda b: math.hypot(c["x"] - b[0], c["y"] - b[1]))
            if math.hypot(c["x"] - b[0], c["y"] - b[1]) < 30:
                interact(s)
                return 0, 0
            return walk(c, {"x": b[0], "y": b[1]})
        if dist(c, s) < 70:
            interact(s)
            return 0, 0
        return walk(c, s)

    if t:                                       # Waffen, gleiche Regeln wie Spieler
        if d < 540 and s["cd"] <= 0 and random.random() < 7 * dt:
            if s["rockets"] > 0 and (s["balls"] == 0 or random.random() < .2):
                fire(s, "rocket", t["x"], t["y"])
            else:
                fire(s, "ball", *aim(s, t, 520))
        behind = math.cos(math.atan2(t["y"] - s["y"], t["x"] - s["x"]) - s["a"]) < -.5
        if d < 220 and behind and random.random() < 2 * dt:
            fire(s, "bomb", 0, 0)

    if dist(s, centre) > G["zone"] - 150:
        return toward(s, centre, dt)
    armed = s["balls"] + s["rockets"] > 0
    if d < 520 and armed and not t["cap"]:
        a = math.atan2(s["y"] - t["y"], s["x"] - t["x"])
        if s["hp"] < s["max"] * .3 and t["hp"] > s["hp"]:     # fliehen
            return toward(s, {"x": s["x"] + math.cos(a) * 300, "y": s["y"] + math.sin(a) * 300}, dt)
        a += .7 if s["id"] % 2 else -.7                      # umkreisen
        return toward(s, {"x": t["x"] + math.cos(a) * 260, "y": t["y"] + math.sin(a) * 260}, dt)
    if t and d < 500 and t["cap"] and (s["id"] % 2 == 0 or not armed):   # Landgang zum Angriff
        isle = min(G["islands"], key=lambda i: dist(t["cap"], i))
    else:
        isle = None
        lead = mate if mate and (mate["pid"] or mate["id"] < s["id"]) else None
        side = lead and lead["cap"] and min(G["islands"], key=lambda i: dist(lead["cap"], i))
        if side and (side["boxes"] or any(o["cap"] and dist(o["cap"], side) <= side["r"] for o in foes)):
            isle = side                         # dem Partner an Land helfen
        elif lead and dist(s, lead) > 300:
            return toward(s, lead, dt)
        wreck = min(G["loot"], key=lambda l: math.hypot(s["x"] - l[0], s["y"] - l[1]), default=None)
        if not isle and wreck and math.hypot(s["x"] - wreck[0], s["y"] - wreck[1]) < 500:
            return toward(s, {"x": wreck[0], "y": wreck[1]}, dt)
        if not isle:
            full = [i for i in G["islands"] if i["boxes"] and dist(i, centre) < G["zone"] - i["r"]]
            isle = min(full, key=lambda i: dist(lead or s, i), default=None)
    if isle:
        if dist(s, isle) < isle["r"] + 60:
            interact(s)
            return 0, 0
        return toward(s, isle, dt)
    if t:                                       # nichts mehr zu looten: jagen
        return toward(s, t, dt)
    return toward(s, centre, dt)


def hurt(s, amount):
    if s in G["ships"] and not s.get("god"):
        s["hp"] -= amount
        if s["hp"] <= 0:
            kill(s)


def step(dt):
    now = time.time()
    for pid, h in list(humans.items()):
        if now - h["seen"] > 30:        # Verbindung weg: Bot uebernimmt
            del humans[pid]
            for s in G["ships"]:
                if s["pid"] == pid:
                    s.update(pid=None, old=pid, name="Bot", cap=None)
    if not any(h["ok"] for h in humans.values()):
        G["running"] = False
    if not G["running"]:
        return
    if G["over"]:
        if now - G["over"] > 6:       # zurueck in die Lobby
            G["running"] = False
        return
    G["time"] += dt
    if G["time"] > 30:
        G["zone"] = max(300, G["zone"] - 24 * dt)
    for s in list(G["ships"]):
        if s not in G["ships"]:
            continue                # gerade erst besiegt
        s["cd"] -= dt
        s["scd"] -= dt
        s["sw"] = max(0, s["sw"] - dt)
        if not s["cap"]:
            s["php"] = min(100, s["php"] + 5 * dt)
        if s["pid"] is None:
            turn, fwd = think(s, dt)
        else:
            k = humans[s["pid"]]["keys"]
            turn = k.get("d", 0) - k.get("a", 0)
            fwd = k.get("w", 0) - k.get("s", 0)
        if s["cap"]:
            s["v"] = 0
            c = s["cap"]
            c["x"] += turn * 140 * dt
            c["y"] -= fwd * 140 * dt
            i = min(G["islands"], key=lambda i: dist(c, i))
            d = dist(c, i)
            if d > i["r"] - 8:
                c["x"] = i["x"] + (c["x"] - i["x"]) / d * (i["r"] - 8)
                c["y"] = i["y"] + (c["y"] - i["y"]) / d * (i["r"] - 8)
        else:
            s["a"] += turn * 1.8 * dt
            s["v"] = max(-50, min(130 + 30 * s["sail"], s["v"] + fwd * 120 * dt)) * (1 - .3 * dt)
        s["x"] = max(30, min(WORLD - 30, s["x"] + math.cos(s["a"]) * s["v"] * dt))
        s["y"] = max(30, min(WORLD - 30, s["y"] + math.sin(s["a"]) * s["v"] * dt))
        for i in G["islands"]:
            d = dist(s, i)
            if 0 < d < i["r"] + 25:
                s["x"] = i["x"] + (s["x"] - i["x"]) / d * (i["r"] + 25)
                s["y"] = i["y"] + (s["y"] - i["y"]) / d * (i["r"] + 25)
        if math.hypot(s["x"] - C, s["y"] - C) > G["zone"]:
            hurt(s, 12 * dt)
    for b in list(G["shots"]):
        b["age"] += dt
        b["life"] -= dt
        if b["k"] == "rocket":
            targets = [s for s in enemies(b["o"]) if dist(b, s) < 450]
            if targets:
                t = min(targets, key=lambda s: dist(b, s))
                diff = (math.atan2(t["y"] - b["y"], t["x"] - b["x"]) - b["a"] + math.pi) % (2 * math.pi) - math.pi
                b["a"] += max(-2.5 * dt, min(2.5 * dt, diff))
        b["x"] += math.cos(b["a"]) * b["v"] * dt
        b["y"] += math.sin(b["a"]) * b["v"] * dt
        for s in G["ships"]:
            if s is not b["o"] and s["team"] == b["o"]["team"]:
                continue            # kein Friendly Fire
            if b["k"] == "bomb":
                hit = b["age"] > (3 if s is b["o"] else 1) and dist(b, s) < 55
            else:
                hit = s is not b["o"] and dist(b, s) < 26
            if hit:
                hurt(s, b["dmg"])
                b["life"] = 0
                break
        if b["life"] <= 0:
            G["shots"].remove(b)
    for l in list(G["loot"]):
        for s in G["ships"]:
            if not s["cap"] and math.hypot(s["x"] - l[0], s["y"] - l[1]) < 40:
                G["loot"].remove(l)
                give_loot(s)
                break
    alive = [s for s in G["ships"] if s["pid"]]
    one_team = len({s["team"] for s in G["ships"]}) <= 1
    if one_team or not alive:
        G["over"] = now
        G["winner"] = " & ".join(s["name"] for s in G["ships"]) if one_team and G["ships"] else "die Bots"


def use(r):
    global G, humans
    G, humans = r["G"], r["humans"]


def give_ship(pid):
    """Jeder zugelassene Spieler bekommt sein eigenes Schiff, auch mitten in der Runde."""
    if not G["running"] or G["over"] or any(s["pid"] == pid for s in G["ships"]):
        return
    old = next((s for s in G["ships"] if s.get("old") == pid), None)   # nach Verbindungsabbruch
    if old:
        old.update(pid=pid, name=humans[pid]["name"], old=None)
        humans[pid]["t"] = old["team"]
    elif pid not in G["had"]:                                          # Versenkte bleiben draussen
        h, mate = humans[pid], None
        if G["duo"]:                # Partner mit gleicher Teamnummer, der noch allein ist
            for s in G["ships"]:
                if s["pid"] in humans and humans[s["pid"]]["pick"] == h["pick"] and \
                        sum(bool(o["pid"]) for o in G["ships"] if o["team"] == s["team"]) == 1:
                    mate = s
                    G["ships"] = [o for o in G["ships"] if o["pid"] or o["team"] != s["team"]]
                    break
        s = new_ship(pid, h["name"], mate, mate and mate["team"])
        h["t"] = s["team"]
        G["ships"].append(s)
        if G["duo"] and not mate:
            G["ships"].append(new_ship(near=s, team=s["team"]))
    G["had"].add(pid)


def create_room(name, private):
    rid = "%06x" % random.getrandbits(24)
    ROOMS[rid] = {"id": rid, "name": str(name)[:20] or "Piratenlobby", "private": bool(private),
                  "code": "".join(random.choices("ABCDEFGHJKMNPQRSTUVWXYZ23456789", k=5)),
                  "G": {"bots": 5, "duo": False, "running": False, "islands": []}, "humans": {},
                  "allowed": set(), "banned": set(), "denied": {}, "host_seen": time.time()}
    return rid


def command(r, pid, cmd, arg):
    h = humans.get(arg) if isinstance(arg, str) else None
    me = next((s for s in G["ships"] if s["pid"] == pid), None) if G["running"] else None
    if cmd == "accept" and h:
        if sum(p["ok"] for p in humans.values()) < MAX_PLAYERS:
            h["ok"] = True
            r["allowed"].add(arg)
            give_ship(arg)
    elif cmd in ("reject", "kick") and h and arg != pid:
        if cmd == "reject":
            r["denied"][h["dev"]] = time.time() + 120
        else:
            r["banned"].add(h["dev"])
        del humans[arg]
        r["allowed"].discard(arg)
        if G["running"]:
            G["ships"] = [s for s in G["ships"] if s["pid"] != arg]
    elif cmd == "bots":
        G["bots"] = max(0, min(10, G["bots"] + int(arg)))
    elif cmd == "duo" and not G["running"]:
        G["duo"] = not G["duo"]
    elif cmd == "start" and not G["running"]:
        if G["duo"] or G["bots"] + sum(p["ok"] for p in humans.values()) >= 2:
            new_round()
            G["had"] = {s["pid"] for s in G["ships"] if s["pid"]}
            G["running"] = True
    elif cmd == "stop":
        G["running"] = False
    elif cmd == "give" and me:
        if arg in ("balls", "rockets", "bombs"):
            me[arg] += {"balls": 100, "rockets": 10, "bombs": 10}[arg]
        elif arg in ("cannon", "sail", "hull") and me[arg] < 4:
            me[arg] += 1
            if arg == "hull":
                me["max"] += 105
                me["hp"] += 105
        elif arg == "heal":
            me["hp"] = me["max"]
        elif arg == "god":
            me["god"] = not me.get("god")


def menu(is_host, msg="", reset=False):
    rooms = []
    for r in ROOMS.values():
        if is_host or not r["private"]:
            rooms.append({"id": r["id"], "name": r["name"], "private": r["private"],
                          "n": sum(p["ok"] for p in r["humans"].values()), "running": r["G"]["running"]})
    return {"menu": {"host": is_host, "hostkey": bool(HOST_KEY), "rooms": rooms, "msg": msg},
            "reset": reset}


def api(data):
    pid, dev = str(data.get("id", ""))[:20], str(data.get("dev", ""))[:20]
    is_host = bool(HOST_KEY) and str(data.get("key", "")).encode() == HOST_KEY.encode()
    actions = data.get("actions", [])[:5]
    rid, code = data.get("room"), str(data.get("code", "")).strip().upper()
    for act in actions:
        if act[0] == "create" and is_host and len(ROOMS) < 3:
            rid = data["room"] = create_room(act[1], act[2])
    r = ROOMS.get(rid)
    if code and not r:
        r = next((x for x in ROOMS.values() if x["code"] == code), None)
        if not r:
            return menu(is_host, "Code nicht gefunden.", True)
    if not r:
        return menu(is_host, "Lobby wurde geschlossen." if rid else "", bool(rid))
    use(r)
    if any(a[0] == "leave" for a in actions):
        h = humans.pop(pid, None)
        if h and G["running"]:
            G["ships"] = [s for s in G["ships"] if s["pid"] != pid]
        r["allowed"].discard(pid)
        return menu(is_host, "", True)
    if not is_host:
        wait = int(r["denied"].get(dev, 0) - time.time())
        if wait > 0:
            return menu(False, f"Abgelehnt. Neue Anfrage in {wait} Sekunden.", True)
        if dev in r["banned"]:
            return menu(False, "Du wurdest aus dieser Lobby entfernt.", True)
    if pid not in humans:
        if len(humans) >= 12 and not is_host:
            return menu(False, "Lobby ist voll.", True)
        used = [p["pick"] for p in humans.values()]
        pick = next((n for n in (1, 2, 3, 4) if used.count(n) < 2), 1)
        humans[pid] = {"pick": pick, "name": str(data.get("name") or "Pirat")[:12], "dev": dev, "keys": {},
                       "ok": is_host or pid in r["allowed"]}
    h = humans[pid]
    h["keys"], h["seen"], h["host"] = data.get("keys", {}), time.time(), is_host
    if is_host:
        h["ok"] = True
        r["host_seen"] = time.time()
        for act in actions:
            if act[0] == "close":
                del ROOMS[r["id"]]
                return menu(True, "Lobby geschlossen.", True)
            if act[0] == "host":
                command(r, pid, act[1], act[2])
    if not G["running"] and any(a[0] == "team" for a in actions):
        h["pick"] = h["pick"] % 4 + 1
    if h["ok"]:
        give_ship(pid)
    info = {"room": r["id"], "title": r["name"], "code": r["code"] if is_host else "",
            "host": is_host, "ok": h["ok"], "bots": G["bots"], "duo": G["duo"],
            "players": [{"name": p["name"], "ok": p["ok"], "boss": p.get("host", False), "team": p["pick"], "me": i == pid,
                         "id": i if is_host else ""}
                        for i, p in humans.items() if p["ok"] or is_host]}
    if not (G["running"] and h["ok"]):
        return {"lobby": info}
    me = next((s for s in G["ships"] if s["pid"] == pid), None)
    if me and not G["over"]:
        for act in actions:
            if me not in G["ships"]:
                break
            if act[0] == "e":
                interact(me)
            elif me["cap"]:
                if act[0] == "ball":
                    swing(me, float(act[1]), float(act[2]))
            elif act[0] == "ball":
                fire(me, "ball", float(act[1]), float(act[2]))
            elif act[0] == "bomb":
                fire(me, "bomb", 0, 0)
            elif act[0] == "rocket":
                others = enemies(me)
                if others:
                    t = min(others, key=lambda o: dist(me, o))
                    fire(me, "rocket", t["x"], t["y"])
    if G["duo"]:
        for s in G["ships"]:
            s["tn"] = G["tn"].setdefault(s["team"], len(G["tn"]) + 1)
    keys = ("id", "x", "y", "a", "v", "hp", "max", "name", "cap", "php", "sw")
    return {"info": info, "t": time.monotonic() * 1000,
            "ships": [dict({k: s[k] for k in keys}, me=s is me, bot=not s["pid"],
                           tn=G["duo"] and s["tn"], mate=G["duo"] and s is not me and s["team"] == h.get("t")) for s in G["ships"]],
            "me": me and {k: me[k] for k in ("balls", "rockets", "bombs", "cannon", "sail", "hull", "msg")},
            "shots": [[b["id"], b["k"], b["x"], b["y"]] for b in G["shots"]],
            "islands": G["islands"], "loot": G["loot"], "zone": G["zone"],
            "over": bool(G["over"]), "winner": G["winner"]}


def small(o):                      # Kommazahlen runden spart Datenvolumen
    if isinstance(o, float):
        return round(o, 1)
    if isinstance(o, dict):
        return {k: small(v) for k, v in o.items()}
    if isinstance(o, list):
        return [small(v) for v in o]
    return o


async def socket(request):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=2000, compress=False)
    await ws.prepare(request)
    data = {"id": "", "actions": []}

    async def sender():
        sent = None            # Inseln nur schicken, wenn sich etwas geaendert hat
        while not ws.closed:
            if data["id"]:
                state = api(data)
                data["actions"] = []
                if "islands" in state:
                    sig = [(data.get("room"), i["x"], len(i["boxes"])) for i in state["islands"]]
                    if sig == sent:
                        del state["islands"]
                    sent = sig
                await ws.send_str(json.dumps(small(state), separators=(",", ":")))
            await asyncio.sleep(.066 if data["id"] and "ships" in locals().get("state", {}) else .25)

    task = asyncio.create_task(sender())
    try:
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                new = json.loads(msg.data)
                new = json.loads(msg.data)
                new["actions"] = (data["actions"] + new["actions"])[:5]
                data.update(new)
    finally:
        task.cancel()
        r = ROOMS.get(data.get("room"))
        if r and data["id"] in r["humans"]:
            r["humans"][data["id"]]["keys"] = {}
    return ws


async def loop():
    last = time.monotonic()
    while True:
        await asyncio.sleep(TICK)
        now = time.monotonic()
        for r in list(ROOMS.values()):
            use(r)
            step(min(now - last, .2))
            if time.time() - r["host_seen"] > 180:      # Host weg: Lobby schliessen
                ROOMS.pop(r["id"], None)
        last = now


async def start(app):
    app["loop"] = asyncio.create_task(loop())


async def index(request):
    return web.FileResponse(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"))


app = web.Application()
app.add_routes([web.get("/", index), web.get("/ws", socket)])
app.on_startup.append(start)
web.run_app(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
