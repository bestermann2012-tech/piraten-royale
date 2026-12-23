"""Piraten Battle Royale - Online-Server (aiohttp + WebSocket)"""
import asyncio, itertools, json, math, os, random, time
from aiohttp import web

WORLD, MAX_PLAYERS, TICK = 3000, 4, 0.05
C = WORLD / 2
humans = {}                      # id -> {name, keys, seen}
G = {"bots": 5, "running": False}
HOST_KEY = os.environ.get("HOST_KEY", "")   # auf Render setzen, nie in den Code schreiben
allowed, banned = set(), set()
IDS = itertools.count()


def dist(a, b):
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def point():
    return {"x": random.uniform(200, WORLD - 200), "y": random.uniform(200, WORLD - 200)}


def new_ship(pid=None, name="Bot"):
    while True:
        p = point()
        if all(dist(p, i) > i["r"] + 60 for i in G["islands"]):
            break
    return dict(p, id=next(IDS), pid=pid, name=name, a=random.uniform(0, 6.28), v=0, hp=100, max=100,
                cannon=1, sail=1, hull=1, balls=40, rockets=2, bombs=2, cd=0,
                cap=None, goal=point(), msg="Such dir eine Insel und loote!")


def new_round():
    islands = []
    while len(islands) < 10:
        i = dict(point(), r=random.randint(110, 200))
        if all(dist(i, o) > i["r"] + o["r"] + 130 for o in islands):
            i["boxes"] = [[i["x"] + random.uniform(-.5, .5) * i["r"],
                           i["y"] + random.uniform(-.5, .5) * i["r"]] for _ in range(3)]
            islands.append(i)
    G.update(islands=islands, shots=[], loot=[], zone=WORLD * .75, time=0, over=0, winner="")
    G["ships"] = [new_ship(pid, h["name"]) for pid, h in humans.items() if h["ok"]]
    bots = len(G["ships"]) + G["bots"]
    while len(G["ships"]) < bots:
        G["ships"].append(new_ship())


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


def give_loot(s):
    k = random.choice(["balls", "balls", "rockets", "bombs", "cannon", "sail", "hull", "repair"])
    if k in ("balls", "rockets", "bombs"):
        n = 20 if k == "balls" else 3
        s[k] += n
        s["msg"] = f"+{n} " + {"balls": "Kugeln", "rockets": "Raketen", "bombs": "Bomben"}[k]
    elif k in ("cannon", "sail", "hull") and s[k] < 4:
        s[k] += 1
        if k == "hull":
            s["max"] += 35
            s["hp"] += 35
        s["msg"] = {"cannon": "Kanonen", "sail": "Segel", "hull": "Rumpf"}[k] + f" Stufe {s[k]}!"
    else:
        s["hp"] = min(s["max"], s["hp"] + 40)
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
        s["cap"] = {"x": i["x"] + math.cos(a) * (i["r"] - 15), "y": i["y"] + math.sin(a) * (i["r"] - 15)}
        s["v"] = 0
        return
    for b in i["boxes"]:
        if math.hypot(cap["x"] - b[0], cap["y"] - b[1]) < 40:
            i["boxes"].remove(b)
            give_loot(s)
            return
    if dist(cap, s) < 80:
        s["cap"] = None


def steer(s, dt):
    others = [o for o in G["ships"] if o is not s]
    t = min(others, key=lambda o: dist(s, o), default=None)
    d = dist(s, t) if t else 9999
    if d < 600:
        goal = t
    else:
        if dist(s, s["goal"]) < 150:
            s["goal"] = point()
        goal = s["goal"]
    if dist(s, {"x": C, "y": C}) > G["zone"] - 100:
        goal = {"x": C, "y": C}
    want = math.atan2(goal["y"] - s["y"], goal["x"] - s["x"])
    if d < 230:
        want += 1.57
    diff = (want - s["a"] + math.pi) % (2 * math.pi) - math.pi
    s["a"] += max(-1.4 * dt, min(1.4 * dt, diff))
    s["v"] = 95
    if d < 450 and random.random() < dt:
        fire(s, "ball", t["x"] + random.uniform(-60, 60), t["y"] + random.uniform(-60, 60))
    s["balls"] = max(s["balls"], 10)


def hurt(s, amount):
    if s in G["ships"] and not s.get("god"):
        s["hp"] -= amount
        if s["hp"] <= 0:
            G["ships"].remove(s)
            G["loot"].append([s["x"], s["y"]])


def step(dt):
    now = time.time()
    for pid, h in list(humans.items()):
        if now - h["seen"] > 10:        # Verbindung weg: Bot uebernimmt
            del humans[pid]
            for s in G["ships"]:
                if s["pid"] == pid:
                    s.update(pid=None, name="Bot", cap=None)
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
        G["zone"] = max(300, G["zone"] - 12 * dt)
    for s in list(G["ships"]):
        s["cd"] -= dt
        if s["pid"] is None:
            steer(s, dt)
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
            hurt(s, 4 * dt)
    for b in list(G["shots"]):
        b["age"] += dt
        b["life"] -= dt
        if b["k"] == "rocket":
            targets = [s for s in G["ships"] if s is not b["o"] and dist(b, s) < 450]
            if targets:
                t = min(targets, key=lambda s: dist(b, s))
                diff = (math.atan2(t["y"] - b["y"], t["x"] - b["x"]) - b["a"] + math.pi) % (2 * math.pi) - math.pi
                b["a"] += max(-2.5 * dt, min(2.5 * dt, diff))
        b["x"] += math.cos(b["a"]) * b["v"] * dt
        b["y"] += math.sin(b["a"]) * b["v"] * dt
        for s in G["ships"]:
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
    if len(G["ships"]) <= 1 or not alive:
        G["over"] = now
        G["winner"] = G["ships"][0]["name"] if len(G["ships"]) == 1 else "die Bots"


