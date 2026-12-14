"""Async SQLAlchemy: engine, session, modellar.

Konkurentlik uchun muhim:
  • SQLite  — WAL rejimi + busy_timeout, aks holda 1000 bir vaqtdagi yozuvda
              "database is locked" xatosi chiqadi.
  • Pool    — default 5+10 ulanish 1000 konkurent so'rovda tugab qoladi
              (QueuePool TimeoutError). Sozlamalar config.py da.
"""
from datetime import datetime, timezone

from sqlalchemy import (
    JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, Numeric,
    String, Text, event, func, select, text, update,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from . import crm_constants as crm
from .config import settings

_kwargs: dict = {"echo": False, "pool_pre_ping": True}

if settings.is_sqlite:
    # SQLite'da yozuv baribir ketma-ket bo'ladi; pul asosan o'qish uchun.
    _kwargs.update(
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        connect_args={"timeout": settings.SQLITE_BUSY_TIMEOUT_MS / 1000},
    )
else:
    _kwargs.update(
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_recycle=settings.DB_POOL_RECYCLE,
    )

engine = create_async_engine(settings.DATABASE_URL, **_kwargs)

if settings.is_sqlite:

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _rec):
        """Har bir ulanishda WAL + busy_timeout — konkurent yozuv uchun shart."""
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute(f"PRAGMA busy_timeout={settings.SQLITE_BUSY_TIMEOUT_MS}")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA cache_size=-16000")  # ~16 MB sahifa keshi
        cur.close()

SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

class Content(Base):
    """Sayt kontenti — bitta JSON hujjat (packages/team/testimonials/cases).

    Frontenddagi DATA tuzilmasi bilan birebir mos; admin panel butun
    hujjatni PUT qiladi — versiya har saqlashda +1 bo'ladi.
    """

    __tablename__ = "content"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

