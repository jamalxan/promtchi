"""Admin login himoyasi (app/loginguard.py) — uch qatlam va ularni aylanib
o'tish urinishlari:

  1. admin bo'lmagan email  -> IP umrbod bloklanadi
  2. noto'g'ri parol         -> 2-xatodan boshlab o'sib boruvchi vaqtinchalik blok
  3. ko'p turli IP'dan hujum -> login hamma uchun vaqtincha to'xtatiladi

Mijoz IP'si `X-Forwarded-For` orqali taqlid qilinadi (conftest: TRUST_PROXY=true).
45.9.x.x — oddiy "tashqi" manzillar; 45.9.9.0/24 — LOGIN_GUARD_ALLOW_IPS.
"""
import pytest

from app import loginguard
from app.auth import create_token
from app.loginguard import DEVICE_COOKIE, guard, ip_key, make_device_token, read_device
from app.ratelimit import client_ip

ADMIN = "test@promtchi.local"
STRANGER = "hacker@example.com"


def ip(n: int, net: int = 1) -> dict:
    return {"X-Forwarded-For": f"45.9.{net}.{n}"}


def login(client, email, password, headers=None):
    return client.post("/api/auth/login", json={"email": email, "password": password}, headers=headers or {})


@pytest.fixture()
def clock(monkeypatch):
    """Vaqtni qo'lda siljitish: clock[0] += 61."""
    t = [1_800_000_000.0]
    monkeypatch.setattr(loginguard, "_now", lambda: t[0])
    return t


# ══════════ 1. Admin bo'lmagan email -> umrbod blok ══════════

def test_foreign_email_bans_ip_forever(client, test_password, clock):
    r = login(client, STRANGER, "x", ip(1))
    assert r.status_code == 401  # birinchi javob oddiy "noto'g'ri" — blok keyingisidan

    # Endi shu IP'dan TO'G'RI email+parol ham o'tmaydi
    r = login(client, ADMIN, test_password, ip(1))
    assert r.status_code == 403
    assert "set-cookie" not in r.headers

    # "Umrbod" — bir yil o'tsa ham
    clock[0] += 365 * 86400
    assert login(client, ADMIN, test_password, ip(1)).status_code == 403

    # Boshqa IP'ga ta'sir qilmaydi
    assert login(client, ADMIN, test_password, ip(2)).status_code == 200


def test_ban_survives_restart(client, test_password):
    login(client, STRANGER, "x", ip(3))
    guard.reset()                      # xotira tozalandi (= jarayon qayta ishga tushdi)
    assert ip_key("45.9.1.3") not in guard.bans
    client.portal.call(guard.sync, True)   # startup'dagi yuklash
    assert ip_key("45.9.1.3") in guard.bans
    assert login(client, ADMIN, test_password, ip(3)).status_code == 403


def test_banned_ip_cannot_request_password_reset(client):
    login(client, STRANGER, "x", ip(4))
    r = client.post("/api/auth/forgot-password", json={"email": ADMIN}, headers=ip(4))
    assert r.status_code == 403


def test_internal_or_unknown_ip_is_never_banned_forever(client, test_password):
    """Proxy noto'g'ri sozlansa hamma 127.0.0.1/10.x bo'lib ko'rinadi — uni
    umrbod bloklash adminni ham tashqarida qoldirardi. Bunday manzil faqat
    vaqtinchalik blok oladi."""
    for h in ({"X-Forwarded-For": "10.0.0.5"}, {"X-Forwarded-For": "127.0.0.1"}, {}):
        assert login(client, STRANGER, "x", h).status_code == 401
        assert login(client, ADMIN, test_password, h).status_code == 200
    assert not guard.bans


def test_allowlisted_ip_is_never_banned(client, test_password):
    assert login(client, STRANGER, "x", ip(7, net=9)).status_code == 401
    assert login(client, ADMIN, test_password, ip(7, net=9)).status_code == 200


