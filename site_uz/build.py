"""Сайт bilety-v-uzbekistan.ru: дешёвые авиабилеты в Узбекистан из России и СНГ — и обратно.

Берёт маршруты из config_uzbekistan.toml (туда) и REVERSE (обратно), для каждого собирает самый дешёвый
билет на каждый день на DAYS_AHEAD дней вперёд и строит статические страницы:
  /                         главная: табло цен, города, сезоны, маршруты, обратные билеты, статьи
  /<город>/                 все рейсы в один город Узбекистана и обратно (например /tashkent/)
  /<откуда>-<куда>/         страница маршрута с календарём цен (/moskva-tashkent/, /tashkent-moskva/)
  /poleznoe/<статья>/       статьи из site_uz/content/*.html

Запуск: py site_uz/build.py --out _site_uz [--origins MOW,LED] [--cache]
"""
import argparse
import json
import os
import shutil
import statistics
import sys
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "site"))
from bot import AIRLINES, MONTHS, MSK, WEEKDAYS, format_price, load_config  # noqa: E402
import month_prices  # noqa: E402
from build import (DAYS_AHEAD, FROM_CASE, MONTH_NOM, breadcrumbs, days_word, esc,  # noqa: E402
                   fetch_by_day, short_date, slugify, ticket_link)

BASE_URL = "https://bilety-v-uzbekistan.ru"
SITE_NAME = "Билеты в Узбекистан"
CHANNEL = "bilety_v_uzbekistan"
INDEXNOW_KEY = "3f9a62d0c4b84e1a8b7d5c2e6a90f137"
CONFIG = HERE.parent / "config_uzbekistan.toml"
# Номер счётчика Яндекс Метрики; пусто — без счётчика
METRIKA_ID = "115144915"
CACHE = HERE.parent / "_cache_uz.json"

# Обратные билеты — домой в Россию: из каких городов Узбекистана и в какие города
REVERSE_FROM = ["TAS", "SKD", "NMA", "FEG", "UGC", "BHK", "AZN"]
REVERSE_TO = ["MOW", "LED", "KZN", "SVX", "OVB", "KRR", "UFA", "KUF"]

# Города Узбекистана. tile — плитка с фото на главной; s — погода по месяцам
# (2 — лучшее время, 1 — можно ехать, 0 — жара или холод)
MAIN_S = [0, 0, 1, 2, 2, 1, 1, 1, 2, 2, 1, 0]
DESERT_S = [0, 0, 1, 2, 2, 1, 0, 0, 2, 2, 1, 0]
CITIES = {
    "TAS": {"tile": True, "photo": "tashkent", "hint": "Столица и главный аэропорт страны",
            "airport": "международный аэропорт Ташкента имени Ислама Каримова, в черте города",
            "s": MAIN_S, "best": "апрель–май, сентябрь–октябрь",
            "season": "В Ташкенте лучше всего весной (апрель–май) и осенью (сентябрь–октябрь). Летом жарко, "
                      "часто выше +35 °C, зимой бывает около нуля и снег."},
    "SKD": {"tile": True, "photo": "samarkand", "hint": "Регистан, Шахи-Зинда, Гур-Эмир",
            "airport": "международный аэропорт Самарканда",
            "s": MAIN_S, "best": "апрель–май, сентябрь–октябрь",
            "season": "Самарканд красивее всего весной, когда всё цветёт, и в сентябре–октябре. "
                      "Летом днём жарко — достопримечательности лучше смотреть утром и вечером."},
    "BHK": {"tile": True, "photo": "buhara", "hint": "Старый город под открытым небом",
            "airport": "международный аэропорт Бухары",
            "s": DESERT_S, "best": "апрель–май, сентябрь–октябрь",
            "season": "Бухара стоит в пустыне: в июле и августе бывает +40 °C и выше. Лучшее время — "
                      "апрель–май и сентябрь–октябрь, зимой холодно и пусто."},
    "UGC": {"tile": True, "photo": "hiva", "hint": "Аэропорт для поездки в Хиву",
            "airport": "аэропорт Ургенча, около 30 км от Хивы",
            "s": DESERT_S, "best": "апрель–май, сентябрь–октябрь",
            "season": "Ургенч — ворота в Хиву. Здесь пустынный климат: жаркое лето, холодная зима. "
                      "Удобнее всего ехать в апреле–мае и в сентябре–октябре."},
    "FEG": {"tile": True, "photo": "fergana", "hint": "Ферганская долина и горы",
            "airport": "международный аэропорт Ферганы, рядом с городом",
            "s": MAIN_S, "best": "апрель–май, сентябрь–октябрь",
            "season": "Ферганская долина окружена горами, летом здесь чуть мягче, чем в пустыне. "
                      "Лучшее время — весна и ранняя осень."},
    "NMA": {"photo": "uzor", "airport": "аэропорт Намангана", "s": MAIN_S},
    "AZN": {"photo": "uzor", "airport": "аэропорт Андижана", "s": MAIN_S},
    "TMJ": {"photo": "uzor", "airport": "аэропорт Термеза", "s": DESERT_S},
    "NCU": {"photo": "uzor", "airport": "аэропорт Нукуса", "s": DESERT_S},
    "KSQ": {"photo": "uzor", "airport": "аэропорт Карши", "s": DESERT_S},
}
MONTH_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]

# Падежи: «из Ташкента», «в Бухару», «в Бухаре»
UZ_FROM = {"Ташкент": "Ташкента", "Самарканд": "Самарканда", "Бухара": "Бухары", "Ургенч": "Ургенча",
           "Фергана": "Ферганы", "Наманган": "Намангана", "Андижан": "Андижана", "Термез": "Термеза",
           "Нукус": "Нукуса", "Карши": "Карши"}
TO_CASE = {"Бухара": "Бухару", "Фергана": "Фергану", "Москва": "Москву", "Казань": "Казань",
           "Самара": "Самару", "Уфа": "Уфу"}
IN_CASE = {"Ташкент": "Ташкенте", "Самарканд": "Самарканде", "Бухара": "Бухаре", "Ургенч": "Ургенче",
           "Фергана": "Фергане", "Наманган": "Намангане", "Андижан": "Андижане", "Термез": "Термезе",
           "Нукус": "Нукусе", "Карши": "Карши"}


def from_case(city):
    return UZ_FROM.get(city) or FROM_CASE.get(city, city)


def to_place(city):
    return "в " + TO_CASE.get(city, city)


def in_place(city):
    return "в " + IN_CASE.get(city, city)


ICONS = {
    "plane": '<path d="M2.5 13.5 21 6.5c.9-.3 1.6.6 1 1.3L12 19.5l-2.2-5.3-5.3-2.2"/><path d="m9.8 14.2 4.4-4.4"/>',
    "home": '<path d="M3.5 11 12 4l8.5 7"/><path d="M5.5 9.5v10h13v-10"/><path d="M10 19.5v-5h4v5"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15.5" rx="3"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8"/>',
    "passport": '<rect x="5" y="2.5" width="14" height="19" rx="2.5"/><circle cx="12" cy="10" r="3.2"/><path d="M9 16.5h6"/>',
    "tag": '<path d="M3 12.2V4.5A1.5 1.5 0 0 1 4.5 3h7.7l8.8 8.8a1.5 1.5 0 0 1 0 2.1l-7.1 7.1a1.5 1.5 0 0 1-2.1 0z"/><circle cx="8" cy="8" r="1.6"/>',
    "send": '<path d="m21.5 3-9 18-2.5-7.5L2.5 11z"/><path d="m21.5 3-11.5 10.5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    "dome": '<path d="M12 3v2"/><path d="M6 13a6 6 0 0 1 12 0"/><path d="M4.5 13h15M6 13v7.5M18 13v7.5M3.5 20.5h17"/><path d="M10 20.5v-4a2 2 0 0 1 4 0v4"/>',
    "route": '<circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="6" r="2.5"/><path d="M8.5 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.5"/>',
    "card": '<rect x="2.5" y="5.5" width="19" height="13" rx="2.5"/><path d="M2.5 10h19M6.5 15h3"/>',
}


