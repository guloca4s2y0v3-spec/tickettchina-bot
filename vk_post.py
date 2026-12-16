"""Дублирование постов с билетами в сообщество ВКонтакте.

Настройки — раздел [vk] в файле канала (config.toml, config_turkey.toml):
    group_id_env    — переменная окружения с номером сообщества
    group_token_env — (необязательно) переменная с ключом сообщества: им публикуем хотя бы текст,
                      если ключ пользователя не сработал (ВК иногда включает Flood control)
    posts_per_day   — сколько постов в день отправлять в ВК (равномерно из очереди Telegram)
Фото на стену ВК грузится только ключом пользователя-админа. Для билетов — свой ключ VK_TICKETS_TOKEN
(приложение Snapster, client_id=4580399), чтобы не делить дневной лимит ВК с «Добрым утром»;
если его нет — общий VK_TOKEN.
"""

import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request


def user_token():
    return os.environ.get("VK_TICKETS_TOKEN") or os.environ.get("VK_TOKEN", "")


def ready(cfg):
    vk = cfg.get("vk")
    return bool(vk and user_token() and os.environ.get(vk["group_id_env"]))


def call(method, token, **params):
    params.update(access_token=token, v="5.199")
    req = urllib.request.Request(f"https://api.vk.com/method/{method}",
                                 data=urllib.parse.urlencode(params).encode())
    with urllib.request.urlopen(req, timeout=60) as r:
        res = json.loads(r.read())
    if "error" in res:
        raise RuntimeError(f"ВК {method}: {res['error'].get('error_msg')}")
    return res["response"]


def short_link(url, token, group_token=""):
    """Длинная партнёрская ссылка → vk.cc/… (в ВК ссылки видны целиком, а не словом «Смотреть»).
    Не вышло ключом пользователя (лимит ВК) — сокращаем ключом сообщества (он умеет только публичные)."""
    try:
        return call("utils.getShortLink", token, url=url, private=1)["short_url"]
    except Exception as e:
        print(f"ВК: не удалось сократить ссылку ({e})", file=sys.stderr)
    if group_token:
        try:
            return call("utils.getShortLink", group_token, url=url)["short_url"]
        except Exception as e:
            print(f"ВК: и ключом сообщества не сократилась ({e})", file=sys.stderr)
    return url


def to_text(post_html, channel, token, group_token=""):
    """Пост из Telegram (HTML) → обычный текст для стены ВК: ссылки пишем адресом."""
    def link(m):
        return f"{m.group(2)}: {short_link(html.unescape(m.group(1)), token, group_token)}"
    text = re.sub(r'<a href="([^"]+)">([^<]+)</a>', link, post_html)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    # Хэштеги и пометки «Реклама» — в самом конце, перед ними зовём в Telegram
    return text.replace("\n#", f"\n✈️ Все дешёвые билеты каждый день — в Telegram: https://t.me/{channel.lstrip('@')}\n\n#", 1)


def upload_photo(img, gid, token):
    server = call("photos.getWallUploadServer", token, group_id=gid)
    boundary = "----vkticket" + str(int(time.time() * 1000))
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"ticket.jpg\"\r\n"
            f"Content-Type: image/jpeg\r\n\r\n").encode() + img + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(server["upload_url"], data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        up = json.loads(r.read())
    photo = call("photos.saveWallPhoto", token, group_id=gid, server=up["server"],
                 photo=up["photo"], hash=up["hash"])[0]
    return f"photo{photo['owner_id']}_{photo['id']}"


def post(cfg, post_html, img=None, delayed=False):
    """Публикует пост на стене сообщества. Возвращает адрес записи.
    delayed — отложенная запись на завтра: видна только админам, для проверки."""
    vk = cfg["vk"]
    gid = os.environ[vk["group_id_env"]].lstrip("-")
    utoken = user_token()
    group_token = os.environ.get(vk.get("group_token_env", ""), "")
    params = {"owner_id": f"-{gid}", "from_group": 1}
    if delayed:
        params["publish_date"] = int(time.time()) + 86400
    try:
        params["message"] = to_text(post_html, cfg["telegram"]["chat_id"], utoken, group_token)
        if img:
            # ВК часто разово отвечает 500/405 или пустым фото («photo is undefined») — со 2–4-й попытки
            # обычно проходит. Каждая попытка берёт новый адрес загрузки.
            for attempt in range(6):
                try:
                    params["attachments"] = upload_photo(img, gid, utoken)
                    break
                except Exception as e:
                    if attempt == 5 or "Flood control" in str(e):
                        raise
                    print(f"ВК: фото не загрузилось ({e}), повтор {attempt + 2}/6", file=sys.stderr)
                    time.sleep(10)
        post_id = call("wall.post", utoken, **params)["post_id"]
    except Exception as e:
        # Ключ пользователя не сработал — публикуем хотя бы текст ключом сообщества
        if not group_token:
            raise
        print(f"ВК: ключ пользователя не сработал ({e}), публикую текст ключом сообщества", file=sys.stderr)
        params.pop("attachments", None)
        if "message" not in params:
            params["message"] = to_text(post_html, cfg["telegram"]["chat_id"], group_token)
        post_id = call("wall.post", group_token, **params)["post_id"]
    return f"https://vk.com/wall-{gid}_{post_id}"
