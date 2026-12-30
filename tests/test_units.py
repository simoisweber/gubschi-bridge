"""Quick tests without Docker: python3 -m unittest tests.test_units"""
import contextlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from gubschi_bridge import cli
from gubschi_bridge.channels.telegram import split
from gubschi_bridge.channels.timer import due
from gubschi_bridge.bridge import RETRIES, Bridge
from gubschi_bridge.sandbox import Failed, Stopped
from gubschi_bridge.store import Store


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.store.save_config({"telegram": {"token": "t", "user": 42}})
        self.m = Bridge(self.store)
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
        self.assertEqual(self.tools(), ["send", "list_timers", "cancel_timer", "list_agents", "cancel_agent"])
        self.assertEqual(self.call("send", to="telegram", text="hi", files=["a"]), (False, "sent"))
        self.assertEqual(self.sent, [("hi", [("a", b"data")])])
        self.store.save_config({**self.store.config, "allow": {"telegram": False, "timer": False, "agent": False}})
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
        self.m.handle(self.store.next_events())
        return json.loads(self.m.claude.call_args[0][0])

    def test_answer(self):
        self.m.submit("telegram", "hello", "owner", [("../../x.txt", b"1")])
        message, = self.handle("the answer")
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
            self.assertEqual(self.store.next_events(), [], "waits before the next try")
            self.store.db.execute("UPDATE events SET not_before=0")
            self.assertEqual(self.sent, [])
        self.assertIn("note", self.handle(Failed("no network"))[0])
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


    def test_together(self):
        for source, text in (("telegram", "a"), ("agent", "b"), ("telegram", "c"), ("new", ""), ("telegram", "d")):
            self.m.submit(source, text)
        self.assertEqual([m["content"] for m in self.handle("one answer")], ["a", "b", "c"])
        self.assertEqual(self.sent, [("one answer", [])])
        self.assertEqual([e["source"] for e in self.store.next_events()], ["new"])

    def test_together_failed(self):
        self.m.submit("telegram", "question")
        self.m.submit("agent", "result")
        self.handle(Failed("no network"))
        self.assertIn("question", self.sent[0][0])
        self.assertNotIn("result", self.sent[0][0])
        self.assertEqual(self.store.waiting(), 1, "only the result is tried again")


class Agents(Case):
    def setUp(self):
        super().setUp()
        self.agent, self.go, self.runs = self.m.channels["agent"], threading.Event(), []

        def run(name, prompt, args, minutes, stopped, tools=False):
            self.runs.append((name, prompt, args[-2:]))
            while not self.go.wait(0.01):
                if stopped():
                    raise Stopped
            if prompt == "bad":
                raise Failed("broken")
            return {"result": "did " + prompt}
        self.m.sandbox.run = run
        threading.Thread(target=self.agent.loop, daemon=True).start()

    def until(self, fn):
        end = time.time() + 3
        while not fn() and time.time() < end:
            time.sleep(0.01)
        self.assertTrue(fn())

    def results(self):
        return [(e["sender"].split(",")[0], e["content"]) for e in self.store.db.execute("SELECT * FROM events ORDER BY id")]

    def test_limit_and_results(self):
        for i in range(5):
            self.assertEqual(self.call("send", to="agent", text=f"t{i}"), (False, f"agent {i + 1} started"))
        self.until(lambda: len(self.runs) == 3)
        time.sleep(0.05)
        self.assertEqual(len(self.runs), 3)
        self.assertTrue(self.call("send", to="agent", text="more", agent=1)[0], "it is still working")
        self.go.set()
        self.until(lambda: len(self.results()) == 5)
        self.assertIn(("agent 5", "did t4"), self.results())

    def test_continue_and_failure(self):
        self.go.set()
        self.call("send", to="agent", text="bad")
        self.until(lambda: self.results() == [("agent 1", "Failed: broken")] and not self.agent.running)
        self.assertFalse(self.call("send", to="agent", text="again", agent=1)[0])
        self.until(lambda: len(self.results()) == 2)
        (_, _, (new, a)), (_, _, (resume, b)) = self.runs
        self.assertEqual((new, resume, a), ("--session-id", "--resume", b))
        self.assertTrue(self.call("send", to="agent", text="x", agent=9)[0])

    def test_cancel_and_stop(self):
        for i in range(5):
            self.call("send", to="agent", text=f"t{i}")
        self.until(lambda: len(self.runs) == 3)
        self.assertFalse(self.call("cancel_agent", id=1)[0])
        self.until(lambda: len(self.results()) == 1)
        self.assertTrue(self.m.stop())
        self.until(lambda: len(self.results()) == 5)
        self.assertEqual({r for _, r in self.results()}, {"Cancelled by you.", "Stopped by your owner with /stop."})
        self.assertFalse(self.m.stop())

    def test_restart(self):
        self.call("send", to="agent", text="long")
        self.until(lambda: self.runs)
        self.agent.start()
        self.assertIn("Interrupted", self.results()[0][1])


class Several(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for p in (mock.patch.dict(os.environ, GUBSCHI_BRIDGE_DIR=tmp.name), contextlib.redirect_stdout(io.StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def add(self, name, **config):
        store = Store(self.root / name)
        store.save_config({**store.config, **config})

    def test_find(self):
        with self.assertRaises(SystemExit):
            cli.find(None)
        self.add("emma")
        self.assertEqual(cli.find(None).config["name"], "gubschi-emma")
        self.add("otto")
        self.assertEqual(cli.find("otto").config["name"], "gubschi-otto")
        for wrong in (None, "anna", "../emma"):
            with self.assertRaises(SystemExit):
                cli.find(wrong)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["emma", "otto"])

    def test_name_is_asked(self):
        with mock.patch("builtins.input", side_effect=["", "../x", "my bot", "-a", " Emma "]):
            self.assertEqual(cli.find(None, new=True).dir, self.root / "emma")

    def test_bot_is_used_once(self):
        self.add("emma", telegram={"token": "t", "user": 1})
        with mock.patch("getpass.getpass", return_value="t"), mock.patch.object(cli, "pair") as pair, \
                mock.patch("pathlib.Path.home", return_value=self.root), self.assertRaises(SystemExit):
            cli.cmd_setup(cli.find("otto", new=True), None)
        pair.assert_not_called()

    def test_deny_is_separate(self):
        self.add("emma")
        self.add("otto")
        with mock.patch("sys.argv", ["gubschi", "deny", "timer", "otto"]):
            cli.main()
        self.assertEqual([cli.find(n).config["allow"]["timer"] for n in ("emma", "otto")], [True, False])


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