def icon(name, label=""):
    aria = f' role="img" aria-label="{esc(label)}"' if label else ' aria-hidden="true"'
    return f'<span class="glass-ico"{aria}><svg viewBox="0 0 24 24">{ICONS[name]}</svg></span>'


def rub(n):
    return format_price(n, "rub")


def num(n):
    return f"{int(n):,}".replace(",", " ")


def city_slug(cfg, code):
    return slugify(cfg["cities"][code])


def hours_text(minutes):
    h, m = divmod(int(minutes), 60)
    return f"{h} ч {m:02d} мин" if m else f"{h} ч"


def photo(code):
    return f"/assets/photos/{CITIES[code]['photo']}.webp"


# ── каркас страницы ──

# Версия стилей: браузеры держат style.css в кэше 45 дней, новая версия — новый адрес
CSS_VER = __import__("hashlib").md5((HERE / "style.css").read_bytes()).hexdigest()[:8]


def page(title, description, path, body, schema=None, solid_top=True, image="/assets/photos/hero.webp"):
    canonical = BASE_URL + path
    schema_tag = ""
    if schema:
        schema_json = json.dumps(schema, ensure_ascii=False).replace("<", "\\u003c")
        schema_tag = f'<script type="application/ld+json">{schema_json}</script>'
    nav = "".join(f'<a href="/{slugify(name)}/"{" class=\"keep\"" if i == 0 else ""}>{esc(name)}</a>'
                  for i, name in enumerate(["Ташкент", "Самарканд", "Бухара", "Ургенч", "Фергана"]))
    names = ["Ташкент", "Самарканд", "Бухара", "Ургенч", "Фергана"]
    roll = "".join(f"<span>{esc(x)}</span>" for x in names + names[:1])
    nav_m = (f'<div class="nav-m"><button type="button" class="nav-m-btn" aria-expanded="false" aria-controls="nav-m-list" '
             f'aria-label="Города: открыть список"><span class="tick"><span class="tick-size">{esc(max(names, key=len))}</span>'
             f'<span class="tick-in" aria-hidden="true">{roll}</span><span class="tick-static">Города</span></span>'
             f'<span class="caret" aria-hidden="true">▾</span></button>'
             f'<div class="nav-m-list" id="nav-m-list" hidden>'
             + "".join(f'<a href="/{slugify(x)}/">{esc(x)}</a>' for x in names) + "</div></div>")
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{canonical}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{SITE_NAME}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{canonical}">
<meta property="og:image" content="{BASE_URL}{image}">
<meta property="og:locale" content="ru_RU">
<meta name="theme-color" content="#0b2147">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="preload" href="/assets/fonts/unbounded-cyrillic-700.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/style.css?v={CSS_VER}">
{schema_tag}
</head>
<body>
<header class="top{' solid' if solid_top else ''}"><div class="wrap">
<a class="logo" href="/">{icon("plane")}<span>Билеты в Узбекистан</span></a>
<div class="top-right">{nav_m}<nav aria-label="Города">{nav}</nav>
<a class="tg-top" href="https://t.me/{CHANNEL}" aria-label="Наш Telegram-канал @{CHANNEL}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21.4 4.1 2.9 11.2c-1.3.5-1.2 1.2-.2 1.5l4.7 1.5 1.8 5.6c.2.6.4.8.9.8.4 0 .6-.2.9-.4l2.3-2.2 4.7 3.5c.9.5 1.5.2 1.7-.8l3.1-14.5c.3-1.3-.5-1.8-1.4-1.1zM8.6 13.9l9-5.7c.4-.3.8-.1.5.2l-7.4 6.7-.3 3.2z"/></svg><span>Мы в Telegram</span></a></div>
</div></header>
<script>
(function () {{
  var box = document.querySelector(".nav-m"); if (!box) return;
  var btn = box.querySelector(".nav-m-btn"), list = box.querySelector(".nav-m-list"), roll = box.querySelector(".tick-in");
  var n = roll.children.length - 1, i = 0, open = false;
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function step() {{
    if (open || still || document.hidden) return;
    i++; roll.style.transition = "transform .45s ease"; roll.style.transform = "translateY(" + (-i * 100 / (n + 1)) + "%)";
    if (i === n) setTimeout(function () {{ roll.style.transition = "none"; roll.style.transform = "translateY(0)"; i = 0; }}, 480);
  }}
  setInterval(step, 2500);
  function toggle(v) {{ open = v; list.hidden = !v; btn.setAttribute("aria-expanded", v ? "true" : "false"); }}
  btn.addEventListener("click", function (e) {{ e.stopPropagation(); toggle(!open); }});
  document.addEventListener("click", function (e) {{ if (open && !box.contains(e.target)) toggle(false); }});
  document.addEventListener("keydown", function (e) {{ if (e.key === "Escape" && open) {{ toggle(false); btn.focus(); }} }});
}})();
</script>
<main>
{body}
</main>
<footer class="foot"><div class="wrap">
<p>Цены — по данным поиска Aviasales, обновляются каждый день. Цена и наличие мест могут измениться
в любой момент — точную стоимость смотрите по ссылке на билет. Свежие билеты каждый день —
в Telegram-канале <a href="https://t.me/{CHANNEL}">@{CHANNEL}</a>.</p>
<p><a href="/poleznoe/">Полезное о поездке в Узбекистан</a></p>
<p class="ad">{{AD_LABELS}}</p>
</div></footer>
<button type="button" class="to-top" id="to-top" aria-label="Наверх" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M5.5 11.5 12 5l6.5 6.5"/></svg></button>
<script>
(function () {{
  var b = document.getElementById("to-top"); if (!b) return;
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function upd() {{ var on = window.scrollY > window.innerHeight; b.hidden = false; b.classList.toggle("on", on); }}
  window.addEventListener("scroll", upd, {{ passive: true }}); upd();
  b.addEventListener("click", function () {{ window.scrollTo({{ top: 0, behavior: still ? "auto" : "smooth" }}); }});
}})();
</script>
</body>
</html>
"""


GOALS_JS = """<script>
(function(){
  // Цели Метрики: какие кнопки нажимают. Названия целей заведены в Метрике (JavaScript-событие).
  function goal(name){ try { if (window.ym) ym(METRIKA, "reachGoal", name); } catch (e) {} }
  document.addEventListener("click", function(ev){
    var a = ev.target.closest && ev.target.closest("a[href]"); if (!a) return;
    var h = a.href;
    if (h.indexOf("t.me/") > -1) goal("telegram");
    else if (h.indexOf("ostrovok") > -1 || h.indexOf("trip.com") > -1) goal("hotel");
    else if (h.indexOf("campaign_id=18") > -1) goal(h.indexOf("site_tour_hot") > -1 ? "tour_hot" : "tour");
    else if (h.indexOf("tp.media") > -1) goal("buy"); else if (h.indexOf("platipomiru") > -1) goal("card");
  }, true);
  window.siteGoal = goal;  // форма поиска зовёт siteGoal("search") в момент перехода на Aviasales
})();
</script>"""


def metrika():
    if not METRIKA_ID:
        return ""
    return ("<!-- Yandex.Metrika -->\n<script>(function(m,e,t,r,i,k,a){m[i]=m[i]||function(){(m[i].a=m[i].a||[]).push(arguments)};"
            "m[i].l=1*new Date();for(var j=0;j<document.scripts.length;j++){if(document.scripts[j].src===r){return;}}"
            "k=e.createElement(t),a=e.getElementsByTagName(t)[0],k.async=1,k.src=r,a.parentNode.insertBefore(k,a)})"
            '(window,document,"script","https://mc.yandex.ru/metrika/tag.js","ym");\n'
            f'ym({METRIKA_ID},"init",{{clickmap:true,trackLinks:true,accurateTrackBounce:true,webvisor:true}});</script>\n'
            f'<noscript><div><img src="https://mc.yandex.ru/watch/{METRIKA_ID}" style="position:absolute;left:-9999px" alt=""></div></noscript>'
            + GOALS_JS.replace("METRIKA", METRIKA_ID))


def finish(html_text, labels):
    html_text = html_text.replace("</head>", metrika() + "\n</head>", 1)
    return html_text.replace("{AD_LABELS}", "<br>".join(esc(x) for x in dict.fromkeys(labels) if x))



ARTICLES = {}  # slug -> статья; заполняется в build(), нужен блоку «Полезно перед поездкой»


def related_box(slugs, default_icon):
    """Блок «Полезно перед поездкой» на страницах билетов: 2–3 подходящие статьи, как в разделе «Полезное»."""
    items = "".join(
        f'<li><a href="/poleznoe/{a["slug"]}/">{icon(a.get("icon", default_icon))}<span><b>{esc(a["h1"])}</b>'
        f'<small>{esc(a["description"][:140].rsplit(" ", 1)[0])}…</small></span></a></li>'
        for a in (ARTICLES.get(s) for s in slugs) if a)
    if not items:
        return ""
    return (f'<section class="band on-light alt related"><div class="wrap"><h2>Полезно перед поездкой</h2>'
            f'<ul class="guides">{items}</ul></div></section>')


RELATED = {  # код города -> статьи; None — для остальных, "back" — для рейсов обратно в Россию
    "TAS": ["kogda-deshevle-letet-v-tashkent", "chto-posmotret-v-uzbekistane-za-nedelyu", "viza-v-uzbekistan-dlya-rossiyan"],
    "SKD": ["chto-posmotret-v-uzbekistane-za-nedelyu", "kak-dobratsya-iz-tashkenta-v-samarkand-i-buharu", "kogda-deshevle-letet-v-tashkent"],
    "BHK": ["chto-posmotret-v-uzbekistane-za-nedelyu", "kak-dobratsya-iz-tashkenta-v-samarkand-i-buharu", "kogda-deshevle-letet-v-tashkent"],
    "UGC": ["chto-posmotret-v-uzbekistane-za-nedelyu", "kak-dobratsya-iz-tashkenta-v-samarkand-i-buharu", "kogda-deshevle-letet-v-tashkent"],
    None: ["kogda-deshevle-letet-v-tashkent", "chto-posmotret-v-uzbekistane-za-nedelyu", "viza-v-uzbekistan-dlya-rossiyan"],
    "back": ["kogda-deshevle-letet-v-tashkent", "kak-platit-za-granitsej"],
}


def related_for(code):
    return related_box(RELATED.get(code, RELATED[None]), "dome")


def tg_box(text="Каждый день — самые дешёвые билеты в Узбекистан и обратно: Москва, Петербург, Казань, "
                "Сибирь и СНГ. Без спама, только цены и ссылки."):
    return f"""<section class="tg">{icon("send")}
