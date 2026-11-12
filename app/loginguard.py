"""Admin login himoyasi — uch qatlam (sozlamalar: config.py, LOGIN_* qiymatlari).

  1. UMRBOD IP BLOKI — admin hisobiga tegishli BO'LMAGAN email bilan kirishga
     uringan IP bazaga (`login_bans`) yoziladi va shu IP'dan login/parol
     tiklash so'rovlari endi qabul qilinmaydi (403). Restartdan keyin ham
     saqlanadi.
  2. VAQTINCHALIK BLOK — admin emaili to'g'ri, parol noto'g'ri bo'lsa:
     1-xato jazosiz, 2-xato 1 daqiqa, 3-xato 15 daqiqa, 4-xato 1 soat,
     keyingi har xatoda ikki baravar (24 soatgacha). To'g'ri kirish hisobni
     nolga qaytaradi.
  3. QALQON — qisqa vaqtda ko'p TURLI IP'dan xato urinish yoki login so'rovlari
     kelsa (taqsimlangan hujum), login HAMMA uchun vaqtincha to'xtatiladi (503).
     Parol umuman tekshirilmaydi — hujum shu zahoti foydasiz bo'lib qoladi.

Nega "ishonchli qurilma" kerak:
  2- va 3-qatlamni faqat IP'ga bog'lasak, hujumchi adminni ham tashqarida
  qoldira oladi: qalqonni ataylab ushlab tursa hech kim kira olmaydi; mobil
  operator NAT'ida (bitta tashqi IP — minglab abonent) o'tirib adminning IP'sini
  bloklatib qo'ysa ham shu. Shuning uchun har muvaffaqiyatli kirishda brauzerga
  imzolangan HttpOnly cookie (`admin_device`) beriladi. Bunday brauzer:
    • IP bloki va qalqondan o'tadi (parol baribir so'raladi),
    • emailini adashib yozsa umrbod bloklanmaydi,
    • xato parol uchun o'z shaxsiy hisobiga ega (IP'niki emas) — ya'ni
      begona odam adminni "qulflab" qo'ya olmaydi, o'g'irlangan cookie bilan
      ham parolni tez-tez sinab bo'lmaydi.
  Cookie kirish huquqini BERMAYDI — u faqat "bu brauzer avval to'g'ri parol
  bilan kirgan" degan dalil.

Holat qayerda turadi:
  • Umrbod bloklar va qalqon holati — bazada; har SYNC_SECONDS da qayta
    o'qiladi, shuning uchun bir necha uvicorn worker ham, `python -m
    app.loginguard ...` buyruqlari ham ishlab turgan server bilan mos keladi.
  • Vaqtinchalik bloklar — xotirada (har worker o'ziniki; restartda tozalanadi).

Qutqaruv yo'llari (o'zingiz bloklanib qolsangiz):
  admin panel → Sozlamalar → "Login himoyasi";  Telegram xabaridagi tugma;
  serverda:  python -m app.loginguard list | unban <ip> | lift
"""
import asyncio
import hashlib
import ipaddress
import json
import logging
import secrets
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy import delete, func, select

from .config import settings
from .db import LoginBan, SessionLocal, Setting
from .ratelimit import ip_in_networks, parse_networks

log = logging.getLogger("promtchi.guard")

DEVICE_COOKIE = "admin_device"
DEVICE_COOKIE_PATH = "/api/auth"   # faqat auth so'rovlariga yuboriladi
# Bazadagi ikki mustaqil yozuv (settings jadvali): bloklar ro'yxatining versiyasi
# va qalqon holati. ALOHIDA saqlanadi — blok qo'shayotgan jarayon qalqon holatini
# (boshqa worker hozirgina yoqqan bo'lishi mumkin) eski qiymat bilan bosib ketmasin.
BANS_KEY = "login_guard_bans_v"
SHIELD_KEY = "login_guard_shield"
SYNC_SECONDS = 10
HITS_WINDOW_SECONDS = 60
HITS_MIN_DISTINCT_IPS = 3
_MAX_TRACKED = 20_000

