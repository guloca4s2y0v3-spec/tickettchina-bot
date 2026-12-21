"""Сайт bilety-vo-vetnam.ru: дешёвые авиабилеты во Вьетнам из России и СНГ.

Берёт маршруты из config_vietnam.toml, для каждого собирает самый дешёвый билет на каждый день
на DAYS_AHEAD дней вперёд и строит статические страницы:
  /                         главная: табло цен, курорты, сезоны, маршруты, статьи
  /<курорт>/                все города вылета на один курорт (например /nyachang/)
  /<откуда>-<куда>/         страница маршрута с календарём цен (например /moskva-nyachang/)
  /poleznoe/<статья>/       статьи из site_vn/content/*.html

Запуск: py site_vn/build.py --out _site_vn [--origins MOW,LED] [--cache]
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
from bot import AIRLINES, MONTHS, MSK, WEEKDAYS, format_price, load_config, tours_button  # noqa: E402
import month_prices  # noqa: E402
from build import (DAYS_AHEAD, FROM_CASE, MONTH_NOM, breadcrumbs, days_word, esc,  # noqa: E402
                   fetch_by_day, in_place, short_date, slugify, ticket_link, to_place)

BASE_URL = "https://bilety-vo-vetnam.ru"
SITE_NAME = "Билеты во Вьетнам"
CHANNEL = "tickettvietnam"
INDEXNOW_KEY = "8d41c7e2b9a64f0d93e5a1c6f7b20e48"
CONFIG = HERE.parent / "config_vietnam.toml"
# Номер счётчика Яндекс Метрики; пусто — без счётчика
METRIKA_ID = "115144833"
CACHE = HERE.parent / "_cache_vn.json"

# Курорты: порядок = порядок на главной; s — сезон по месяцам (2 — отлично, 1 — можно, 0 — дожди)
RESORTS = {
    "NHA": {"photo": "nha-trang", "hint": "Пляжи и сухо с февраля по сентябрь",
            "airport": "аэропорт Камрань, около 35 км от центра Нячанга",
            "s": [1, 2, 2, 2, 2, 2, 2, 2, 1, 0, 0, 1],
            "season": "Сухой сезон в Нячанге — с февраля по сентябрь, море спокойное. "
                      "С октября по декабрь идут дожди и бывают шторма, в январе погода переменчивая."},
    "PQC": {"photo": "fukuok", "hint": "Лучший сезон — с ноября по апрель",
            "airport": "международный аэропорт Фукуок в центре острова",
            "s": [2, 2, 2, 2, 1, 0, 0, 0, 0, 1, 2, 2],
            "season": "На Фукуоке сухо и солнечно с ноября по апрель. С мая по октябрь — сезон дождей "
                      "и волн на западном побережье."},
    "DAD": {"photo": "danang", "hint": "Море и Хойан рядом, сезон февраль–август",
            "airport": "аэропорт Дананга почти в черте города",
            "s": [1, 1, 2, 2, 2, 2, 2, 2, 1, 0, 0, 1],
            "season": "В Дананге пляжный сезон — с февраля по август. С сентября по декабрь — дожди "
                      "и тайфуны, купаться получается не каждый день."},
    "HAN": {"photo": "hanoj", "hint": "Столица и бухта Халонг, лучше весной и осенью",
            "airport": "аэропорт Нойбай, около 30 км от центра Ханоя",
            "s": [1, 1, 2, 2, 1, 0, 0, 0, 1, 2, 2, 1],
            "season": "Ханой лучше всего в марте–апреле и в октябре–ноябре. Зимой прохладно и пасмурно, "
                      "летом жарко, влажно и часто идут ливни."},
    "SGN": {"photo": "hoshimin", "hint": "Мегаполис юга, сухо с декабря по апрель",
            "airport": "аэропорт Таншоннят в городской черте",
            "s": [2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 2, 2],
            "season": "В Хошимине тепло круглый год. С декабря по апрель сухо, с мая по ноябрь — "
                      "короткие ливни после обеда."},
}
MONTH_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
# Название курорта для заголовков: «Нячанг (Камрань)»
RESORT_EXTRA = {"NHA": "Камрань"}

# Линейные иконки для стеклянных кружков
ICONS = {
    "plane": '<path d="M2.5 13.5 21 6.5c.9-.3 1.6.6 1 1.3L12 19.5l-2.2-5.3-5.3-2.2"/><path d="m9.8 14.2 4.4-4.4"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15.5" rx="3"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8"/>',
    "wave": '<path d="M2.5 15c2 0 2-1.8 4-1.8s2 1.8 4 1.8 2-1.8 4-1.8 2 1.8 4 1.8 2-1.8 3-1.8"/><path d="M2.5 19.5c2 0 2-1.8 4-1.8s2 1.8 4 1.8 2-1.8 4-1.8 2 1.8 4 1.8 2-1.8 3-1.8"/><path d="M8 10.5a4 4 0 0 1 8 0"/>',
    "passport": '<rect x="5" y="2.5" width="14" height="19" rx="2.5"/><circle cx="12" cy="10" r="3.2"/><path d="M9 16.5h6"/>',
    "tag": '<path d="M3 12.2V4.5A1.5 1.5 0 0 1 4.5 3h7.7l8.8 8.8a1.5 1.5 0 0 1 0 2.1l-7.1 7.1a1.5 1.5 0 0 1-2.1 0z"/><circle cx="8" cy="8" r="1.6"/>',
    "send": '<path d="m21.5 3-9 18-2.5-7.5L2.5 11z"/><path d="m21.5 3-11.5 10.5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    "lantern": '<path d="M12 2.5v2.5M9 5h6"/><path d="M8 7.5c-2 1.2-2.5 3.2-2.5 4.5S6 15.3 8 16.5h8c2-1.2 2.5-3.2 2.5-4.5S18 8.7 16 7.5z"/><path d="M9 16.5v2h6v-2M12 18.5v3"/>',
    "route": '<circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="6" r="2.5"/><path d="M8.5 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.5"/>',
    "hotel": '<path d="M3 20.5V9l9-5.5L21 9v11.5"/><path d="M8.5 20.5v-5h7v5M3 20.5h18"/>',
    "card": '<rect x="2.5" y="5.5" width="19" height="13" rx="2.5"/><path d="M2.5 10h19M6.5 15h3"/>',
}


def icon(name, label=""):
    aria = f' role="img" aria-label="{esc(label)}"' if label else ' aria-hidden="true"'
    return f'<span class="glass-ico"{aria}><svg viewBox="0 0 24 24">{ICONS[name]}</svg></span>'


def rub(n):
    return format_price(n, "rub")


def num(n):
    return f"{int(n):,}".replace(",", " ")


VN_FROM = {"Нячанг": "Нячанга", "Фукуок": "Фукуока", "Дананг": "Дананга", "Ханой": "Ханоя", "Хошимин": "Хошимина"}


def from_case(city):
    return VN_FROM.get(city) or FROM_CASE.get(city, city)


def resort_slug(cfg, code):
    return slugify(cfg["cities"][code])


def hours_text(minutes):
    h, m = divmod(int(minutes), 60)
    return f"{h} ч {m:02d} мин" if m else f"{h} ч"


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
                  for i, name in enumerate(["Нячанг", "Фукуок", "Дананг", "Ханой", "Хошимин"]))
    names = ["Нячанг", "Фукуок", "Дананг", "Ханой", "Хошимин"]
    roll = "".join(f"<span>{esc(x)}</span>" for x in names + names[:1])
    nav_m = (f'<div class="nav-m"><button type="button" class="nav-m-btn" aria-expanded="false" aria-controls="nav-m-list" '
             f'aria-label="Курорты: открыть список"><span class="tick"><span class="tick-size">{esc(max(names, key=len))}</span>'
             f'<span class="tick-in" aria-hidden="true">{roll}</span><span class="tick-static">Курорты</span></span>'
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
<meta name="theme-color" content="#08332f">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="preload" href="/assets/fonts/unbounded-cyrillic-700.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/style.css?v={CSS_VER}">
{schema_tag}
</head>
<body>
<header class="top{' solid' if solid_top else ''}"><div class="wrap">
<a class="logo" href="/">{icon("plane")}<span>Билеты во Вьетнам</span></a>
<div class="top-right">{nav_m}<nav aria-label="Курорты">{nav}</nav>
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
<p><a href="/poleznoe/">Полезное о поездке во Вьетнам</a></p>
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
    """Подставить в подвал отметки о рекламе, которые есть на этой странице."""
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


RELATED = {  # код курорта -> статьи; None — для остальных
    "NHA": ["nyachang-zimoj", "nyachang-ili-fukuok", "kogda-deshevle-letet-vo-vetnam"],
    "PQC": ["nyachang-ili-fukuok", "pogoda-vo-vetname-po-mesyacam", "kogda-deshevle-letet-vo-vetnam"],
    None: ["pogoda-vo-vetname-po-mesyacam", "kogda-deshevle-letet-vo-vetnam", "viza-vo-vetnam-dlya-rossiyan"],
}


def related_for(code):
    return related_box(RELATED.get(code, RELATED[None]), "lantern")


def tg_box(text="Каждый день — самые дешёвые билеты во Вьетнам из Москвы, Петербурга, Сибири и СНГ. "
                "Без спама, только цены и ссылки."):
    return f"""<section class="tg">{icon("send")}
