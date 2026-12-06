"""3 tilli (UZ/RU/EN) SSR sahifalar — xizmatlar, yechimlar, portfolio, FAQ,
biz haqimizda, aloqa, blog, sitemap.xml, robots.txt.

Bosh sahifa (/{lang}/) BU YERDA emas — main.py'dagi tez ishlaydigan
_PageCache orqali xizmat qiladi (static/index*.html, admin-tahrirlanadigan
kontentga bog'liq). Bu yerdagi sahifalar Jinja2 orqali kod-darajasida
saqlangan, real faktlarga asoslangan trilingual kontentni (app/content/*)
render qiladi — TZ v1.0 (15.09.2026), 2/5/6/8/9/13-bo'limlar.
"""
import html
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from starlette.routing import Match

from . import faq_store, seo, services_store
from .content.markdown_lite import render_body
from .config import settings
from .content import LANGS
from .content.about import ABOUT
from .content.common import COMMON, FOOTER, LANG_NAMES, LANG_SHORT, NAV, ORG, PROJECT_TYPE_OPTIONS
from .content.legal import LEGAL_LABEL, LEGAL_SLUGS, PRIVACY, TERMS, UPDATED_DATE, UPDATED_LABEL
from .content.solutions import SLUGS as SOLUTION_SLUGS, SOLUTION_KEYS, SOLUTIONS
from .db import Content, Post, SessionLocal

router = APIRouter()

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _asset_v(*names: str) -> str:
    """Statik fayllar uchun kesh-buster.

    site.css `max-age=86400` bilan uzatiladi, shuning uchun deploy'dan keyin
    qaytgan foydalanuvchi YANGI HTML + ESKI CSS oladi va sahifa buzilgan
    ko'rinadi (sr-only sarlavha chiqib qoladi, nav ro'yxat bo'lib to'kiladi).
    Fayl mtime'idan hosil qilingan qiymat URL'ni o'zgartiradi — brauzer
    yangisini so'rashga majbur bo'ladi."""
    stamp = 0.0
    for name in names:
        try:
            stamp = max(stamp, (STATIC_DIR / name).stat().st_mtime)
        except OSError:
            continue
    return format(int(stamp), "x")


ASSET_V = _asset_v("site.css", "site.js", "winter.js")


def _check_lang(lang: str) -> str:
    if lang not in LANGS:
        raise HTTPException(404, "Sahifa topilmadi")
    return lang


def _slug_for(slugs_map: dict, key: str, lang: str) -> str:
    return slugs_map[key][lang]


def _key_for_slug(slugs_map: dict, slug: str, lang: str) -> str | None:
    for key, by_lang in slugs_map.items():
        if by_lang.get(lang) == slug:
            return key
    return None


# Statik ORG (app/content/common.py) — admin panelda o'zgartiriladigan
# aloqa ma'lumotlari (Telegram/Email/Telefon/Instagram) bilan sinxron
# turishi uchun har 60s'da /api/content dagi `contacts`/`socials`'dan
# yengil kesh orqali yangilanadi (bosh sahifadagi katta trafikga
# mo'ljallangan content_cache'dan alohida — bu yerda faqat aloqa
# maydonlari kerak, ichki sahifalar kamroq so'raladi).
_live_org_cache: dict = {"org": None, "ts": 0.0}
_LIVE_ORG_TTL = 60.0


async def _live_org() -> dict:
    now = time.monotonic()
    cached = _live_org_cache["org"]
    if cached is not None and (now - _live_org_cache["ts"]) < _LIVE_ORG_TTL:
        return cached
    org = dict(ORG)
    try:
        async with SessionLocal() as session:
            row = await session.get(Content, 1)
        data = row.data if row else {}
        contacts = {c.get("label"): c for c in data.get("contacts", [])}
        tg = contacts.get("Telegram")
        if tg and tg.get("value"):
            org["telegram_handle"] = tg["value"]
            org["telegram_url"] = tg.get("url") or org["telegram_url"]
        email = contacts.get("Email")
        if email and email.get("value"):
            org["email"] = email["value"]
        phone = contacts.get("Telefon") or contacts.get("Phone")
        if phone and phone.get("value"):
            org["phone"] = phone["value"]
            url = phone.get("url", "")
            if url.startswith("tel:"):
                org["phone_tel"] = url[len("tel:"):]
        ig = next((s for s in data.get("socials", []) if s.get("icon") == "instagram"), None)
        if ig and ig.get("url"):
            org["instagram_url"] = ig["url"]
    except Exception:
        pass  # DB vaqtincha ishlamasa — statik ORG bilan davom etadi
    _live_org_cache["org"] = org
    _live_org_cache["ts"] = now
    return org


def _abs_image(image: str) -> str | None:
    """og:image mutlaq URL bo'lishi kerak. `image` — admin panelda tasdiqlangan
    ikkita shakldan biri (schemas._validate_media_url): to'liq http(s):// havola
    yoki /static/uploads/... nisbiy yo'l — faqat ikkinchisiga SITE_URL qo'shiladi
    (seo.abs_url ni to'g'ridan-to'g'ri chaqirish allaqachon mutlaq havolani
    ikki marta prefikslab, buzib qo'yishi mumkin edi)."""
    if not image:
        return None
    return image if image.startswith("http") else seo.abs_url(image)


async def _base_ctx(request: Request, lang: str, path_by_lang: dict, title: str, desc: str,
                     breadcrumbs: list | None = None, og_type: str = "website",
                     noindex: bool = False, hreflang_paths: dict | None = None,
                     og_image: str | None = None) -> dict:
    """`hreflang_paths` — faqat <head> hreflang teglari uchun (bo'lmasa path_by_lang
    ishlatiladi). Bir tilda mavjud, boshqalarida yo'q kontent (masalan blog posti)
    uchun ikkalasi FARQLANADI: `path_by_lang` header'dagi til almashtirgich uchun
    (boshqa tilda mos indeks sahifasiga yo'naltiradi), `hreflang_paths` esa faqat
    haqiqatan mavjud tarjimalarni e'lon qiladi — aks holda mavjud bo'lmagan
    "tarjima"ni qidiruv tizimiga yolg'on va'da qilgan bo'lardik."""
    canonical = seo.abs_url(path_by_lang[lang])
    alt = seo.alternates(hreflang_paths if hreflang_paths is not None else path_by_lang)
    crumb_schema = None
    crumbs_nav = None
    if breadcrumbs:
        crumbs_nav = breadcrumbs
        crumb_schema = seo.json_ld(seo.breadcrumb_schema(breadcrumbs))
    org = await _live_org()
    return {
        "request": request,
        "lang": lang,
        "html_lang": seo.hreflang_code(lang).split("-")[0],
        "langs": LANGS,
        "lang_short": LANG_SHORT,
        "lang_names": LANG_NAMES,
        "lang_urls": path_by_lang,
        "canonical": canonical,
        "alt_links": alt,
        "og_type": og_type,
        "og_locale": seo.hreflang_code(lang).replace("-", "_"),
        "og_image": og_image or seo.OG_DEFAULT,
        "org": org,
        "nav": NAV[lang],
        "footer": FOOTER[lang],
        "common": COMMON[lang],
        "page_title": title,
        "page_desc": desc,
        "ga_id": settings.GA_MEASUREMENT_ID,
        "gsc_token": settings.SEARCH_CONSOLE_VERIFICATION,
        "asset_v": ASSET_V,
        "legal": {
            "privacy": f"/{lang}/{LEGAL_SLUGS['privacy'][lang]}/",
            "terms": f"/{lang}/{LEGAL_SLUGS['terms'][lang]}/",
        },
        "org_schema": seo.json_ld(seo.organization_schema(org)),
        "website_schema": seo.json_ld(seo.website_schema(lang)),
        "breadcrumb_schema": crumb_schema,
        "breadcrumbs": crumbs_nav,
        "noindex": noindex,
    }


