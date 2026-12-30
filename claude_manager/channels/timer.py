import time
from datetime import datetime

from .base import Channel

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def once(when):
    return "-" in when


def due(when, since, now):
    """Did the moment `when` pass between `since` and `now`? Catches up on the same day, and later for single dates."""
    first, *rest = when.lower().split() or [""]
    if once(when):
        at = datetime.strptime(when, "%Y-%m-%d %H:%M")
    else:
        if unknown := set(rest) - set(DAYS):
            raise ValueError(f"unknown days: {', '.join(sorted(unknown))}")
        clock = datetime.strptime(first, "%H:%M")
        at = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
        if rest and DAYS[now.weekday()] not in rest:
            return False
    return since < at <= now


class Timer(Channel):
    name = "timer"
    about = "a message to yourself that arrives later and wakes you up. Needs `when`. Write everything you need to know into it"
    options = {"when": {"type": "string", "description": 'only for timer, local time: "2027-01-08 09:00" (once), "06:30" (every day) '
                                                        'or "06:30 mon fri" (on these days)'}}

    def loop(self):
        while True:
            self.check(datetime.now())
            time.sleep(5)

    def check(self, now):
        with self.store.tx() as db:
            for t in db.execute("SELECT * FROM timers ORDER BY id").fetchall():
                if due(t["due"], datetime.fromtimestamp(t["since"]), now):
                    self.manager.submit(self.name, t["message"], f"timer {t['id']} ({t['due']})")
                    if once(t["due"]):
                        db.execute("DELETE FROM timers WHERE id=?", (t["id"],))
                    else:
                        db.execute("UPDATE timers SET since=? WHERE id=?", (now.timestamp(), t["id"]))
            at, since = self.store.config["new_session_at"], self.store.get("new_session_since")
            if at and (since is None or due(at, datetime.fromtimestamp(since), now)):
                self.store.set("new_session_since", now.timestamp())
                if since is not None:
                    self.manager.submit("new", "")

    def send(self, text, files, when=""):
        if files:
            raise ValueError("a timer has no files. Write their paths into the text")
        now, when = datetime.now(), " ".join(when.split())
        due(when, now, now)  # raises if it is not understood
        if once(when) and datetime.strptime(when, "%Y-%m-%d %H:%M") <= now:
            raise ValueError(f"{when} is in the past, it is now {now:%Y-%m-%d %H:%M}")
        with self.store.tx() as db:
            new = db.execute("INSERT INTO timers (due, message, since) VALUES (?, ?, ?)", (when, text, now.timestamp()))
            return f"timer {new.lastrowid} set"

    def tools(self):
        def list_timers():
            with self.store.lock:
                rows = self.store.db.execute("SELECT * FROM timers ORDER BY id").fetchall()
            return "\n".join(f"{t['id']}: {t['due']}: {t['message']}" for t in rows) or "none"

        def cancel_timer(id):
            with self.store.tx() as db:
                if not db.execute("DELETE FROM timers WHERE id=?", (id,)).rowcount:
                    raise ValueError(f"there is no timer {id}")
            return "cancelled"

        return {"list_timers": ("List your timers.", {}, list_timers),
                "cancel_timer": ("Cancel a timer.", {"id": {"type": "integer"}}, cancel_timer)}
