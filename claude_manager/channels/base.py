class Channel:
    name = about = ""
    options = {}          # more parameters of send(), as JSON schema properties
    conversation = False  # someone is waiting for an answer: Claude's final answer goes back, and errors are reported at once

    def __init__(self, manager):
        self.manager, self.store = manager, manager.store

    def active(self):
        return True

    def loop(self):
        """May raise. It is then started again."""
        raise NotImplementedError

    def send(self, text, files):
        """Returns what Claude should know, or None."""
        raise NotImplementedError

    def busy(self):
        """Called every few seconds while Claude works on a message of this channel."""

    def tools(self):
        """More tools for Claude, if send() is not enough. Name -> (description, properties, function). All are required."""
        return {}