def _service_cards(lang: str, services: list) -> list:
    return [{"slug": s["slugs"][lang], "nav": s[lang]["nav"], "value": s[lang]["value"]} for s in services]


def _case_cards(lang: str, cases: list, exclude: str | None = None) -> list:
    return [{"slug": c["slugs"][lang], **c[lang]} for c in cases if c["key"] != exclude]


def _post_tags(tags: str) -> list[str]:
    return [t.strip() for t in tags.split(",") if t.strip()]


async def _posts_tagged(lang: str, tag: str, limit: int = 3) -> list[dict]:
    """Berilgan `tag` (odatda xizmat `key`i) bilan belgilangan, chop etilgan
    postlar — xizmat sahifasidagi "Mavzu bo'yicha maqolalar" bo'limi va
    blog<->xizmat topical cluster bog'lanishi uchun (TZ GEO audit, 8-bo'lim:
    "Blog → Service → Contact internal linking")."""
    async with SessionLocal() as session:
        res = await session.execute(
            select(Post).where(Post.published == True, Post.lang == lang)  # noqa: E712
            .order_by(Post.created_at.desc(), Post.id.desc()).limit(200)
        )
        rows = res.scalars().all()
    matched = [p for p in rows if tag in _post_tags(p.tags)][:limit]
    return [{
        "slug": _slugify(p.title, p.id),
        "title": p.title,
        "excerpt": p.excerpt or ((p.body[:130] + "…") if len(p.body) > 130 else p.body),
    } for p in matched]


# ══════════ XIZMATLAR ══════════
# Kontent app/db.py Service jadvalidan (admin-tahrirlanadigan, TZ 19-bo'lim) —
# app/services_store.py orqali xotira keshi bilan o'qiladi.

@router.get("/{lang}/xizmatlar/", response_class=HTMLResponse)
async def services_index(request: Request, lang: str):
    _check_lang(lang)
    services = await services_store.get_services()
    path_by_lang = {l: f"/{l}/xizmatlar/" for l in LANGS}
    intro = {
        "uz": "Web va mobil ilovadan tortib, AI va CRM/ERP tizimlarigacha — biznesingiz uchun kerakli barcha raqamli yechimlar.",
        "ru": "От веб- и мобильных приложений до AI и CRM/ERP систем — все цифровые решения, нужные вашему бизнесу.",
        "en": "From web and mobile apps to AI and CRM/ERP systems — every digital solution your business needs.",
    }[lang]
    # <title> H1'dan alohida: H1 qisqa va sahifa ichida tabiiy ko'rinadi,
    # <title> esa qidiruv natijasida nima taklif qilinishini aytadi.
    seo_title = {
        "uz": "Xizmatlar — veb-sayt, mobil ilova, CRM/ERP va AI | promtchi",
        "ru": "Услуги — сайты, мобильные приложения, CRM/ERP и AI | promtchi",
        "en": "Services — web, mobile, CRM/ERP and AI development | promtchi",
    }[lang]
    ctx = await _base_ctx(request, lang, path_by_lang,
                     title=seo_title, desc=intro,
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (NAV[lang]["services"], None)])
    t_label = {"uz": "7 yo'nalish", "ru": "7 направлений", "en": "7 directions"}[lang]
    ctx.update(services=_service_cards(lang, services), t_h1=NAV[lang]["services"], t_intro=intro, t_label=t_label)
    return templates.TemplateResponse(request, "services_index.html", ctx)


@router.get("/{lang}/xizmatlar/{slug}/", response_class=HTMLResponse)
async def service_detail(request: Request, lang: str, slug: str):
    _check_lang(lang)
    services = await services_store.get_services()
    match = next((s for s in services if s["slugs"][lang] == slug), None)
    if match is None:
        new_path = await services_store.find_redirect(f"/{lang}/xizmatlar/{slug}/")
        if new_path:
            return RedirectResponse(new_path, status_code=301)
        raise HTTPException(404, "Xizmat topilmadi")
    s = match[lang]
    slugs = match["slugs"]
    path_by_lang = {l: f"/{l}/xizmatlar/{slugs[l]}/" for l in LANGS}
    ctx = await _base_ctx(request, lang, path_by_lang, title=s["title"], desc=s["meta"],
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"),
                                  (NAV[lang]["services"], f"/{lang}/xizmatlar/"),
                                  (s["nav"], None)])
    cases = await services_store.get_cases()
    canonical_url = seo.abs_url(path_by_lang[lang])
    # Shu xizmatga bog'langan umumiy FAQ (admin "FAQ sahifasi"da service'ga
    # biriktirgan savollar, TZ 14-bo'lim) xizmatning o'ziga xos FAQ ro'yxatiga
    # qo'shiladi — ikkalasi ham /faq/ va shu sahifada ko'rinadi (indexable).
    linked_faq = [(f["question"], f["answer"]) for f in await faq_store.get_items(lang, service_key=match["key"])]
    faq_items = [*s.get("faq", []), *linked_faq]
    ctx.update(
        s={**s, "slug": slug, "faq": faq_items},
        all_services=_service_cards(lang, services),
        related_cases=_case_cards(lang, cases)[:2],
        related_posts=await _posts_tagged(lang, match["key"]),
        service_schema=seo.json_ld(seo.service_schema(s["h1"], s["value"], canonical_url, lang)),
        faq_schema=seo.json_ld(seo.faq_schema(faq_items)) if faq_items else None,
    )
    return templates.TemplateResponse(request, "service_detail.html", ctx)


# ══════════ YECHIMLAR ══════════

@router.get("/{lang}/yechimlar/", response_class=HTMLResponse)
async def solutions_index(request: Request, lang: str):
    _check_lang(lang)
    path_by_lang = {l: f"/{l}/yechimlar/" for l in LANGS}
    intro = {
        "uz": "Sohangizga mos raqamli yechim — savdo, logistika va ishlab chiqarish uchun real tajribaga asoslangan CRM/ERP/avtomatlashtirish.",
        "ru": "Цифровое решение под вашу отрасль — CRM/ERP/автоматизация на основе реального опыта для продаж, логистики и производства.",
        "en": "A digital solution for your industry — CRM/ERP/automation grounded in real experience for sales, logistics and manufacturing.",
    }[lang]
    seo_title = {
        "uz": "Yechimlar — savdo, logistika va ishlab chiqarish | promtchi",
        "ru": "Решения — продажи, логистика и производство | promtchi",
        "en": "Solutions — sales, logistics and manufacturing | promtchi",
    }[lang]
    ctx = await _base_ctx(request, lang, path_by_lang, title=seo_title, desc=intro,
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (NAV[lang]["solutions"], None)])
    solutions = [{"slug": SOLUTION_SLUGS[k][lang], "nav": SOLUTIONS[k][lang]["nav"],
                  "intro": SOLUTIONS[k][lang]["intro"]} for k in SOLUTION_KEYS]
    t_label = {"uz": "3 soha", "ru": "3 отрасли", "en": "3 industries"}[lang]
    ctx.update(solutions=solutions, t_h1=NAV[lang]["solutions"], t_intro=intro, t_label=t_label)
    return templates.TemplateResponse(request, "solutions_index.html", ctx)


