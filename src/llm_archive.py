"""按 UTC 日期归档一次模型调用的请求和结果。"""
import base64
import json
import os
import time
from datetime import datetime, timezone
from http.client import IncompleteRead
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError
from uuid import uuid4


_write_lock = Lock()


class ArchivedCall:
    def __init__(self, agent, payload):
        self.agent = agent
        self.payload = payload
        self.path = None
        self.status = None
        self.raw = None

    def __enter__(self):
        directory = os.environ.get("LLM_ARCHIVE_DIR")
        if directory:
            folder = Path(directory)
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            now = datetime.now(timezone.utc)
            self.path = folder / f"{now:%Y-%m-%d}.jsonl"
            self.call_id = uuid4().hex
            self.write("request", payload=self.payload)
        self.started = time.perf_counter()
        return self

    def fetch(self, opener, request, timeout, max_bytes=None):
        try:
            response = opener(request, timeout=timeout)
        except HTTPError as error:
            self.status = error.code
            if self.path:
                with error:
                    self.raw = error.read()
            raise
        with response:
            self.status = getattr(response, "status", 200)
            try:
                # Enabled archives keep even an oversized reply rejected by the caller.
                if self.path or max_bytes is None:
                    self.raw = response.read()
                else:
                    self.raw = response.read(max_bytes + 1)
            except IncompleteRead as error:
                self.raw = error.partial
                raise
            return self.raw

    def __exit__(self, exc_type, exc, traceback):
        if self.path:
            fields = {"http_status": self.status,
                      "elapsed_ms": round((time.perf_counter() - self.started) * 1000),
                      "error": getattr(exc, "code", exc_type.__name__) if exc_type else None,
                      "raw_response": None}
            if self.raw is not None:
                try:
                    fields["raw_response"] = self.raw.decode("utf-8")
                except UnicodeDecodeError:
                    fields["raw_response_base64"] = base64.b64encode(self.raw).decode("ascii")
            self.write("result", **fields)

    def write(self, event, **fields):
        record = {"at": datetime.now(timezone.utc).isoformat(), "call_id": self.call_id,
                  "agent": self.agent, "event": event, **fields}
        line = json.dumps(record, ensure_ascii=False).encode("utf-8", "backslashreplace") + b"\n"
        with _write_lock:
            fd = os.open(self.path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "ab", buffering=0) as file:
                if os.name == "posix":
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX)
                remaining = memoryview(line)
                while remaining:
                    remaining = remaining[file.write(remaining):]
                os.fsync(fd)