def test_ipv6_ban_covers_whole_64(client, test_password):
    login(client, STRANGER, "x", {"X-Forwarded-For": "2a01:4f8:1:2:aaaa::1"})
    r = login(client, ADMIN, test_password, {"X-Forwarded-For": "2a01:4f8:1:2:bbbb::9"})
    assert r.status_code == 403
    r = login(client, ADMIN, test_password, {"X-Forwarded-For": "2a01:4f8:1:3::1"})
    assert r.status_code == 200


# ══════════ 2. Noto'g'ri parol -> o'sib boruvchi vaqtinchalik blok ══════════

def test_wrong_password_escalating_lock(client, test_password, clock):
    h = ip(10)
    assert login(client, ADMIN, "bad1", h).status_code == 401            # 1-xato: jazosiz
    r = login(client, ADMIN, "bad2", h)                                   # 2-xato -> 60s
    assert r.status_code == 401 and r.headers["retry-after"] == "60"

    r = login(client, ADMIN, test_password, h)                            # blok ichida to'g'ri parol ham yo'q
    assert r.status_code == 429 and 0 < int(r.headers["retry-after"]) <= 61

    clock[0] += 61
    r = login(client, ADMIN, "bad3", h)                                   # 3-xato -> 15 daqiqa
    assert r.status_code == 401 and r.headers["retry-after"] == "900"
    clock[0] += 899
    assert login(client, ADMIN, test_password, h).status_code == 429
    clock[0] += 2
    r = login(client, ADMIN, "bad4", h)                                   # 4-xato -> 1 soat
    assert r.headers["retry-after"] == "3600"
    clock[0] += 3601
    r = login(client, ADMIN, "bad5", h)                                   # 5-xato -> 2 soat
    assert r.headers["retry-after"] == "7200"

    # Boshqa IP'dagi haqiqiy admin bundan zarar ko'rmaydi
    assert login(client, ADMIN, test_password, ip(11)).status_code == 200


def test_lock_is_capped_at_24h():
    assert guard._lock_seconds(1) == 0
    assert [guard._lock_seconds(n) for n in (2, 3, 4, 5, 6)] == [60, 900, 3600, 7200, 14400]
    assert guard._lock_seconds(50) == 86400
    assert guard._lock_seconds(10_000) == 86400


def test_successful_login_resets_failures(client, test_password, clock):
    h = ip(12)
    assert login(client, ADMIN, "bad", h).status_code == 401
    assert login(client, ADMIN, test_password, h).status_code == 200
    client.cookies.clear()
    # hisob nolga qaytgan: yana bitta xato — yana jazosiz
    r = login(client, ADMIN, "bad", h)
    assert r.status_code == 401 and "retry-after" not in r.headers
    assert login(client, ADMIN, test_password, h).status_code == 200


def test_parallel_burst_cannot_try_many_passwords(client):
    """12 ta so'rov BIR VAQTDA: birinchi xato qayd etilguncha qolganlari
    darvozadan o'tib ulgurmasligi kerak — ko'pi bilan 2 ta parol tekshiriladi
    (1-xato jazosiz, 2-xato blok), qolgani 429."""
    from concurrent.futures import ThreadPoolExecutor

    def attempt(i):
        return login(client, ADMIN, f"guess-{i}", ip(13)).status_code

    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(attempt, range(12)))
    assert codes.count(401) <= 2, codes
    assert set(codes) <= {401, 429}, codes
    assert guard.fails[ip_key("45.9.1.13")][0] <= 2


def test_only_one_password_check_at_a_time_per_client():
    """Parallel so'rovlar bilan bir yo'la ko'p parol sinab bo'lmaydi."""
    assert guard.begin("45.9.1.99") is True
    assert guard.begin("45.9.1.99") is False
    guard.end("45.9.1.99")
    assert guard.begin("45.9.1.99") is True
    guard.end("45.9.1.99")


