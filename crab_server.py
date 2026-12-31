# -*- coding: utf-8 -*-
"""꽃게 난투 방 서버 (파이썬 기본 기능만 사용)

《연동 서버 연구》의 방 서버 구조를 실시간 액션 게임에 맞게 바꾼 것이에요.
  - 방 코드 6자리로 입장 → 사람마다 개인 표(ticket) → 끊겨도 제자리로 복귀
  - 손님은 '조작'만 보내고, 방장은 '상태 전체 + 버전 번호'를 모두에게 보냄
  - 서버는 방장이 보낸 상태만, 그 방 사람에게만 전달 (손님은 결과를 정할 수 없음)
  - Host / Origin 검사로 다른 웹사이트가 몰래 접속하는 것을 막음
"""
import asyncio, base64, hashlib, ipaddress, json, os, re, secrets, socket, struct, sys, time, webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8790            # 연동 서버(8787)와 겹치지 않는 번호
MAX_PEOPLE = 8         # 한 방의 인원
MAX_ROOMS = 50
MAX_MSG = 64 * 1024
KEEP_SEAT = 60         # 끊긴 사람의 자리를 지켜 주는 시간(초)
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/deco.js": ("deco.js", "text/javascript; charset=utf-8"),
    "/p2p.js": ("p2p.js", "text/javascript; charset=utf-8"),
    "/three.min.js": ("three.min.js", "text/javascript; charset=utf-8"),
}
rooms = {}             # 코드 → Room
wrong = {}             # IP → [틀린 횟수, 풀리는 시각]


def log(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))    # 실제로 보내지는 않고 내 주소만 확인
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def host_ok(host):
    """주소창에 IP나 localhost로 들어온 요청만 받음 (DNS 바꿔치기 방지)"""
    name = re.sub(r":\d+$", "", host or "").strip("[]").lower()
    if name in ("localhost", socket.gethostname().lower()):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def clean_name(v):
    v = "".join(c for c in str(v or "") if c.isprintable()).strip()[:12]
    return v


def clean_look(v):
    v = v if isinstance(v, list) else []
    out = [x if isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 64 else 0 for x in v[:4]]
    return out + [0] * (4 - len(out))


class Person:
    def __init__(self, pid, conn, msg):
        self.id, self.conn, self.ticket = pid, conn, secrets.token_urlsafe(16)
        self.name, self.look, self.left = clean_name(msg.get("n")) or f"꽃게{pid}", clean_look(msg.get("lk")), 0
        self.ready = False


class Room:
    def __init__(self, code):
        self.code, self.people, self.host = code, {}, None
        self.phase, self.go, self.next_id = "lobby", None, 1

    def send(self, obj, skip=None, only_fast=False):
        data = frame(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())
        for p in self.people.values():
            if p.conn and p.id != skip:
                p.conn.push(data, only_fast)

    def tell(self):
        self.send({"t": "room", "code": self.code, "host": self.host, "phase": self.phase,
                   "people": [{"id": p.id, "n": p.name, "lk": p.look, "rd": p.ready, "on": bool(p.conn)} for p in self.people.values()]})

    def add(self, conn, msg):
        p = Person(self.next_id, conn, msg)
        self.next_id += 1
        self.people[p.id] = p
        if self.host is None:
            self.host = p.id
        return p

    def lost(self, p, forget):
        """나가거나 끊김. 방장이 없어지면 다음 사람이 방장이 되고 대기실로 돌아감"""
        p.conn, p.left = None, time.time()
        if forget:
            self.people.pop(p.id, None)
        if self.host == p.id:
            on = [q for q in self.people.values() if q.conn]
            self.host = on[0].id if on else None
            self.phase, self.go = "lobby", None
            if on:
                log(f"방 {self.code}: 방장이 {on[0].name}(으)로 바뀜")
        if not self.people:
            rooms.pop(self.code, None)
        self.tell()


def frame(data, op=1):
    n = len(data)
    head = bytes([0x80 | op])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += b"\x7e" + struct.pack(">H", n)
    else:
        head += b"\x7f" + struct.pack(">Q", n)
    return head + data