@router.get("/{lang}/yechimlar/{slug}/", response_class=HTMLResponse)
async def solution_detail(request: Request, lang: str, slug: str):
    _check_lang(lang)
    key = _key_for_slug(SOLUTION_SLUGS, slug, lang)
    if key is None:
        raise HTTPException(404, "Yechim topilmadi")
    s = SOLUTIONS[key][lang]
    path_by_lang = {l: f"/{l}/yechimlar/{SOLUTION_SLUGS[key][l]}/" for l in LANGS}
    ctx = await _base_ctx(request, lang, path_by_lang, title=s["title"], desc=s["meta"],
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"),
                                  (NAV[lang]["solutions"], f"/{lang}/yechimlar/"),
                                  (s["nav"], None)])
    services_by_key = {sv["key"]: sv for sv in await services_store.get_services()}
    cases_by_key = {c["key"]: c for c in await services_store.get_cases()}
    related_services = [{"slug": services_by_key[k]["slugs"][lang], "nav": services_by_key[k][lang]["nav"]}
                         for k in s.get("services_ref", []) if k in services_by_key]
    related_cases = [{"slug": cases_by_key[k]["slugs"][lang], **cases_by_key[k][lang]}
                      for k in s.get("case_ref", []) if k in cases_by_key]
    ctx.update(
        s=s, related_services=related_services, related_cases=related_cases,
        faq_schema=seo.json_ld(seo.faq_schema(s["faq"])) if s.get("faq") else None,
    )
    return templates.TemplateResponse(request, "solution_detail.html", ctx)


# ══════════ PORTFOLIO ══════════

@router.get("/{lang}/portfolio/", response_class=HTMLResponse)
async def portfolio_index(request: Request, lang: str):
    _check_lang(lang)
    cases = await services_store.get_cases()
    path_by_lang = {l: f"/{l}/portfolio/" for l in LANGS}
    intro = {
        "uz": "Real loyihalarimiz — muammo, yechim va natija bilan. Har biri haqiqiy mijoz uchun (yoki o'z mahsulotimiz sifatida) ishlab chiqilgan.",
        "ru": "Наши реальные проекты — с проблемой, решением и результатом. Каждый разработан для реального клиента (или как наш собственный продукт).",
        "en": "Our real projects — with the problem, solution and result. Each was built for a real client (or as our own product).",
    }[lang]
    seo_title = {
        "uz": "Portfolio — real loyihalar va keyslar | promtchi",
        "ru": "Портфолио — реальные проекты и кейсы | promtchi",
        "en": "Portfolio — real projects and case studies | promtchi",
    }[lang]
    ctx = await _base_ctx(request, lang, path_by_lang, title=seo_title, desc=intro,
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (NAV[lang]["portfolio"], None)])
    t_label = {"uz": "Real loyihalar", "ru": "Реальные проекты", "en": "Real projects"}[lang]
    ctx.update(cases=_case_cards(lang, cases), t_h1=NAV[lang]["portfolio"], t_intro=intro, t_label=t_label)
    return templates.TemplateResponse(request, "portfolio_index.html", ctx)


@router.get("/{lang}/portfolio/{slug}/", response_class=HTMLResponse)
async def portfolio_detail(request: Request, lang: str, slug: str):
    _check_lang(lang)
    cases = await services_store.get_cases()
    match = next((c for c in cases if c["slugs"][lang] == slug), None)
    if match is None:
        new_path = await services_store.find_redirect(f"/{lang}/portfolio/{slug}/")
        if new_path:
            return RedirectResponse(new_path, status_code=301)
        raise HTTPException(404, "Loyiha topilmadi")
    c = match[lang]
    slugs = match["slugs"]
    path_by_lang = {l: f"/{l}/portfolio/{slugs[l]}/" for l in LANGS}
    # Case title uch tilda ham bir xil (brend nomi) edi — endi case'ning O'Z
    # `cat` maydoni (DB'dagi tasdiqlangan kategoriya) bilan farqlanadi.
    case_title = {
        "uz": f"{c['title']} — {c.get('cat', '')} keysi | promtchi",
        "ru": f"{c['title']} — кейс: {c.get('cat', '')} | promtchi",
        "en": f"{c['title']} — {c.get('cat', '')} case study | promtchi",
    }[lang].replace("  ", " ").replace(" —  ", " — ")
    ctx = await _base_ctx(request, lang, path_by_lang, title=case_title, desc=c["meta"],
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"),
                                  (NAV[lang]["portfolio"], f"/{lang}/portfolio/"),
                                  (c["title"], None)],
                     og_image=_abs_image(match["image"]))
    ctx.update(c={**c, "slug": slug, "image": match["image"]}, other_cases=_case_cards(lang, cases, exclude=match["key"]))
    return templates.TemplateResponse(request, "portfolio_detail.html", ctx)


# ══════════ FAQ ══════════

@router.get("/{lang}/faq/", response_class=HTMLResponse)
async def faq_page(request: Request, lang: str):
    _check_lang(lang)
    path_by_lang = {l: f"/{l}/faq/" for l in LANGS}
    items = [(f["question"], f["answer"]) for f in await faq_store.get_items(lang)]
    desc = {"uz": "promtchi haqida ko'p so'raladigan savollar: narx, muddat, to'lov, texnik yordam va xizmatlar.",
            "ru": "Часто задаваемые вопросы о promtchi: цена, сроки, оплата, техподдержка и услуги.",
            "en": "Frequently asked questions about promtchi: pricing, timelines, payment, support and services."}[lang]
    title = {"uz": "Savol-javob", "ru": "Вопросы и ответы", "en": "FAQ"}[lang]
    t_label = {"uz": "Narx · muddat · jarayon", "ru": "Цена · сроки · процесс", "en": "Price · timeline · process"}[lang]
    seo_title = {
        "uz": "Savol-javob — narx, muddat va ish jarayoni | promtchi",
        "ru": "Вопросы и ответы — цены, сроки и процесс работы | promtchi",
        "en": "FAQ — pricing, timelines and how we work | promtchi",
    }[lang]
    ctx = await _base_ctx(request, lang, path_by_lang, title=seo_title, desc=desc,
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (NAV[lang]["faq"], None)])
    ctx.update(items=items, t_h1=title, t_label=t_label, faq_schema=seo.json_ld(seo.faq_schema(items)))
    return templates.TemplateResponse(request, "faq.html", ctx)


# ══════════ BIZ HAQIMIZDA ══════════