<div><h2>Билеты в Telegram</h2><p>{esc(text)}</p></div>
<a class="btn" href="https://t.me/{CHANNEL}">Подписаться на @{CHANNEL}</a>
</section>"""


def season_table(cfg):
    head = "".join(f'<th scope="col">{m}</th>' for m in MONTH_SHORT)
    names = {2: "отличный сезон", 1: "можно ехать", 0: "дожди"}
    rows = []
    for code, r in RESORTS.items():
        cells = "".join(f'<td class="s{v}" title="{MONTH_NOM[i]}: {names[v]}"><span class="sr">{names[v]}</span></td>'
                        for i, v in enumerate(r["s"]))
        rows.append(f'<tr><th scope="row"><a href="/{resort_slug(cfg, code)}/">{esc(cfg["cities"][code])}</a></th>{cells}</tr>')
    return f"""<div class="season-wrap"><table class="season">
<caption class="sr">Погода на курортах Вьетнама по месяцам</caption>
<thead><tr><td></td>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<ul class="legend"><li class="l2">Отличный сезон</li><li class="l1">Можно ехать</li><li class="l0">Дожди и шторма</li></ul>"""


def calendar(days, links):
    """Календарь на DAYS_AHEAD дней: неделя с понедельника, самый дешёвый день выделен."""
    by_date = {datetime.fromisoformat(t["departure_at"]).date(): t for t in days}
    start = min(by_date)
    end = max(by_date)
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
            short = f'{t["price"] / 1000:.1f}'.replace(".", ",")   # «29,5» — цена в тысячах для телефона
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
    code = r["dest"]
    res = RESORTS[code]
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
             ("plane", "Прямые рейсы", f"{len(direct)} из {len(days)} дней"
              if direct else "только с пересадкой"),
             ]
    if fastest:
        chips.append(("clock", "В пути от", hours_text(fastest)))
    chips.append(("calendar", "Обычная цена", rub(median)))
    chips_html = "".join(f'<li>{icon(i)}<span><small>{esc(a)}</small><b>{esc(b)}</b></span></li>' for i, a, b in chips)

    tour = tours_button({"origin": r["origin"], "destination": code}, cfg)
    hotels = HOTELS[code][2] if code in HOTELS else links.get("hotels_url")
    labels = [links.get("ad_label")]
    side_links = []
    if hotels:
        side_links.append(f'<a class="side-cta" href="{esc(hotels)}" rel="sponsored nofollow">{icon("hotel")}'
                          f'<span><b>Отели {esc(in_place(d))}</b><small>Островок — цены и отзывы</small></span></a>')
        labels.append(links.get("hotels_ad_label"))
    if tour:
        side_links.append(f'<a class="side-cta" href="{esc(tour["url"])}" rel="sponsored nofollow">{icon("wave")}'
                          f'<span><b>Туры во Вьетнам</b><small>Перелёт и отель вместе — Travelata</small></span></a>')
        labels.append(cfg["tours"].get("ad_label"))

    same_dest = sorted((x for x in routes if x["dest"] == code and x is not r), key=lambda x: x["min_price"])[:8]
    same_origin = sorted((x for x in routes if x["origin"] == r["origin"] and x is not r), key=lambda x: x["min_price"])
    li = lambda x, name: f'<li><a href="/{x["slug"]}/">{esc(name)}</a><span>от {rub(x["min_price"])}</span></li>'
    side = f"""<aside class="side">
{''.join(side_links)}
<div class="side-box"><h3>Из {esc(from_o)} на другие курорты</h3><ul>{''.join(li(x, x['dest_name']) for x in same_origin)}</ul></div>
<div class="side-box"><h3>{esc(d)} из других городов</h3><ul>{''.join(li(x, x['origin_name']) for x in same_dest)}</ul>
<p><a href="/{resort_slug(cfg, code)}/">Все города вылета</a></p></div>
</aside>"""

    best_weekdays = {}
    for t in days:
        best_weekdays.setdefault(datetime.fromisoformat(t["departure_at"]).weekday(), []).append(t["price"])
    wd_avg = sorted(((statistics.mean(v), k) for k, v in best_weekdays.items() if len(v) >= 3))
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
        (f"В какой аэропорт прилетают {to_d}?", f"Рейсы прилетают в {res['airport']}."),
        ("Нужна ли виза во Вьетнам?", "Россиянам — нет, если поездка не дольше 45 дней. "
         "Перед вылетом нужно заполнить электронную карту прибытия."),
    ]
    faq_html = "".join(f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in faq)
    dest_photo = f"/assets/photos/{res['photo']}.webp"

    body = f"""<section class="route-hero" style="background-image:url({dest_photo})"><div class="wrap">