class Conn:
    """웹소켓 연결 하나"""
    def __init__(self, reader, writer):
        self.r, self.w, self.room, self.me = reader, writer, None, None
        self.ip = (writer.get_extra_info("peername") or ["?"])[0]
        self.seen = time.time()

    def push(self, data, only_fast=False):
        if self.w.is_closing():
            return
        waiting = self.w.transport.get_write_buffer_size()
        if waiting > 1_000_000:          # 완전히 막힌 기기는 끊고 다시 들어오게 함
            self.w.transport.abort()
        elif not (only_fast and waiting > 120_000):
            self.w.write(data)

    def say(self, obj):
        self.push(frame(json.dumps(obj, ensure_ascii=False).encode()))

    async def read(self):
        """메시지 하나를 읽음. 끝나면 None"""
        whole = b""
        while True:
            a, b = await self.r.readexactly(2)
            op, n = a & 15, b & 127
            if n == 126:
                n = struct.unpack(">H", await self.r.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", await self.r.readexactly(8))[0]
            if not b & 128 or n + len(whole) > MAX_MSG:
                return None
            self.seen = time.time()
            key = await self.r.readexactly(4)
            data = await self.r.readexactly(n)
            if n:
                pad = (key * (n // 4 + 1))[:n]
                data = (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")
            if op == 8:
                return None
            if op == 9:
                self.push(frame(data, 10))
            elif op in (0, 1, 2):
                whole += data
                if a & 128:
                    return whole

    async def pulse(self):
        """5초마다 신호를 보내고, 20초 동안 답이 없으면 끊긴 것으로 봄"""
        while not self.w.is_closing():
            await asyncio.sleep(5)
            if time.time() - self.seen > 20:
                self.w.transport.abort()
            else:
                self.push(frame(b"", 9))

    async def run(self):
        beat = asyncio.create_task(self.pulse())
        try:
            while True:
                raw = await asyncio.wait_for(self.read(), 900)
                if raw is None:
                    break
                try:
                    msg = json.loads(raw)
                except (ValueError, RecursionError):
                    continue
                if isinstance(msg, dict):
                    self.handle(msg)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            beat.cancel()
            if self.room and self.me and self.me.conn is self:
                log(f"방 {self.room.code}: {self.me.name} 연결 끊김")
                self.room.lost(self.me, forget=False)

    # ── 받은 말 처리 ──
    def handle(self, m):
        t = m.get("t")
        if self.room is None:
            if t == "make":
                self.make(m)
            elif t in ("join", "back"):
                self.join(m, t == "back")
            return
        room, me = self.room, self.me
        boss = room.host == me.id
        if t == "i":                                   # 조작: 방장에게만
            host = room.people.get(room.host)
            if host and host.conn and not boss:
                m["from"] = me.id                      # 이름표는 서버가 붙임
                host.conn.say(m)
        elif t == "s" and boss and room.phase == "play":   # 상태 전체: 방장만
            room.send(m, skip=me.id, only_fast=not m.get("e"))
        elif t == "go" and boss:
            room.phase, room.go = "play", {"t": "go", "ros": m.get("ros"), "diff": m.get("diff"), "map": m.get("map")}
            room.send(room.go, skip=me.id)
            room.tell()
            log(f"방 {room.code}: 경기 시작")
        elif t == "lobby" and boss:
            room.phase, room.go = "lobby", None
            room.tell()
        elif t == "w" and room.phase == "lobby":       # 준비방에서 걸어 다니는 위치
            room.send({"t": "w", "from": me.id, "w": m.get("w")}, skip=me.id, only_fast=True)
        elif t == "o" and boss and room.phase == "lobby":   # 준비방 놀이터의 공과 점수: 방장만
            room.send({"t": "o", "o": m.get("o")}, skip=me.id, only_fast=True)
        elif t == "look":
            me.ready = bool(m.get("rd"))
            me.name, me.look = clean_name(m.get("n")) or f"꽃게{me.id}", clean_look(m.get("lk"))
            room.tell()
        elif t == "leave":
            self.room = None
            log(f"방 {room.code}: {me.name} 나감")
            room.lost(me, forget=True)

    def make(self, m):
        if len(rooms) >= MAX_ROOMS:
            return self.say({"t": "no", "why": "방이 너무 많아요. 잠시 뒤에 다시 해주세요"})
        code = next(c for c in iter(lambda: f"{secrets.randbelow(1000000):06d}", None) if c not in rooms)
        room = rooms[code] = Room(code)
        p = room.add(self, m)
        log(f"방 {code} 만들어짐: {p.name} ({self.ip})")
        self.sit(room, p)

    def join(self, m, back):
        tries = wrong.get(self.ip, [0, 0])
        if time.time() < tries[1]:
            return self.say({"t": "no", "why": "방 코드를 여러 번 틀렸어요. 30초 뒤에 다시 해주세요"})
        room = rooms.get(str(m.get("code")))
        if not room:
            if not back:
                tries[0] += 1
                if tries[0] >= 8:
                    tries[:] = [0, time.time() + 30]
                wrong[self.ip] = tries
            return self.say({"t": "no", "why": "그 방은 이제 없어요" if back else "그런 방이 없어요. 코드를 확인해 주세요"})
        wrong.pop(self.ip, None)
        if back:
            tk = str(m.get("tk")).encode()
            p = next((p for p in room.people.values() if secrets.compare_digest(p.ticket.encode(), tk)), None)
            if not p:
                return self.say({"t": "no", "why": "자리가 비워졌어요. 방 코드로 다시 들어와 주세요"})
            old, p.conn = p.conn, self
            if old:
                old.room = None
                old.w.close()
            if room.host is None:
                room.host = p.id
            log(f"방 {room.code}: {p.name} 돌아옴")
            return self.sit(room, p)
        if len(room.people) >= MAX_PEOPLE:
            return self.say({"t": "no", "why": "방이 꽉 찼어요 (최대 8명)"})
        p = room.add(self, m)
        log(f"방 {room.code}: {p.name} 들어옴 ({self.ip})")
        self.sit(room, p)

    def sit(self, room, p):
        self.room, self.me = room, p
        self.say({"t": "in", "id": p.id, "code": room.code, "tk": p.ticket})
        room.tell()
        if room.go and room.host != p.id:
            self.say({**room.go, "again": True})


# ── 웹 페이지와 웹소켓 입구 ──
async def door(reader, writer):
    try:
        head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)).decode("latin-1").split("\r\n")
        method, path, _ = head[0].split(" ", 2)
        h = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in head[1:] if line)}
        path = path.split("?")[0]
        if not host_ok(h.get("host")):
            return await reply(writer, 403, "주소가 올바르지 않아요")
        if path == "/ws" and h.get("upgrade", "").lower() == "websocket" and h.get("sec-websocket-key"):
            origin = h.get("origin")
            if origin and origin.split("://")[-1].lower() != h["host"].lower():
                return await reply(writer, 403, "다른 사이트에서는 접속할 수 없어요")
            key = hashlib.sha1((h["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
            writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {base64.b64encode(key).decode()}\r\n\r\n").encode())
            return await Conn(reader, writer).run()
        if method != "GET" or path not in FILES:
            return await reply(writer, 404, "없는 주소예요")
        name, kind = FILES[path]
        with open(os.path.join(HERE, name), "rb") as f:
            body = f.read()
        if path == "/":     # 게임 화면에 '방 서버에서 열렸음'을 알려 주고, 3D 부품은 이 폴더 것을 씀
            body = re.sub(rb"https://cdn\.jsdelivr\.net/npm/three@[^\"]+", b"/three.min.js", body)
            room = json.dumps({"url": f"http://{lan_ip()}:{PORT}"})
            body = body.replace(b"<head>", b"<head><script>window.ROOM=" + room.encode() + b"</script>", 1)
        await reply(writer, 200, body, kind)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError, ValueError, OSError):
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


async def reply(writer, code, body, kind="text/plain; charset=utf-8"):
    body = body.encode() if isinstance(body, str) else body
    writer.write((f"HTTP/1.1 {code} OK\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\n"
                  "Cache-Control: no-cache\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\nConnection: close\r\n\r\n").encode() + body)
    await writer.drain()


async def sweep():
    """오래 끊긴 사람과 빈 방 치우기"""
    while True:
        await asyncio.sleep(10)
        now = time.time()
        for room in list(rooms.values()):
            gone = [p for p in room.people.values() if not p.conn and now - p.left > KEEP_SEAT]
            for p in gone:
                room.people.pop(p.id, None)
            if not room.people:
                rooms.pop(room.code, None)
                log(f"방 {room.code} 정리됨")
            elif gone:
                room.tell()


async def main():
    global PORT
    for port in range(PORT, PORT + 10):
        try:
            server = await asyncio.start_server(door, "0.0.0.0", port)
            PORT = port
            break
        except OSError:
            continue
    else:
        print("열 수 있는 포트가 없어요. 이미 켜 둔 서버를 꺼 주세요.")
        return
    print("=" * 56)
    print("  꽃게 난투 방 서버가 열렸어요")
    print(f"  이 컴퓨터:          http://127.0.0.1:{PORT}")
    print(f"  같은 와이파이 기기: http://{lan_ip()}:{PORT}")
    print("  방화벽 창이 뜨면 '개인 네트워크' 허용을 눌러 주세요")
    print("  끝내려면 이 창을 닫으세요")
    print("=" * 56, flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    cleaner = asyncio.create_task(sweep())
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