@router.get("/{lang}/biz-haqimizda/", response_class=HTMLResponse)
async def about_page(request: Request, lang: str):
    _check_lang(lang)
    path_by_lang = {l: f"/{l}/biz-haqimizda/" for l in LANGS}
    a = ABOUT[lang]
    ctx = await _base_ctx(request, lang, path_by_lang, title=a["title"], desc=a["meta"],
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (NAV[lang]["about"], None)])
    # Real jamoa a'zolarining ism/rasm/bio'sini ko'rsatish uchun ularning roziligi
    # biznes tomonidan hali tasdiqlanmagan (TZ 12/29-bo'lim) — shu sabab bu yerda
    # ismlar EMAS, faqat umumiy "Bizning ekspertiza" bloki (a.team_title/team_lead,
    # app/content/about.py) ko'rsatiladi. Rozilik kelgach shu yerga real profillar
    # (TeamIn: name/role/photo) qo'shiladi.
    t_label = {"uz": "2023 yildan", "ru": "С 2023 года", "en": "Since 2023"}[lang]
    ctx.update(a=a, t_label=t_label, faq_schema=seo.json_ld(seo.faq_schema(a["entity_qa"])))
    return templates.TemplateResponse(request, "about.html", ctx)


@router.get("/{lang}/jamoa/", include_in_schema=False)
async def team_redirect(lang: str):
    """TZ 3.2 route ro'yxatida /{lang}/jamoa/ tavsiya etilgan, lekin real jamoa
    profillari hali alohida sahifa uchun tayyor emas (TZ 12/29-bo'lim — rozilik
    kutilmoqda). Bo'sh/thin sahifa yoki 404 o'rniga /biz-haqimizda/ dagi mavjud
    "Bizning ekspertiza" blokiga 301 — profillar tasdiqlangach shu yerga
    to'liq /jamoa/ sahifasi qo'shilishi mumkin."""
    _check_lang(lang)
    return RedirectResponse(f"/{lang}/biz-haqimizda/", status_code=301)


# ══════════ ALOQA ══════════

@router.get("/{lang}/aloqa/", response_class=HTMLResponse)
async def contact_page(request: Request, lang: str):
    _check_lang(lang)
    path_by_lang = {l: f"/{l}/aloqa/" for l in LANGS}
    title = {"uz": "Aloqa", "ru": "Контакты", "en": "Contact"}[lang]
    seo_title = {
        "uz": "Aloqa — loyihangizni muhokama qilamiz | promtchi",
        "ru": "Контакты — обсудим ваш проект | promtchi",
        "en": "Contact — let's discuss your project | promtchi",
    }[lang]
    desc = {"uz": "promtchi bilan bog'laning — Telegram, email yoki forma orqali. 24 soat ichida javob beramiz.",
            "ru": "Свяжитесь с promtchi — через Telegram, email или форму. Ответим в течение 24 часов.",
            "en": "Get in touch with promtchi — via Telegram, email or the form. We reply within 24 hours."}[lang]
    ctx = await _base_ctx(request, lang, path_by_lang, title=seo_title, desc=desc,
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (NAV[lang]["contact"], None)])
    sub = {"uz": "G'oyangizni yozing — 24 soat ichida bog'lanamiz.",
           "ru": "Опишите идею — свяжемся с вами в течение 24 часов.",
           "en": "Write down your idea — we'll get back to you within 24 hours."}[lang]
    ctx.update(t_h1=title, t_sub=sub, project_types=PROJECT_TYPE_OPTIONS[lang])
    return templates.TemplateResponse(request, "contact.html", ctx)


# ══════════ MAXFIYLIK SIYOSATI / FOYDALANISH SHARTLARI ══════════

async def _legal_page(request: Request, lang: str, doc_key: str, docs: dict):
    doc = docs[lang]
    path_by_lang = {l: f"/{l}/{LEGAL_SLUGS[doc_key][l]}/" for l in LANGS}
    ctx = await _base_ctx(request, lang, path_by_lang, title=doc["title"], desc=doc["meta"],
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (doc["h1"], None)])
    ctx.update(doc=doc, legal_label=LEGAL_LABEL[lang], updated_label=UPDATED_LABEL[lang], updated_date=UPDATED_DATE)
    return templates.TemplateResponse(request, "legal.html", ctx)


# Har til o'z slug'iga ega (TZ 3.3) — {lang} path param emas, aks holda
# masalan /ru/maxfiylik-siyosati/ noto'g'ri (uz) tilda render bo'lardi.
for _l in LANGS:
    def _mk_privacy(lang=_l):
        async def handler(request: Request):
            return await _legal_page(request, lang, "privacy", PRIVACY)
        return handler

    def _mk_terms(lang=_l):
        async def handler(request: Request):
            return await _legal_page(request, lang, "terms", TERMS)
        return handler

    router.add_api_route(f"/{_l}/{LEGAL_SLUGS['privacy'][_l]}/", _mk_privacy(),
                          methods=["GET"], response_class=HTMLResponse)
    router.add_api_route(f"/{_l}/{LEGAL_SLUGS['terms'][_l]}/", _mk_terms(),
                          methods=["GET"], response_class=HTMLResponse)


# ══════════ /{lang}/ ni majburiy trailing-slash'siz variantlar uchun redirect ══════════
# (masalan /uz/aloqa -> /uz/aloqa/) — hreflang/canonical bitta shaklga ega bo'lishi uchun.


# ══════════ BLOG (mavjud Post admin CRUD'idan — app/main.py) ══════════

_SLUG_RE = re.compile(r"[^a-z0-9]+")


# Kirilldan lotinga — RU maqolalari uchun. Busiz NFKD normalizatsiyasi kirill
# harflarini butunlay tashlab yuborardi va slug "post-14" ko'rinishida chiqardi
# (URL'da mavzu ko'rinmaydi — qidiruv uchun ham, odam uchun ham foydasiz).
_CYR2LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _translit(text: str) -> str:
    return "".join(_CYR2LAT.get(ch, ch) for ch in text.lower())


def _slugify(text: str, post_id: int) -> str:
    norm = unicodedata.normalize("NFKD", _translit(text)).encode("ascii", "ignore").decode()
    slug = _SLUG_RE.sub("-", norm.lower()).strip("-")[:80] or "post"
    return f"{slug}-{post_id}"


def _post_id_from_slug(slug: str) -> int | None:
    m = re.search(r"-(\d+)$", slug)
    return int(m.group(1)) if m else None