MSG_BANNED = "Bu IP manzildan admin panelga kirish bloklangan"
MSG_LOCKDOWN = "Xavfsizlik rejimi: shubhali faollik sababli login vaqtincha to'xtatilgan"
MSG_LOCKED = "Juda ko'p noto'g'ri urinish — {}dan so'ng qayta urining"

_allow_nets = parse_networks(settings.LOGIN_GUARD_ALLOW_IPS.split(","))

# Qurilma cookie'si sessiya tokenidan BOSHQA kalit bilan imzolanadi. Ikkalasi
# ham JWT; bitta kalit bo'lsa qurilma cookie'sini `admin_session` o'rniga
# qo'yib admin panelga kirib bo'lardi (u 180 kun yashaydi va HttpOnly bo'lsa-da
# sessiyadan ancha kengroq tarqaladi). Alohida kalit — imzo darajasidagi to'siq.
_DEVICE_KEY = hashlib.sha256(("admin-device:" + settings.JWT_SECRET).encode()).hexdigest()


def _now() -> float:
    """Devor soati (epoch). Alohida funksiya — testlar vaqtni siljita olishi uchun."""
    return time.time()


def human(seconds: int) -> str:
    """Soniyani o'qiladigan ko'rinishga: 45 soniya / 15 daqiqa / 2 soat."""
    seconds = max(1, int(seconds))
    if seconds < 60:
        return f"{seconds} soniya"
    if seconds < 3600:
        return f"{-(-seconds // 60)} daqiqa"
    return f"{-(-seconds // 3600)} soat"


def _parse(ip: str):
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        return addr.ipv4_mapped
    return addr


def ip_key(ip: str) -> str:
    """Blok/hisob kaliti: IPv4 — manzilning o'zi; IPv6 — /64 tarmoq."""
    addr = _parse(ip)
    if addr is None:
        return (ip or "unknown").strip().lower()[:64] or "unknown"
    if addr.version == 6:
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def is_allowed(ip: str) -> bool:
    return bool(_allow_nets) and ip_in_networks(ip, _allow_nets)


def bannable(ip: str) -> bool:
    """Umrbod bloklash mumkinmi. Ichki/loopback manzil hech qachon bloklanmaydi:
    proxy noto'g'ri sozlangan bo'lsa (TRUST_PROXY) hamma so'rov 127.0.0.1 bo'lib
    ko'rinadi — uni bloklash adminning o'zini ham abadiy tashqarida qoldirardi."""
    addr = _parse(ip)
    return addr is not None and addr.is_global and not is_allowed(ip)


# ══════════ ISHONCHLI QURILMA COOKIE'SI ══════════

def make_device_token(email: str, jti: str | None = None) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "typ": "device",
            "sub": email.lower(),
            "jti": jti or secrets.token_hex(8),
            "iat": now,
            "exp": now + timedelta(days=settings.LOGIN_DEVICE_DAYS),
        },
        _DEVICE_KEY,
        algorithm=settings.JWT_ALG,
    )


def read_device(token: str | None) -> dict | None:
    """Cookie yaroqli bo'lsa {"sub", "jti"}, aks holda None. Sessiya tokeni
    (typ yo'q) bu yerda qabul QILINMAYDI — ikki token bir-birining o'rnini bosa
    olmasligi kerak."""
    if not token:
        return None
    try:
        p = jwt.decode(token, _DEVICE_KEY, algorithms=[settings.JWT_ALG])
    except jwt.InvalidTokenError:
        return None
    if p.get("typ") != "device" or not p.get("sub") or not p.get("jti"):
        return None
    return {"sub": str(p["sub"]), "jti": str(p["jti"])}


def set_device_cookie(response, email: str, device: dict | None) -> None:
    response.set_cookie(
        key=DEVICE_COOKIE,
        value=make_device_token(email, device["jti"] if device else None),
        max_age=settings.LOGIN_DEVICE_DAYS * 86400,
        httponly=True,
        secure=settings.is_production,
        samesite="strict",
        path=DEVICE_COOKIE_PATH,
    )


