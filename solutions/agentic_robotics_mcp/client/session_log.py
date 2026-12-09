"""Per-session JSONL log for the desktop client; --debug adds detail and console echo."""

import json
import os
from datetime import datetime
from pathlib import Path

DEFAULT_DIRECTORY = Path(__file__).resolve().parent.parent / "logs"


class NullLog:
    """Default for callers that do not log, so no call site needs a branch."""

    debug = False
    path = None

    def log(self, kind, **fields):
        pass

    def trace(self, kind, **fields):
        pass

    def close(self):
        pass


class SessionLog:
    """One file per run, named so that plain sorting is chronological."""

    def __init__(self, debug=False, directory=None, name="chat", echo=print):
        self.debug = debug
        self.echo = echo
        directory = Path(directory or os.getenv("BRIDGE_LOG_DIR") or DEFAULT_DIRECTORY)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"{datetime.now():%Y-%m-%dT%H-%M-%S}-{name}.jsonl"
        self.file = self.path.open("a", encoding="utf-8")

    def log(self, kind, **fields):
        """Always recorded, and shown on the terminal when the operator asked for debug."""
        record = self._write(kind, fields)
        if self.debug:
            self.echo(json.dumps(record, indent=2, default=str))

    def trace(self, kind, **fields):
        """Request bodies and raw stream deltas: too noisy to keep outside debug runs."""
        if self.debug:
            self._write(kind, fields)

    def _write(self, kind, fields):
        record = {"ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                  "event": kind, **fields}
        # Flush every line: a killed client must still leave a usable log behind.
        self.file.write(json.dumps(record, default=str) + "\n")
        self.file.flush()
        return record

    def close(self):
        self.file.close()