@router.get("/{lang}/blog/", response_class=HTMLResponse)
async def blog_index(request: Request, lang: str):
    _check_lang(lang)
    path_by_lang = {l: f"/{l}/blog/" for l in LANGS}
    title = {"uz": "Blog", "ru": "Блог", "en": "Blog"}[lang]
    desc = {"uz": "promtchi blogi — AI, avtomatlashtirish, CRM/ERP va dasturiy ta'minot haqida amaliy maqolalar: nimadan boshlash va qaysi yechim kimga mos.",
            "ru": "Блог promtchi — практические статьи об AI, автоматизации, CRM/ERP и разработке ПО: с чего начать и какое решение кому подходит.",
            "en": "The promtchi blog — practical articles on AI, automation, CRM/ERP and software development: where to start and which solution fits whom."}[lang]
    async with SessionLocal() as session:
        res = await session.execute(
            select(Post).where(Post.published == True, Post.lang == lang)  # noqa: E712
            .order_by(Post.created_at.desc(), Post.id.desc()).limit(50)
        )
        rows = res.scalars().all()
        # Qaysi tillarda umuman maqola bor — bo'sh blog sahifasi indeksga
        # tushmasligi va hreflang faqat HAQIQATAN mavjud tarjimalarga
        # ishora qilishi uchun (hozir maqolalar faqat uz'da).
        langs_with_posts = set(await session.scalars(
            select(Post.lang).where(Post.published == True, Post.noindex == False).distinct()  # noqa: E712
        ))
    posts = [{
        "slug": _slugify(p.title, p.id),
        "title": p.title,
        "date": p.created_at.strftime("%Y-%m-%d"),
        "category": p.category,
        "excerpt": p.excerpt or ((p.body[:150] + "…") if len(p.body) > 150 else p.body),
    } for p in rows]
    empty = {"uz": "Hozircha maqolalar yo'q — tez orada qo'shiladi.",
             "ru": "Пока нет статей — скоро появятся.",
             "en": "No articles yet — coming soon."}[lang]
    seo_title = {
        "uz": "Blog — avtomatlashtirish, CRM va AI haqida | promtchi",
        "ru": "Блог — об автоматизации, CRM и AI | promtchi",
        "en": "Blog — automation, CRM and AI insights | promtchi",
    }[lang]
    # Maqolasiz blog sahifasi — "bo'sh sahifa" sifatida indekslanmasin
    # (Google buni soft-404/thin content deb baholaydi). Maqola qo'shilishi
    # bilan avtomatik indekslanadigan holatga qaytadi.
    hreflang_paths = {l: f"/{l}/blog/" for l in LANGS if l in langs_with_posts} or None
    ctx = await _base_ctx(request, lang, path_by_lang, title=seo_title, desc=desc,
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"), (NAV[lang]["blog"], None)],
                     noindex=not posts, hreflang_paths=hreflang_paths)
    ctx.update(posts=posts, t_h1=title, t_empty=empty)
    return templates.TemplateResponse(request, "blog_index.html", ctx)


@router.get("/{lang}/blog/{slug}/", response_class=HTMLResponse)
async def blog_detail(request: Request, lang: str, slug: str):
    _check_lang(lang)
    post_id = _post_id_from_slug(slug)
    p = None
    if post_id is not None:
        async with SessionLocal() as session:
            p = await session.get(Post, post_id)
    if p is None or not p.published or p.lang != lang or _slugify(p.title, p.id) != slug:
        # Sarlavha/til o'zgarib eski slug ishlamay qolgan bo'lishi mumkin —
        # 404'dan oldin redirect jadvalini tekshiramiz (TZ 27-bo'lim).
        new_path = await services_store.find_redirect(f"/{lang}/blog/{slug}/")
        if new_path:
            return RedirectResponse(new_path, status_code=301)
        raise HTTPException(404, "Post topilmadi")
    # Boshqa 2 til uchun mos tarjima yo'q — til almashtirgich o'sha tilning
    # blog ro'yxatiga tushadi, lekin <head> hreflang faqat o'z tiliga beriladi
    # (yolg'on "tarjima bor" da'vosi qilinmasin).
    own_path = f"/{lang}/blog/{slug}/"
    path_by_lang = {l: (own_path if l == lang else f"/{l}/blog/") for l in LANGS}
    excerpt = p.excerpt or ((p.body[:160] + "…") if len(p.body) > 160 else p.body)
    seo_title = p.seo_title or f"{p.title} — promtchi®"
    seo_desc = p.seo_description or excerpt
    ctx = await _base_ctx(request, lang, path_by_lang, title=seo_title, desc=seo_desc,
                     breadcrumbs=[(NAV[lang]["home"], f"/{lang}/"),
                                  (NAV[lang]["blog"], f"/{lang}/blog/"), (p.title, None)],
                     og_type="article", noindex=p.noindex, hreflang_paths={lang: own_path},
                     og_image=_abs_image(p.image))
    canonical_url = seo.abs_url(own_path)
    tags = _post_tags(p.tags)
    services_by_key = {sv["key"]: sv for sv in await services_store.get_services()}
    # `tags` tartibi muhim — birinchi mos keluvchi xizmat "asosiy" hisoblanadi
    # (masalan ERP/CRM'ni solishtiruvchi maqolada birinchi tag ERP'ni belgilaydi).
    related_service = next((services_by_key[t] for t in tags if t in services_by_key), None)
    ctx.update(
        p={
            "title": p.title, "body_html": render_body(p.body), "image": p.image,
            "date": p.created_at.strftime("%Y-%m-%d"),
            "published_iso": p.created_at.isoformat(timespec="seconds"),
            "modified_iso": (p.updated_at or p.created_at).isoformat(timespec="seconds"),
            "category": p.category,
            "tags": tags,
            "author": p.author,
        },
        related_service=({"slug": related_service["slugs"][lang], "nav": related_service[lang]["nav"]}
                          if related_service else None),
        article_schema=seo.json_ld(seo.article_schema(
            p.title, excerpt, canonical_url, p.created_at.date().isoformat(),
            _abs_image(p.image) or "", lang,
            date_modified=(p.updated_at or p.created_at).date().isoformat())),
    )
    return templates.TemplateResponse(request, "blog_detail.html", ctx)


# ══════════ SITEMAP / ROBOTS ══════════

def _day(iso: str | None) -> str | None:
    """ISO vaqt tamg'asidan YYYY-MM-DD — sitemap <lastmod> uchun."""
    return iso.split("T")[0] if iso else None


def _newest(rows: list[dict]) -> str | None:
    days = [d for d in (_day(r.get("updated_at")) for r in rows) if d]
    return max(days) if days else None