<div><h2>Билеты в Telegram</h2><p>{esc(text)}</p></div>
<a class="btn" href="https://t.me/{CHANNEL}">Подписаться на @{CHANNEL}</a>
</section>"""


def season_table(cfg):
    head = "".join(f'<th scope="col">{m}</th>' for m in MONTH_SHORT)
    names = {2: "лучшее время", 1: "можно ехать", 0: "жара или холод"}
    rows = []
    for code, c in CITIES.items():
        if not c.get("tile"):
            continue
        cells = "".join(f'<td class="s{v}" title="{MONTH_NOM[i]}: {names[v]}"><span class="sr">{names[v]}</span></td>'
                        for i, v in enumerate(c["s"]))
        label = "Хива (Ургенч)" if code == "UGC" else cfg["cities"][code]
        rows.append(f'<tr><th scope="row"><a href="/{city_slug(cfg, code)}/">{esc(label)}</a></th>{cells}</tr>')
    return f"""<div class="season-wrap"><table class="season">
<caption class="sr">Погода в городах Узбекистана по месяцам</caption>
<thead><tr><td></td>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<ul class="legend"><li class="l2">Лучшее время</li><li class="l1">Можно ехать</li><li class="l0">Жара или холод</li></ul>"""


def calendar(days, links):
    by_date = {datetime.fromisoformat(t["departure_at"]).date(): t for t in days}
    start, end = min(by_date), max(by_date)
    best = min(t["price"] for t in days)
    out, month = [], None
    d = start
    while d <= end:
        if d.month != month:
            month = d.month
            out.append(f'<div class="month-name">{MONTH_NOM[month - 1].capitalize()} {d.year}</div>')
            out.extend(f'<div class="wd">{w}</div>' for w in WEEKDAYS)
            out.extend('<div></div>' for _ in range(d.weekday()))
        t = by_date.get(d)
        if t:
            cls = "best" if t["price"] == best else "cheap" if t["price"] <= best * 1.12 else ""
            transfers = "прямой" if t.get("transfers", 0) == 0 else f"пересадок: {t['transfers']}"
            label = f"{short_date(d)}: {rub(t['price'])}, {transfers}"
            short = f'{t["price"] / 1000:.1f}'.replace(".", ",")
            out.append(f'<a class="day {cls}" href="{esc(ticket_link(t, links))}" rel="sponsored nofollow" '
                       f'aria-label="{esc(label)}"><span class="d">{d.day}</span>'
                       f'<span class="p">{num(t["price"])}</span><span class="p short">{short}</span></a>')
        else:
            out.append(f'<span class="day empty"><span class="d">{d.day}</span></span>')
        d += timedelta(days=1)
    return f'<div class="cal">{"".join(out)}</div>'


# ── страницы ──

def route_page(r, cfg, routes, updated):
    o, d, days = r["origin_name"], r["dest_name"], r["days"]
    links = cfg["links"]
    reverse = r["reverse"]
    uz = r["origin"] if reverse else r["dest"]   # город Узбекистана на этом маршруте
    c = CITIES[uz]
    cheapest = min(days, key=lambda t: t["price"])
    cdate = datetime.fromisoformat(cheapest["departure_at"])
    median = int(statistics.median(t["price"] for t in days))
    direct = [t for t in days if t.get("transfers", 0) == 0]
    durations = [t["duration_to"] for t in days if t.get("duration_to")]
    fastest = min(durations) if durations else None
    airlines = sorted({AIRLINES.get(t.get("airline"), t.get("airline", "")) for t in days} - {""})
    price = rub(cheapest["price"])
    from_o, to_d = from_case(o), to_place(d)
    months = list(dict.fromkeys(datetime.fromisoformat(t["departure_at"]).month for t in days))
    period = "–".join(MONTH_NOM[m - 1] for m in months[:2])
    path = f"/{r['slug']}/"
    title = f"Авиабилеты {o} — {d} от {price}: дешёвые билеты на {period}"
    description = (f"Билеты из {from_o} {to_d} от {price} в одну сторону — цены на каждый день на {DAYS_AHEAD} дней вперёд. "
                   f"{'Есть прямые рейсы. ' if direct else ''}Обновляется ежедневно.")

    chips = [("tag", "Самый дешёвый", price),
             ("plane", "Прямые рейсы", f"{len(direct)} из {len(days)} дней" if direct else "только с пересадкой")]
    if fastest:
        chips.append(("clock", "В пути от", hours_text(fastest)))
    chips.append(("calendar", "Обычная цена", rub(median)))
    chips_html = "".join(f'<li>{icon(i)}<span><small>{esc(a)}</small><b>{esc(b)}</b></span></li>' for i, a, b in chips)

    li = lambda x, name: f'<li><a href="/{x["slug"]}/">{esc(name)}</a><span>от {rub(x["min_price"])}</span></li>'
    back = next((x for x in routes if x["origin"] == r["dest"] and x["dest"] == r["origin"]), None)
    back_box = (f'<a class="side-cta" href="/{back["slug"]}/">{icon("home" if not reverse else "plane")}'
                f'<span><b>Обратно: {esc(back["origin_name"])} — {esc(back["dest_name"])}</b>'
                f'<small>от {rub(back["min_price"])} в одну сторону</small></span></a>') if back else ""
    if reverse:
        others = sorted((x for x in routes if x["origin"] == r["origin"] and x is not r), key=lambda x: x["min_price"])
        same = sorted((x for x in routes if x["reverse"] and x["dest"] == r["dest"] and x is not r),
                      key=lambda x: x["min_price"])[:8]
        boxes = (f'<div class="side-box"><h3>Из {esc(from_o)} в другие города</h3><ul>{"".join(li(x, x["dest_name"]) for x in others)}</ul></div>'
                 f'<div class="side-box"><h3>{esc(d)} из других городов Узбекистана</h3><ul>{"".join(li(x, x["origin_name"]) for x in same)}</ul></div>')
    else:
        others = sorted((x for x in routes if x["origin"] == r["origin"] and x is not r), key=lambda x: x["min_price"])
        same = sorted((x for x in routes if x["dest"] == uz and x is not r), key=lambda x: x["min_price"])[:8]
        boxes = (f'<div class="side-box"><h3>Из {esc(from_o)} в другие города</h3><ul>{"".join(li(x, x["dest_name"]) for x in others)}</ul></div>'
                 f'<div class="side-box"><h3>{esc(d)} из других городов</h3><ul>{"".join(li(x, x["origin_name"]) for x in same)}</ul>'
                 f'<p><a href="/{city_slug(cfg, uz)}/">Все рейсы {esc(to_place(d))}</a></p></div>')
    side = f'<aside class="side">{back_box}{boxes}</aside>'

    by_wd = {}
    for t in days:
        by_wd.setdefault(datetime.fromisoformat(t["departure_at"]).weekday(), []).append(t["price"])
    wd_avg = sorted((statistics.mean(v), k) for k, v in by_wd.items() if len(v) >= 3)
    weekday_tip = (f" Дешевле всего обычно вылеты по дням: {', '.join(WEEKDAYS[k] for _, k in wd_avg[:2])}."
                   if len(wd_avg) >= 4 else "")
    savings = (f", поэтому самые дешёвые даты экономят {rub(median - cheapest['price'])} и больше"
               if median - cheapest["price"] >= median * 0.1 else ", цены по дням почти не отличаются")

    faq = [
        (f"Сколько стоит билет {o} — {d}?",
         f"Самый дешёвый билет в одну сторону сейчас — {price}, вылет {short_date(cdate)}. "
         f"Обычная цена на ближайшие {DAYS_AHEAD} дней — около {rub(median)}."),
        (f"Есть ли прямые рейсы из {from_o} {to_d}?",
         (f"Да: в ближайшие {DAYS_AHEAD} дней прямые рейсы есть в {days_word(len(direct))}, "
          f"самый дешёвый прямой — {rub(min(t['price'] for t in direct))}.")
         if direct else f"В ближайшие {DAYS_AHEAD} дней прямых рейсов в поиске нет — летают с пересадкой."),
        (f"Какие авиакомпании летают из {from_o} {to_d}?",
         ", ".join(airlines) + "." if airlines else "Данных об авиакомпаниях пока нет."),
    ]
    if reverse:
        faq.append((f"Откуда вылетают рейсы {o} — {d}?", f"Из {c['airport']}."))
    else:
        faq.append((f"В какой аэропорт прилетают {to_d}?", f"Рейсы прилетают в {c['airport']}."))
        faq.append(("Нужна ли виза в Узбекистан?", "Россиянам — нет, если поездка не дольше 60 дней. "
                    "Въезд по загранпаспорту, первые 15 дней регистрироваться не нужно."))
    faq_html = "".join(f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in faq)
    hub = f"/{city_slug(cfg, uz)}/"
    hub_name = f"Билеты из {from_case(o)}" if reverse else f"Билеты {to_d}"
    season = "" if reverse or not c.get("season") else f"<p>{esc(c['season'])}</p>"
    tip = (f"<p>Если удобно, сравните соседние города: из Ташкента, Самарканда и Ферганы часто летают разные "
           f"авиакомпании, и билет домой из соседнего города бывает заметно дешевле.</p>" if reverse else
           f"<p>Билеты туда и обратно ищите отдельно: обратный рейс из {esc(from_case(d))} часто дешевле "
           f"в другой день, а иногда выгоднее вернуться из другого города Узбекистана.</p>")

    body = f"""<section class="route-hero" style="background-image:url({photo(uz)})"><div class="wrap">