<p class="crumbs"><a href="/">Главная</a> › <a href="/{resort_slug(cfg, code)}/">Билеты {esc(to_d)}</a> › {esc(o)}</p>
<h1>Авиабилеты {esc(o)} — {esc(d)}</h1>
<p class="from-price">от {price}</p>
<p><a class="btn hero-buy" href="{esc(ticket_link(cheapest, links))}" rel="sponsored nofollow">Купить на {cdate.day} {MONTHS[cdate.month - 1]} за {price}</a></p>
<ul class="chips">{chips_html}</ul>
</div></section>
<div class="band"><div class="wrap split">
<div class="on-light">
<h2>Цены по дням вылета</h2>
<p class="intro">Самый дешёвый билет в одну сторону на каждый день, в рублях (на телефоне — в тысячах рублей). Нажмите на дату — откроется
поиск на Aviasales с этим рейсом. Жёлтым выделен самый выгодный день, светлым — дни дороже него не больше чем на 12%.
Обновлено {updated}.</p>
{calendar(days, links)}
<p class="ad-inline">{esc(links.get('ad_label', ''))}</p>
<h2 class="mt">Как купить билет {esc(o)} — {esc(d)} дешевле</h2>
<p>Сейчас самый дешёвый вылет из {esc(from_o)} {esc(to_d)} — {short_date(cdate)} за {price}, рейс
{esc(AIRLINES.get(cheapest.get('airline'), cheapest.get('airline', '')))}{', без пересадок' if cheapest.get('transfers', 0) == 0 else ''}.
Обычная цена в ближайшие два месяца — около {rub(median)}{savings}.{weekday_tip}</p>
<p>{esc(res['season'])}</p>
<p>Билеты туда и обратно ищите отдельно: обратный рейс из {esc(from_case(d))} часто дешевле
в другой день, а иногда выгоднее вернуться через другой город.</p>
<h2 class="mt">Частые вопросы</h2>
<div class="faq">{faq_html}</div>
</div>
{side}
</div></div>
{related_for(r["dest"])}
<div class="band tight"><div class="wrap">{tg_box()}</div></div>
"""
    schema = [
        breadcrumbs([("Главная", f"{BASE_URL}/"), (f"Билеты {to_d}", f"{BASE_URL}/{resort_slug(cfg, code)}/"),
                     (f"{o} — {d}", BASE_URL + path)]),
        {"@context": "https://schema.org", "@type": "FAQPage",
         "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                        for q, a in faq]},
    ]
    return finish(page(title, description, path, body, schema, image=dest_photo), labels)


def resort_page(code, cfg, routes, updated):
    name = cfg["cities"][code]
    res = RESORTS[code]
    rs = sorted((x for x in routes if x["dest"] == code), key=lambda x: x["min_price"])
    if not rs:
        return None
    best = rs[0]
    path = f"/{resort_slug(cfg, code)}/"
    title = f"Дешёвые авиабилеты {to_place(name)} от {rub(best['min_price'])} — из России и СНГ"
    description = (f"Билеты {to_place(name)} из {len(rs)} городов: самые дешёвые цены на каждый день, прямые рейсы, "
                   f"сезон и аэропорт. От {rub(best['min_price'])} в одну сторону.")
    rows = "".join(
        f'<li><a href="/{x["slug"]}/">{esc(x["origin_name"])} — {esc(name)}</a>'
        f'<span>{"прямые · " if x["direct"] else ""}от {rub(x["min_price"])}</span></li>' for x in rs)
    months = [MONTH_NOM[i] for i, v in enumerate(res["s"]) if v == 2]
    dest_photo = f"/assets/photos/{res['photo']}.webp"
    body = f"""<section class="route-hero" style="background-image:url({dest_photo})"><div class="wrap">
