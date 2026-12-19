"""Цены по месяцам для статей сайтов (site_vn, site_uz): таблицы и цифры в тексте пересчитываются при каждой сборке.

В тексте статьи (и в ответах faq) можно писать:
  {{prices_date}}                        — дата сборки, «19 декабря 2026»
  {{table MOW-NHA=Нячанг, MOW-PQC=Фукуок}} — таблица: строки — 10 месяцев, начиная с текущего, столбцы — направления
  {{m MOW-NHA 1}}                        — самый дешёвый билет в ближайшем январе: «28 991 ₽»
  {{md MOW-NHA 1}}                       — то же, только прямой рейс
  {{min MOW-NHA}} / {{max MOW-NHA}}      — самый дешёвый и самый дорогой месяц (по минимальной цене месяца)
  {{cheap MOW-NHA}} / {{dear MOW-NHA}}   — названия самых дешёвых / самых дорогих месяцев: «январь и март»
Цена — минимальная найденная в одну сторону (данные Aviasales через Travelpayouts).
"""
import json
import re
import sys
import time
import urllib.error
from datetime import date

from build import MONTH_NOM, http_get_json

API = "https://api.travelpayouts.com/aviasales/v3/grouped_prices"
MONTHS_AHEAD = 10  # дальше данных мало, одна случайная цена может «сделать» месяц самым дешёвым
TAG = re.compile(r"\{\{(\w+)(?: ([^}]*))?\}\}")


def window(today, count=None):
    """Ключи месяцев «2026-12», «2027-01» … — текущий месяц и следующие, всего MONTHS_AHEAD."""
    y, m = today.year, today.month
    out = []
    for _ in range(count or MONTHS_AHEAD):
        out.append(f"{y}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def fetch(origin, dest, token):
    """{"2027-01": {"price": 28991, "direct": 39000 или None}, ...}"""
    result = {}
    for direct in ("false", "true"):
        params = {"origin": origin, "destination": dest, "currency": "rub", "group_by": "month",
                  "market": "ru", "direct": direct, "token": token}
        try:
            data = http_get_json(API, params).get("data") or {}
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
            print(f"  ! цены по месяцам {origin}-{dest}: {e}", file=sys.stderr)
            data = {}
        for month, t in data.items():
            row = result.setdefault(month, {"price": None, "direct": None})
            if direct == "true":
                row["direct"] = t["price"]
            if row["price"] is None or t["price"] < row["price"]:
                row["price"] = t["price"]
        time.sleep(0.3)
    return result


def keys_in(texts):
    keys = set()
    for text in texts:
        for name, arg in TAG.findall(text):
            if name == "table":
                keys.update(part.split("=")[0].strip() for part in arg.split(","))
            elif arg:
                keys.add(arg.split()[0])
    return keys


def tys(n):
    return f"от {round(n / 1000)} тыс."


def join_names(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " и " + names[-1]


class Prices:
    def __init__(self, data, today, rub, updated):
        self.data, self.months, self.rub, self.updated = data, window(today), rub, updated
        self.year = window(today, 12)  # для «в октябре — от …»: ближайший такой месяц в пределах года

    def series(self, key):
        d = self.data.get(key, {})
        return [(m, d[m]) for m in self.months if m in d and d[m]["price"]]

    def in_month(self, key, num, direct=False):
        for m in self.year:
            if int(m[5:]) == num:
                row = self.data.get(key, {}).get(m)
                value = row and (row["direct"] if direct else row["price"])
                return self.rub(value) if value else "—"
        return "—"

    def extremes(self, key, dear=False):
        s = self.series(key)
        if not s:
            return None, []
        best = (max if dear else min)(r["price"] for _, r in s)
        # месяцы, где цена в пределах 8% от лучшей, — не больше трёх
        near = [m for m, r in s if (r["price"] >= best * 0.92 if dear else r["price"] <= best * 1.08)]
        near = sorted(near, key=lambda m: abs(dict(s)[m]["price"] - best))[:3]
        return best, [MONTH_NOM[int(m[5:]) - 1] for m in sorted(near)]

    def table(self, arg):
        cols = [(k.strip(), v.strip()) for k, v in (p.split("=", 1) for p in arg.split(","))]
        head = "".join(f"<th>{name}</th>" for _, name in cols)
        rows = []
        for m in self.months:
            cells, any_price = [], False
            for key, _ in cols:
                row = self.data.get(key, {}).get(m)
                if row and row["price"]:
                    any_price = True
                    extra = (f"<small>прямой {tys(row['direct'])}</small>"
                             if row["direct"] and row["direct"] - row["price"] > 500 else "")
                    cells.append(f"<td>{tys(row['price'])}{extra}</td>")
                else:
                    cells.append("<td>—</td>")
            if any_price:
                name = MONTH_NOM[int(m[5:]) - 1].capitalize()
                rows.append(f"<tr><td>{name} {m[:4]}</td>{''.join(cells)}</tr>")
        if not rows:
            return '<p class="note">Цены по месяцам сейчас обновляются — загляните на страницы направлений.</p>'
        return (f'<div class="table-scroll"><table class="facts cols"><tr><th>Месяц</th>{head}</tr>'
                + "".join(rows) + "</table></div>")

    def render(self, text):
        def sub(match):
            name, arg = match.group(1), (match.group(2) or "").strip()
            if name == "prices_date":
                return self.updated
            if name == "table":
                return self.table(arg)
            parts = arg.split()
            if name in ("m", "md"):
                return self.in_month(parts[0], int(parts[1]), direct=name == "md")
            if name in ("min", "max", "cheap", "dear"):
                best, names = self.extremes(parts[0], dear=name in ("max", "dear"))
                if best is None:
                    return "—"
                return self.rub(best) if name in ("min", "max") else join_names(names)
            return match.group(0)
        # нет данных по месяцу — пишем это словами, а не «от —»
        return TAG.sub(sub, text).replace("от —", "нет данных")


def apply(articles, cfg_token, cache, rub, updated, today=None):
    """Подставить цены во все статьи. cache — словарь, куда складываются ответы API (ключ «months:MOW-NHA»)."""
    today = today or date.today()
    texts = [a["body"] for a in articles] + [ans for a in articles for _, ans in a["faq"]]
    data = {}
    for key in sorted(keys_in(texts)):
        ck = f"months:{key}"
        if ck not in cache:
            print(f"Цены по месяцам {key}...")
            origin, dest = key.split("-")
            cache[ck] = fetch(origin, dest, cfg_token)
        data[key] = cache[ck]
    prices = Prices(data, today, rub, updated)
    for a in articles:
        if TAG.search(a["body"]):
            a["updated"] = today.isoformat()  # цены в статье свежие — значит, и дата «Обновлено» сегодняшняя
        a["body"] = prices.render(a["body"])
        a["faq"] = [(q, prices.render(ans)) for q, ans in a["faq"]]
    return articles