<p class="crumbs"><a href="/">Главная</a> › <a href="{hub}">{esc(hub_name)}</a> › {esc(d if reverse else o)}</p>
<h1>Авиабилеты {esc(o)} — {esc(d)}</h1>
<p class="from-price">от {price}</p>
<p><a class="btn hero-buy" href="{esc(ticket_link(cheapest, links))}" rel="sponsored nofollow">Купить на {cdate.day} {MONTHS[cdate.month - 1]} за {price}</a></p>
<ul class="chips">{chips_html}</ul>
</div></section>
<div class="band"><div class="wrap split">
<div class="on-light">
<h2>Цены по дням вылета</h2>
<p class="intro">Самый дешёвый билет в одну сторону на каждый день, в рублях (на телефоне — в тысячах рублей).
Нажмите на дату — откроется поиск на Aviasales с этим рейсом. Жёлтым выделен самый выгодный день, светлым — дни
дороже него не больше чем на 12%. Обновлено {updated}.</p>
{calendar(days, links)}
<p class="ad-inline">{esc(links.get('ad_label', ''))}</p>
<h2 class="mt">Как купить билет {esc(o)} — {esc(d)} дешевле</h2>
<p>Сейчас самый дешёвый вылет из {esc(from_o)} {esc(to_d)} — {short_date(cdate)} за {price}, рейс
{esc(AIRLINES.get(cheapest.get('airline'), cheapest.get('airline', '')))}{', без пересадок' if cheapest.get('transfers', 0) == 0 else ''}.
Обычная цена в ближайшие два месяца — около {rub(median)}{savings}.{weekday_tip}</p>
{season}
{tip}
<h2 class="mt">Частые вопросы</h2>
<div class="faq">{faq_html}</div>
</div>
{side}
</div></div>
{related_for(("back" if r["origin"] in CITIES else r["dest"]))}
<div class="band tight"><div class="wrap">{tg_box()}</div></div>
"""
    schema = [
        breadcrumbs([("Главная", f"{BASE_URL}/"), (hub_name, BASE_URL + hub), (f"{o} — {d}", BASE_URL + path)]),
        {"@context": "https://schema.org", "@type": "FAQPage",
         "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                        for q, a in faq]},
    ]
    return finish(page(title, description, path, body, schema, image=photo(uz)), [links.get("ad_label")])


def city_page(code, cfg, routes, updated):
    name = cfg["cities"][code]
    c = CITIES[code]
    rs = sorted((x for x in routes if x["dest"] == code), key=lambda x: x["min_price"])
    back = sorted((x for x in routes if x["origin"] == code), key=lambda x: x["min_price"])
    if not rs:
        return None
    best = rs[0]
    path = f"/{city_slug(cfg, code)}/"
    extra = " (Хива)" if code == "UGC" else ""
    title = f"Дешёвые авиабилеты {to_place(name)}{extra} от {rub(best['min_price'])} — из России и СНГ"
    description = (f"Билеты {to_place(name)} из {len(rs)} городов России и СНГ: самые дешёвые цены на каждый день, "
                   f"прямые рейсы{', билеты обратно' if back else ''}. От {rub(best['min_price'])} в одну сторону.")
    rows = "".join(f'<li><a href="/{x["slug"]}/">{esc(x["origin_name"])} — {esc(name)}</a>'
                   f'<span>{"прямые, " if x["direct"] else ""}от {rub(x["min_price"])}</span></li>' for x in rs)
    back_rows = "".join(f'<li><a href="/{x["slug"]}/">{esc(name)} — {esc(x["dest_name"])}</a>'
                        f'<span>{"прямые, " if x["direct"] else ""}от {rub(x["min_price"])}</span></li>' for x in back)
    back_html = (f'<h2 class="mt">Билеты из {esc(from_case(name))} в Россию</h2>'
                 f'<ul class="price-list">{back_rows}</ul>') if back else ""
    chips = [f'<li>{icon("route")}<span><small>Городов вылета</small><b>{len(rs)}</b></span></li>',
             f'<li>{icon("plane")}<span><small>С прямыми рейсами</small><b>{sum(1 for x in rs if x["direct"])}</b></span></li>']
    if c.get("best"):
        chips.append(f'<li>{icon("sun")}<span><small>Лучшее время</small><b>{esc(c["best"])}</b></span></li>')
    season = f'<h2 class="mt">Когда ехать {esc(to_place(name))}</h2><p>{esc(c["season"])}</p>' if c.get("season") else ""
    others = "".join(f'<li><a href="/{city_slug(cfg, k)}/">{esc(cfg["cities"][k])}</a></li>'
                     for k in CITIES if k != code and any(x["dest"] == k for x in routes))
    body = f"""<section class="route-hero" style="background-image:url({photo(code)})"><div class="wrap">