# ══════════ 3. Qalqon — taqsimlangan hujumda login to'xtatiladi ══════════

def _trip_shield(client):
    """5 ta turli IP'dan bittadan xato urinish. Hujumchilarda adminning
    cookie'lari yo'q — shuning uchun so'rovlar cookie'siz yuboriladi."""
    saved = list(client.cookies.jar)
    client.cookies.clear()
    try:
        for n in range(20, 25):
            assert login(client, STRANGER, "x", ip(n)).status_code == 401
    finally:
        client.cookies.clear()
        for c in saved:
            client.cookies.jar.set_cookie(c)


def test_many_ips_pause_login_for_everyone(client, test_password, clock):
    _trip_shield(client)
    assert guard.lockdown_left() > 0

    # Hech qachon xato qilmagan yangi IP, TO'G'RI parol — baribir yopiq
    r = login(client, ADMIN, test_password, ip(30))
    assert r.status_code == 503
    assert 0 < int(r.headers["retry-after"]) <= 901
    assert "set-cookie" not in r.headers

    # Parolni tiklash (qutqaruv yo'li) qalqon paytida ham ishlaydi
    r = client.post("/api/auth/forgot-password", json={"email": "nobody@example.com"}, headers=ip(30))
    assert r.status_code == 200

    # Muddat tugadi — login o'zi ochiladi
    clock[0] += 901
    assert login(client, ADMIN, test_password, ip(30)).status_code == 200


def test_shield_duration_doubles_when_attack_repeats(client, clock):
    _trip_shield(client)
    assert 899 <= guard.lockdown_left() <= 901
    clock[0] += 1000
    for n in range(40, 45):
        login(client, STRANGER, "x", ip(n))
    assert 1799 <= guard.lockdown_left() <= 1801


def test_request_flood_from_several_ips_pauses_login(client, test_password, clock):
    """Xato/to'g'riligidan qat'i nazar: bir daqiqada 3+ IP'dan 40 ta login so'rovi."""
    for i in range(40):
        login(client, ADMIN, "bad", ip(50 + i % 3))
        if guard.lockdown_left():
            break
    assert guard.lockdown_left() > 0
    assert login(client, ADMIN, test_password, ip(60)).status_code == 503


def test_single_ip_flood_does_not_pause_login(client, test_password, clock):
    for _ in range(60):
        login(client, ADMIN, "bad", ip(70))
    assert guard.lockdown_left() == 0
    assert login(client, ADMIN, test_password, ip(71)).status_code == 200


def test_lockdown_survives_restart(client, test_password, clock):
    _trip_shield(client)
    guard.reset()
    client.portal.call(guard.sync, True)
    assert login(client, ADMIN, test_password, ip(31)).status_code == 503


# ══════════ Ishonchli qurilma ══════════

def test_trusted_device_can_log_in_during_lockdown(client, test_password, clock):
    assert login(client, ADMIN, test_password, ip(80)).status_code == 200   # qurilma cookie'si olindi
    assert client.cookies.get(DEVICE_COOKIE)
    _trip_shield(client)
    # Shu brauzer (cookie bor) butunlay boshqa IP'dan ham kira oladi...
    assert login(client, ADMIN, test_password, ip(81)).status_code == 200
    # ...lekin parol baribir shart
    assert login(client, ADMIN, "bad", ip(81)).status_code == 401
    # Cookie'siz mijoz — yopiq
    client.cookies.clear()
    assert login(client, ADMIN, test_password, ip(81)).status_code == 503


def test_trusted_device_email_typo_is_not_banned(client, test_password):
    assert login(client, ADMIN, test_password, ip(82)).status_code == 200
    assert login(client, "tset@promtchi.local", test_password, ip(82)).status_code == 401
    assert not guard.bans
    assert login(client, ADMIN, test_password, ip(82)).status_code == 200


