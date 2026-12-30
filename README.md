# Gubschi Bridge

Passes messages to a Claude that lives in an isolated container, and Claude's messages back to the outside.

```
 your computer                      │  container
                                    │
 Telegram ⇄ ┐                       │
            ├ Gubschi Bridge  ⇄ ────┼──── Claude ── its files and tools
 Timer    ⇄ ┤                       │
 Agent    ⇄ ┘ ─────────────────────┼──── helpers: more Claudes in the same container
```

- **In:** a message arrives, or a timer is due. The bridge starts `claude -p` in the container with everything that is waiting: each message with its source and files. It is always the same conversation, so Claude knows everything it has received and sent.
- **Out:** Claude has the tool `send` with a destination. The bridge checks whether you allow it and does the sending. Tokens stay on your computer.
- **Helpers:** Claude should finish quickly, because new messages only reach it afterwards. Longer work it sends to `agent`: the bridge starts another Claude for it, and its answer comes back as a message. Claude can continue a helper later, list and cancel them. A helper does not get the tool `send`.

The container comes with a browser. Everything else Claude should be able to do in there (calendar, notes) is not part of this repository.

## Start

You need Linux with Docker (usable without sudo), Python 3.10 or newer, a Claude account and a Telegram bot token from @BotFather.

    ./gubschi setup

This asks for a name, connects the bot, builds the container, logs Claude in and starts a systemd user service called `gubschi-NAME`. To keep it running while you are logged out: `loginctl enable-linger`.

On Telegram, `/new` starts a fresh conversation and `/stop` stops what is running, helpers included. For a timer, just ask: "wake up at 6:30 every day and ...".

You can have several. Run `./gubschi setup` again and choose another name. Each has its own bot, container, home folder, Claude login, settings and service. If you have more than one, add the name to the commands: `./gubschi deny timer emma`, `./gubschi shell emma`.

    ./gubschi status                      permissions, waiting messages, timers, helpers
    ./gubschi deny timer                  forbid sending to a channel, at once. Undo: allow
    ./gubschi build                       rebuild the container, also to update Claude
    ./gubschi browser                     see and use Claude's browser
    ./gubschi shell                       a terminal in the container
    ./gubschi login                       log Claude in again
    journalctl --user -u gubschi-NAME     the log

## Log in to websites

Claude has a Chromium that keeps running. To log in somewhere for it, run `./gubschi browser` and open the link it prints. If you are connected with SSH, it also prints the command for the tunnel that you need on the computer in front of you. End it with Ctrl+C when you are done. The login stays in the container's home folder, until the website ends it.

Claude can then do everything there that you can. `deny` has no effect on it.

## Services

Every executable program in `~/services` of the container is started and kept running, also after a restart. Claude knows this and can add its own, for example to keep a login alive.

## Settings

`~/.gubschi-bridge/NAME/config.json`. Everything you leave out keeps its default, see `gubschi_bridge/store.py`. The most useful ones:

| Setting | What it does |
|---|---|
| `environment` | folder with your own Dockerfile. It starts with `FROM gubschi-bridge` and adds tools |
| `docker_args` | more options for `docker run`, such as `"-v", "/home/you/Shared:/home/claude/shared"`. Replaces the default list |
| `claude_args` | more options for `claude`, such as `"--model", "opus"` |
| `new_session_at` | when the conversation starts fresh every day, or `null` |
| `max_agents` | how many helpers work at the same time, normally 3. More have to wait |
| `timeout_minutes` | when a run is stopped |

After changing `environment` or `docker_args`, run `./gubschi build`. The home folder `/home/claude` is a Docker volume and survives that. Files that your Dockerfile puts there are only copied into it the first time.

## Add a channel

Write a class with `loop` (wait for messages) and `send`, and put it in the list. `gubschi_bridge/channels/__init__.py` shows how, `telegram.py`, `timer.py` and `agent.py` are the examples. A new channel is forbidden for sending until you allow it.

## Limits

- The permissions cover what goes through the bridge. The container has internet access, so whatever you log Claude in to there (websites, or connectors of the Claude account such as Gmail) is not controlled by them.
- Programs that listen only on `127.0.0.1` of your computer are out of reach for Claude. Those that listen on all addresses, and devices in your network, are not.
- A helper that is working cannot receive messages. Claude can cancel it, or continue it with the new information when it is finished.
- Helpers do not get the tool `send`, but they live in the same container as the main Claude. That is an order of work, not a security boundary.
- If a run is interrupted by a restart, Claude gets the message again, with a note to check what is already done. Failed timer and helper messages are tried again after 1, 10 and 60 minutes. Helpers that were working are not restarted; Claude is told and decides. For a failed Telegram message you get the error and can send it again.

- Chromium runs without its own sandbox, because Docker does not allow it. What protects your computer from a malicious website is the container. It does not protect what is inside: the Claude login, other logins and shared folders.

## Tests

    python3 -m unittest tests.test_units   quick
    python3 tests/browser.py               the browser, in a real container
    python3 tests/e2e.py                   with a real container, a stand-in for Telegram and Claude