<p class="crumbs"><a href="/">Главная</a> › {esc(name)}</p>
<h1>Авиабилеты {esc(to_place(name))}{esc(extra)}</h1>
<p class="from-price">от {rub(best['min_price'])}</p>
<ul class="chips">{''.join(chips)}</ul>
</div></section>
<div class="band"><div class="wrap split">
<div class="on-light">
<h2>Откуда дешевле улететь {esc(to_place(name))}</h2>
<p class="intro">Минимальная цена билета в одну сторону на ближайшие {DAYS_AHEAD} дней. Обновлено {updated}.</p>
<ul class="price-list">{rows}</ul>
{back_html}
{season}
<h2 class="mt">Аэропорт</h2>
<p>Рейсы прилетают в {esc(c['airport'])}.</p>
</div>
<aside class="side"><div class="side-box"><h3>Другие города Узбекистана</h3><ul class="plain">{others}</ul></div></aside>
</div></div>
{hotel_wide(HOTELS[code][0], HOTELS[code][2], photo(code), cfg) if code in HOTELS else ""}
{related_for(code)}
<div class="band tight"><div class="wrap">{tg_box()}</div></div>"""
    schema = [breadcrumbs([("Главная", f"{BASE_URL}/"), (f"Билеты {to_place(name)}", BASE_URL + path)])]
    return finish(page(title, description, path, body, schema, image=photo(code)), [cfg["links"].get("ad_label"), hotels_label(cfg) if code in HOTELS else None])


# Скрипт формы поиска: собирает ссылку /search/MOW2101TAS1 и открывает её через партнёрскую переадресацию
FINDER_JS = """
<script>
(function(){
  var f = document.getElementById("finder"); if (!f) return;
  var dm = function(v){ var p = v.split("-"); return p[2] + p[1]; };
  f.querySelector(".swap").onclick = function(){ var a = f.from.value; f.from.value = f.to.value; f.to.value = a; };
  f.d1.onchange = function(){ f.d2.min = f.d1.value; };
  f.onsubmit = function(e){
    e.preventDefault();
    var msg = f.querySelector(".finder-msg");
    msg.className = "finder-msg err";
    if (!f.d1.value) { msg.textContent = "Выберите дату вылета"; f.d1.focus(); return; }
    if (f.from.value === f.to.value) { msg.textContent = "Города вылета и прилёта совпадают"; return; }
    if (f.d2.value && f.d2.value < f.d1.value) { msg.textContent = "Дата обратно раньше даты туда"; return; }
    var path = "/search/" + f.from.value + dm(f.d1.value) + f.to.value + (f.d2.value ? dm(f.d2.value) : "") + "1";
    msg.className = "finder-msg"; msg.textContent = "Открываем поиск…";
    if (window.siteGoal) siteGoal("search");
    location.href = f.dataset.base + encodeURIComponent("https://www.aviasales.ru" + path);
  };
})();
</script>
"""


# ── Отели (Островок через Travelpayouts; ссылки созданы API links/v1/create, sub_id=site_hotel) ──
OSTROVOK_LABEL = "Реклама. ООО «Бронирование гостиниц», ИНН 7703389880. erid: 2VtzqxcX5Ts"


def hotels_label(cfg):
    return cfg["links"].get("hotels_ad_label") or OSTROVOK_LABEL


def hotel_card(title, hint, url, photo_url):
    return (f'<a class="hotel" href="{esc(url)}" rel="sponsored nofollow">'
            f'<span class="hotel-ph" style="background-image:url({photo_url})"></span>'
            f'<span class="hotel-body"><b>{esc(title)}</b><small>{esc(hint)}</small>'
            f'<span class="hotel-btn">Смотреть отели</span></span></a>')


def hotel_wide(title, url, photo_url, cfg):
    """Широкая карточка «Отели в …» на странице курорта/города."""
    return f"""<div class="band tight"><div class="wrap">