def test_trusted_device_survives_ban_and_lock_of_shared_ip(client, test_password):
    """Mobil operator NAT'i: hujumchi admin bilan bitta tashqi IP'da. U IP'ni
    bloklatib qo'ysa ham adminning o'z brauzeri kira oladi."""
    assert login(client, ADMIN, test_password, ip(83)).status_code == 200
    device = client.cookies.get(DEVICE_COOKIE)
    client.cookies.clear()
    assert login(client, STRANGER, "x", ip(83)).status_code == 401          # hujumchi -> IP umrbod blok
    assert login(client, ADMIN, test_password, ip(83)).status_code == 403
    client.cookies.set(DEVICE_COOKIE, device)
    assert login(client, ADMIN, test_password, ip(83)).status_code == 200


def test_trusted_device_still_has_its_own_password_lock(client, test_password, clock):
    """O'g'irlangan qurilma cookie'si parolni cheksiz sinash imkonini bermaydi —
    IP almashtirish ham yordam bermaydi (hisob qurilmaga bog'langan)."""
    assert login(client, ADMIN, test_password, ip(84)).status_code == 200
    assert login(client, ADMIN, "bad", ip(85)).status_code == 401
    assert login(client, ADMIN, "bad", ip(86)).status_code == 401
    assert login(client, ADMIN, test_password, ip(87)).status_code == 429


def test_device_cookie_of_removed_admin_gives_nothing(client, test_password, clock):
    _trip_shield(client)
    client.cookies.set(DEVICE_COOKIE, make_device_token("removed@promtchi.local"))
    assert login(client, ADMIN, test_password, ip(88)).status_code == 503


def test_forged_or_wrong_kind_of_cookie_is_not_a_device(client, test_password, clock):
    assert read_device(create_token(ADMIN)) is None      # sessiya tokeni qurilma emas
    assert read_device("not-a-jwt") is None
    assert read_device(None) is None
    _trip_shield(client)
    client.cookies.set(DEVICE_COOKIE, create_token(ADMIN))
    assert login(client, ADMIN, test_password, ip(89)).status_code == 503


def test_device_cookie_does_not_authenticate(client, test_password):
    assert login(client, ADMIN, test_password, ip(90)).status_code == 200
    device = client.cookies.get(DEVICE_COOKIE)
    client.cookies.clear()
    client.cookies.set("admin_session", device)          # qurilma cookie'sini sessiya o'rnida ishlatish
    assert client.get("/api/admin/account").status_code == 401
    # Kalit bir xil bo'lib qolgan taqdirda ham tur ("typ") bo'yicha rad etiladi
    import jwt as pyjwt
    from app.config import settings
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    forged = pyjwt.encode(
        {"typ": "device", "sub": ADMIN, "jti": "x", "iat": now, "exp": now + timedelta(days=1)},
        settings.JWT_SECRET, algorithm=settings.JWT_ALG,
    )
    client.cookies.set("admin_session", forged)
    assert client.get("/api/admin/account").status_code == 401


# ══════════ Boshqaruv (faqat super admin) ══════════

def test_admin_can_list_and_unban(client, test_password):
    login(client, STRANGER, "x", ip(100))
    assert client.get("/api/admin/login-guard").status_code == 401         # login qilinmagan

    assert login(client, ADMIN, test_password, ip(101)).status_code == 200
    snap = client.get("/api/admin/login-guard").json()
    assert snap["bans_total"] == 1
    assert snap["bans"][0]["ip"] == "45.9.1.100" and snap["bans"][0]["email"] == STRANGER

    assert client.post("/api/admin/login-guard/unban", json={"ip": "45.9.1.100"}).status_code == 200
    assert client.post("/api/admin/login-guard/unban", json={"ip": "45.9.1.100"}).status_code == 404
    client.cookies.clear()
    assert login(client, ADMIN, test_password, ip(100)).status_code == 200