<p class="crumbs"><a href="/">Главная</a> › {esc(name)}</p>
<h1>Авиабилеты {esc(to_place(name))}</h1>
<p class="from-price">от {rub(best['min_price'])}</p>
<ul class="chips">
<li>{icon("route")}<span><small>Городов вылета</small><b>{len(rs)}</b></span></li>
<li>{icon("plane")}<span><small>С прямыми рейсами</small><b>{sum(1 for x in rs if x['direct'])}</b></span></li>
<li>{icon("sun")}<span><small>Лучшие месяцы</small><b>{esc(months[0])} – {esc(months[-1])}</b></span></li>
</ul>
</div></section>
{search_form(cfg, code, f"Билет {to_place(name)} на свою дату")}
<div class="band"><div class="wrap split">
<div class="on-light">
<h2>Откуда дешевле улететь {esc(to_place(name))}</h2>
<p class="intro">Минимальная цена билета в одну сторону на ближайшие {DAYS_AHEAD} дней. Обновлено {updated}.</p>
<ul class="price-list">{rows}</ul>
<h2 class="mt">Когда ехать {esc(to_place(name))}</h2>
<p>{esc(res['season'])}</p>
<h2 class="mt">Аэропорт</h2>
<p>Рейсы прилетают в {esc(res['airport'])}.</p>
</div>
<aside class="side">
<div class="side-box"><h3>Другие курорты</h3><ul>{''.join(
        f'<li><a href="/{resort_slug(cfg, c)}/">{esc(cfg["cities"][c])}</a><span>{esc(RESORTS[c]["hint"].split(",")[0])}</span></li>'
        for c in RESORTS if c != code)}</ul></div>