<a class="hotel-wide" href="{esc(url)}" rel="sponsored nofollow" style="background-image:url({photo_url})">
<span class="hotel-wide-body"><b>{esc(title)}</b>
<small>Цены за ночь, фото и отзывы гостей на Островке. Оплата российской картой.</small>
<span class="btn">Смотреть отели</span></span></a>
<p class="ad-inline">{esc(hotels_label(cfg))}</p>
</div></div>"""


HOTELS = {  # код города: (заголовок, подсказка, ссылка)
    "TAS": ("Отели в Ташкенте", "Центр, рядом с метро и аэропортом", "https://ostrovok.tpk.lu/jU8w9H6R?erid=2VtzqxcX5Ts"),
    "SKD": ("Отели в Самарканде", "У Регистана и в старом городе", "https://ostrovok.tpk.lu/dN30Y7QZ?erid=2VtzqxcX5Ts"),
    "BHK": ("Отели в Бухаре", "Гостевые дома в старом городе", "https://ostrovok.tpk.lu/TF9M8atz?erid=2VtzqxcX5Ts"),
    "UGC": ("Отели в Хиве", "Ичан-Кала — около 35 км от аэропорта Ургенча", "https://ostrovok.tpk.lu/m6RU0aQp?erid=2VtzqxcX5Ts"),
    "FEG": ("Отели в Фергане", "Ферганская долина и горы", "https://ostrovok.tpk.lu/h5XcsAX4?erid=2VtzqxcX5Ts"),
}


def hotels_section(cfg):
    cards = "".join(hotel_card(t, h, u, photo(k)) for k, (t, h, u) in HOTELS.items())
    return f"""<section class="band on-light"><div class="wrap">
<h2>Дешёвые отели в Узбекистане</h2>
<p class="intro">Отели, хостелы и гостевые дома в Ташкенте, Самарканде, Бухаре и Хиве — с ценами за ночь,
фото и отзывами на Островке. Оплатить можно российской картой.</p>
<div class="hotels">{cards}</div>
<p class="ad-inline">{esc(hotels_label(cfg))}</p>
</div></section>"""


def search_form(cfg):
    """Полоса «Найти билет на свою дату»: города и даты → поиск Aviasales по партнёрской ссылке.
    Ссылка собирается в браузере: /search/MOW2101TAS1 (туда) или MOW2101TAS28011 (туда-обратно)."""
    home = ['TAS', 'SKD', 'BHK', 'UGC', 'FEG', 'NMA', 'AZN', 'TMJ', 'NCU', 'KSQ']
    cities = cfg["cities"]
    others = sorted((c for c in cities if c not in home), key=lambda c: cities[c])
    def options(selected):
        group = lambda title, codes: f'<optgroup label="{title}">' + "".join(
            f'<option value="{c}"{" selected" if c == selected else ""}>{esc(cities[c])}</option>' for c in codes) + "</optgroup>"
        return group("Узбекистан", home) + group("Россия и СНГ", others)
    links = cfg["links"]
    base = ("https://tp.media/r?" + urllib.parse.urlencode({"campaign_id": 100, "marker": links["marker"], "p": 4114,
            "trs": links["trs"], "sub_id": "site_form", "erid": links.get("erid", "")}) + "&u=")
    today = datetime.now(MSK).date().isoformat()
    return f"""<section class="finder-band"><div class="wrap">
<form class="finder" id="finder" data-base="{esc(base)}" novalidate>
<h2 class="finder-title">{icon("calendar")}<span>Найти билет на свою дату</span></h2>
<label><span>Откуда</span><select name="from">{options("MOW")}</select></label>
<button type="button" class="swap" aria-label="Поменять города местами">⇄</button>
<label><span>Куда</span><select name="to">{options("TAS")}</select></label>
<label><span>Туда</span><input type="date" name="d1" min="{today}" required></label>
<label><span>Обратно</span><input type="date" name="d2" min="{today}"></label>
<button type="submit" class="btn">Найти билеты</button>
<p class="finder-msg" role="status">Дату обратно можно не указывать — тогда покажем билеты в одну сторону.</p>
</form>
<p class="ad-inline">{esc(links.get("ad_label", ""))}</p>
</div></section>""" + FINDER_JS


def home_page(cfg, routes, updated, articles):
    featured = ["MOW", "LED", "KZN", "SVX", "OVB"]
    fwd = [x for x in routes if not x["reverse"]]
    rev = [x for x in routes if x["reverse"]]

    # Табло: только популярные города вылета. Москва — всегда, на то направление, куда из неё дешевле всего;
    # в остальные города — самый дешёвый билет из популярных городов, города вылета не повторяются.
    popular = ["MOW", "LED", "KZN", "OVB", "SVX"]
    dests = list([k for k, c in CITIES.items() if c.get("tile")])
    pick = {}
    moscow = sorted((x for x in fwd if x["origin"] == "MOW" and x["dest"] in dests), key=lambda x: x["min_price"])
    if moscow:
        pick[moscow[0]["dest"]] = moscow[0]
    used = {x["origin"] for x in pick.values()}
    for code in dests:
        if code in pick:
            continue
        cands = sorted((x for x in fwd if x["dest"] == code and x["origin"] in popular), key=lambda x: x["min_price"])
        fresh = [x for x in cands if x["origin"] not in used]
        # Новый город вылета — если он не дороже самого дешёвого варианта больше чем на 30%
        best = fresh[0] if fresh and fresh[0]["min_price"] <= cands[0]["min_price"] * 1.3 else (cands[:1] or [None])[0]
        if best:
            pick[code] = best
            used.add(best["origin"])
    board = []
    for code in dests:
        if code in pick:
            x = pick[code]
            t = x["cheapest"]
            dep = datetime.fromisoformat(t["departure_at"])
            # Название ведёт на календарь цен, кнопка «Купить» — сразу к этому билету
            board.append(f'<div class="fare"><a class="fare-route" href="/{x["slug"]}/">'
                         f'<b>{esc(x["origin_name"])} — {esc(x["dest_name"])}</b>'
                         f'<small>{short_date(dep)}, {"прямой" if t.get("transfers", 0) == 0 else "с пересадкой"}</small></a>'
                         f'<span class="price">{rub(t["price"])}</span>'
                         f'<a class="buy" href="{esc(ticket_link(t, cfg["links"]))}" rel="sponsored nofollow">Купить</a></div>')

    tiles, small = [], []
    for code, c in CITIES.items():
        rs = [x for x in fwd if x["dest"] == code]
        if not rs:
            continue
        low = min(x["min_price"] for x in rs)
        name = cfg["cities"][code]
        if c.get("tile"):
            label = "Ургенч и Хива" if code == "UGC" else name
            tiles.append(f'<a class="resort" href="/{city_slug(cfg, code)}/" style="background-image:url({photo(code)})">'
                         f'<span class="resort-body"><span><b>{esc(label)}</b><small>{esc(c["hint"])}</small></span>'
                         f'<span class="price">от {rub(low)}</span></span></a>')
        else:
            small.append(f'<li><a href="/{city_slug(cfg, code)}/">{esc(name)}</a><span>от {rub(low)}</span></li>')

    by_origin = {}
    for x in fwd:
        by_origin.setdefault(x["origin"], []).append(x)
    cities = []
    for o in cfg["routes"]:
        if o in by_origin:
            lis = "".join(f'<li><a href="/{x["slug"]}/">{esc(x["dest_name"])}</a><span>от {rub(x["min_price"])}</span></li>'
                          for x in sorted(by_origin[o], key=lambda x: x["min_price"]))
            cities.append(f'<div class="city"><h3>Из {esc(from_case(cfg["cities"][o]))}</h3><ul>{lis}</ul></div>')

    by_uz = {}
    for x in rev:
        by_uz.setdefault(x["origin"], []).append(x)
    back = []
    for o in REVERSE_FROM:
        if o in by_uz:
            lis = "".join(f'<li><a href="/{x["slug"]}/">{esc(x["dest_name"])}</a><span>от {rub(x["min_price"])}</span></li>'
                          for x in sorted(by_uz[o], key=lambda x: x["min_price"]))
            back.append(f'<div class="city"><h3>Из {esc(from_case(cfg["cities"][o]))}</h3><ul>{lis}</ul></div>')

    guides = "".join(f'<li><a href="/poleznoe/{a["slug"]}/">{icon(a.get("icon", "dome"))}<span><b>{esc(a["h1"])}</b>'
                     f'<small>{esc(a["description"][:140].rsplit(" ", 1)[0])}…</small></span></a></li>' for a in articles)

    low = min((x["min_price"] for x in fwd), default=0)
    title = f"Дешёвые авиабилеты в Узбекистан от {rub(low)} — Ташкент, Самарканд, Бухара, Фергана"
    description = ("Самые дешёвые билеты в Узбекистан из России и СНГ и обратно на каждый день: Ташкент, Самарканд, "
                   "Бухара, Ургенч (Хива), Фергана, Наманган. Прямые рейсы, сезоны. Цены обновляются ежедневно.")
    small_html = (f'<h3 class="mt-s">Другие города</h3><ul class="price-list">{"".join(small)}</ul>') if small else ""
    back_html = f"""<section class="band alt"><div class="wrap">