def remove(pid):
    humans.pop(pid, None)
    allowed.discard(pid)
    G["ships"] = [s for s in G["ships"] if s["pid"] != pid]


def host_command(pid, cmd, arg):
    me = next((s for s in G["ships"] if s["pid"] == pid), None)
    if cmd == "accept" and arg in humans:
        if sum(h["ok"] for h in humans.values()) < MAX_PLAYERS:
            humans[arg]["ok"] = True
            allowed.add(arg)
    elif cmd == "kick" and arg != pid:
        banned.add(arg)
        remove(arg)
    elif cmd == "bots":
        G["bots"] = max(0, min(10, G["bots"] + int(arg)))
    elif cmd == "start" and not G["running"]:
        if G["bots"] + sum(h["ok"] for h in humans.values()) >= 2:
            new_round()
            G["running"] = True
    elif cmd == "stop":
        G["running"] = False
    elif cmd == "give" and me and G["running"]:
        if arg in ("balls", "rockets", "bombs"):
            me[arg] += {"balls": 100, "rockets": 10, "bombs": 10}[arg]
        elif arg in ("cannon", "sail", "hull") and me[arg] < 4:
            me[arg] += 1
            if arg == "hull":
                me["max"] += 35
                me["hp"] += 35
        elif arg == "heal":
            me["hp"] = me["max"]
        elif arg == "god":
            me["god"] = not me.get("god")
        me["msg"] = "Host-Geschenk: " + str(arg)


def api(data):
    pid = str(data.get("id", ""))[:20]
    is_host = bool(HOST_KEY) and str(data.get("key", "")).encode() == HOST_KEY.encode()
    if pid in banned and not is_host:
        return {"kicked": True}
    if pid not in humans:
        if len(humans) >= 12 and not is_host:
            return {"full": True}
        humans[pid] = {"name": str(data.get("name") or "Pirat")[:12], "keys": {},
                       "ok": is_host or pid in allowed}
    h = humans[pid]
    h["keys"], h["seen"], h["host"] = data.get("keys", {}), time.time(), is_host
    if is_host:
        h["ok"] = True
    actions = data.get("actions", [])[:5]
    for act in actions:
        if act[0] == "host" and is_host:
            host_command(pid, act[1], act[2])
    info = {"host": is_host, "ok": h["ok"], "bots": G["bots"], "hostkey": bool(HOST_KEY),
            "players": [{"name": p["name"], "ok": p["ok"], "boss": p.get("host", False),
                         "id": i if is_host else ""}
                        for i, p in humans.items() if p["ok"] or is_host]}
    if not (G["running"] and h["ok"]):
        return {"lobby": info}
    me = next((s for s in G["ships"] if s["pid"] == pid), None)
    if me and not G["over"]:
        for act in actions:
            if act[0] == "e":
                interact(me)
            elif me["cap"]:
                continue
            elif act[0] == "ball":
                fire(me, "ball", float(act[1]), float(act[2]))
            elif act[0] == "bomb":
                fire(me, "bomb", 0, 0)
            elif act[0] == "rocket":
                others = [o for o in G["ships"] if o is not me]
                if others:
                    t = min(others, key=lambda o: dist(me, o))
                    fire(me, "rocket", t["x"], t["y"])
    keys = ("id", "x", "y", "a", "v", "hp", "max", "name", "cap")
    return {"info": info, "t": time.monotonic() * 1000, "ships": [dict({k: s[k] for k in keys}, me=s is me) for s in G["ships"]],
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
    data = {"id": "", "name": "", "keys": {}, "actions": []}

    async def sender():
        sent = None            # Inseln nur schicken, wenn sich etwas geaendert hat
        while not ws.closed:
            if data["id"]:
                state = api(data)
                data["actions"] = []
                if "islands" in state:
                    sig = [(i["x"], len(i["boxes"])) for i in state["islands"]]
                    if sig == sent:
                        del state["islands"]
                    sent = sig
                await ws.send_str(json.dumps(small(state), separators=(",", ":")))
            await asyncio.sleep(.066)

    task = asyncio.create_task(sender())
    try:
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                new = json.loads(msg.data)
                data.update(id=new["id"], name=new["name"], keys=new["keys"], key=new.get("key", ""))
                data["actions"] = (data["actions"] + new["actions"])[:5]
    finally:
        task.cancel()
    return ws


async def loop():
    last = time.monotonic()
    while True:
        await asyncio.sleep(TICK)
        now = time.monotonic()
        step(min(now - last, .2))
        last = now


async def start(app):
    app["loop"] = asyncio.create_task(loop())


async def index(request):
    return web.FileResponse(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"))


new_round()
app = web.Application()
app.add_routes([web.get("/", index), web.get("/ws", socket)])
app.on_startup.append(start)
web.run_app(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
