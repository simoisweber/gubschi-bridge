# Claude Manager

Passes messages to a Claude that lives in an isolated container, and Claude's messages back to the outside.

```
 your computer                      │  container
                                    │
 Telegram ⇄ ┐                       │
            ├ Claude Manager  ⇄ ────┼──── Claude ── its files and tools
 Timer    ⇄ ┘                       │
```

- **In:** a message arrives, or a timer is due. The manager starts `claude -p` in the container with the message, its source and its files. There is one queue and one conversation, so Claude knows everything it has received and sent.
- **Out:** Claude has the tool `send` with a destination. The manager checks whether you allow it and does the sending. Tokens stay on your computer.

What Claude can do inside its container (browser, calendar, notes) is not part of this repository.

## Start

You need Linux with Docker (usable without sudo), Python 3.10 or newer, a Claude account and a Telegram bot token from @BotFather.

    ./claude-manager setup

This connects the bot, builds the container, logs Claude in and starts a systemd user service. To keep it running while you are logged out: `loginctl enable-linger`.

On Telegram, `/new` starts a fresh conversation and `/stop` stops what is running. For a timer, just ask: "wake up at 6:30 every day and ...".

    ./claude-manager status               permissions, waiting messages, timers
    ./claude-manager deny timer           forbid sending to a channel, at once. Undo: allow
    ./claude-manager build                rebuild the container, also to update Claude
    ./claude-manager shell                a terminal in the container
    ./claude-manager login                log Claude in again
    journalctl --user -u claude-manager   the log

## Settings

`~/.claude-manager/config.json`. Everything you leave out keeps its default, see `claude_manager/store.py`. The most useful ones:

| Setting | What it does |
|---|---|
| `environment` | folder with your own Dockerfile. It starts with `FROM claude-manager` and adds tools |
| `docker_args` | more options for `docker run`, such as `"-v", "/home/you/Shared:/home/claude/shared"`. Replaces the default list |
| `claude_args` | more options for `claude`, such as `"--model", "opus"` |
| `new_session_at` | when the conversation starts fresh every day, or `null` |
| `timeout_minutes` | when a run is stopped |

After changing `environment` or `docker_args`, run `./claude-manager build`. The home folder `/home/claude` is a Docker volume and survives that. Files that your Dockerfile puts there are only copied into it the first time.

## Add a channel

Write a class with `loop` (wait for messages) and `send`, and put it in the list. `claude_manager/channels/__init__.py` shows how, `telegram.py` and `timer.py` are the examples. A new channel is forbidden for sending until you allow it.

## Limits

- The permissions cover what goes through the manager. The container has internet access, so whatever you log Claude in to there (websites, or connectors of the Claude account such as Gmail) is not controlled by them.
- Programs that listen only on `127.0.0.1` of your computer are out of reach for Claude. Those that listen on all addresses, and devices in your network, are not.
- If a run is interrupted by a restart, Claude gets the message again, with a note to check what is already done. Failed timer messages are tried again after 1, 10 and 60 minutes. For a failed Telegram message you get the error and can send it again.

## Tests

    python3 -m unittest tests.test_units   quick
    python3 tests/e2e.py                   with a real container, a stand-in for Telegram and Claude
