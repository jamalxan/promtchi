"""IP aniqlash va rate-limit (token bucket).

Nega token bucket va nima uchun "har 30 soniyada 1 ta" emas:
  Eski mantiq bitta IP dan 30 soniyada 1 ta arizaga ruxsat berardi. Reverse-proxy
  ortida BARCHA foydalanuvchilar bitta IP (proxy) sifatida ko'rinadi, ya'ni butun
  sayt daqiqasiga 2 ta ariza qabul qilardi. Bundan tashqari bitta ofis yoki uyali
  operator NAT'i ortidagi odamlar ham bir-birini bloklardi.

  Token bucket burst'ga ruxsat beradi (masalan 10 daqiqada 5 ta), shuning uchun
  real odamlar bloklanmaydi, spam esa baribir to'xtatiladi.
"""
import ipaddress
import os
import time

# Cloudflare edge tarmoqlari (https://www.cloudflare.com/ips-v4 va /ips-v6,
# 2026-11-12 holatiga). `CF-Connecting-IP` header'iga FAQAT so'rov shu
# tarmoqlardan kelgan bo'lsa ishoniladi. Cloudflare yangi diapazon qo'shsa —
# kodga tegmasdan TRUSTED_EDGE_CIDRS (vergul bilan) orqali kengaytiriladi.
_CLOUDFLARE_CIDRS = (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
    "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
)


def parse_networks(items) -> list:
    """Matnli IP/CIDR ro'yxatini tarmoqlarga aylantiradi (yaroqsizlari tashlanadi)."""
    nets = []
    for raw in items:
        raw = raw.strip()
        if not raw:
            continue
        try:
            nets.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            pass
    return nets


_EDGE_NETS = parse_networks(
    list(_CLOUDFLARE_CIDRS) + os.getenv("TRUSTED_EDGE_CIDRS", "").split(",")
)


def ip_in_networks(ip: str, nets) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr.version == n.version and addr in n for n in nets)


def client_ip(headers, peer_host: str, trust_proxy: bool, hops: int = 1) -> str:
    """Haqiqiy mijoz IP'si. `headers` — .get() ga ega mapping (starlette Headers).

    trust_proxy=False bo'lsa faqat TCP peer IP ishlatiladi (header'lar
    soxtalashtirilishi mumkin, shuning uchun ishonchsiz proxy'da o'qilmaydi).

    trust_proxy=True bo'lganda ham `CF-Connecting-IP` KO'R-KO'RONA o'qilmaydi:
    origin serverga Cloudflare'ni chetlab to'g'ridan-to'g'ri ulangan odam bu
    header'ni o'zi yozib yubora oladi — shu bilan IP blokini aylanib o'tar yoki
    BEGONA (masalan adminning) IP'sini bloklatib qo'yar edi. Shuning uchun
    avval bizga eng yaqin proxy ko'rgan manzil (X-Forwarded-For'ning o'ngdan
    `hops`-inchi elementi) olinadi; u Cloudflare tarmog'idan bo'lsagina
    `CF-Connecting-IP` qabul qilinadi, aks holda o'sha manzilning o'zi mijoz.
    """
    if not trust_proxy:
        return peer_host or "unknown"

    edge = ""
    xff = headers.get("x-forwarded-for")
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            # o'ngdan `hops`-inchi element — bizga eng yaqin ishonchli proxy'dan keyingisi
            edge = parts[max(0, len(parts) - hops)]
    if not edge:
        edge = (headers.get("x-real-ip") or "").strip() or (peer_host or "")

    cf = (headers.get("cf-connecting-ip") or "").strip()
    if cf and ip_in_networks(edge, _EDGE_NETS):
        return cf
    return edge or "unknown"


class TokenBucket:
    """Xotiradagi token bucket. Kalit boshiga ikkita float — juda ixcham.

    Eslatma: bir nechta uvicorn worker ishlatilsa har bir worker o'z hisobini
    yuritadi (limit worker soniga ko'payadi). Qat'iy global limit kerak bo'lsa
    Redis backend qo'shish kerak.
    """

    __slots__ = ("capacity", "rate", "max_keys", "_b")

    def __init__(self, capacity: int, window_seconds: int, max_keys: int = 50_000):
        self.capacity = float(max(1, capacity))
        self.rate = self.capacity / max(1, window_seconds)  # token/sekund
        self.max_keys = max_keys
        self._b: dict[str, list[float]] = {}  # key -> [tokens, last_seen]

    def hit(self, key: str, cost: float = 1.0) -> tuple[bool, int]:
        """(ruxsat, retry_after_seconds) qaytaradi."""
        now = time.monotonic()
        slot = self._b.get(key)
        if slot is None:
            if len(self._b) >= self.max_keys:
                self._prune(now)
            slot = [self.capacity, now]
            self._b[key] = slot

        tokens = min(self.capacity, slot[0] + (now - slot[1]) * self.rate)
        slot[1] = now
        if tokens >= cost:
            slot[0] = tokens - cost
            return True, 0
        slot[0] = tokens
        return False, max(1, int((cost - tokens) / self.rate) + 1)

    def peek(self, key: str, cost: float = 1.0) -> tuple[bool, int]:
        """Token yemasdan tekshirish (login uchun: faqat xato urinish jazolanadi)."""
        slot = self._b.get(key)
        if slot is None:
            return True, 0
        tokens = min(self.capacity, slot[0] + (time.monotonic() - slot[1]) * self.rate)
        if tokens >= cost:
            return True, 0
        return False, max(1, int((cost - tokens) / self.rate) + 1)

    def _prune(self, now: float) -> None:
        """To'lgan (ya'ni faol bo'lmagan) kalitlarni tashlaymiz."""
        full = self.capacity - 1e-9
        drop = [
            k for k, s in self._b.items()
            if min(self.capacity, s[0] + (now - s[1]) * self.rate) >= full
        ]
        for k in drop:
            self._b.pop(k, None)
        if len(self._b) >= self.max_keys:  # hali ham to'la — eng eskilarini tashlaymiz
            for k, _ in sorted(self._b.items(), key=lambda kv: kv[1][1])[: self.max_keys // 4]:
                self._b.pop(k, None)

    def __len__(self) -> int:
        return len(self._b)


class MinInterval:
    """Bitta kalit uchun minimal interval (ikki marta bosishdan himoya)."""

    __slots__ = ("seconds", "max_keys", "_t")

    def __init__(self, seconds: int, max_keys: int = 50_000):
        self.seconds = seconds
        self.max_keys = max_keys
        self._t: dict[str, float] = {}

    def hit(self, key: str) -> tuple[bool, int]:
        if self.seconds <= 0:
            return True, 0
        now = time.monotonic()
        last = self._t.get(key)
        if last is not None and now - last < self.seconds:
            return False, max(1, int(self.seconds - (now - last)) + 1)
        if len(self._t) >= self.max_keys:
            cutoff = now - self.seconds
            for k in [k for k, v in self._t.items() if v < cutoff]:
                self._t.pop(k, None)
        self._t[key] = now
        return True, 0