<h2>Билеты из Узбекистана в Россию</h2>
<p class="intro">Домой или в гости: самые дешёвые билеты из Ташкента, Самарканда, Ферганы и других городов
в Москву, Петербург, Казань и другие города России.</p>
<div class="routes">{''.join(back)}</div>
</div></section>""" if back else ""
    body = f"""<section class="hero" style="background-image:url(/assets/photos/hero.webp)"><div class="wrap">
<div>
<h1>Дешёвые авиабилеты в Узбекистан</h1>
<p class="lead">Каждое утро собираем самые низкие цены на перелёт из {len(by_origin)} городов России и СНГ
в Ташкент, Самарканд, Бухару и другие города Узбекистана — и обратно.</p>
<ul class="hero-facts">
<li>{icon("passport")}<span>Без визы до 60 дней для россиян</span></li>
<li>{icon("calendar")}<span>Цены на каждый день на 2 месяца вперёд</span></li>
</ul>
</div>
<div class="board" aria-labelledby="board-title">
<div class="board-head"><h2 id="board-title">Табло дешёвых билетов</h2><span>{esc(updated)}</span></div>
{''.join(board)}
<p class="board-note">В одну сторону, на одного взрослого. «Купить» — сразу к билету, название — цены на все даты.</p>
</div>
</div></section>

{search_form(cfg)}

<section class="band on-light"><div class="wrap">
<h2>Города Узбекистана</h2>
<p class="intro">Ташкент — главный аэропорт страны, но прямые рейсы из России летают и в Самарканд, Бухару,
Ургенч, Фергану и Наманган. Часто выгоднее лететь сразу туда, куда едете.</p>
<div class="resorts">{''.join(tiles)}</div>
{small_html}
</div></section>

{hotels_section(cfg)}

<section class="band dark"><div class="wrap">
<h2>Когда лучше ехать в Узбекистан</h2>
<p class="intro">Лучшее время — весна и ранняя осень. Летом в пустынных Бухаре и Хиве бывает +40 °C, зимой холодно.</p>
{season_table(cfg)}
</div></section>

<section class="band"><div class="wrap">
<h2>Билеты в Узбекистан из вашего города</h2>
<p class="intro">Минимальная цена в одну сторону на ближайшие {DAYS_AHEAD} дней. Обновлено {esc(updated)}.</p>
<div class="routes">{''.join(cities)}</div>
</div></section>

{back_html}

<section class="band on-light"><div class="wrap">
<h2>Перед поездкой</h2>
<ul class="guides">{guides}</ul>
</div></section>

<div class="band tight"><div class="wrap">{tg_box()}</div></div>

<section class="band seo"><div class="wrap article">
<h2>Как найти дешёвые билеты в Узбекистан</h2>
<p>Цена на один и тот же рейс в Ташкент или Самарканд может отличаться в полтора-два раза в зависимости
от дня вылета. Поэтому мы показываем не одну «цену от», а самый дешёвый билет на каждый день
на два месяца вперёд — и в Узбекистан, и обратно.</p>
<h3>Прямые рейсы и лоукостеры</h3>
<p>В Узбекистан летают и узбекские, и российские авиакомпании, в том числе лоукостеры. Прямые рейсы
есть из Москвы, Петербурга, Казани, Екатеринбурга, Новосибирска и многих других городов. Из небольших
городов часто выгоднее лететь с пересадкой в Москве или сразу в региональный аэропорт Узбекистана.</p>
<h3>Ташкент или другой город</h3>
<p>Если едете в Самарканд, Бухару или Фергану, сравните цены: прямой рейс туда иногда дешевле, чем
билет в Ташкент и поезд. В Хиву удобнее всего лететь через Ургенч — до Хивы около 30 км.</p>
<h3>Что нужно для въезда</h3>
<p>Россиянам виза не нужна для поездок до 60 дней, въезд — по загранпаспорту. Первые 15 дней регистрироваться
не нужно, при более долгой поездке регистрацию обычно оформляет отель. Подробности — в статье
<a href="/poleznoe/viza-v-uzbekistan-dlya-rossiyan/">о визе в Узбекистан</a>.</p>
</div></section>
"""
    schema = [{"@context": "https://schema.org", "@type": "WebSite", "name": SITE_NAME, "url": f"{BASE_URL}/",
               "inLanguage": "ru"}]
    return finish(page(title, description, "/", body, schema, solid_top=False), [cfg["links"].get("ad_label"), hotels_label(cfg)])


def load_articles():
    articles = []
    for path in sorted((HERE / "content").glob("*.html")):
        head, body = path.read_text(encoding="utf-8").split("\n---\n", 1)
        art = {"faq": [], "body": body}
        for line in head.splitlines():
            key, value = line.split(":", 1)
            if key == "faq":
                q, a = value.split("|", 1)
                art["faq"].append((q.strip(), a.strip()))
            else:
                art[key.strip()] = value.strip()
        articles.append(art)
    return articles


def article_page(art, cfg, routes):
    path = f"/poleznoe/{art['slug']}/"
    d = datetime.fromisoformat(art["updated"])
    top = sorted((x for x in routes if not x["reverse"]), key=lambda x: x["min_price"])[:8]
    lis = "".join(f'<li><a href="/{x["slug"]}/">{esc(x["origin_name"])} — {esc(x["dest_name"])}</a>'
                  f'<span>от {rub(x["min_price"])}</span></li>' for x in top)
    faq_html = "".join(f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in art["faq"])
    body = f"""<div class="band"><div class="wrap split">