async def _all_urls() -> list[tuple[dict, str]]:
    """[(path_by_lang, lastmod_hint), ...] — har biri uchun hreflang alternate qatorlari chiqadi.

    lastmod FAQAT kontenti qachon o'zgargani REAL ma'lum bo'lgan sahifalarga
    qo'yiladi (DB qatorining `updated_at`i): xizmat/portfolio sahifalari, ularning
    indekslari va blog. Statik kontentli sahifalarga (bosh sahifa, yechimlar,
    biz haqimizda, aloqa, huquqiy sahifalar) sana YOZILMAYDI — hammasiga bir xil
    "bugun"ni yozish noto'g'ri signal bo'lardi va Google bunday lastmod'ga
    ishonishni to'xtatadi.
    """
    services = await services_store.get_services()
    cases = await services_store.get_cases()
    async with SessionLocal() as session:
        blog_last = await session.scalar(
            select(func.max(Post.updated_at)).where(Post.published == True, Post.noindex == False)  # noqa: E712
        )
        blog_post_langs = set(await session.scalars(
            select(Post.lang).where(Post.published == True, Post.noindex == False).distinct()  # noqa: E712
        ))
    blog_day = blog_last.date().isoformat() if blog_last else None
    urls = []
    for l in LANGS:
        urls.append(({lang: f"/{lang}/" for lang in LANGS}, None))
    for sv in services:
        urls.append(({l: f"/{l}/xizmatlar/" for l in LANGS}, _newest(services)))
    for sv in services:
        urls.append(({l: f"/{l}/xizmatlar/{sv['slugs'][l]}/" for l in LANGS}, _day(sv.get("updated_at"))))
    for k in SOLUTION_KEYS:
        urls.append(({l: f"/{l}/yechimlar/" for l in LANGS}, None))
    for k in SOLUTION_KEYS:
        urls.append(({l: f"/{l}/yechimlar/{SOLUTION_SLUGS[k][l]}/" for l in LANGS}, None))
    urls.append(({l: f"/{l}/portfolio/" for l in LANGS}, _newest(cases)))
    for c in cases:
        urls.append(({l: f"/{l}/portfolio/{c['slugs'][l]}/" for l in LANGS}, _day(c.get("updated_at"))))
    urls.append(({l: f"/{l}/faq/" for l in LANGS}, _newest(await faq_store.get_all())))
    urls.append(({l: f"/{l}/biz-haqimizda/" for l in LANGS}, None))
    urls.append(({l: f"/{l}/aloqa/" for l in LANGS}, None))
    # bo'sh blog indekslari (hozir ru/en) sitemap'ga qo'shilmaydi — ular
    # noindex, ya'ni "yuboramiz-u, indekslama" degan qarama-qarshi signal
    # bermaslik kerak
    blog_langs = [l for l in LANGS if l in blog_post_langs]
    if blog_langs:
        urls.append(({l: f"/{l}/blog/" for l in blog_langs}, blog_day))
    urls.append(({l: f"/{l}/{LEGAL_SLUGS['privacy'][l]}/" for l in LANGS}, None))
    urls.append(({l: f"/{l}/{LEGAL_SLUGS['terms'][l]}/" for l in LANGS}, None))
    # duplikatlarni olib tashlaymiz (services_index N marta qo'shildi — soddalik uchun)
    seen = set()
    uniq = []
    for path_by_lang, hint in urls:
        key = path_by_lang["uz"]
        if key in seen:
            continue
        seen.add(key)
        uniq.append((path_by_lang, hint))
    return uniq


@router.get("/sitemap.xml", include_in_schema=False)
async def sitemap(request: Request):
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
             'xmlns:xhtml="http://www.w3.org/1999/xhtml">']
    for path_by_lang, hint in await _all_urls():
        # LANGS emas, yozuvning O'Z tillari — ba'zi sahifalar (bo'sh blog
        # indeksi) barcha tillarda mavjud bo'lmaydi
        for lang in path_by_lang:
            loc = seo.abs_url(path_by_lang[lang])
            alt_tags = "".join(
                f'<xhtml:link rel="alternate" hreflang="{h}" href="{u}"/>'
                for h, u in seo.alternates(path_by_lang)
            )
            lastmod = f"<lastmod>{hint}</lastmod>" if hint else ""
            parts.append(f"<url><loc>{loc}</loc>{lastmod}{alt_tags}</url>")
    # blog postlari — real DB'dan; noindex postlar va boshqa tilning
    # mavjud bo'lmagan "tarjimasi" (hreflang alternate) sitemap'ga qo'shilmaydi.
    async with SessionLocal() as session:
        res = await session.execute(
            select(Post).where(Post.published == True, Post.noindex == False)  # noqa: E712
        )
        for p in res.scalars().all():
            slug = _slugify(p.title, p.id)
            own_path = f"/{p.lang}/blog/{slug}/"
            loc = seo.abs_url(own_path)
            lastmod = (p.updated_at or p.created_at).date().isoformat()
            alt_tags = "".join(
                f'<xhtml:link rel="alternate" hreflang="{h}" href="{u}"/>'
                for h, u in seo.alternates({p.lang: own_path})
            )
            parts.append(f"<url><loc>{loc}</loc><lastmod>{lastmod}</lastmod>{alt_tags}</url>")
    parts.append("</urlset>")
    return Response("".join(parts), media_type="application/xml")


async def all_indexable_urls() -> list[str]:
    """sitemap.xml'dagi <loc> to'plami bilan AYNAN bir xil absolyut URL ro'yxati —
    IndexNow to'liq yuborish uchun (app/indexnow.py). Sitemap bilan bir manbadan
    (_all_urls + published/indexable postlar) hosil bo'ladi, ikkisi ajralib
    ketmasin."""
    urls: list[str] = []
    for path_by_lang, _hint in await _all_urls():
        for lang in path_by_lang:
            urls.append(seo.abs_url(path_by_lang[lang]))
    async with SessionLocal() as session:
        res = await session.execute(
            select(Post).where(Post.published == True, Post.noindex == False)  # noqa: E712
        )
        for p in res.scalars().all():
            urls.append(seo.abs_url(f"/{p.lang}/blog/{_slugify(p.title, p.id)}/"))
    return urls


# Brauzerlar va ba'zi kroulerlar faviconni HTML'dagi <link>dan qat'i nazar
# ildizdan (/favicon.ico) so'raydi — ilgari bu 404 qaytarardi.
_FAVICON = Path(__file__).resolve().parent.parent / "static" / "favicon.ico"


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(
        _FAVICON,
        media_type="image/x-icon",
        headers={"Cache-Control": "public, max-age=604800"},
    )


_ROBOTS_DISALLOW = (
    "Disallow: /admin\n"
    "Disallow: /api/admin/\n"
    # Interaktiv API hujjatlari qidiruv natijasida chiqmasligi kerak
    # (ENABLE_DOCS=false bo'lganda ular umuman ochilmaydi — bu esa
    # yoqib qo'yilgan holat uchun qo'shimcha himoya).
    "Disallow: /docs\n"
    "Disallow: /redoc\n"
    "Disallow: /openapi.json\n"
)
# AI/GEO: javob beruvchi AI tizimlarning kroulerlari ALOHIDA guruh bilan
# aniq ruxsat oladi. robots.txt'da bot o'z nomidagi guruhni topsa `*`
# guruhini o'qimaydi — shuning uchun Disallow ro'yxati har guruhda
# takrorlanadi (aks holda /admin kabi yo'llar ularga ochiq qolardi).
# Ro'yxat: OpenAI (ChatGPT qidiruv + brauzing), Anthropic (Claude),
# Perplexity, Google AI (Gemini/AI Overviews — Google-Extended),
# Apple Intelligence, Meta AI, Amazon (Alexa), Common Crawl (ko'p
# modellarning o'quv manbai), DuckDuckGo AI, You.com, Cohere, Mistral.
_AI_BOTS = (
    "GPTBot", "OAI-SearchBot", "ChatGPT-User",
    "ClaudeBot", "Claude-SearchBot", "Claude-User", "anthropic-ai",
    "PerplexityBot", "Perplexity-User",
    "Google-Extended", "Applebot", "Applebot-Extended",
    "meta-externalagent", "meta-externalfetcher", "FacebookBot",
    "Amazonbot", "CCBot", "DuckAssistBot", "YouBot", "cohere-ai", "MistralAI-User",
)


@router.get("/robots.txt", include_in_schema=False)
async def robots():
    groups = ["User-agent: *\nAllow: /\n" + _ROBOTS_DISALLOW]
    for bot in _AI_BOTS:
        groups.append(f"User-agent: {bot}\nAllow: /\n" + _ROBOTS_DISALLOW)
    body = "\n".join(groups) + f"\nSitemap: {settings.SITE_URL}/sitemap.xml\n"
    return Response(body, media_type="text/plain")