# ══════════ HIMOYA HOLATI ══════════

class LoginGuard:
    def __init__(self):
        self.on_lockdown = None  # callable(seconds:int, reason:str) — main.py Telegram'ga ulaydi
        self._tasks: set[asyncio.Task] = set()
        self._lock = asyncio.Lock()  # bazaga yozuvlar navbat bilan — oxirgi yozuv doim eng yangi holat
        self._writing = 0   # hozir bazaga yozayotgan amallar soni
        self._epoch = 0     # tugallangan yozuvlar hisobi (sync() eskirgan o'qishni tashlashi uchun)
        self.reset()

    def reset(self) -> None:
        """Xotiradagi holatni tozalaydi (bazaga tegmaydi)."""
        self.bans: set[str] = set()
        self.fails: dict[str, list] = {}       # identity -> [xatolar, oxirgi xato vaqti, blok tugashi]
        self.inflight: set[str] = set()        # hozir paroli tekshirilayotganlar
        self.fail_ips: dict[str, float] = {}   # qalqon (a): xato qilgan IP -> vaqt
        self.hits: deque = deque(maxlen=max(200, settings.LOGIN_SHIELD_REQUESTS * 4))  # qalqon (b)
        self.lockdown_until: float = 0.0
        self.strikes: int = 0
        self.last_trigger: float = 0.0
        self.bans_version: str = ""
        self.shield_version: str = ""

    # ── kim so'rayapti ───────────────────────────────────────────────────────
    @staticmethod
    def identity(ip: str, device: dict | None) -> str:
        return f"dev:{device['jti']}" if device else ip_key(ip)

    def lockdown_left(self, now: float | None = None) -> int:
        left = self.lockdown_until - (now if now is not None else _now())
        return int(left) + 1 if left > 0 else 0

    def lock_left(self, ident: str, now: float | None = None) -> int:
        rec = self.fails.get(ident)
        if rec is None:
            return 0
        left = rec[2] - (now if now is not None else _now())
        return int(left) + 1 if left > 0 else 0

    # ── darvoza ──────────────────────────────────────────────────────────────
    def gate(self, ip: str, device: dict | None, *, count: bool = False):
        """So'rov o'tkazilsinmi. None — ha; aks holda (status, xabar, retry_after).

        count=True (faqat middleware'dagi login POST) — so'rov qalqonning
        "juda ko'p so'rov" hisobiga ham qo'shiladi.
        """
        now = _now()
        key = ip_key(ip)
        if device is None and not is_allowed(ip):
            if key in self.bans:
                return 403, MSG_BANNED, 0
            if count and not self.lockdown_left(now):
                self._note_request(key, now)
            left = self.lockdown_left(now)
            if left:
                return 503, MSG_LOCKDOWN, left
        left = self.lock_left(self.identity(ip, device), now)
        if left:
            return 429, MSG_LOCKED.format(human(left)), left
        return None

    def begin(self, ident: str) -> bool:
        """Bitta mijozdan bir vaqtda bitta parol tekshiruvi. Busiz 50 ta parallel
        so'rov birinchi xato qayd etilishidan OLDIN darvozadan o'tib, bir yo'la
        50 ta parolni sinab ko'rar edi."""
        if ident in self.inflight:
            return False
        self.inflight.add(ident)
        return True

    def end(self, ident: str) -> None:
        self.inflight.discard(ident)

    # ── natijani qayd etish ──────────────────────────────────────────────────
    def _lock_seconds(self, fails: int) -> int:
        if fails < 2:
            return 0
        steps = settings.LOGIN_LOCK_STEPS
        i = fails - 2
        if i < len(steps):
            return min(steps[i], settings.LOGIN_LOCK_MAX_SECONDS)
        return min(steps[-1] * 2 ** min(i - len(steps) + 1, 30), settings.LOGIN_LOCK_MAX_SECONDS)

    async def record_failure(
        self, ip: str, device: dict | None, *, unknown_email: bool, email: str = "", ua: str = ""
    ) -> dict:
        """Muvaffaqiyatsiz urinish. Qaytaradi: {"action": "banned"|"locked"|"warned", ...}."""
        now = _now()
        key = ip_key(ip)
        if unknown_email and device is None and bannable(ip):
            await self.ban(key, email, ua)
            self._shield_fail(key, now)
            await self.flush()
            return {"action": "banned", "ip": key}

        ident = self.identity(ip, device)
        rec = self.fails.get(ident)
        if rec is None or now - rec[1] > settings.LOGIN_FAIL_RESET_SECONDS:
            rec = [0, now, 0.0]
            if len(self.fails) >= _MAX_TRACKED:
                self._prune(now)
        rec[0] += 1
        rec[1] = now
        seconds = self._lock_seconds(rec[0])
        rec[2] = now + seconds if seconds else 0.0
        self.fails[ident] = rec
        if device is None:
            self._shield_fail(key, now)
            await self.flush()
        return {"action": "locked" if seconds else "warned", "fails": rec[0], "seconds": seconds}

    def record_success(self, ip: str, device: dict | None) -> None:
        self.fails.pop(self.identity(ip, device), None)
        self.fail_ips.pop(ip_key(ip), None)

    def _prune(self, now: float) -> None:
        stale = [
            k for k, r in self.fails.items()
            if r[2] <= now and now - r[1] > settings.LOGIN_FAIL_RESET_SECONDS
        ]
        for k in stale:
            self.fails.pop(k, None)
        if len(self.fails) >= _MAX_TRACKED:  # hali ham to'la — eng eskilarini tashlaymiz
            for k, _ in sorted(self.fails.items(), key=lambda kv: kv[1][1])[: _MAX_TRACKED // 4]:
                self.fails.pop(k, None)

    # ── qalqon ───────────────────────────────────────────────────────────────
    def _shield_fail(self, key: str, now: float) -> None:
        """(a) qisqa vaqtda ko'p TURLI IP'dan xato urinish."""
        need = settings.LOGIN_SHIELD_IPS
        if need <= 0 or self.lockdown_left(now):
            return
        cutoff = now - settings.LOGIN_SHIELD_WINDOW_SECONDS
        self.fail_ips = {k: t for k, t in self.fail_ips.items() if t > cutoff}
        self.fail_ips[key] = now
        if len(self.fail_ips) >= need:
            self._trip(now, f"{len(self.fail_ips)} ta turli IP'dan xato urinish")

    def _note_request(self, key: str, now: float) -> None:
        """(b) bir daqiqada kamida 3 xil IP'dan juda ko'p login so'rovi."""
        need = settings.LOGIN_SHIELD_REQUESTS
        if need <= 0:
            return
        self.hits.append((now, key))
        while self.hits and now - self.hits[0][0] > HITS_WINDOW_SECONDS:
            self.hits.popleft()
        if len(self.hits) >= need:
            distinct = len({k for _, k in self.hits})
            if distinct >= HITS_MIN_DISTINCT_IPS:
                self._trip(now, f"bir daqiqada {distinct} ta IP'dan {len(self.hits)} ta login so'rovi")

    def _trip(self, now: float, reason: str) -> None:
        if now - self.last_trigger > 86400:
            self.strikes = 0
        seconds = min(
            settings.LOGIN_SHIELD_SECONDS * 2 ** min(self.strikes, 20),
            settings.LOGIN_SHIELD_MAX_SECONDS,
        )
        self.strikes += 1
        self.last_trigger = now
        self.lockdown_until = now + seconds
        self.fail_ips.clear()
        self.hits.clear()
        log.warning("Login QALQONI yoqildi — %s; %sga to'xtatildi", reason, human(seconds))
        self._spawn(self._persist(shield=True))
        if self.on_lockdown is not None:
            try:
                self.on_lockdown(seconds, reason)
            except Exception as e:  # xabarnoma xatosi himoyani buzmasin
                log.warning("Qalqon xabarnomasi yuborilmadi: %s", e)

    async def lift(self) -> None:
        """Qalqonni qo'lda o'chirish (admin panel / Telegram / CLI)."""
        self.lockdown_until = 0.0
        self.strikes = 0
        self.fail_ips.clear()
        self.hits.clear()
        await self._persist(shield=True)

    # ── umrbod bloklar ───────────────────────────────────────────────────────
    async def ban(self, key: str, email: str = "", ua: str = "") -> None:
        self.bans.add(key)  # xotirada DARHOL kuchga kiradi, baza keyin

        async def op(s):
            await s.merge(LoginBan(ip=key, email=email[:200], ua=ua[:200]))

        await self._persist(op)
        log.warning("Login: IP umrbod bloklandi — ip=%s email=%s", key, email)

    async def unban(self, ip: str) -> bool:
        """Umrbod blokni ham, shu IP'ning vaqtinchalik blokini ham olib tashlaydi."""
        key = ip_key(ip)
        had = key in self.bans or key in self.fails
        self.bans.discard(key)
        self.fails.pop(key, None)
        deleted = 0

        async def op(s):
            nonlocal deleted
            res = await s.execute(delete(LoginBan).where(LoginBan.ip == key))
            deleted = res.rowcount or 0

        await self._persist(op)
        return had or bool(deleted)

    # ── baza bilan moslash ───────────────────────────────────────────────────
    async def _persist(self, op=None, *, shield: bool = False) -> None:
        """Bazaga yozadi: `op` — blok qo'shish/o'chirish (bloklar versiyasi
        yangilanadi); shield=True — qalqon holati. Chaqiruvchi xotirani OLDINDAN
        o'zgartirgan bo'ladi. Yozuvlar `_lock` bilan navbatga qo'yiladi va qiymat
        yozish paytida xotiradan olinadi — shuning uchun bazada doim eng so'nggi
        holat qoladi; `_writing`/`_epoch` esa sync() o'zi boshlab qo'ygan eski
        o'qish natijasi bilan xotirani ortga qaytarib yubormasligini ta'minlaydi."""
        self._writing += 1
        try:
            async with self._lock:
                async with SessionLocal() as s:
                    if op is not None:
                        await op(s)
                        self.bans_version = secrets.token_hex(6)
                        await s.merge(Setting(key=BANS_KEY, value=self.bans_version))
                    if shield:
                        self.shield_version = secrets.token_hex(6)
                        await s.merge(Setting(key=SHIELD_KEY, value=json.dumps({
                            "v": self.shield_version,
                            "lockdown_until": self.lockdown_until,
                            "strikes": self.strikes,
                            "last_trigger": self.last_trigger,
                        })))
                    await s.commit()
        finally:
            self._writing -= 1
            self._epoch += 1

    async def sync(self, force: bool = False) -> None:
        """Bazadagi holat o'zgargan bo'lsa (boshqa worker yoki CLI) — qayta o'qiydi."""
        if self._writing:
            return
        epoch = self._epoch
        async with SessionLocal() as s:
            res = await s.execute(
                select(Setting.key, Setting.value).where(Setting.key.in_([BANS_KEY, SHIELD_KEY]))
            )
            rows = dict(res.all())
            bans_v = rows.get(BANS_KEY) or ""
            try:
                shield = json.loads(rows.get(SHIELD_KEY) or "{}")
            except ValueError:
                shield = {}
            bans = None
            if force or bans_v != self.bans_version:
                bans = set((await s.execute(select(LoginBan.ip))).scalars().all())
        if self._writing or epoch != self._epoch:
            return  # o'qish paytida o'zimiz yozdik — natija eskirgan, keyingi aylanishda
        if bans is not None:
            self.bans = bans
            self.bans_version = bans_v
        if force or shield.get("v", "") != self.shield_version:
            self.shield_version = shield.get("v", "")
            self.lockdown_until = float(shield.get("lockdown_until") or 0)
            self.strikes = int(shield.get("strikes") or 0)
            self.last_trigger = float(shield.get("last_trigger") or 0)

    async def sync_loop(self) -> None:
        while True:
            await asyncio.sleep(SYNC_SECONDS)
            try:
                await self.sync()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Login himoyasi holatini o'qib bo'lmadi: %s", e)

    async def flush(self) -> None:
        """Qalqon yoqilganda boshlangan bazaga yozishni kutadi — javob
        qaytishidan oldin holat bazada bo'lsin (restart/boshqa worker ko'rsin)."""
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _spawn(self, coro) -> None:
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:  # event loop yo'q (sinxron chaqiruv) — holat xotirada qoladi
            coro.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ── admin panel uchun ────────────────────────────────────────────────────
    async def snapshot(self, limit: int = 200) -> dict:
        now = _now()
        async with SessionLocal() as s:
            total = await s.scalar(select(func.count()).select_from(LoginBan))
            res = await s.execute(select(LoginBan).order_by(LoginBan.created_at.desc()).limit(limit))
            bans = [b.as_dict() for b in res.scalars().all()]
        locks = [
            {
                "key": k,
                "label": "ishonchli qurilma" if k.startswith("dev:") else k,
                "fails": r[0],
                "retry_after": int(r[2] - now) + 1,
            }
            for k, r in self.fails.items() if r[2] > now
        ]
        return {
            "lockdown": {"active": bool(self.lockdown_left(now)), "retry_after": self.lockdown_left(now)},
            "bans_total": int(total or 0),
            "bans": bans,
            "locks": sorted(locks, key=lambda x: -x["retry_after"])[:100],
            "rules": {
                "lock_steps": settings.LOGIN_LOCK_STEPS,
                "shield_ips": settings.LOGIN_SHIELD_IPS,
                "shield_window": settings.LOGIN_SHIELD_WINDOW_SECONDS,
                "shield_requests": settings.LOGIN_SHIELD_REQUESTS,
            },
        }

    async def wipe(self) -> None:
        """HAMMA bloklarni o'chiradi va holatni nolga qaytaradi (testlar uchun)."""
        self.reset()

        async def op(s):
            await s.execute(delete(LoginBan))

        await self._persist(op, shield=True)

    def unlock(self, key: str) -> bool:
        """Vaqtinchalik blokni olib tashlash (kalit — snapshot()dagi `key`)."""
        return self.fails.pop(key, None) is not None


guard = LoginGuard()


# ══════════ CLI ══════════
# Ishlab turgan server o'zgarishni SYNC_SECONDS ichida o'zi ilib oladi.

async def _cli(argv: list[str]) -> int:
    from .db import Base, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await guard.sync(force=True)
    cmd = argv[0] if argv else ""
    if cmd == "list":
        snap = await guard.snapshot(limit=1000)
        left = snap["lockdown"]["retry_after"]
        print(f"Qalqon: {'YOQILGAN, yana ' + human(left) if left else 'o`chiq'}")
        print(f"Umrbod bloklangan IP'lar: {snap['bans_total']}")
        for b in snap["bans"]:
            print(f"  {b['ip']:<42} {b['created_at'] or '':<34} {b['email']}")
        return 0
    if cmd == "unban" and len(argv) == 2:
        ok = await guard.unban(argv[1])
        print("Blokdan chiqarildi" if ok else "Bunday IP bloklar ro'yxatida yo'q")
        return 0 if ok else 1
    if cmd == "lift":
        await guard.lift()
        print("Qalqon o'chirildi — login ochiq")
        return 0
    print("Foydalanish: python -m app.loginguard list | unban <ip> | lift")
    return 2


if __name__ == "__main__":
    sys.exit(asyncio.run(_cli(sys.argv[1:])))
