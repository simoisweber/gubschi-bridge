import json
import os
import secrets
import time
import urllib.error
import urllib.request

from .base import Channel

HELP = "Write to me or send a file.\n/new start a fresh conversation\n/stop stop what is running"
FILES = ("document", "photo", "voice", "audio", "video", "video_note", "animation")


class TelegramError(Exception):
    pass


class Api:
    def __init__(self, token, url="https://api.telegram.org"):
        self.token, self.url = token, url

    def open(self, path, body=None, content_type="application/json", timeout=60):
        try:
            return urllib.request.urlopen(urllib.request.Request(f"{self.url}/{path}", body, {"Content-Type": content_type}), timeout=timeout)
        except urllib.error.HTTPError as e:
            raise TelegramError(f"Telegram: HTTP {e.code} {e.read()[:300].decode(errors='replace')}") from None
        except OSError as e:
            raise TelegramError(f"Telegram cannot be reached: {e}") from None

    def call(self, method, **params):
        with self.open(f"bot{self.token}/{method}", json.dumps(params).encode(), timeout=30 + params.get("timeout", 0)) as r:
            return json.load(r)["result"]

    def download(self, file_id):
        path = self.call("getFile", file_id=file_id)["file_path"]
        with self.open(f"file/bot{self.token}/{path}", timeout=300) as r:
            return os.path.basename(path), r.read()

    def upload(self, chat, name, data):
        mark = secrets.token_hex(16)
        name = name.replace('"', "'").replace("\r", " ").replace("\n", " ")
        body = (f'--{mark}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'
                f'--{mark}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n\r\n').encode() + data + f"\r\n--{mark}--\r\n".encode()
        self.open(f"bot{self.token}/sendDocument", body, f"multipart/form-data; boundary={mark}", 300).close()


def split(text, size=4000):
    while text:
        cut = len(text) if len(text) <= size else (text.rfind("\n", size // 2, size) + 1 or size)
        yield text[:cut]
        text = text[cut:]


class Telegram(Channel):
    name = "telegram"
    about = "a message to your owner. Plain text, no Markdown"
    conversation = True

    def active(self):
        return bool(self.store.config["telegram"])

    @property
    def owner(self):
        return self.store.config["telegram"]["user"]

    @property
    def api(self):
        c = self.store.config["telegram"]
        return Api(c["token"], c.get("api", "https://api.telegram.org"))

    def loop(self):
        while True:
            for u in self.api.call("getUpdates", timeout=50, offset=self.store.get("telegram_offset", 0), allowed_updates=["message"]):
                self.on_message(u.get("message", {}), {"telegram_offset": u["update_id"] + 1})

    def on_message(self, msg, seen):
        def done():
            for k, v in seen.items():
                self.store.set(k, v)

        text = msg.get("text") or msg.get("caption") or ""
        if msg.get("from", {}).get("id") != self.owner or msg["chat"]["type"] != "private":
            return done()
        if text in ("/start", "/help", "/stop"):
            done()
            if text == "/stop":
                waiting = self.store.waiting() - bool(self.manager.current)
                stopped = self.manager.stop()
                self.send(("Stopped." if stopped else "Nothing is running.") + (f" Still waiting: {waiting}" if waiting > 0 else ""))
            else:
                self.send(HELP)
            return
        if text == "/new":
            with self.store.tx():
                self.manager.submit("new", "")
                done()
            return
        files = []
        for kind in FILES:
            if item := msg.get(kind):
                item = item[-1] if kind == "photo" else item
                try:
                    name, data = self.api.download(item["file_id"])
                    files.append((item.get("file_name") or name, data))
                except TelegramError as e:
                    text += f"\n[the {kind} could not be downloaded: {e}]"
                break  # an animation is also listed as a document
        if quoted := msg.get("reply_to_message", {}):
            text = f"[in reply to: {quoted.get('text') or quoted.get('caption') or 'a file'}]\n{text}"
        with self.store.tx():
            self.manager.submit(self.name, text or ("" if files else "[a message without text or file]"), "owner", files)
            done()

    def send(self, text, files=()):
        for part in split(text):
            for wait in (2, 10, None):  # the network may be down for a moment
                try:
                    self.api.call("sendMessage", chat_id=self.owner, text=part)
                    break
                except TelegramError as e:
                    if wait is None or "HTTP 4" in str(e):
                        raise
                    time.sleep(wait)
        for name, data in files:
            self.api.upload(self.owner, name, data)

    def busy(self):
        self.api.call("sendChatAction", chat_id=self.owner, action="typing")