</aside>
</div></div>
{hotel_wide(HOTELS[code][0], HOTELS[code][2], dest_photo, cfg) if code in HOTELS else ""}
{related_for(code)}
<div class="band tight"><div class="wrap">{tg_box()}</div></div>"""
    schema = [breadcrumbs([("Главная", f"{BASE_URL}/"), (f"Билеты {to_place(name)}", BASE_URL + path)])]
    return finish(page(title, description, path, body, schema, image=dest_photo), [cfg["links"].get("ad_label"), hotels_label(cfg) if code in HOTELS else None])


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


HOTELS = {  # код: (заголовок, подсказка, ссылка, фото)
    "NHA": ("Отели в Нячанге", "Пляж в центре города, много недорогих отелей", "https://ostrovok.tpk.lu/pwnr8UVY?erid=2VtzqxcX5Ts", "nha-trang"),
    "PQC": ("Отели на Фукуоке", "Отели у моря и бунгало на пляже", "https://ostrovok.tpk.lu/y9yjIAGv?erid=2VtzqxcX5Ts", "fukuok"),
    "DAD": ("Отели в Дананге", "Длинные пляжи, Хойан в 30 км", "https://ostrovok.tpk.lu/jSfT9VGf?erid=2VtzqxcX5Ts", "danang"),
    "HAN": ("Отели в Ханое", "Старый квартал и поездки в Халонг", "https://ostrovok.tpk.lu/4d12H3La?erid=2VtzqxcX5Ts", "hanoj"),
    "SGN": ("Отели в Хошимине", "Центр мегаполиса юга", "https://ostrovok.tpk.lu/uFmdQNjI?erid=2VtzqxcX5Ts", "hoshimin"),
    "PHT": ("Отели в Фантхьете и Муйне", "Дюны, кайтсёрфинг и тихие пляжи", "https://ostrovok.tpk.lu/7wdI2HHr?erid=2VtzqxcX5Ts", "muine"),
}


def hotels_section(cfg):
    cards = "".join(hotel_card(t, h, u, f"/assets/photos/{p}.webp") for t, h, u, p in HOTELS.values())
    return f"""<section class="band on-light"><div class="wrap">
<h2>Дешёвые отели во Вьетнаме</h2>
<p class="intro">Летите сами, без тура? Отели, апартаменты и гостевые дома на всех курортах — с ценами за ночь,
фото и отзывами на Островке. Оплатить можно российской картой.</p>
<div class="hotels">{cards}</div>
<p class="ad-inline">{esc(hotels_label(cfg))}</p>
</div></section>"""


# Туры Travelata по курортам: адрес страницы курорта; у городов вылета — свой поддомен (spb.travelata.ru …)
TOUR_RESORTS = [
    ("NHA", "Нячанг", "nha_trang", "nha-trang", "Самый популярный курорт: пляж в центре города, острова и Винперл"),
    ("PQC", "Фукуок", "phu-quoc", "fukuok", "Остров с белыми пляжами, сезон с ноября по апрель"),
    ("DAD", "Дананг", "da-nang", "danang", "Длинные пляжи, Мраморные горы и Хойан рядом"),
    (None, "Фантхьет и Муйне", "phan_thiet", "muine", "Песчаные дюны, кайтсёрфинг и тихие пляжи"),
]
TOUR_CITIES = [("", "Москвы"), ("spb", "Санкт-Петербурга"),
               ("barnaul", "Барнаула"),
               ("belgorod", "Белгорода"),
               ("blagoveshchensk", "Благовещенска"),
               ("vladivostok", "Владивостока"),
               ("volgograd", "Волгограда"),
               ("voronezh", "Воронежа"),
               ("ekburg", "Екатеринбурга"),
               ("izhevsk", "Ижевска"),
               ("irkutsk", "Иркутска"),
               ("kzn", "Казани"),
               ("kaliningrad", "Калининграда"),
               ("kemerovo", "Кемерова"),
               ("kirov", "Кирова"),
               ("krasnodar", "Краснодара"),
               ("krasnoyarsk", "Красноярска"),
               ("magnitogorsk", "Магнитогорска"),
               ("makhachkala", "Махачкалы"),
               ("mineralnye-vody", "Минеральных Вод"),
               ("murmansk", "Мурманска"),
               ("nizhnevartovsk", "Нижневартовска"),
               ("nnovgorod", "Нижнего Новгорода"),
               ("nsk", "Новосибирска"),
               ("omsk", "Омска"),
               ("orenburg", "Оренбурга"),
               ("penza", "Пензы"),
               ("perm", "Перми"),
               ("rostov-on-don", "Ростова-на-Дону"),
               ("samara", "Самары"),
               ("saratov", "Саратова"),
               ("sochi", "Сочи"),
               ("surgut", "Сургута"),
               ("syktyvkar", "Сыктывкара"),
               ("tomsk", "Томска"),
               ("tyumen", "Тюмени"),
               ("ulan-ude", "Улан-Удэ"),
               ("ulyanovsk", "Ульяновска"),
               ("ufa", "Уфы"),
               ("khabarovsk", "Хабаровска"),
               ("cheboksary", "Чебоксар"),
               ("chelyabinsk", "Челябинска"),
               ("chita", "Читы"),
               ("yuzhno-sakhalinsk", "Южно-Сахалинска"),
               ("yakutsk", "Якутска"),
               ("yaroslavl", "Ярославля")]


def tour_link(cfg, url, sub_id):
    tours, links = cfg["tours"], cfg["links"]
    params = {"campaign_id": tours["campaign_id"], "marker": links["marker"], "p": tours["p"], "trs": links["trs"],
              "sub_id": sub_id}
    if tours.get("erid"):
        params["erid"] = tours["erid"]
    return "https://tp.media/r?" + urllib.parse.urlencode(params) + "&u=" + urllib.parse.quote(url, safe="")


def tours_section(cfg, routes):
    """Раздел «Туры во Вьетнам»: курорты с переходом на Travelata, город вылета выбирается в списке."""
    if not cfg.get("tours", {}).get("enabled"):
        return ""
    base = tour_link(cfg, "", "site_tour").rsplit("&u=", 1)[0] + "&u="
    cards = []
    for code, name, slug, photo_name, about in TOUR_RESORTS:
        flight = [x["min_price"] for x in routes if x["dest"] == code and x["origin"] == "MOW"]
        note = f'<small class="tour-flight">Перелёт из Москвы от {rub(min(flight))}</small>' if flight else ""
        url = f"https://travelata.ru/vietnam/resorts/{slug}"
        cards.append(f'<a class="tour" data-path="/vietnam/resorts/{slug}" href="{esc(tour_link(cfg, url, "site_tour"))}" rel="sponsored nofollow" '
                     f'style="background-image:url(/assets/photos/{photo_name}.webp)"><span class="tour-body">'
                     f'<b>Туры {esc(("на " if code == "PQC" else "в ") + (TO_TOUR.get(name, name)))}</b><small>{esc(about)}</small>{note}'
                     f'<span class="tour-btn">Смотреть туры</span></span></a>')
    options = "".join(f'<option value="{sub}">из {esc(city)}</option>' for sub, city in TOUR_CITIES)
    all_url = "https://travelata.ru/vietnam"
    hot_url = "https://travelata.ru/tury/vietnam"  # «Горящие туры» на Travelata: туры с ближайшим вылетом, обычно дешевле
    return f"""<section class="band"><div class="wrap">