# ══════════ LLMS.TXT (AI/GEO) ══════════
# https://llmstxt.org — AI assistentlar (ChatGPT, Claude, Perplexity, Gemini)
# saytni bitta qisqa, aniq matndan tushunishi uchun: kompaniya → xizmatlar →
# yechimlar → keyslar → FAQ → kontakt. Faqat saytda allaqachon ko'rinadigan,
# tasdiqlangan faktlar — yangi da'vo yo'q (TZ 2/22). Ingliz tili asosiy
# (modellar uchun eng ishonchli), UZ/RU havolalari alohida bo'limda.

_LLMS_TTL = 300.0
_llms_cache: dict = {"body": None, "ts": 0.0}


def _plain(text: str) -> str:
    """HTML belgilari va ortiqcha bo'shliqlarsiz bitta qator."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(text or ""))).strip()


async def _build_llms_txt() -> str:
    org = await _live_org()
    a = ABOUT["en"]
    services = await services_store.get_services()
    cases = await services_store.get_cases()
    faq_items = await faq_store.get_all()
    u = seo.abs_url
    lines = [
        "# promtchi",
        "",
        f"> {_plain(a['lead'])}",
        "",
        f"- Official site: {u('/en/')} (English) · {u('/uz/')} (Uzbek, primary) · {u('/ru/')} (Russian)",
        f"- Location: {org['city_en']}, {org['country_en']} · Founded: {org['founded']}",
        f"- Contact: {org['email']} · {org['phone']} · Telegram {org['telegram_handle']} ({org['telegram_url']})",
        "- Working languages: Uzbek, Russian, English",
        f"- Legal name / brand: {org['legal_name']} (promtchi®)",
        "",
        "## What we do",
        "",
    ]
    lines += [f"- {_plain(x)}" for x in a.get("what_we_do", [])]
    lines += ["", "## Services", ""]
    for sv in services:
        d = sv["data_en"] if "data_en" in sv else sv.get("en", {})
        slug = sv["slugs"]["en"]
        lines.append(f"- [{_plain(d.get('h1') or d.get('nav'))}]({u(f'/en/xizmatlar/{slug}/')}): {_plain(d.get('value') or d.get('meta'))}")
    lines += ["", "## Industry solutions", ""]
    for key in SOLUTION_KEYS:
        s = SOLUTIONS[key]["en"]
        lines.append(f"- [{_plain(s['h1'])}]({u(f'/en/yechimlar/{SOLUTION_SLUGS[key]['en']}/')}): {_plain(s['intro'])}")
    lines += ["", "## Case studies", ""]
    for c in cases:
        d = c["data_en"] if "data_en" in c else c.get("en", {})
        slug = c["slugs"]["en"]
        lines.append(f"- [{_plain(d.get('title'))}]({u(f'/en/portfolio/{slug}/')}): {_plain(d.get('short'))} Result: {_plain(d.get('result'))}")
    lines += ["", "## Frequently asked questions", ""]
    for q, ans in a.get("entity_qa", []):
        lines.append(f"- **{_plain(q)}** {_plain(ans)}")
    for item in [i for i in faq_items if i.get("published", True)][:12]:
        en = item.get("en") or {}
        q, ans = en.get("question"), en.get("answer")
        if q and ans:
            lines.append(f"- **{_plain(q)}** {_plain(ans)}")
    lines += [
        "",
        "## Company pages",
        "",
        f"- [About promtchi]({u('/en/biz-haqimizda/')})",
        f"- [All services]({u('/en/xizmatlar/')})",
        f"- [Portfolio]({u('/en/portfolio/')})",
        f"- [FAQ]({u('/en/faq/')})",
        f"- [Blog]({u('/en/blog/')})",
        f"- [Contact]({u('/en/aloqa/')})",
        "",
        "## Other languages",
        "",
        f"- Uzbek (asosiy): {u('/uz/')} · xizmatlar {u('/uz/xizmatlar/')} · FAQ {u('/uz/faq/')}",
        f"- Russian: {u('/ru/')} · услуги {u('/ru/xizmatlar/')} · FAQ {u('/ru/faq/')}",
        "",
        f"## Sitemap: {u('/sitemap.xml')}",
        "",
    ]
    return "\n".join(lines)


@router.get("/llms.txt", include_in_schema=False)
async def llms_txt():
    now = time.monotonic()
    if _llms_cache["body"] is None or now - _llms_cache["ts"] > _LLMS_TTL:
        _llms_cache["body"] = await _build_llms_txt()
        _llms_cache["ts"] = now
    return Response(_llms_cache["body"], media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})


# llms-full.txt — llmstxt.org'ning "to'liq" varianti: AI modeli bitta so'rov bilan
# har bir xizmat/yechim sahifasining asosiy matni, barcha FAQ va blog maqolalarini
# oladi (llms.txt faqat ro'yxat + havolalar). Faqat saytda ko'rinadigan matn —
# yangi da'vo yo'q. Ingliz tilida (xizmat/yechim), blog — o'z tilida.
_llms_full_cache: dict = {"body": None, "ts": 0.0}


def _html_to_text(html_: str) -> str:
    """Blog gavdasi (render_body HTML) → o'qiladigan oddiy matn: blok teglari
    (p/h*/li/br) qator uzilishiga aylanadi, qolgan teglar tushadi, &#34; kabi
    HTML belgilari asl holiga qaytadi — AI modeliga yopishib ketgan jumlalar
    va kodlangan belgilar bilan emas, tiniq matn beriladi."""
    t = re.sub(r"</(?:p|h[1-6]|li|blockquote|pre|div|tr)>|<br\s*/?>", "\n", html_ or "", flags=re.I)
    t = re.sub(r"<li[^>]*>", "- ", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\n[ \t]*", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _section_lines(title: str, value) -> list[str]:
    """Xizmat/yechim ma'lumotining bitta maydonini Markdown qatorlariga aylantiradi."""
    if not value:
        return []
    out = [f"### {title}", ""]
    if isinstance(value, str):
        out.append(_plain(value))
    else:
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                out.append(f"- **{_plain(item[0])}** {_plain(item[1])}")
            elif isinstance(item, dict):
                q = item.get("q") or item.get("question") or item.get("title")
                a = item.get("a") or item.get("answer") or item.get("text")
                out.append(f"- **{_plain(q)}** {_plain(a)}" if q else f"- {_plain(a)}")
            else:
                out.append(f"- {_plain(item)}")
    out.append("")
    return out


