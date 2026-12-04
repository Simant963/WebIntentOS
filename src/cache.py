import json
import time
from collections import OrderedDict
from hashlib import sha256
from itertools import islice
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry


class ReadCache:
    CAPACITY = 128
    PROBE_INTERVAL = 5

    def __init__(self, url, database_path):
        self.client = Redis.from_url(
            url, decode_responses=True, socket_connect_timeout=0.2,
            socket_timeout=0.2, retry=Retry(NoBackoff(), 0),
        ) if url and url.lower() != "off" else None
        identity = sha256(str(Path(database_path).resolve()).encode()).hexdigest()[:20]
        self.prefix = f"webintentos:v1:{identity}"
        self.entries = OrderedDict()
        self.lock = Lock()
        self.jobs = Queue(maxsize=self.CAPACITY)
        self.stopped = Event()
        self.connected = False
        if self.client is not None:
            self.worker = Thread(target=self._sync, name="redis-read-cache", daemon=True)
            self.worker.start()

    def fetch(self, key, ttl, load):
        if self.client is None:
            return load()
        name = f"{self.prefix}:{key}"
        with self.lock:
            cached = self.entries.pop(name, None)
            if cached is not None and cached[0] > time.monotonic():
                self.entries[name] = cached
                return cached[1]
        value = load()
        if value is not None:
            expiry = time.monotonic() + ttl
            self._remember(name, expiry, value)
            try:
                self.jobs.put_nowait((name, expiry, value))
            except Full:
                pass
        return value

    def _remember(self, name, expiry, value, *, replace=True):
        with self.lock:
            if not replace and self.entries.get(name, (0,))[0] > time.monotonic():
                return
            self.entries[name] = (expiry, value)
            self.entries.move_to_end(name)
            if len(self.entries) > self.CAPACITY:
                self.entries.popitem(last=False)

    def _warm(self):
        names = list(islice(self.client.scan_iter(match=f"{self.prefix}:*", count=self.CAPACITY), self.CAPACITY))
        if not names:
            return
        with self.client.pipeline(transaction=False) as pipe:
            for name in names:
                pipe.get(name).pttl(name)
            rows = pipe.execute()
        for name, value, ttl in zip(names, rows[::2], rows[1::2]):
            if value is not None and ttl > 0:
                try:
                    data = json.loads(value)
                except ValueError:
                    continue
                self._remember(name, time.monotonic() + ttl / 1000, data, replace=False)

    def _sync(self):
        probe_at = 0
        while not self.stopped.is_set():
            now = time.monotonic()
            if now >= probe_at:
                try:
                    self.client.ping()
                    if not self.connected:
                        self._warm()
                    self.connected = True
                except RedisError:
                    self.connected = False
                probe_at = time.monotonic() + self.PROBE_INTERVAL

            try:
                job = self.jobs.get(timeout=max(0, probe_at - time.monotonic()))
            except Empty:
                continue
            if job is None:
                break
            name, expiry, value = job
            ttl_ms = int((expiry - time.monotonic()) * 1000)
            if self.connected and ttl_ms > 0:
                try:
                    self.client.set(name, json.dumps(value), px=ttl_ms)
                except RedisError:
                    self.connected = False

    def status(self):
        if self.client is None:
            return "disabled"
        return "redis" if self.connected else "unavailable"

    def close(self):
        if self.client is not None:
            self.stopped.set()
            try:
                self.jobs.put_nowait(None)
            except Full:
                pass
            self.worker.join(timeout=0.5)
            if not self.worker.is_alive():
                self.client.close()