<div class="tours-head">
<div><h2>Туры во Вьетнам</h2>
<p class="intro">Перелёт, отель, трансфер и страховка одним заказом. Туры от всех крупных туроператоров собраны на Travelata —
выберите город вылета и курорт, цены и даты смотрите на сайте.</p></div>
<label class="tour-from"><span>Город вылета</span><select id="tour-from">{options}</select></label>
</div>
<div class="tours" id="tours" data-base="{esc(base)}">{''.join(cards)}</div>
<p class="tours-all"><a class="btn btn-hot" id="tours-hot" data-path="/tury/vietnam" href="{esc(tour_link(cfg, hot_url, 'site_tour_hot'))}" rel="sponsored nofollow">🔥 Горящие туры во Вьетнам</a>
<a class="btn" id="tours-all" data-path="/vietnam" href="{esc(tour_link(cfg, all_url, 'site_tour'))}" rel="sponsored nofollow">Все туры во Вьетнам</a></p>
<p class="ad-inline">{esc(cfg["tours"].get("ad_label", ""))}</p>
</div></section>""" + TOURS_JS


TO_TOUR = {"Фукуок": "Фукуок", "Фантхьет и Муйне": "Фантхьет и Муйне"}

TOURS_JS = """
<script>
(function(){
  var sel = document.getElementById("tour-from"), box = document.getElementById("tours"); if (!sel || !box) return;
  var links = Array.prototype.slice.call(box.querySelectorAll("a.tour")).concat([document.getElementById("tours-hot"), document.getElementById("tours-all")]);
  sel.onchange = function(){
    var host = (sel.value ? sel.value + "." : "") + "travelata.ru";
    links.forEach(function(a){
      var base = box.dataset.base;
      if (a.id === "tours-hot") base = base.replace("sub_id=site_tour", "sub_id=site_tour_hot");
      a.href = base + encodeURIComponent("https://" + host + a.getAttribute("data-path"));
    });
  };
})();
</script>
"""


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


def search_form(cfg, to="NHA", title="Найти билет на свою дату"):
    """Полоса «Найти билет на свою дату»: города и даты → поиск Aviasales по партнёрской ссылке.
    Ссылка собирается в браузере: /search/MOW2101TAS1 (туда) или MOW2101TAS28011 (туда-обратно)."""
    home = ['NHA', 'PQC', 'DAD', 'HAN', 'SGN']
    cities = cfg["cities"]
    others = sorted((c for c in cities if c not in home), key=lambda c: cities[c])
    def options(selected):
        group = lambda title, codes: f'<optgroup label="{title}">' + "".join(
            f'<option value="{c}"{" selected" if c == selected else ""}>{esc(cities[c])}</option>' for c in codes) + "</optgroup>"
        return group("Вьетнам", home) + group("Россия и СНГ", others)
    links = cfg["links"]
    base = ("https://tp.media/r?" + urllib.parse.urlencode({"campaign_id": 100, "marker": links["marker"], "p": 4114,
            "trs": links["trs"], "sub_id": "site_form", "erid": links.get("erid", "")}) + "&u=")
    today = datetime.now(MSK).date().isoformat()
    return f"""<section class="finder-band"><div class="wrap">