class Lead(Base):
    """Aloqa formasi arizalari — CRM Kanban voronkasining asosiy jadvali.

    stage — 8 bosqichli voronka (app/crm_constants.py STAGE_SLUGS), Kanban
    ustunlari va Telegram inline tugmalari shu tartibga qat'iy amal qiladi.

    Eski `status` ("new"/"replied") va `tg_sent` ustunlari CRM Kanban bilan
    to'liq ALMASHTIRILDI (endi hech qayerda o'qilmaydi/yozilmaydi) — lekin
    ustunlarning o'zi bazadan REMOVE qilinmadi: ishlab turgan production
    bazasida DROP COLUMN xavfli va keraksiz (SQLite eski versiyalarida
    umuman ishlamasligi mumkin), shuning uchun ular shunchaki "orphan"
    holida qoladi. Bir martalik ma'lumot ko'chirish (`status='replied'`
    bo'lgan eski arizalarni `stage='in_work'`ga o'tkazish) `run_data_fixups()`
    da bajariladi.

    `contact`/`full_name` kabi promptdagi nomlar ATAYLAB ishlatilmadi —
    mavjud `name`/`phone` ustunlari (va ularga tayangan barcha eski kod:
    LeadIn, admin.html, telegram.py) o'zgarishsiz qoladi, faqat YANGI
    maydonlar (`contact_normalized`, `contact_type`) qo'shildi.
    """

    __tablename__ = "leads"
    __table_args__ = (
        Index("ix_leads_created_at", "created_at"),
        Index("ix_leads_stage_position", "stage", "position"),
        Index("ix_leads_contact_normalized", "contact_normalized"),
        Index("ix_leads_assigned_to", "assigned_to"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str] = mapped_column(String(120), default="")
    contact_normalized: Mapped[str] = mapped_column(String(80), default="")
    contact_type: Mapped[str] = mapped_column(String(16), default="other")
    project_type: Mapped[str] = mapped_column(String(60), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str] = mapped_column(String(64), default="")

    # Eski (endi ishlatilmaydigan) maydonlar — pastdagi izohga qarang.
    status: Mapped[str] = mapped_column(String(16), default="new", nullable=False)
    tg_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    stage: Mapped[str] = mapped_column(String(20), default=crm.DEFAULT_STAGE, nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    assigned_to: Mapped[str | None] = mapped_column(
        String(200), ForeignKey("admin_accounts.email", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(20), default=crm.DEFAULT_SOURCE, nullable=False)
    budget: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tg_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tg_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tg_sync_state: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    tg_last_error: Mapped[str] = mapped_column(Text, default="")

    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    stage_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "phone": self.phone,
            "contact_normalized": self.contact_normalized,
            "contact_type": self.contact_type,
            "project_type": self.project_type,
            "message": self.message,
            # status/tg_sent — CRM stage-tizimi bilan ALMASHTIRILDI (endi
            # yozilmaydi), lekin hozircha as_dict()da qoladi: eski Arizalar
            # sahifasi (static/admin.html) va Telegramning eski 2-holatli
            # tugmasi CRM Backend API/Kanban UI bosqichlarida almashtirilmaguncha
            # shu maydonlarga tayanadi — ular olib tashlanguncha sinmasin.
            "status": self.status or "new",
            "tg_sent": bool(self.tg_sent),
            "stage": self.stage or crm.DEFAULT_STAGE,
            "position": self.position,
            "assigned_to": self.assigned_to,
            "source": self.source or crm.DEFAULT_SOURCE,
            "budget": float(self.budget) if self.budget is not None else None,
            "next_action_at": self.next_action_at.isoformat() if self.next_action_at else None,
            "tg_message_id": self.tg_message_id,
            "tg_chat_id": self.tg_chat_id,
            "tg_sync_state": self.tg_sync_state,
            "tg_last_error": self.tg_last_error,
            "is_archived": bool(self.is_archived),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "stage_changed_at": self.stage_changed_at.isoformat() if self.stage_changed_at else None,
        }

class LeadStageHistory(Base):
    """Har bir bosqich o'tishi — Kanban'dagi "Tarix" timeline'i shu yerdan o'qiladi.

    changed_by=None — tizim (masalan avtomatik `new`ga qo'yilishi); aks holda
    o'zgartirgan admin emaili.
    """

    __tablename__ = "lead_stage_history"
    __table_args__ = (Index("ix_lsh_lead_id", "lead_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(Integer, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    from_stage: Mapped[str] = mapped_column(String(20), default="")
    to_stage: Mapped[str] = mapped_column(String(20), nullable=False)
    changed_by: Mapped[str | None] = mapped_column(
        String(200), ForeignKey("admin_accounts.email", ondelete="SET NULL"), nullable=True
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "lead_id": self.lead_id,
            "from_stage": self.from_stage,
            "to_stage": self.to_stage,
            "changed_by": self.changed_by,
            "changed_at": self.changed_at.isoformat() if self.changed_at else None,
            "duration_seconds": self.duration_seconds,
        }

class LeadNote(Base):
    """Menejer qo'ng'iroqdan keyin yozadigan qisqa izoh."""

    __tablename__ = "lead_notes"
    __table_args__ = (Index("ix_lead_notes_lead_id", "lead_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(Integer, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    author: Mapped[str] = mapped_column(String(200), ForeignKey("admin_accounts.email", ondelete="SET NULL"), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "lead_id": self.lead_id,
            "author": self.author,
            "text": self.text,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

class Post(Base):
    """Blog/yangilik postlari — landing'da alohida bo'limda va /{lang}/blog/{slug}/
    SEO sahifasida chiqadi (TZ 6-bo'lim: to'liq admin maydonlari).

    `lang` — har post BITTA tilga tegishli (tarjima qilingan "bir xil maqola"
    emas, mustaqil yozilgan maqola); shu sabab /{lang}/blog/ faqat o'sha tilga
    tegishli postlarni ko'rsatadi va hreflang alternate faqat o'ziga (+ x-default,
    agar uz bo'lsa) beriladi — boshqa tilda "tarjimasi bor" deb yolg'on da'vo
    qilinmaydi.
    """

    __tablename__ = "posts"
    __table_args__ = (Index("ix_posts_created_at", "created_at"), Index("ix_posts_lang", "lang"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="")
    excerpt: Mapped[str] = mapped_column(Text, default="")
    image: Mapped[str] = mapped_column(String(1000), default="")
    video: Mapped[str] = mapped_column(String(1000), default="")
    category: Mapped[str] = mapped_column(String(80), default="")
    tags: Mapped[str] = mapped_column(String(300), default="")  # vergul bilan ajratilgan
    author: Mapped[str] = mapped_column(String(120), default="")
    lang: Mapped[str] = mapped_column(String(2), default="uz", nullable=False)
    seo_title: Mapped[str] = mapped_column(String(200), default="")
    seo_description: Mapped[str] = mapped_column(String(300), default="")
    noindex: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "excerpt": self.excerpt,
            "image": self.image,
            "video": self.video,
            "category": self.category,
            "tags": self.tags,
            "author": self.author,
            "lang": self.lang or "uz",
            "seo_title": self.seo_title,
            "seo_description": self.seo_description,
            "noindex": bool(self.noindex),
            "published": bool(self.published),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

class Review(Base):
    """Mijoz fikri — FOYDALANUVCHI yozadi, admin tahrirlay OLMAYDI.

    Admin faqat moderatsiya qiladi: tasdiqlash (approved) yoki o'chirish.
    Matnni o'zgartirish imkoni ataylab yo'q — fikr mijozning o'z so'zi.
    Yozish uchun mijozga berilgan bir martalik kod (ReviewCode) talab qilinadi,
    shuning uchun faqat haqiqiy mijozlar fikr qoldira oladi.
    """

    __tablename__ = "reviews"
    __table_args__ = (Index("ix_reviews_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(120), default="")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    company: Mapped[str] = mapped_column(String(120), default="")
    code: Mapped[str] = mapped_column(String(32), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self, admin: bool = False) -> dict:
        d = {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "company": self.company,
            "text": self.text,
            "rating": self.rating,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        if admin:
            d["approved"] = bool(self.approved)
            d["code"] = self.code
        return d

class ReviewCode(Base):
    """Fikr yozish uchun bir martalik kod — admin mijozga beradi."""

    __tablename__ = "review_codes"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    client: Mapped[str] = mapped_column(String(160), default="")
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "client": self.client,
            "used": self.used_at is not None,
            "used_at": self.used_at.isoformat() if self.used_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

class Service(Base):
    """Xizmat sahifasi (/{lang}/xizmatlar/{slug}/) — admin-tahrirlanadigan (TZ 19-bo'lim).

    `key` — barcha tillarda bir xil, hreflang/related-link va seed bilan
    solishtirish uchun barqaror ichki identifikator (URL'da ishlatilmaydi).
    `data_{lang}` — nav/h1/title/meta/value/for_whom/problem/solution/
    includes/features/tech/price_note/faq maydonlarini saqlaydigan JSON
    hujjat (app/content/services.py'dagi eski Python dict bilan bir xil
    shakl — templates/service_detail.html shu maydonlarga tayanadi).
    """

    __tablename__ = "services"
    __table_args__ = (Index("ix_services_order", "order"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    slug_uz: Mapped[str] = mapped_column(String(140), nullable=False)
    slug_ru: Mapped[str] = mapped_column(String(140), nullable=False)
    slug_en: Mapped[str] = mapped_column(String(140), nullable=False)
    data_uz: Mapped[dict] = mapped_column(JSON, nullable=False)
    data_ru: Mapped[dict] = mapped_column(JSON, nullable=False)
    data_en: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        # `slug` har tilning o'z dict'i ICHIDA ham takrorlanadi (data_{lang}'da
        # saqlanmasa ham) — admin.html forma va app/pages.py::service_detail
        # ikkalasi ham `s[lang]["slug"]`ga tayanadi, bitta joyda o'zgarsa
        # ikkalasi ham sinxron qolishi uchun shu yerda birlashtiriladi.
        return {
            "id": self.id,
            "key": self.key,
            "order": self.order,
            "published": bool(self.published),
            "slugs": {"uz": self.slug_uz, "ru": self.slug_ru, "en": self.slug_en},
            "uz": {**self.data_uz, "slug": self.slug_uz},
            "ru": {**self.data_ru, "slug": self.slug_ru},
            "en": {**self.data_en, "slug": self.slug_en},
            # sitemap <lastmod> uchun — faqat qator haqiqatan o'zgarganda yangilanadi
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

class PortfolioCase(Base):
    """Portfolio case (/{lang}/portfolio/{slug}/) — admin-tahrirlanadigan (TZ 19-bo'lim).

    `data_{lang}` shakli app/content/portfolio.py'dagi eski Python dict bilan
    bir xil: title/cat/client/duration/short/problem/solution/result/tech/meta.

    `image` — case'ning skrinshoti (TZ 13-bo'lim: "Screenshots"); tilga bog'liq
    EMAS (bitta loyiha uchun bitta rasm, 3 tilda takror kiritilmasin) — shu
    sabab top-level ustun, data_{lang} ichida emas. Bo'sh bo'lsa <head>dagi
    og:image umumiy org.logo'ga qaytadi (app/pages.py::_base_ctx).
    """

    __tablename__ = "portfolio_cases"
    __table_args__ = (Index("ix_portfolio_cases_order", "order"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    image: Mapped[str] = mapped_column(String(1000), default="")
    slug_uz: Mapped[str] = mapped_column(String(140), nullable=False)
    slug_ru: Mapped[str] = mapped_column(String(140), nullable=False)
    slug_en: Mapped[str] = mapped_column(String(140), nullable=False)
    data_uz: Mapped[dict] = mapped_column(JSON, nullable=False)
    data_ru: Mapped[dict] = mapped_column(JSON, nullable=False)
    data_en: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        # slug takrorlanishi haqida Service.as_dict()dagi izohga qarang.
        return {
            "id": self.id,
            "key": self.key,
            "order": self.order,
            "published": bool(self.published),
            "image": self.image,
            "slugs": {"uz": self.slug_uz, "ru": self.slug_ru, "en": self.slug_en},
            "uz": {**self.data_uz, "slug": self.slug_uz},
            "ru": {**self.data_ru, "slug": self.slug_ru},
            "en": {**self.data_en, "slug": self.slug_en},
            # sitemap <lastmod> uchun — faqat qator haqiqatan o'zgarganda yangilanadi
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

class FaqItem(Base):
    """/{lang}/faq/ sahifasidagi to'liq savol-javob — admin-tahrirlanadigan (TZ 19-bo'lim).

    Ilgari app/content/faq.py'da qattiq yozilgan 24 ta juftlik edi (Service/
    PortfolioCase kabi endi DB yagona manba). Slug talab qilinmaydi — FAQ
    o'z sahifasiga ega emas, /faq/ ro'yxatida ko'rsatiladi.

    `service_key` — bo'sh bo'lsa umumiy (kompaniya darajasidagi) savol; aks
    holda `Service.key`ga ishora qiladi va o'sha xizmat sahifasida ham
    ko'rsatiladi (TZ 14-bo'lim: "Category yoki service bilan bog'lash",
    "FAQ ... service page'da server-rendered/indexable bo'lishi").
    `show_on_home` — TRUE bo'lsa bosh sahifadagi qisqa "Savol-javob" bo'limida
    ham chiqadi (TZ 14: "Home'da ko'rsatish/ko'rsatmaslik") — ilgari alohida,
    mustaqil Content.data.faq (3 ta) bor edi, endi shu yagona jadvaldan
    tanlab ko'rsatiladi (ikkinchi parallel manba yo'q).
    """

    __tablename__ = "faq_items"
    __table_args__ = (Index("ix_faq_items_order", "order"), Index("ix_faq_items_service_key", "service_key"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    category: Mapped[str] = mapped_column(String(80), default="")
    service_key: Mapped[str] = mapped_column(String(60), default="")
    show_on_home: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    question_uz: Mapped[str] = mapped_column(Text, nullable=False)
    answer_uz: Mapped[str] = mapped_column(Text, nullable=False)
    question_ru: Mapped[str] = mapped_column(Text, nullable=False)
    answer_ru: Mapped[str] = mapped_column(Text, nullable=False)
    question_en: Mapped[str] = mapped_column(Text, nullable=False)
    answer_en: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "key": self.key,
            "order": self.order,
            "published": bool(self.published),
            "category": self.category,
            "service_key": self.service_key,
            "show_on_home": bool(self.show_on_home),
            # sitemap <lastmod> uchun (app/pages.py::_all_urls)
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "uz": {"question": self.question_uz, "answer": self.answer_uz},
            "ru": {"question": self.question_ru, "answer": self.answer_ru},
            "en": {"question": self.question_en, "answer": self.answer_en},
        }

class SlugRedirect(Base):
    """Xizmat/portfolio slug'i o'zgarganda avtomatik yaratiladigan 301 (TZ 27-bo'lim:
    "Slugs o'zgarsa 301 redirect yaratiladi"). `old_path`/`new_path` — to'liq
    ichki yo'l, masalan "/uz/xizmatlar/eski-slug/"."""

    __tablename__ = "slug_redirects"
    __table_args__ = (Index("ix_slug_redirects_old_path", "old_path", unique=True),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    old_path: Mapped[str] = mapped_column(String(300), nullable=False)
    new_path: Mapped[str] = mapped_column(String(300), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

class Setting(Base):
    """Kalit-qiymat sozlamalar (masalan Telegram bot token/chat ID).

    .env dagi qiymatlar default bo'lib xizmat qiladi; admin panel orqali
    o'zgartirilganlari shu jadvalda saqlanadi va ustunlik qiladi.
    """

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)

class AdminToken(Base):
    """Parolni tiklash / email qo'shish-o'chirishni tasdiqlash uchun bir martalik token.

    purpose — "reset_password" | "add_email" | "remove_email" | "set_primary".
    payload — reset_password/remove_email/set_primary uchun tegishli admin email
              (oddiy matn); add_email uchun JSON: {"email","password","password_hash"}
              (yangi hisob ASOSIY admin tasdiqlagan zahoti tayyor parol bilan
              yaratilishi uchun — parol matni faqat Telegram admin(lar)ga
              xabar yuborish uchun vaqtincha saqlanadi, token bir martalik).
    """

    __tablename__ = "admin_tokens"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

class LoginBan(Base):
    """Admin loginida UMRBOD bloklangan IP (app/loginguard.py).

    `ip` — normallashtirilgan kalit: IPv4 manzilning o'zi, IPv6 uchun /64
    tarmoq (bitta mijozga odatda butun /64 beriladi — bitta manzilni bloklash
    hech narsani to'xtatmaydi). `email` — o'sha urinishda kiritilgan (admin
    bo'lmagan) email, `ua` — brauzer; ikkalasi faqat admin ko'rishi uchun.
    """

    __tablename__ = "login_bans"

    ip: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(200), default="")
    ua: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        return {
            "ip": self.ip,
            "email": self.email,
            "ua": self.ua,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

class AdminAccount(Base):
    """Admin panelga kira oladigan hisob — har birining o'z paroli bor.

    Ko'pi bilan auth.MAX_ADMIN_ACCOUNTS ta hisob (ilova darajasida cheklanadi). Aynan bittasi
    is_primary=True — yangi email qo'shish/o'chirishni FAQAT shu hisob
    tasdiqlay oladi (tasdiqlash havolasi doim uning emailiga yuboriladi).
    password_hash bo'sh bo'lsa — hisob hali faollashtirilmagan (yangi
    qo'shilgan, egasi hali "parolni tiklash" orqali o'z parolini
    o'rnatmagan); bunday holda kirish rad etiladi.

    role — CRM ruxsatlar matritsasi uchun ("superadmin" | "admin" | "manager",
    app/crm_constants.py ADMIN_ROLES). is_primary=True bo'lgan hisob HAR DOIM
    role="superadmin" (ikkalasi sinxron saqlanadi — is_primary sайт-darajasidagi
    eski "Super Admin" ruxsatlarini, role esa CRM ruxsatlar matritsasini
    boshqaradi; ular bir xil odam uchun bir xil ma'noni bildiradi).
    """

    __tablename__ = "admin_accounts"

    email: Mapped[str] = mapped_column(String(200), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(200), default="")
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    role: Mapped[str] = mapped_column(String(20), default=crm.DEFAULT_ADMIN_ROLE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def as_dict(self) -> dict:
        return {
            "email": self.email,
            "is_primary": bool(self.is_primary),
            "role": "superadmin" if self.is_primary else self.role,
            "activated": bool(self.password_hash),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

class TelegramSettings(Base):
    """CRM Kanban'ning Telegram integratsiyasi sozlamalari — bitta qator (id=1).

    Bu — mavjud (app/telegram.py, umumiy `settings` jadvalidagi tg_bot_token/
    tg_chat_id) ariza-botining SOZLAMALARI shu jadvalga ko'chiriladi (bitta
    bot, bitta token — ikkinchi mustaqil bot ISHGA TUSHIRILMAYDI: bir xil
    tokenda ikkita getUpdates pollerini parallel ishlatish Telegram
    tomonidan 409 Conflict bilan taqiqlangan). `run_data_fixups()` eski
    qiymatlarni shifrlab shu yerga bir martalik ko'chiradi.

    bot_token_enc — app/crypto.py (Fernet) bilan shifrlangan holda saqlanadi;
    hech qachon ochiq matnda qaytarilmaydi (faqat maskalangan holda UI ga).
    """

    __tablename__ = "crm_telegram_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    bot_token_enc: Mapped[str] = mapped_column(Text, default="")
    leads_chat_id: Mapped[str] = mapped_column(String(64), default="")
    topic_thread_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notify_chat_id: Mapped[str] = mapped_column(String(64), default="")
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    send_on_create: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    edit_on_update: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_health_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_health_status: Mapped[str] = mapped_column(Text, default="")

# Eski bazalarga yangi ustunlarni qo'shish (create_all mavjud jadvalni o'zgartirmaydi)
_MIGRATIONS = [
    "ALTER TABLE leads ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'new'",
    "ALTER TABLE leads ADD COLUMN tg_sent BOOLEAN NOT NULL DEFAULT 0",
    "ALTER TABLE posts ADD COLUMN video VARCHAR(1000) DEFAULT ''",
    # ── CRM Kanban (Lead) ────────────────────────────────────────────────────
    "ALTER TABLE leads ADD COLUMN contact_normalized VARCHAR(80) DEFAULT ''",
    "ALTER TABLE leads ADD COLUMN contact_type VARCHAR(16) DEFAULT 'other'",
    "ALTER TABLE leads ADD COLUMN stage VARCHAR(20) NOT NULL DEFAULT 'new'",
    "ALTER TABLE leads ADD COLUMN position INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE leads ADD COLUMN assigned_to VARCHAR(200)",
    "ALTER TABLE leads ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'website'",
    "ALTER TABLE leads ADD COLUMN budget NUMERIC(12, 2)",
    "ALTER TABLE leads ADD COLUMN next_action_at DATETIME",
    "ALTER TABLE leads ADD COLUMN tg_message_id BIGINT",
    "ALTER TABLE leads ADD COLUMN tg_chat_id VARCHAR(64)",
    "ALTER TABLE leads ADD COLUMN tg_sync_state VARCHAR(16) NOT NULL DEFAULT 'pending'",
    "ALTER TABLE leads ADD COLUMN tg_last_error TEXT DEFAULT ''",
    "ALTER TABLE leads ADD COLUMN is_archived BOOLEAN NOT NULL DEFAULT 0",
    # NOT NULL + CURRENT_TIMESTAMP birga ADD COLUMN'da SQLite tomonidan taqiqlangan
    # ("Cannot add a NOT NULL column with default value NULL/CURRENT_TIMESTAMP") —
    # shu sabab bu ikkitasi bu yerda nullable qo'shiladi, keyin
    # run_data_fixups() ularni created_at bilan to'ldiradi.
    "ALTER TABLE leads ADD COLUMN updated_at DATETIME",
    "ALTER TABLE leads ADD COLUMN stage_changed_at DATETIME",
    # ── CRM rollar (AdminAccount) ────────────────────────────────────────────
    "ALTER TABLE admin_accounts ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'manager'",
    # ── Blog/Yangiliklar SEO maydonlari (TZ 6-bo'lim) ────────────────────────
    "ALTER TABLE posts ADD COLUMN excerpt TEXT DEFAULT ''",
    "ALTER TABLE posts ADD COLUMN category VARCHAR(80) DEFAULT ''",
    "ALTER TABLE posts ADD COLUMN tags VARCHAR(300) DEFAULT ''",
    "ALTER TABLE posts ADD COLUMN author VARCHAR(120) DEFAULT ''",
    "ALTER TABLE posts ADD COLUMN lang VARCHAR(2) NOT NULL DEFAULT 'uz'",
    "ALTER TABLE posts ADD COLUMN seo_title VARCHAR(200) DEFAULT ''",
    "ALTER TABLE posts ADD COLUMN seo_description VARCHAR(300) DEFAULT ''",
    "ALTER TABLE posts ADD COLUMN noindex BOOLEAN NOT NULL DEFAULT 0",
    # ── Portfolio screenshot (TZ 5/13-bo'lim) ────────────────────────────────
    "ALTER TABLE portfolio_cases ADD COLUMN image VARCHAR(1000) DEFAULT ''",
    # ── FAQ — category/service bog'lash, bosh sahifada ko'rsatish (TZ 14-bo'lim) ─
    "ALTER TABLE faq_items ADD COLUMN category VARCHAR(80) DEFAULT ''",
    "ALTER TABLE faq_items ADD COLUMN service_key VARCHAR(60) DEFAULT ''",
    "ALTER TABLE faq_items ADD COLUMN show_on_home BOOLEAN NOT NULL DEFAULT 0",
    # ── Testimonial ixtiyoriy kompaniya maydoni (UI audit P3.2, 2026-09-23) ──
    "ALTER TABLE reviews ADD COLUMN company VARCHAR(120) DEFAULT ''",
]

async def run_migrations(eng) -> None:
    """Yo'q ustunlarni qo'shadi; allaqachon mavjud bo'lsa jim o'tadi.

    Har bir stmt alohida tranzaksiyada — Postgres'da xato tranzaksiyani
    bekor qilsa ham keyingilariga ta'sir qilmaydi.
    """
    for stmt in _MIGRATIONS:
        try:
            async with eng.begin() as conn:
                await conn.execute(text(stmt))
        except Exception:
            pass  # ustun allaqachon bor

async def run_data_fixups(session: AsyncSession) -> None:
    """Sxema o'zgarishidan keyingi BIR MARTALIK ma'lumot ko'chirishlar.

    Idempotent — har startup'da xavfsiz qayta ishga tushadi (WHERE shartlari
    ikkinchi marta hech narsani topmaydi):
      1. Eski `status='replied'` arizalar -> `stage='in_work'` (5-savolga
         "to'liq almashtirish" javobi: eski 2-holatli tizimdan CRM
         voronkasiga bir martalik ko'chirish).
      2. `is_primary=True` hisob HAR DOIM `role='superadmin'` bo'lishi kerak
         (ikkalasi sinxron — AdminAccount docstring'iga qarang).
      3. Eski umumiy `settings` jadvalidagi tg_bot_token/tg_chat_id ->
         yangi `crm_telegram_settings` (shifrlab) — FAQAT birinchi marta,
         `crm_telegram_settings` jadvali hali bo'sh bo'lsagina.
    """
    from . import crypto  # shu yerda import — db.py crypto.py'ni har doim kerak qilmaydi

    # updated_at/stage_changed_at ALTER orqali NULL holida qo'shilgan edi
    # (SQLite NOT NULL+CURRENT_TIMESTAMP'ni ADD COLUMN'da taqiqlaydi) —
    # created_at bilan to'ldiramiz (eng mantiqiy tarixiy qiymat).
    await session.execute(
        update(Lead).where(Lead.updated_at.is_(None)).values(updated_at=Lead.created_at)
    )
    await session.execute(
        update(Lead).where(Lead.stage_changed_at.is_(None)).values(stage_changed_at=Lead.created_at)
    )
    await session.execute(
        update(Lead).where(Lead.status == "replied", Lead.stage == "new").values(stage="in_work")
    )
    await session.execute(
        update(AdminAccount).where(AdminAccount.is_primary.is_(True), AdminAccount.role != "superadmin")
        .values(role="superadmin")
    )

    existing = await session.scalar(select(TelegramSettings).where(TelegramSettings.id == 1))
    if existing is None:
        res = await session.execute(
            select(Setting.key, Setting.value).where(Setting.key.in_(["tg_bot_token", "tg_chat_id"]))
        )
        stored = dict(res.all())
        old_token = (stored.get("tg_bot_token") or "").strip()
        old_chat = (stored.get("tg_chat_id") or "").strip()
        session.add(TelegramSettings(
            id=1,
            bot_token_enc=crypto.encrypt(old_token),
            leads_chat_id=old_chat,
            is_enabled=bool(old_token),
        ))

    # 4. Content.data — TZ 1-bo'lim: admin panel orqali 3 tilni boshqarish
    #    RU/EN homepage'ga ham tegishli bo'lishi kerak. Ilgira `packages`/
    #    `team`/`testimonials` FAQAT o'zbekcha (flat list) saqlanardi —
    #    RU/EN sahifalar mustaqil qattiq-yozilgan matnga tayanardi (admin
    #    tahrirlagani ko'rinmasdi). Endi har biri `{uz:[...], ru:[...], en:[...]}`
    #    shaklida — bir martalik ko'chirish: mavjud (uz) ro'yxat saqlanadi,
    #    ru/en esa avvaldan mavjud professional tarjima (DEFAULT_CONTENT,
    #    ilgari static/index.ru.html/.en.html'da qattiq yozilgan edi) bilan
    #    to'ldiriladi — TZ 22-bo'lim: avtomatik tarjima emas.
    #    `cases`/`faq` maydonlari BUTUNLAY olib tashlanadi — homepage
    #    "Loyihalar" gridi Portfolio bazasidan (services_store), bosh
    #    sahifadagi qisqa FAQ esa FaqItem bazasidan (faq_store, TZ 14-bo'lim:
    #    "Home'da ko'rsatish/ko'rsatmaslik" — show_on_home) to'g'ridan-to'g'ri
    #    o'qiydi, ikkinchi parallel manba saqlanmaydi.
    from sqlalchemy.orm.attributes import flag_modified

    from .schemas import DEFAULT_CONTENT

    content_row = await session.get(Content, 1)
    if content_row is not None:
        data = content_row.data
        changed = False

        if "faq" in data:
            del data["faq"]
            changed = True

        for key in ("packages", "team", "testimonials"):
            if isinstance(data.get(key), list):
                data[key] = {
                    "uz": data[key],
                    "ru": DEFAULT_CONTENT[key]["ru"],
                    "en": DEFAULT_CONTENT[key]["en"],
                }
                changed = True

        if "cases" in data:
            del data["cases"]
            changed = True

        if changed:
            flag_modified(content_row, "data")

    # 5. FaqItem.category/service_key/show_on_home — bu ustunlar FaqItem
    #    jadvali ALLAQACHON seed qilingandan KEYIN qo'shildi (ALTER TABLE,
    #    mavjud qatorlar uchun bo'sh/False bilan) — bu bosh sahifadagi qisqa
    #    FAQ bo'limini BUTUNLAY BO'SH qoldirib qo'ygan edi (hech bir qator
    #    show_on_home=True emas edi, faqat yangi/bo'sh bazada seed_if_empty()
    #    to'g'ri qiymat bilan yaratardi). Mavjud 24 ta savolni `key` (q01..q24)
    #    orqali topib, BIR MARTALIK to'g'ri qiymatlar bilan to'ldiramiz —
    #    `Setting` markeri orqali faqat bir marta (keyinchalik admin shu
    #    maydonlarni qo'lda o'zgartirsa, keyingi restart buni QAYTA YOZIB
    #    YUBORMASLIGI kerak).
    backfill_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "faq_service_backfill_done")
    )
    if backfill_marker is None:
        from .faq_store import _SEED_CATEGORY, _SEED_SERVICE_KEY, _SEED_SHOW_ON_HOME

        res = await session.execute(select(FaqItem).where(FaqItem.key.like("q%")))
        for item in res.scalars().all():
            suffix = item.key[1:]
            if suffix.isdigit():
                idx = int(suffix) - 1
                service_key = _SEED_SERVICE_KEY.get(idx, "")
                item.category = _SEED_CATEGORY.get(service_key, "Umumiy")
                item.service_key = service_key
                item.show_on_home = idx in _SEED_SHOW_ON_HOME
        session.add(Setting(key="faq_service_backfill_done", value="1"))

    # 6. Service.title — 3 ta xizmat sahifasining <title> matni SEO audit'da
    #    Google SERP uchun juda uzun (67-74 belgi) topildi, ~50-60 belgigacha
    #    qisqartirildi (seed manbai app/content/services.py'da ham tuzatilgan,
    #    lekin allaqachon seed qilingan DB qatorlarga bu o'zgarish avtomatik
    #    tegmaydi) — bir martalik, Setting markeri bilan.
    title_fix_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "service_title_length_fix_done")
    )
    if title_fix_marker is None:
        _TITLE_FIXES = {
            ("web", "ru"): "Разработка сайтов — лендинг, корпоративный сайт | promtchi",
            ("web", "en"): "Web Development — landing page, corporate website | promtchi",
            ("ai", "ru"): "AI-чат-боты и AI-решения для бизнеса | promtchi",
            ("automation", "uz"): "Avtomatlashtirish — sotuv, ombor, hisobot | promtchi",
            ("automation", "ru"): "Автоматизация — продажи, склад, отчётность | promtchi",
            ("automation", "en"): "Business Automation — sales, inventory, reporting | promtchi",
        }
        res = await session.execute(select(Service).where(Service.key.in_({k for k, _ in _TITLE_FIXES})))
        by_key = {s.key: s for s in res.scalars().all()}
        for (key, lang), new_title in _TITLE_FIXES.items():
            svc = by_key.get(key)
            if svc is None:
                continue
            data = getattr(svc, f"data_{lang}")
            data["title"] = new_title
            flag_modified(svc, f"data_{lang}")
        session.add(Setting(key="service_title_length_fix_done", value="1"))

    # 7. SEO/GEO growth audit (2026-09-16, TZ v3.0 bosqich 2) — har xizmat
    #    sahifasiga "Integratsiyalar"/"Ish jarayoni" bo'limlari va Toshkent/
    #    O'zbekiston semantik qamrovi (meta/for_whom) qo'shildi. Bu maydonlar
    #    ALLAQACHON seed qilingan DB qatorlarida yo'q edi — app/content/
    #    services.py'dagi yangilangan matnni bir martalik nusxalaymiz
    #    (_TITLE_FIXES'dagi bilan bir xil naqsh: hali hech qanday admin bu
    #    maydonlarni qo'lda tahrirlamagan, shu sabab to'g'ridan-to'g'ri
    #    almashtirish xavfsiz). Keyingi restartlarda marker orqali
    #    o'tkazib yuboriladi — shu vaqtdan keyingi admin tahrirlari saqlanadi.
    geo_fix_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "service_geo_content_v1_done")
    )
    if geo_fix_marker is None:
        from .content.services import SERVICES as SEED_SERVICES, SERVICE_KEYS as SEED_SERVICE_KEYS

        res = await session.execute(select(Service).where(Service.key.in_(SEED_SERVICE_KEYS)))
        by_key = {s.key: s for s in res.scalars().all()}
        for key in SEED_SERVICE_KEYS:
            svc = by_key.get(key)
            if svc is None:
                continue
            for lang in ("uz", "ru", "en"):
                seed = SEED_SERVICES[key][lang]
                data = getattr(svc, f"data_{lang}")
                data["meta"] = seed["meta"]
                data["for_whom"] = seed["for_whom"]
                data["integrations"] = list(seed["integrations"])
                data["process"] = list(seed["process"])
                flag_modified(svc, f"data_{lang}")
        session.add(Setting(key="service_geo_content_v1_done", value="1"))

    # 8. SEO/GEO growth audit (2026-09-16) — 7 ta original blog maqolasi
    #    (app/content/blog_seed.py, topical authority uchun, TZ 7-bo'lim).
    #    Bir martalik: admin keyinchalik shu postlarni tahrirlasa/o'chirsa,
    #    keyingi restart ularni qayta yaratmaydi (Setting markeri).
    blog_seed_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "blog_seo_articles_v1_done")
    )
    if blog_seed_marker is None:
        from .content.blog_seed import ARTICLES

        for art in ARTICLES:
            session.add(Post(
                title=art["title"], body=art["body"], excerpt=art["excerpt"],
                category=art["category"], tags=art["tags"], author="promtchi",
                lang="uz", seo_title=art["seo_title"], seo_description=art["seo_description"],
                noindex=False, published=True,
            ))
        session.add(Setting(key="blog_seo_articles_v1_done", value="1"))


    # 9. PRODUCTION_SEO_AUDIT.md (2026-09-16), bo'lim 1 — Content.data["contacts"]
    #    ichida eski/yasama qiymatlar (placeholder telefon +998 90 000 00 00,
    #    eski Telegram @promtchi/@promtchiuz) production DB'da qolib ketgan edi.
    #    Bosh sahifa /api/content orqali aynan shu qiymatni o'qib ko'rsatardi —
    #    ichki sahifalar (pages.py::_live_org) ham xuddi shu Content jadvalidan
    #    o'qigani uchun bu yerda tuzatilsa hammasi darhol to'g'irlanadi. Faqat
    #    ANIQ eski qiymatlarni almashtiramiz (boshqa, keyinroq admin qo'lda
    #    kiritgan qiymatga tegmasin) — bir martalik, Setting markeri bilan.
    contact_fix_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "contact_accuracy_fix_v1_done")
    )
    if contact_fix_marker is None:
        content_row = await session.get(Content, 1)
        if content_row is not None:
            data = content_row.data
            changed = False
            for c in data.get("contacts", []):
                if c.get("icon") == "telegram" and (
                    c.get("value") in ("@promtchi", "@promtchiuz")
                    or c.get("url") in ("https://t.me/promtchi", "https://t.me/promtchiuz")
                ):
                    c["value"], c["url"] = "@promtchiadmin", "https://t.me/promtchiadmin"
                    changed = True
                if c.get("icon") == "phone" and c.get("url") == "tel:+998900000000":
                    c["value"], c["url"] = "+998 99 366 76 66", "tel:+998993667666"
                    changed = True
            for s in data.get("socials", []):
                if s.get("icon") == "telegram" and s.get("url") in (
                    "https://t.me/promtchi", "https://t.me/promtchiuz",
                ):
                    s["url"] = "https://t.me/promtchiadmin"
                    changed = True
            if changed:
                flag_modified(content_row, "data")
        session.add(Setting(key="contact_accuracy_fix_v1_done", value="1"))

    # 10. app/content/faq.py'dagi FAQ javoblarida "(@promtchiuz)" matn
    #     ko'rinishida eslatilgan edi — production'da FaqItem jadvaliga
    #     ALLAQACHON seed qilingan qatorlarda bu matn ESKI qolgan
    #     (seed_if_empty faqat bo'sh bazada ishlaydi). Bir martalik almashtirish
    #     — keyingi admin tahriri saqlanadi (marker).
    faq_contact_fix_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "faq_contact_text_fix_v1_done")
    )
    if faq_contact_fix_marker is None:
        res = await session.execute(
            select(FaqItem).where(
                FaqItem.answer_uz.like("%@promtchiuz%")
                | FaqItem.answer_ru.like("%@promtchiuz%")
                | FaqItem.answer_en.like("%@promtchiuz%")
            )
        )
        for item in res.scalars().all():
            item.answer_uz = item.answer_uz.replace("@promtchiuz", "@promtchiadmin")
            item.answer_ru = item.answer_ru.replace("@promtchiuz", "@promtchiadmin")
            item.answer_en = item.answer_en.replace("@promtchiuz", "@promtchiadmin")
        session.add(Setting(key="faq_contact_text_fix_v1_done", value="1"))

    # 11. PRODUCTION_SEO_AUDIT.md bo'lim 2.1 — keyword cannibalization: 7 ta eski
    #     blog maqola (id 1,2,3,5,6,7,8) va ularning to'liqroq/yangi versiyasi
    #     (id 9-15, app/content/blog_seed.py) bir xil mavzuni bir xil H1/title
    #     bilan qamrab olgan. Eski postlar unpublish qilinadi (sitemap/blog
    #     ro'yxatidan avtomatik chiqadi — Post.published filtri) va 301 redirect
    #     (SlugRedirect) yangisiga yo'naltiradi — SEO equity yo'qolmaydi. Bir
    #     martalik, Setting markeri bilan (keyingi admin harakatlarini
    #     buzmaslik uchun).
    blog_dedupe_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "blog_cannibalization_fix_v1_done")
    )
    if blog_dedupe_marker is None:
        from .pages import _slugify

        _OLD_TO_NEW_POST_ID = {1: 12, 2: 11, 3: 10, 5: 9, 6: 13, 7: 14, 8: 15}
        ids = set(_OLD_TO_NEW_POST_ID) | set(_OLD_TO_NEW_POST_ID.values())
        res = await session.execute(select(Post).where(Post.id.in_(ids)))
        by_id = {p.id: p for p in res.scalars().all()}
        for old_id, new_id in _OLD_TO_NEW_POST_ID.items():
            old_p, new_p = by_id.get(old_id), by_id.get(new_id)
            if old_p is None or new_p is None or not old_p.published:
                continue
            # Xarita production'dagi UZ postlarining ID'lariga bog'langan.
            # Yangi (bo'sh) bazada RU/EN tarjimalari ham qo'shilgani uchun
            # ID'lar boshqacha joylashishi mumkin — turli tildagi juftlikni
            # HECH QACHON dublikat deb hisoblamaymiz.
            if old_p.lang != new_p.lang:
                continue
            old_path = f"/{old_p.lang}/blog/{_slugify(old_p.title, old_p.id)}/"
            new_path = f"/{new_p.lang}/blog/{_slugify(new_p.title, new_p.id)}/"
            old_p.published = False
            existing = await session.scalar(
                select(SlugRedirect).where(SlugRedirect.old_path == old_path)
            )
            if existing is not None:
                existing.new_path = new_path
            else:
                session.add(SlugRedirect(old_path=old_path, new_path=new_path))
        session.add(Setting(key="blog_cannibalization_fix_v1_done", value="1"))

    # 12. PRODUCTION_SEO_AUDIT.md bo'lim 2.2 — CRM va AI xizmat sahifalarida
    #     (uz/ru/en, 6 URL) integratsiya haqida deyarli bir xil ma'noli FAQ
    #     savoli ikki marta takrorlangan (admin panel orqali qo'shilgan —
    #     app/content/services.py seed faylida bunday dublikat yo'q, shu
    #     sabab bu yerda DB darajasida tuzatiladi). UZ matni audit'da so'zma-so'z
    #     keltirilgan; RU/EN uchun ehtimoliy matn variantlari kiritilgan — ANIQ
    #     mos kelmasa hech narsa o'zgarmaydi (xavfsiz no-op, hech qanday
    #     content UYDIRILMAYDI/qo'shilmaydi, faqat aniq mos kelgan qator
    #     o'chiriladi).
    faq_dedupe_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "service_faq_dedupe_v1_done")
    )
    if faq_dedupe_marker is None:
        _DUP_QUESTIONS = {
            ("crm", "uz"): {"Mavjud CRM yoki boshqa tizimlarga integratsiya qilasizmi?"},
            ("crm", "ru"): {
                "Можно интегрировать с другими CRM или системами?",
                "Вы интегрируетесь с другими CRM или системами?",
            },
            ("crm", "en"): {
                "Do you integrate with other CRM or systems?",
                "Can you integrate with other CRM systems?",
            },
            ("ai", "uz"): {"AI chatbotni Telegram yoki saytga integratsiya qilasizmi?"},
            ("ai", "ru"): {
                "Можно интегрировать AI-чат-бота с Telegram или сайтом?",
                "Вы интегрируете AI-чат-бота с Telegram или сайтом?",
            },
            ("ai", "en"): {
                "Do you integrate the AI chatbot with Telegram or a website?",
                "Can you integrate the AI chatbot with Telegram or a website?",
            },
        }
        res = await session.execute(select(Service).where(Service.key.in_(["crm", "ai"])))
        for svc in res.scalars().all():
            for lang in ("uz", "ru", "en"):
                dups = _DUP_QUESTIONS.get((svc.key, lang), set())
                if not dups:
                    continue
                data = getattr(svc, f"data_{lang}")
                faq = data.get("faq")
                if not isinstance(faq, list):
                    continue
                new_faq = [pair for pair in faq if pair[0] not in dups]
                if len(new_faq) != len(faq):
                    data["faq"] = new_faq
                    flag_modified(svc, f"data_{lang}")
        session.add(Setting(key="service_faq_dedupe_v1_done", value="1"))

    # 13. #12 ("service_faq_dedupe_v1") Service.data_{lang}["faq"] ichida
    #     qidirgan edi va HAR DOIM no-op bo'lgan — chunki audit'da keltirilgan
    #     aniq matn haqiqatda `faq_items` jadvalida, `service_key="ai"/"crm"`
    #     orqali bog'langan qatorda ekan (app/pages.py::service_detail bu
    #     ikkalasini — Service.data va faq_store.get_items(service_key=...)ni —
    #     bitta sahifada ketma-ket ko'rsatadi va FAQPage JSON-LD'da ham
    #     birlashtiradi, shu sabab ikkalasi HAM saqlanib qolsa ko'rinadigan
    #     dublikat bo'lib qoladi). Bu yerda FaqItem qatori O'CHIRILMAYDI (hali
    #     ham umumiy /{lang}/faq/ sahifasida to'g'ri, dublikat bo'lmagan holda
    #     ko'rinadi) — faqat service_key="" qilib xizmat sahifasidan UZILADI,
    #     Service.data'dagi (bir xil ma'noli, allaqachon batafsilroq) versiya
    #     yagona qoladi. Yangi seed (app/faq_store.py::_SEED_SERVICE_KEY) bu
    #     ikki savolni boshidanoq bog'lamaydi — shu sabab bu migratsiya faqat
    #     ESKI (allaqachon seed qilingan) bazalarga ta'sir qiladi, aniq matn
    #     mos kelmasa hech narsa o'zgarmaydi (xavfsiz no-op).
    faq_items_dup_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "faq_items_linked_dup_unlink_v1_done")
    )
    if faq_items_dup_marker is None:
        _LINKED_FAQ_DUP_UNLINK = {
            "crm": "Mavjud CRM yoki boshqa tizimlarga integratsiya qilasizmi?",
            "ai": "AI chatbotni Telegram yoki saytga integratsiya qilasizmi?",
        }
        res = await session.execute(
            select(FaqItem).where(FaqItem.service_key.in_(_LINKED_FAQ_DUP_UNLINK))
        )
        for item in res.scalars().all():
            if item.question_uz == _LINKED_FAQ_DUP_UNLINK.get(item.service_key):
                item.service_key = ""
        session.add(Setting(key="faq_items_linked_dup_unlink_v1_done", value="1"))

    # 14. Shu 7 maqolaning RU va EN lokalizatsiyasi (TZ 15-bo'lim: "RU/EN
    #    versiyalar ham lokalizatsiya qilinadi"). Ilgari blog faqat uz'da
    #    edi — /ru/blog/ va /en/blog/ bo'sh sahifa bo'lib turardi.
    #    Yangi da'vo yoki statistika qo'shilmaydi, bu — TARJIMA; ichki
    #    havolalar esa har til o'z slug'iga moslangan.
    #    Bir martalik: admin tahrirlasa/o'chirsa qayta yaratilmaydi.
    blog_i18n_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "blog_i18n_ru_en_v1_done")
    )
    if blog_i18n_marker is None:
        from .content.blog_seed_en import ARTICLES_EN
        from .content.blog_seed_ru import ARTICLES_RU

        for lang, arts in (("ru", ARTICLES_RU), ("en", ARTICLES_EN)):
            # Agar shu tilda post allaqachon bo'lsa (admin o'zi qo'shgan
            # bo'lishi mumkin) — tegmaymiz, dublikat yaratmaymiz.
            has_lang = await session.scalar(
                select(func.count()).select_from(Post).where(Post.lang == lang)
            )
            if has_lang:
                continue
            for art in arts:
                session.add(Post(
                    title=art["title"], body=art["body"], excerpt=art["excerpt"],
                    category=art["category"], tags=art["tags"], author="promtchi",
                    lang=lang, seo_title=art["seo_title"],
                    seo_description=art["seo_description"],
                    noindex=False, published=True,
                ))
        session.add(Setting(key="blog_i18n_ru_en_v1_done", value="1"))

    # 15. SEO kalit so'zlar kengaytmasi (2026-09-22, mijoz taqdim etgan
    #     uz/ru kalit so'zlar ro'yxati) — xizmat sahifalarining `for_whom`
    #     va `price_note` matnlariga tabiiy ravishda tegishli qidiruv
    #     iboralari qo'shildi (masalan "CRM tizim narxi", "ERP tizim
    #     buyurtma qilish", "arzon mobil ilova yasash"). `en` tegilmadi —
    #     mijoz faqat uz/ru ro'yxat berdi. Bir martalik, keyingi admin
    #     tahriri saqlanadi (marker).
    seo_kw_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "service_seo_keywords_v1_done")
    )
    if seo_kw_marker is None:
        from .content.services import SERVICES as SEED_SERVICES, SERVICE_KEYS as SEED_SERVICE_KEYS

        res = await session.execute(select(Service).where(Service.key.in_(SEED_SERVICE_KEYS)))
        by_key = {s.key: s for s in res.scalars().all()}
        for key in SEED_SERVICE_KEYS:
            svc = by_key.get(key)
            if svc is None:
                continue
            for lang in ("uz", "ru"):
                seed = SEED_SERVICES[key][lang]
                data = getattr(svc, f"data_{lang}")
                data["for_whom"] = seed["for_whom"]
                data["price_note"] = seed["price_note"]
                flag_modified(svc, f"data_{lang}")
        session.add(Setting(key="service_seo_keywords_v1_done", value="1"))

    # 16. #15'ning davomi — endi `en` uchun ham xuddi shu keng ayt so'zlar
    #     (mijoz so'ragan uz/ru ro'yxatining ingliz tiliga tabiiy moslashtirilgan
    #     varianti) `for_whom`/`price_note`ga qo'shildi. #15 markeri allaqachon
    #     ishlatib bo'lingani uchun alohida marker — keyingi admin tahriri
    #     saqlanadi.
    seo_kw_en_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "service_seo_keywords_en_v1_done")
    )
    if seo_kw_en_marker is None:
        from .content.services import SERVICES as SEED_SERVICES, SERVICE_KEYS as SEED_SERVICE_KEYS

        res = await session.execute(select(Service).where(Service.key.in_(SEED_SERVICE_KEYS)))
        by_key = {s.key: s for s in res.scalars().all()}
        for key in SEED_SERVICE_KEYS:
            svc = by_key.get(key)
            if svc is None:
                continue
            seed = SEED_SERVICES[key]["en"]
            data = svc.data_en
            data["for_whom"] = seed["for_whom"]
            data["price_note"] = seed["price_note"]
            flag_modified(svc, "data_en")
        session.add(Setting(key="service_seo_keywords_en_v1_done", value="1"))

    # 17. UI audit K6 (2026-09-23) — Content.data["contacts"]dagi email
    #     eski "promtchi@gmail.com" bo'lib qolgan edi, holbuki kod bazasidagi
    #     BARCHA boshqa manba (schemas.py DEFAULT_CONTENT, content/common.py
    #     ORG, testlar) allaqachon "hello@promtchi.uz"ni yagona to'g'ri
    #     manzil sifatida ishlatadi — bosh sahifa shu Content jadvalidan
    #     o'qigani uchun u yerda eski qiymat ko'rinib qolgan edi (bitta
    #     saytda 2 xil email — audit K6). Faqat ANIQ eski qiymatni
    #     almashtiramiz — admin keyinroq boshqa manzil kiritgan bo'lsa
    #     tegilmaydi. Bir martalik, Setting markeri bilan.
    email_fix_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "contact_email_fix_v1_done")
    )
    if email_fix_marker is None:
        content_row = await session.get(Content, 1)
        if content_row is not None:
            data = content_row.data
            changed = False
            for c in data.get("contacts", []):
                if c.get("icon") == "email" and c.get("value") == "promtchi@gmail.com":
                    c["value"], c["url"] = "hello@promtchi.uz", "mailto:hello@promtchi.uz"
                    changed = True
            if changed:
                flag_modified(content_row, "data")
        session.add(Setting(key="contact_email_fix_v1_done", value="1"))

    # 18. #17'ning davomi — xuddi shu eski email `socials` massivida ham
    #     (Email ikonkasi bilan) qolib ketgan ekan; #17 markeri allaqachon
    #     ishlatib bo'lingani uchun alohida marker.
    email_fix2_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "contact_email_fix_v2_done")
    )
    if email_fix2_marker is None:
        content_row = await session.get(Content, 1)
        if content_row is not None:
            data = content_row.data
            changed = False
            for s in data.get("socials", []):
                if s.get("icon") == "email" and s.get("url") == "mailto:promtchi@gmail.com":
                    s["url"] = "mailto:hello@promtchi.uz"
                    if s.get("value") == "promtchi@gmail.com":
                        s["value"] = "hello@promtchi.uz"
                    changed = True
            if changed:
                flag_modified(content_row, "data")
        session.add(Setting(key="contact_email_fix_v2_done", value="1"))

    # 19. UI audit P3.4 (2026-09-23) — #9'dagi telefon tuzatish faqat ESKI
    #     placeholder raqam ("tel:+998900000000") bo'lsa ishlagan. Production'da
    #     raqamning o'zi to'g'ri edi, lekin `value` bo'shliqsiz qolgan ekan
    #     ("+998931606706"), shu sabab #9 shartiga to'g'ri kelmay o'tkazib
    #     yuborilgan. Bu yerda ANIQ shu holatni (to'g'ri raqam, formatsiz value)
    #     tuzatamiz — keyingi admin tahriri saqlanadi (marker).
    phone_format_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "contact_phone_format_v1_done")
    )
    if phone_format_marker is None:
        content_row = await session.get(Content, 1)
        if content_row is not None:
            data = content_row.data
            changed = False
            for c in data.get("contacts", []):
                if c.get("icon") == "phone" and c.get("value") == "+998931606706":
                    c["value"] = "+998 93 160 67 06"
                    changed = True
            if changed:
                flag_modified(content_row, "data")
        session.add(Setting(key="contact_phone_format_v1_done", value="1"))

    # 20. Yangi aloqa raqami (2026-12-14): +998 93 160 67 06 -> +998 99 366 76 66.
    #     Faqat ANIQ eski raqamni almashtiramiz (boshqa qiymatga tegmaymiz),
    #     label va tartib saqlanadi. Bir martalik — keyingi admin tahriri
    #     saqlanadi (marker).
    phone_new_marker = await session.scalar(
        select(Setting.value).where(Setting.key == "contact_phone_new_v1_done")
    )
    if phone_new_marker is None:
        content_row = await session.get(Content, 1)
        if content_row is not None:
            data = content_row.data
            changed = False
            for c in data.get("contacts", []):
                if c.get("icon") == "phone" and (
                    c.get("url") == "tel:+998931606706"
                    or c.get("value") in ("+998 93 160 67 06", "+998931606706")
                ):
                    c["value"], c["url"] = "+998 99 366 76 66", "tel:+998993667666"
                    changed = True
            if changed:
                flag_modified(content_row, "data")
        session.add(Setting(key="contact_phone_new_v1_done", value="1"))

    await session.commit()

async def get_session() -> AsyncSession:
    async with SessionLocal() as session:
        yield session