async def _build_llms_full_txt() -> str:
    base = await _build_llms_txt()
    services = await services_store.get_services()
    cases = await services_store.get_cases()
    faq_items = await faq_store.get_all()
    u = seo.abs_url
    lines = [base.rstrip(), "", "---", "", "# Full content", ""]
    lines += ["## Services (full)", ""]
    for sv in services:
        d = sv["data_en"] if "data_en" in sv else sv.get("en", {})
        slug = sv["slugs"]["en"]
        lines += [f"## {_plain(d.get('h1') or d.get('nav'))}", f"URL: {u(f'/en/xizmatlar/{slug}/')}", ""]
        for key_, label in (("value", "Summary"), ("for_whom", "Who it is for"), ("problem", "Problem"),
                            ("solution", "Our approach"), ("includes", "What is included"),
                            ("features", "Features"), ("integrations", "Integrations"),
                            ("process", "Process"), ("tech", "Technology"), ("price_note", "Pricing"),
                            ("faq", "FAQ")):
            lines += _section_lines(label, d.get(key_))
    lines += ["## Industry solutions (full)", ""]
    for key_ in SOLUTION_KEYS:
        s = SOLUTIONS[key_]["en"]
        slug = SOLUTION_SLUGS[key_]["en"]
        lines += [f"## {_plain(s['h1'])}", f"URL: {u(f'/en/yechimlar/{slug}/')}", ""]
        for k2, label in (("intro", "Summary"), ("challenges", "Typical challenges"),
                          ("approach", "Our approach"), ("faq", "FAQ")):
            lines += _section_lines(label, s.get(k2))
    lines += ["## Case studies (full)", ""]
    for c in cases:
        d = c["data_en"] if "data_en" in c else c.get("en", {})
        slug = c["slugs"]["en"]
        lines += [f"## {_plain(d.get('title'))}", f"URL: {u(f'/en/portfolio/{slug}/')}", ""]
        for k2, label in (("short", "Summary"), ("task", "Task"), ("solution", "Solution"),
                          ("result", "Result"), ("stack", "Stack")):
            lines += _section_lines(label, d.get(k2))
    lines += ["## All FAQ", ""]
    for item in faq_items:
        if not item.get("published", True):
            continue
        en = item.get("en") or {}
        if en.get("question") and en.get("answer"):
            lines.append(f"- **{_plain(en['question'])}** {_plain(en['answer'])}")
    lines += ["", "## Blog articles", ""]
    async with SessionLocal() as session:
        res = await session.execute(
            select(Post).where(Post.published == True, Post.noindex == False)  # noqa: E712
            .order_by(Post.created_at.desc())
        )
        for p in res.scalars().all():
            url = u(f"/{p.lang}/blog/{_slugify(p.title, p.id)}/")
            lines += [f"## {_plain(p.title)}", f"URL: {url} · Language: {p.lang} · Published: {p.created_at.date().isoformat()}", "",
                      _html_to_text(render_body(p.body)), ""]
    return "\n".join(lines) + "\n"


@router.get("/llms-full.txt", include_in_schema=False)
async def llms_full_txt():
    now = time.monotonic()
    if _llms_full_cache["body"] is None or now - _llms_full_cache["ts"] > _LLMS_TTL:
        _llms_full_cache["body"] = await _build_llms_full_txt()
        _llms_full_cache["ts"] = now
    return Response(_llms_full_cache["body"], media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})


# ══════════ INDEXNOW KALIT FAYLI ══════════
# https://promtchi.uz/{INDEXNOW_KEY}.txt — ichida kalitning o'zi. Bing/Yandex
# IndexNow so'rovini qabul qilishdan oldin shu faylni o'qib egalikni tekshiradi
# (app/indexnow.py). Marshrut dinamik (/{token}.txt) — kalit bo'sh yoki mos
# kelmasa 404 (robots.txt/llms.txt yuqorida aniq yo'l bilan e'lon qilingan,
# ular avval mos keladi).

@router.get("/{token}.txt", include_in_schema=False)
async def indexnow_key_file(token: str):
    key = settings.INDEXNOW_KEY
    if not key or token != key:
        raise HTTPException(404)
    return Response(key, media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=86400", "X-Robots-Tag": "noindex"})


# ══════════ 404 (til-mos) ══════════

_CATCH_ALL_PATHS = {"/{lang}/{full_path:path}", "/{lang}"}


def _route_exists(request: Request, path: str) -> bool:
    """`path` biror HAQIQIY marshrutga (catch-all 404 emas) mos keladimi.

    Yo'naltirishdan oldin tekshiriladi — aks holda har qanday noto'g'ri URL
    avval 301, keyin 404 berardi (ikki bosqichli xato, crawl byudjeti isrofi)."""
    scope = dict(request.scope)
    scope["path"] = path
    scope["root_path"] = ""

    def walk(routes):
        for route in routes:
            # FastAPI >=0.140: include_router() marshrutlarni _IncludedRouter
            # ichiga o'raydi — haqiqiy ro'yxat original_router.routes'da.
            inner = getattr(route, "original_router", None)
            if inner is not None:
                yield from walk(inner.routes)
            else:
                yield route

    for route in walk(request.app.router.routes):
        if getattr(route, "path", None) in _CATCH_ALL_PATHS:
            continue
        try:
            match, _ = route.matches(scope)
        except Exception:
            continue
        if match == Match.FULL:
            return True
    return False


def _seo_redirect(request: Request, lang: str, rest: str):
    """Kanonik URL'ga 301: oxirida `/` yo'q (`/uz/xizmatlar` → `/uz/xizmatlar/`)
    yoki til prefiksi tushib qolgan (`/xizmatlar/` → `/uz/xizmatlar/`) havolalar.

    Ilgari ikkalasi ham 404 edi — tashqi saytlar/ijtimoiy tarmoqlardagi
    shunday havolalar og'irligi yo'qolardi. Yo'naltirish FAQAT maqsad sahifa
    mavjud bo'lsa (_route_exists). Starlette'ning o'z `redirect_slashes`i 307
    beradi va faqat marshrut aniq mos kelganda ishlaydi — SEO uchun 301 kerak."""
    query = f"?{request.url.query}" if request.url.query else ""
    if lang in LANGS:
        if rest and not rest.endswith("/"):
            target = f"/{lang}/{rest}/"
            if _route_exists(request, target):
                return RedirectResponse(target + query, status_code=301)
        return None
    # til prefiksi yo'q: /xizmatlar/crm/ → /uz/xizmatlar/crm/
    tail = f"{lang}/{rest}" if rest else f"{lang}/"
    if not tail.endswith("/"):
        tail += "/"
    target = f"/uz/{tail}"
    if _route_exists(request, target):
        return RedirectResponse(target + query, status_code=301)
    return None


@router.get("/{lang}", include_in_schema=False)
async def lang_root(request: Request, lang: str):
    """`/uz` → `/uz/` (301, ilgari Starlette 307 berardi); `/xizmatlar` →
    `/uz/xizmatlar/`; noma'lum bitta segment (`/foo`) — to'g'ridan-to'g'ri 404
    (ilgari `/foo/`ga 307 qilib, keyin 404 berardi)."""
    if lang in LANGS:
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"/{lang}/{query}", status_code=301)
    redirect = _seo_redirect(request, lang, "")
    if redirect is not None:
        return redirect
    return await lang_404(request, "uz", lang)


@router.get("/{lang}/{full_path:path}", response_class=HTMLResponse, include_in_schema=False)
async def lang_404(request: Request, lang: str, full_path: str):
    redirect = _seo_redirect(request, lang, full_path)
    if redirect is not None:
        return redirect
    lang = lang if lang in LANGS else "uz"
    path_by_lang = {l: f"/{l}/" for l in LANGS}
    ctx = await _base_ctx(request, lang, path_by_lang,
                     title=f"{COMMON[lang]['not_found_title']} — promtchi®",
                     desc=COMMON[lang]["not_found_body"])
    ctx.update(is_404=True)
    return templates.TemplateResponse(request, "404.html", ctx, status_code=404)
