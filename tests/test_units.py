"""Quick tests without Docker: python3 -m unittest tests.test_units"""
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from claude_manager.channels.telegram import split
from claude_manager.channels.timer import due
from claude_manager.manager import RETRIES, Failed, Manager
from claude_manager.store import Store


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.store.save_config({"telegram": {"token": "t", "user": 42}})
        self.m = Manager(self.store)
        self.sent = []
        self.m.channels["telegram"].send = lambda text, files=(): self.sent.append((text, list(files)))
        self.m.channels["telegram"].busy = lambda: None
        self.m.sandbox = mock.Mock()
        self.m.sandbox.read.side_effect = lambda p: (p, b"data")
        self.m.sandbox.put.side_effect = lambda name, data: "/in/" + name

    def call(self, name, **arguments):
        r = self.m.answer({"method": "tools/call", "params": {"name": name, "arguments": arguments}})
        return r["isError"], r["content"][0]["text"]

    def tools(self):
        return [t["name"] for t in self.m.answer({"method": "tools/list"})["tools"]]


class Timers(Case):
    def test_due(self):  # 2027-01-08 is a Friday
        for when, since, now, want in [
                ("06:30", "2027-01-07 06:30:05", "2027-01-08 06:29", False),
                ("06:30", "2027-01-07 06:30:05", "2027-01-08 06:30:10", True),
                ("06:30", "2027-01-08 06:30:10", "2027-01-08 06:31", False),
                ("06:30", "2027-01-08 12:00", "2027-01-08 12:01", False),  # set after today's time
                ("06:30", "2027-01-07 06:30:05", "2027-01-08 15:00", True),  # computer was off
                ("06:30 mon fri", "2027-01-01 00:00", "2027-01-08 07:00", True),
                ("06:30 mon", "2027-01-01 00:00", "2027-01-08 07:00", False),
                ("2027-01-07 09:00", "2027-01-01 00:00", "2027-01-08 07:00", True),
                ("2027-01-09 09:00", "2027-01-01 00:00", "2027-01-08 07:00", False)]:
            self.assertEqual(due(when, datetime.fromisoformat(since), datetime.fromisoformat(now)), want, (when, since, now))

    def test_set_fire_cancel(self):
        for wrong in ("soon", "06:30 monday", "25:00", "2020-01-01 10:00", ""):
            self.assertTrue(self.call("send", to="timer", text="x", when=wrong)[0], wrong)
        now = datetime.now()
        self.call("send", to="timer", text="once", when=f"{now + timedelta(days=1):%Y-%m-%d %H:%M}")
        self.call("send", to="timer", text="daily", when=f"{now:%H:%M}")
        self.assertIn("daily", self.call("list_timers")[1])
        timer = self.m.channels["timer"]
        timer.check(now)
        self.assertEqual(self.store.waiting(), 0)
        later = now + timedelta(days=1, minutes=1)
        timer.check(later)
        timer.check(later)
        events = [e["content"] for e in self.store.db.execute("SELECT * FROM events WHERE source='timer'")]
        self.assertEqual(sorted(events), ["daily", "once"])
        self.assertNotIn("once", self.call("list_timers")[1])
        self.assertFalse(self.call("cancel_timer", id=2)[0])
        self.assertTrue(self.call("cancel_timer", id=2)[0])


class Permissions(Case):
    def test_deny_counts_at_once(self):
        self.assertEqual(self.tools(), ["send", "list_timers", "cancel_timer"])
        self.assertEqual(self.call("send", to="telegram", text="hi", files=["a"]), (False, "sent"))
        self.assertEqual(self.sent, [("hi", [("a", b"data")])])
        self.store.save_config({**self.store.config, "allow": {"telegram": False, "timer": False}})
        self.assertEqual(self.tools(), [])
        self.assertTrue(self.call("send", to="telegram", text="hi")[0])
        self.assertTrue(self.call("list_timers")[0])
        self.assertEqual(len(self.sent), 1)

    def test_wrong_calls(self):
        for a in ({"to": "mail", "text": "x"}, {"to": "telegram"}, {"to": "telegram", "text": "x", "when": "06:30"}, {}):
            self.assertTrue(self.call("send", **a)[0], a)
        self.m.sandbox.read.side_effect = OSError("no such file")
        self.assertTrue(self.call("send", to="telegram", text="x", files=["b"])[0])
        self.assertEqual(self.sent, [])


class Delivery(Case):
    def handle(self, answer):
        self.m.claude = mock.Mock(side_effect=answer if isinstance(answer, Exception) or callable(answer) else [answer])
        event = self.store.next_event()
        self.m.handle(event)
        return json.loads(self.m.claude.call_args[0][0])

    def test_answer(self):
        self.m.submit("telegram", "hello", "owner", [("../../x.txt", b"1")])
        message = self.handle("the answer")
        self.assertEqual((message["source"], message["content"]), ("telegram", "hello"))
        self.assertRegex(message["files"][0], r"^/in/[\d-]+/\w+-x\.txt$")
        self.assertEqual(self.sent, [("the answer", [])])
        self.assertEqual((self.store.waiting(), list(self.store.files.iterdir())), (0, []))

    def test_no_double_answer(self):
        self.m.submit("telegram", "hello")
        self.handle(lambda p: self.call("send", to="telegram", text="via tool") and "done")
        self.assertEqual([t for t, _ in self.sent], ["via tool"])

    def test_timer_answer_is_not_sent(self):
        self.m.submit("timer", "wake up")
        self.handle("nothing to do")
        self.assertEqual(self.sent, [])

    def test_retry(self):
        self.m.submit("timer", "important")
        for i in range(len(RETRIES)):
            self.handle(Failed("no network"))
            self.assertIsNone(self.store.next_event(), "waits before the next try")
            self.store.db.execute("UPDATE events SET not_before=0")
            self.assertEqual(self.sent, [])
        self.assertIn("note", self.handle(Failed("no network")))
        self.assertIn("important", self.sent[0][0])
        self.assertEqual(self.store.waiting(), 0)

    def test_telegram_error_is_reported_at_once(self):
        self.m.submit("telegram", "hello")
        self.handle(Failed("not logged in"))
        self.assertIn("not logged in", self.sent[0][0])
        self.assertEqual(self.store.waiting(), 0)

    def test_new(self):
        self.store.set("session", "s1")
        self.m.submit("new", "")
        self.handle(Failed("no network"))
        self.assertIsNone(self.store.get("session"))


class Other(Case):
    def test_transaction(self):
        with self.assertRaises(ZeroDivisionError), self.store.tx():
            self.m.submit("timer", "x")
            1 / 0
        self.assertEqual(self.store.waiting(), 0)

    def test_split(self):
        text = "line\n" * 3000
        self.assertEqual("".join(split(text)), text)
        self.assertTrue(all(len(p) <= 4000 for p in split(text)))

    def test_telegram_messages(self):
        t = self.m.channels["telegram"]
        def msg(text, user=42, kind="private"):
            t.on_message({"from": {"id": user}, "chat": {"id": user, "type": kind}, "text": text}, {"telegram_offset": 7})
        msg("stranger", 666)
        msg("group", 42, "group")
        self.assertEqual((self.store.waiting(), self.store.get("telegram_offset")), (0, 7))
        msg("hi")
        msg("/new")
        self.assertEqual([e["source"] for e in self.store.db.execute("SELECT source FROM events")], ["telegram", "new"])


if __name__ == "__main__":
    unittest.main()