<article class="article on-light">
<p class="crumbs dark"><a href="/">Главная</a> › <a href="/poleznoe/">Полезное</a></p>
<h1>{esc(art['h1'])}</h1>
<p class="meta">Обновлено {d.day} {MONTHS[d.month - 1]} {d.year}</p>
{art['body']}
{'<h2>Частые вопросы</h2><div class="faq">' + faq_html + '</div>' if faq_html else ''}
</article>
<aside class="side"><div class="side-box"><h3>Дешёвые билеты в Узбекистан</h3><ul>{lis}</ul></div></aside>
</div></div>
<div class="band tight"><div class="wrap">{tg_box()}</div></div>"""
    org = {"@type": "Organization", "name": SITE_NAME, "url": f"{BASE_URL}/"}
    schema = [
        breadcrumbs([("Главная", f"{BASE_URL}/"), ("Полезное", f"{BASE_URL}/poleznoe/"), (art["h1"], BASE_URL + path)]),
        {"@context": "https://schema.org", "@type": "Article", "headline": art["h1"], "description": art["description"],
         "datePublished": art["published"], "dateModified": art["updated"], "inLanguage": "ru",
         "mainEntityOfPage": BASE_URL + path, "author": org, "publisher": org},
    ]
    if art["faq"]:
        schema.append({"@context": "https://schema.org", "@type": "FAQPage",
                       "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                                      for q, a in art["faq"]]})
    return finish(page(art["title"], art["description"], path, body, schema), [cfg["links"].get("ad_label")])


def guides_page(cfg, articles):
    items = "".join(f'<li><a href="/poleznoe/{a["slug"]}/">{icon(a.get("icon", "dome"))}<span><b>{esc(a["h1"])}</b>'
                    f'<small>{esc(a["description"])}</small></span></a></li>' for a in articles)
    body = f"""<div class="band on-light"><div class="wrap">
<p class="crumbs dark"><a href="/">Главная</a> › Полезное</p>
<h1>Полезное о поездке в Узбекистан</h1>
<p class="intro">Виза, регистрация, деньги и сезоны — коротко и по делу.</p>
<ul class="guides">{items}</ul>
</div></div>"""
    return finish(page("Полезное о поездке в Узбекистан: виза, регистрация, деньги",
                       "Что нужно знать перед поездкой в Узбекистан: виза для россиян, регистрация, карты и наличные, сезоны.",
                       "/poleznoe/", body, guides_schema(articles)), [])


def guides_schema(articles):
    """Разметка для страницы «Полезное»: хлебные крошки и список статей."""
    return [
        breadcrumbs([("Главная", f"{BASE_URL}/"), ("Полезное", f"{BASE_URL}/poleznoe/")]),
        {"@context": "https://schema.org", "@type": "CollectionPage", "name": "Полезное", "inLanguage": "ru",
         "url": f"{BASE_URL}/poleznoe/",
         "mainEntity": {"@type": "ItemList", "itemListElement": [
             {"@type": "ListItem", "position": i, "url": f"{BASE_URL}/poleznoe/{a['slug']}/", "name": a["h1"]}
             for i, a in enumerate(articles, 1)]}},
    ]


FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#163a73"/>'
           '<path d="M10 37 52 21c2-.7 3.6 1.4 2.2 3L30 50l-5-12-12-5" fill="none" stroke="#f4a62a" stroke-width="4.5" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')


def collect(cfg, token, origins, use_cache):
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if use_cache and CACHE.exists() else {}
    pairs = [(o, d, False) for o, dests in cfg["routes"].items() if not origins or o in origins for d in dests]
    pairs += [(o, d, True) for o in REVERSE_FROM for d in REVERSE_TO if not origins or d in origins]
    routes = []
    for origin, dest, reverse in pairs:
        key = f"{origin}-{dest}"
        if key not in cache:
            print(f"Ищу {key}...")
            cache[key] = fetch_by_day(origin, dest, cfg, token)
            if use_cache:
                CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        days = cache[key]
        if not days:
            continue
        o, d = cfg["cities"].get(origin, origin), cfg["cities"].get(dest, dest)
        routes.append({"origin": origin, "dest": dest, "origin_name": o, "dest_name": d, "reverse": reverse,
                       "slug": f"{slugify(o)}-{slugify(d)}", "days": days,
                       "min_price": min(t["price"] for t in days),
                       "cheapest": min(days, key=lambda t: t["price"]),
                       "direct": any(t.get("transfers", 0) == 0 for t in days)})
    return routes


def build(out, token, origins, use_cache):
    cfg = load_config(CONFIG)
    now = datetime.now(MSK)
    updated = f"{now.day} {MONTHS[now.month - 1]} {now.year}"
    routes = collect(cfg, token, origins, use_cache)
    articles = load_articles()
    ARTICLES.update({a["slug"]: a for a in articles})
    # Цены по месяцам в статьях («Когда дешевле лететь» и др.) — свежие при каждой сборке
    mcache = json.loads(CACHE.read_text(encoding="utf-8")) if use_cache and CACHE.exists() else {}
    month_prices.apply(articles, token, mcache, rub, updated, now.date())
    if use_cache:
        CACHE.write_text(json.dumps(mcache, ensure_ascii=False), encoding="utf-8")

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    urls = []

    def write(path, html_text, lastmod=None):
        target = out / path.strip("/") / "index.html" if path != "/" else out / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html_text, encoding="utf-8")
        urls.append((BASE_URL + path, lastmod or now.date().isoformat()))

    write("/", home_page(cfg, routes, updated, articles))
    for code in CITIES:
        html_text = city_page(code, cfg, routes, updated)
        if html_text:
            write(f"/{city_slug(cfg, code)}/", html_text)
    for r in routes:
        write(f"/{r['slug']}/", route_page(r, cfg, routes, updated))
    write("/poleznoe/", guides_page(cfg, articles))
    for art in articles:
        write(f"/poleznoe/{art['slug']}/", article_page(art, cfg, routes), art["updated"])

    shutil.copy(HERE / "style.css", out / "style.css")
    shutil.copytree(HERE / "assets", out / "assets")
    # Файлы подтверждения для Яндекс Вебмастера и Google (yandex_*.html, google*.html) — в корень сайта
    for f in (HERE / "static").glob("*") if (HERE / "static").exists() else []:
        shutil.copy(f, out / f.name)
    (out / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"<url><loc>{u}</loc><lastmod>{m}</lastmod></url>\n" for u, m in urls) + "</urlset>\n",
        encoding="utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {BASE_URL}/sitemap.xml\n", encoding="utf-8")
    (out / f"{INDEXNOW_KEY}.txt").write_text(INDEXNOW_KEY, encoding="utf-8")
    (out / "CNAME").write_text("bilety-v-uzbekistan.ru\n", encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    (out / "urls.txt").write_text("\n".join(u for u, _ in urls), encoding="utf-8")
    print(f"Готово: страниц {len(urls)}, маршрутов {len(routes)} в {out}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="_site_uz")
    parser.add_argument("--origins", default="", help="только эти города России/СНГ, через запятую (для пробы)")
    parser.add_argument("--cache", action="store_true", help="сохранять цены в _cache_uz.json и брать оттуда")
    args = parser.parse_args()
    token = os.environ.get("TRAVELPAYOUTS_TOKEN")
    if not token:
        sys.exit("Не задан TRAVELPAYOUTS_TOKEN")
    origins = {x.strip().upper() for x in args.origins.split(",") if x.strip()}
    build(Path(args.out), token, origins, args.cache)


if __name__ == "__main__":
    main()
