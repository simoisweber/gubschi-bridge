"""Where messages come from and where Claude can send some. To add a channel, write a class like this and put it in the list:

    class Example(Channel):
        name = "example"                    # source and destination that Claude sees
        about = "what sending does"         # for Claude

        def active(self): ...               # is it set up? Its settings are store.config["example"]
        def loop(self): ...                 # wait for messages and pass each one on with self.bridge.submit(...)
        def send(self, text, files): ...    # files: pairs of name and bytes

Then allow it with `./gubschi allow example NAME`.
"""
from .agent import Agent
from .telegram import Telegram
from .timer import Timer

CHANNELS = [Telegram, Timer, Agent]