<form class="finder" id="finder" data-base="{esc(base)}" novalidate>
<h2 class="finder-title">{icon("calendar")}<span>{esc(title)}</span></h2>
<label><span>Откуда</span><select name="from">{options("MOW")}</select></label>
<button type="button" class="swap" aria-label="Поменять города местами">⇄</button>
<label><span>Куда</span><select name="to">{options(to)}</select></label>
<label><span>Туда</span><input type="date" name="d1" min="{today}" required></label>
<label><span>Обратно</span><input type="date" name="d2" min="{today}"></label>
<button type="submit" class="btn">Найти билеты</button>
<p class="finder-msg" role="status">Дату обратно можно не указывать — тогда покажем билеты в одну сторону.</p>
</form>
<p class="ad-inline">{esc(links.get("ad_label", ""))}</p>
</div></section>""" + FINDER_JS


def home_page(cfg, routes, updated, articles):
    featured = ["MOW", "LED", "OVB", "SVX", "VVO", "KZN"]
    # Табло: только популярные города вылета. Москва — всегда, на то направление, куда из неё дешевле всего;
    # в остальные города — самый дешёвый билет из популярных городов, города вылета не повторяются.
    popular = ["MOW", "LED", "OVB", "SVX", "KZN", "VVO"]
    dests = list(RESORTS)
    pick = {}
    moscow = sorted((x for x in routes if x["origin"] == "MOW" and x["dest"] in dests), key=lambda x: x["min_price"])
    if moscow:
        pick[moscow[0]["dest"]] = moscow[0]
    used = {x["origin"] for x in pick.values()}
    for code in dests:
        if code in pick:
            continue
        cands = sorted((x for x in routes if x["dest"] == code and x["origin"] in popular), key=lambda x: x["min_price"])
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

    tiles = []
    for code, res in RESORTS.items():
        rs = [x for x in routes if x["dest"] == code]
        price = f'<span class="price">от {rub(min(x["min_price"] for x in rs))}</span>' if rs else ""
        tiles.append(f'<a class="resort" href="/{resort_slug(cfg, code)}/" style="background-image:url(/assets/photos/{res["photo"]}.webp)">'
                     f'<span class="resort-body"><span><b>{esc(cfg["cities"][code])}</b><small>{esc(res["hint"])}</small></span>{price}</span></a>')

    by_origin = {}
    for x in routes:
        by_origin.setdefault(x["origin"], []).append(x)
    order = list(cfg["routes"])
    cities = []
    for o in order:
        if o not in by_origin:
            continue
        lis = "".join(f'<li><a href="/{x["slug"]}/">{esc(x["dest_name"])}</a><span>от {rub(x["min_price"])}</span></li>'
                      for x in sorted(by_origin[o], key=lambda x: x["min_price"]))
        cities.append(f'<div class="city"><h3>Из {esc(from_case(cfg["cities"][o]))}</h3><ul>{lis}</ul></div>')

    guides = "".join(f'<li><a href="/poleznoe/{a["slug"]}/">{icon(a.get("icon", "lantern"))}<span><b>{esc(a["h1"])}</b>'
                     f'<small>{esc(a["description"][:140].rsplit(" ", 1)[0])}…</small></span></a></li>' for a in articles)

    low = min((x["min_price"] for x in routes), default=0)
    title = f"Дешёвые авиабилеты во Вьетнам от {rub(low)} — Нячанг, Фукуок, Дананг, Ханой"
    description = ("Самые дешёвые билеты во Вьетнам из России и СНГ на каждый день: Нячанг (Камрань), Фукуок, "
                   "Дананг, Ханой, Хошимин. Прямые рейсы, сезоны по месяцам, виза. Цены обновляются ежедневно.")
    body = f"""<section class="hero" style="background-image:url(/assets/photos/hero.webp)"><div class="wrap">
<div>
<h1>Дешёвые авиабилеты во Вьетнам</h1>
<p class="lead">Каждое утро собираем самые низкие цены на перелёт из {len(by_origin)} городов России и СНГ
на пять курортов Вьетнама.</p>
<ul class="hero-facts">
<li>{icon("passport")}<span>Без визы до 45 дней для россиян</span></li>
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
<h2>Курорты Вьетнама</h2>
<p class="intro">Вьетнам вытянут на 1 650 км с севера на юг, поэтому сезон на курортах разный:
когда в Нячанге дожди, на Фукуоке самое солнце.</p>
<div class="resorts">{''.join(tiles)}</div>
</div></section>

{tours_section(cfg, routes)}

{hotels_section(cfg)}

<section class="band dark"><div class="wrap">
<h2>Когда лучше ехать во Вьетнам</h2>
<p class="intro">Погода на курортах по месяцам. Выбирайте курорт под даты отпуска — или даты под курорт.</p>
{season_table(cfg)}
</div></section>

<section class="band"><div class="wrap">
<h2>Билеты во Вьетнам из вашего города</h2>
<p class="intro">Минимальная цена в одну сторону на ближайшие {DAYS_AHEAD} дней. Обновлено {esc(updated)}.</p>
<div class="routes">{''.join(cities)}</div>
</div></section>

<section class="band on-light alt"><div class="wrap">
<h2>Перед поездкой</h2>
<ul class="guides">{guides}</ul>
</div></section>

<div class="band tight"><div class="wrap">{tg_box()}</div></div>