def test_admin_can_lift_lockdown(client, test_password, clock):
    assert login(client, ADMIN, test_password, ip(102)).status_code == 200  # sessiya + qurilma
    _trip_shield(client)
    assert client.get("/api/admin/login-guard").json()["lockdown"]["active"] is True
    assert client.post("/api/admin/login-guard/lift").status_code == 200
    client.cookies.clear()
    assert login(client, ADMIN, test_password, ip(103)).status_code == 200


def test_guard_admin_api_requires_super_admin(client, make_account, login_as):
    make_account("manager.guard@promtchi.local", "ManagerPass123!", "manager")
    c = login_as("manager.guard@promtchi.local", "ManagerPass123!")
    assert c.get("/api/admin/login-guard").status_code == 403
    assert c.post("/api/admin/login-guard/lift").status_code == 403
    assert c.post("/api/admin/login-guard/unban", json={"ip": "1.2.3.4"}).status_code == 403


# ══════════ IP'ni soxtalashtirish ══════════

def test_cf_connecting_ip_trusted_only_from_cloudflare_edge():
    cf_edge, attacker, victim = "173.245.48.10", "45.9.1.200", "45.9.1.201"
    # Cloudflare orqali kelgan haqiqiy so'rov
    assert client_ip({"x-forwarded-for": f"{victim}, {cf_edge}", "cf-connecting-ip": victim}, "127.0.0.1", True) == victim
    # Origin'ga to'g'ridan-to'g'ri ulanib, header'ni o'zi yozgan hujumchi
    assert client_ip({"x-forwarded-for": attacker, "cf-connecting-ip": victim}, "127.0.0.1", True) == attacker
    # XFF'ni ham soxtalashtirsa — proxy qo'shgan oxirgi element (o'zining IP'si) hisobga olinadi
    assert client_ip(
        {"x-forwarded-for": f"{victim}, {cf_edge}, {attacker}", "cf-connecting-ip": victim}, "127.0.0.1", True
    ) == attacker
    # Proxy'ga ishonilmasa header'lar umuman o'qilmaydi
    assert client_ip({"x-forwarded-for": victim, "cf-connecting-ip": victim}, "9.9.9.9", False) == "9.9.9.9"


def test_spoofed_cf_header_cannot_get_someone_else_banned(client, test_password):
    """Hujumchi adminning IP'sini CF-Connecting-IP'ga yozib, uni bloklatmoqchi."""
    h = {"X-Forwarded-For": "45.9.1.210", "CF-Connecting-IP": "45.9.1.211"}
    assert login(client, STRANGER, "x", h).status_code == 401
    assert ip_key("45.9.1.210") in guard.bans        # o'zi bloklandi
    assert ip_key("45.9.1.211") not in guard.bans    # jabrlanuvchi emas
    assert login(client, ADMIN, test_password, ip(211)).status_code == 200


def test_cross_site_form_post_cannot_get_admin_ip_banned(client, test_password):
    """Begona sayt admin brauzeridan yashirincha login so'rovi yubortirib, uning
    IP'sini bloklatmoqchi. Brauzer CORS ruxsatisiz faqat "oddiy" content-type
    yubora oladi — bunday so'rov urinish deb hisoblanmasligi kerak."""
    body = '{"email": "hacker@example.com", "password": "x"}'
    for ctype in ("text/plain", "application/x-www-form-urlencoded"):
        r = client.post("/api/auth/login", content=body, headers={**ip(220), "Content-Type": ctype})
        assert r.status_code == 422
    assert not guard.bans
    assert login(client, ADMIN, test_password, ip(220)).status_code == 200


def test_ip_key_normalisation():
    assert ip_key("45.9.1.1") == "45.9.1.1"
    assert ip_key("::ffff:45.9.1.1") == "45.9.1.1"
    assert ip_key("2a01:4f8:1:2:3:4:5:6") == "2a01:4f8:1:2::/64"
    assert ip_key("") == "unknown"
