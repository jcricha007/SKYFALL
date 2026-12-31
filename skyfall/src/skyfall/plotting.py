"""Bound Tk work by visible pixels. Keep full source rows for recording and review."""
from __future__ import annotations

from collections import deque
import math
import time


def envelope(rows, width, columns):
    """Take both extrema per bucket per signal in original time order."""
    import numpy as np
    data = np.asarray(rows, dtype=float)
    n = len(data)
    if not n:
        return data
    buckets = max(1, int(width)//(2*len(columns)))
    if n <= buckets*2*len(columns)+2:
        return data
    stride = math.ceil(n/buckets)
    starts = np.arange(0, n, stride)
    # Repeat the last sample to pad only the final incomplete bucket.
    where = [np.array([0, n-1])]
    for col in columns:
        chunks = np.pad(data[:,col], (0, len(starts)*stride-n), mode="edge").reshape(-1, stride)
        where.extend((starts+chunks.argmin(axis=1), starts+chunks.argmax(axis=1)))
    return data[np.unique(np.concatenate(where))]


class NumericHistory:
    """Reuse a contiguous prefix across appends and rolling history eviction."""
    def __init__(self):
        self.rows = []
        self.data = None

    def update(self, rows):
        import numpy as np
        if self.rows == rows:
            return self.data
        count = 0
        start = 0
        if self.rows and rows:
            try:
                start = self.rows.index(rows[0])
                size = min(len(self.rows)-start, len(rows))
                if self.rows[start:start+size] == rows[:size]:
                    count = size
            except ValueError:
                pass
        if not count:
            self.data = np.array(list(zip(*rows)), dtype=float).T.copy()
        else:
            data = np.empty((len(rows), len(rows[0])))
            data[:count] = self.data[start:start+count]
            if len(rows)>count:
                data[count:] = rows[count:]
            self.data = data
        self.rows = list(rows)
        return self.data


class CanvasLayer:
    def __init__(self, canvas):
        self.canvas = canvas
        self.items = {}
        self.used = set()

    def put(self, tag, shape, *points, **style):
        self.used.add(tag)
        last = self.items.get(tag)
        if last:
            item, previous, old_points = last
            if old_points != points:
                self.canvas.coords(item, *points)
            if style != previous:
                self.canvas.itemconfigure(item, **style)
        else:
            item = getattr(self.canvas, "create_"+shape)(*points, **style)
        self.items[tag] = item, style, points

    def finish(self):
        for tag in self.items.keys()-self.used:
            self.canvas.delete(self.items.pop(tag)[0])
        self.used.clear()


class DesktopStats:
    def __init__(self):
        self.draws = deque(maxlen=10000)
        self.polls = deque(maxlen=36000)
        self.gaps = deque(maxlen=10000)
        self.hidden_skips = self.queue_peak = 0
        self.last_poll = self.last_tick = None

    def tick(self, depth):
        now = time.perf_counter()
        self.queue_peak = max(depth, self.queue_peak)
        if self.last_tick is not None:
            self.gaps.append((now-self.last_tick)*1000)
        self.last_tick = now

    def poll(self):
        now = time.perf_counter()
        if self.last_poll is not None:
            self.polls.append((now-self.last_poll)*1000)
        self.last_poll = now

    def report(self):
        def stats(values):
            seq = sorted(values)
            return dict(n=len(seq), p95=seq[math.ceil(.95*len(seq))-1], max=seq[-1]) if seq else dict(n=0)
        return dict(draw_ms=stats(self.draws), input_poll_ms=stats(self.polls),
                    tick_interval_ms=stats(self.gaps), hidden_skips=self.hidden_skips,
                    peak_queue=self.queue_peak)