<section class="band seo"><div class="wrap article">
<h2>Как найти дешёвые билеты во Вьетнам</h2>
<p>Перелёт — самая большая статья расходов поездки во Вьетнам, и цена на один и тот же рейс может
отличаться в два раза в зависимости от дня. Поэтому мы показываем не одну «цену от», а самый дешёвый
билет на каждый день вылета на два месяца вперёд.</p>
<h3>Прямые рейсы и пересадки</h3>
<p>Прямые рейсы во Вьетнам летают из Москвы и ряда городов Сибири и Дальнего Востока — чаще всего
в Нячанг (аэропорт Камрань) и на Фукуок. Из остальных городов удобнее лететь с одной пересадкой:
через Москву, Ташкент, Алматы или города Китая. Пересадка часто делает билет дешевле прямого.</p>
<h3>Сколько лететь</h3>
<p>Прямой рейс из Москвы до Нячанга или Фукуока идёт около 9–10 часов, из Владивостока — заметно
меньше. С пересадкой дорога занимает от 12 часов до суток.</p>
<h3>Что нужно для въезда</h3>
<p>Россиянам виза не нужна для поездок до 45 дней. Обязательна электронная карта прибытия — её
заполняют онлайн не раньше чем за 72 часа до въезда. Подробности — в статье
<a href="/poleznoe/viza-vo-vetnam-dlya-rossiyan/">о визе во Вьетнам</a>.</p>
</div></section>
"""
    schema = [{"@context": "https://schema.org", "@type": "WebSite", "name": SITE_NAME, "url": f"{BASE_URL}/",
               "inLanguage": "ru"}]
    return finish(page(title, description, "/", body, schema, solid_top=False),
                  [cfg["links"].get("ad_label"), cfg.get("tours", {}).get("ad_label"), hotels_label(cfg)])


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
    top = sorted(routes, key=lambda x: x["min_price"])[:8]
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
<aside class="side"><div class="side-box"><h3>Дешёвые билеты во Вьетнам</h3><ul>{lis}</ul></div></aside>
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
    items = "".join(f'<li><a href="/poleznoe/{a["slug"]}/">{icon(a.get("icon", "lantern"))}<span><b>{esc(a["h1"])}</b>'
                    f'<small>{esc(a["description"])}</small></span></a></li>' for a in articles)
    body = f"""<div class="band on-light"><div class="wrap">
<p class="crumbs dark"><a href="/">Главная</a> › Полезное</p>
<h1>Полезное о поездке во Вьетнам</h1>
<p class="intro">Виза, сезоны, аэропорты и деньги — коротко и по делу, с проверенными фактами.</p>
<ul class="guides">{items}</ul>
</div></div>"""
    return finish(page("Полезное о поездке во Вьетнам: виза, сезоны, аэропорты",
                       "Что нужно знать перед поездкой во Вьетнам: виза для россиян, карта прибытия, сезоны на курортах.",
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


FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#0e4f4b"/>'
           '<path d="M10 37 52 21c2-.7 3.6 1.4 2.2 3L30 50l-5-12-12-5" fill="none" stroke="#f4a62a" stroke-width="4.5" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')


def collect(cfg, token, origins, use_cache):
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if use_cache and CACHE.exists() else {}
    routes = []
    for origin, dests in cfg["routes"].items():
        if origins and origin not in origins:
            continue
        for dest in dests:
            key = f"{origin}-{dest}"
            if key not in cache:
                print(f"Ищу {key}...")
                cache[key] = fetch_by_day(origin, dest, cfg, token)
            days = cache[key]
            if not days:
                continue
            o, d = cfg["cities"].get(origin, origin), cfg["cities"].get(dest, dest)
            routes.append({"origin": origin, "dest": dest, "origin_name": o, "dest_name": d,
                           "slug": f"{slugify(o)}-{slugify(d)}", "days": days,
                           "min_price": min(t["price"] for t in days),
                           "cheapest": min(days, key=lambda t: t["price"]),
                           "direct": any(t.get("transfers", 0) == 0 for t in days)})
    if use_cache:
        CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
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
    for code in RESORTS:
        html_text = resort_page(code, cfg, routes, updated)
        if html_text:
            write(f"/{resort_slug(cfg, code)}/", html_text)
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
    (out / "CNAME").write_text("bilety-vo-vetnam.ru\n", encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    (out / "urls.txt").write_text("\n".join(u for u, _ in urls), encoding="utf-8")
    print(f"Готово: страниц {len(urls)}, маршрутов {len(routes)} в {out}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="_site_vn")
    parser.add_argument("--origins", default="", help="только эти города вылета, через запятую (для пробы)")
    parser.add_argument("--cache", action="store_true", help="сохранять цены в _cache_vn.json и брать оттуда")
    args = parser.parse_args()
    token = os.environ.get("TRAVELPAYOUTS_TOKEN")
    if not token:
        sys.exit("Не задан TRAVELPAYOUTS_TOKEN")
    origins = {x.strip().upper() for x in args.origins.split(",") if x.strip()}
    build(Path(args.out), token, origins, args.cache)


if __name__ == "__main__":
    main()
