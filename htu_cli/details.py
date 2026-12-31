"""按教学班增量预读日历。跨次读取以磁盘文件为准。"""

import re
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, Lock, Thread, current_thread

from .calendar import State
from .detail_cache import DetailCache
from .transport import BACKOFF, DETAIL_LIMIT, ClientError, DetailCancelled, DetailRequest


class _Download:
    def __init__(self, background):
        self.background = background
        self.request = DetailRequest()
        self.result = Future()
        self.ready = Event()

    def cancel(self):
        self.request.cancel()
        # 共享下载的前台无需等到后台网络调用返回。
        self.ready.set()


class Details:
    def __init__(self, session, fetch, available, *, term, demo=False, root=None):
        self.session = session
        self.cache = DetailCache(session, term=term, demo=demo, root=root)
        self._fetch = fetch
        self._available = available
        self.interval = 2.0
        self.backoff = (0, 0) if demo else BACKOFF
        self._stop = Event()
        self._lock = Lock()
        self._loading = {}
        self._caller = ContextVar("detail_stop", default=None)
        self._active = {}
        self._attempted = set()
        self._worker = None
        self._scheduled = False
        self._scanned = False
        self._pages = None
        self._pending = {}
        self._versions = {}
        self._finished = {}
        self.paused = False
        self.foreground = False
        self.monitoring = False
        self.done = self.failed = self.total = 0
        self.error = ""
        self.on_error = None

    def stop(self):
        self._stop.set()
        with self._lock:
            for job in self._loading.values():
                job.cancel()
        # 休眠中的预读立即结束。服务器仍在处理时不阻塞窗口退出。
        if self.running and self._worker is not current_thread():
            self._worker.join(timeout=0.05)

    @contextmanager
    def cancellable(self, stop: Event):
        """让同一次点击触发的一个或多个资料读取共用取消标志。"""
        token = self._caller.set(stop)
        try:
            self._check()
            yield
            self._check()
        finally:
            self._caller.reset(token)

    def cancel(self, stop: Event):
        stop.set()
        with self._lock:
            job = self._active.get(stop)
            if job is not None:
                job.cancel()

    def interrupt_background(self):
        """为选退课、监控让出发送通道，保留用户已接管的资料和磁盘缓存。"""
        with self._lock:
            for job in self._loading.values():
                if job.background:
                    job.cancel()

    @property
    def stopped(self):
        return self._stop.is_set() or self.session.halted

    @property
    def running(self):
        return self._worker is not None and self._worker.is_alive()

    def _check(self):
        stop = self._caller.get()
        if stop is not None and stop.is_set():
            raise DetailCancelled("已停止读取课程资料。")
        if self.stopped:
            raise ClientError("会话已结束，停止获取课程资料。")

    def _wait(self, seconds, *, job=None):
        if job is None:
            self._stop.wait(seconds)
        else:
            job.request.stopped.wait(seconds)
            job.request.check()
        self._check()

    def _slot(self):
        self._wait(self.interval)
        self._idle()

    def _idle(self, job=None):
        while job is None or job.background:
            if self.error:
                raise ClientError(self.error)
            if not (self.paused or self.foreground or self.monitoring):
                break
            self._wait(0.1, job=job)

    def read(self, kind, key, *, background=False, version=None):
        """同一教学日历只允许一个下载者。命中空表时同样直接返回。"""
        if kind != "jxrl":
            raise ClientError("未知资料类型。")
        stop = self._caller.get()
        pair = (kind, key)
        with self._lock:
            self._check()
            if version is not None and self._versions.get(key) != version:
                raise DetailCancelled("课程安排已变化。")
            job = self._loading.get(pair)
            owner = job is None or job.request.stopped.is_set()
            if owner:
                self._loading[pair] = job = _Download(background)
            elif not background:
                job.background = False
                if self.session.network is not None:
                    self.session.network.attach_calendar(job.request)
            if stop is not None:
                self._active[stop] = job
        try:
            if owner:
                try:
                    value, saved = self._read_one(pair, job)
                    job.result.set_result((value, saved))
                except BaseException as exc:
                    job.result.set_exception(exc)
                    raise
                finally:
                    job.ready.set()
            else:
                job.ready.wait()
                job.request.check()
                value, saved = job.result.result()
            self._check()
            job.request.check()
            return None if background and not saved else value
        finally:
            with self._lock:
                if stop is not None:
                    self._active.pop(stop, None)
                # 用户取消后可立即重新打开同一项，迟到的线程不能删除新任务。
                if owner and self._loading.get(pair) is job:
                    del self._loading[pair]

    def _read_one(self, pair, job):
        kind, key = pair
        self._check()
        cached = self.cache.get(kind, key)
        if cached is not None:
            return cached, True
        with self._lock:
            job.request.check()
            if job.background and pair in self._attempted:
                return None, False
            self._attempted.add(pair)
        for attempt, delay in enumerate((0, *self.backoff)):
            self._wait(delay, job=job)
            self._idle(job)
            job.request.check()
            try:
                value = self._fetch(key, detail=job.request)
            except ClientError:
                job.request.check()
                if self.stopped or attempt == len(self.backoff):
                    raise
                continue
            self._check()
            job.request.check()
            if not value.empty_grid and value.state != State.COMPLETE:
                if value.state in (State.FAILED, State.UNKNOWN) and attempt < len(self.backoff):
                    continue
                # 只有明确返回的静态空数组可保存为空表，解析异常不能当作空表。
                return value, False
            # 与重新绑定排课互斥，迟到的旧响应不能盖掉新日历。
            with self._lock:
                job.request.check()
                saved = self.cache.put(kind, key, value)
                if saved and self._finished.get(key):
                    self._finished[key] = False
                    self.failed -= 1
                return value, saved

    def start(self, page=None, *, full=True, fresh=True):
        """首次全量入口可接着读后续页。刷新或搜索只登记已取得的教学班。"""
        with self._lock:
            if self.stopped or self.error:
                return
            if page is not None:
                self._enqueue(page, fresh)
            if full and not self._scanned:
                self._scanned = True
                if page is None:
                    self._pages = (1, 1)
                elif page.total > 150 and len(page.rows) == 150:
                    self._pages = (2, (page.total + 149) // 150)
            if self._scheduled or not (self._pending or self._pages):
                return
            self._scheduled = True
            self._worker = Thread(target=self._run, name="htu-details", daemon=True)
            self._worker.start()

    def _enqueue(self, page, fresh):
        """同一学期、任务号仅占一个进度名额。排课变化时替换原任务。"""
        seen = set()
        for row in page.rows:
            raw = row.get("kcrwdm")
            if type(raw) not in (str, int):
                continue
            key = str(raw)
            if (key in seen or not re.fullmatch(r"[a-zA-Z0-9_-]{1,31}", key)
                    or self.session.contains_cookie_value(key)):
                continue
            seen.add(key)
            changed = self.cache.bind_calendar(key, row, fresh=fresh)
            if key in self._versions and not changed:
                continue
            if changed:
                job = self._loading.get(("jxrl", key))
                if job is not None:
                    job.cancel()
                self._attempted.discard(("jxrl", key))
                if key in self._finished:
                    self.failed -= int(self._finished.pop(key))
                    self.done -= 1
            self._versions[key] = self._versions.get(key, 0) + 1
            self._pending[key] = self._versions[key]
        self.total = len(self._versions)

    def _read_pages(self, number, last):
        while number <= last:
            self._slot()
            page = self._available(page=number)
            with self._lock:
                before = self.total
                self._enqueue(page, fresh=True)
                if self.total == before or len(page.rows) < 150:
                    break
            last = min(last, (page.total + 149) // 150) if number > 1 else (page.total + 149) // 150
            number += 1

    def _run(self):
        try:
            while True:
                with self._lock:
                    if self.stopped or self.error or not (self._pending or self._pages):
                        # 和 start 共用锁，防止最后一项刚完成时错过新任务。
                        self._scheduled = False
                        return
                    pages, self._pages = self._pages, None
                if pages:
                    self._read_pages(*pages)
                # 各通道独立限速，刷新和搜索向同一队列追加任务。
                workers = [Thread(target=self._consume, daemon=True, name=f"htu-prefetch-{i}")
                           for i in range(min(DETAIL_LIMIT, len(self._pending)))]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join()
        except Exception as exc:
            self._abort(exc)

    def _consume(self):
        try:
            while True:
                self._check()
                with self._lock:
                    if self.error or not self._pending:
                        return
                    key = next(iter(self._pending))
                    version = self._pending.pop(key)
                    cached = self.cache.get("jxrl", key, adopt=True) is not None
                failed = False
                if not cached:
                    self._slot()
                    try:
                        failed = self.read("jxrl", key, background=True, version=version) is None
                    except ClientError as exc:
                        if self.stopped:
                            raise
                        if self.on_error:
                            self.on_error("preload", exc)
                        failed = True
                with self._lock:
                    if self._versions[key] == version:
                        self._finished[key] = failed
                        self.done += 1
                        self.failed += int(failed)
        except Exception as exc:
            self._abort(exc)

    def _abort(self, exc):
        """限流、证书错误或会话终止时一起停止，不能让另一条通道继续发送。"""
        with self._lock:
            if self._stop.is_set() or self.error:
                return
            if self.on_error:
                self.on_error("preload", exc)
            self.error = (str(exc) if isinstance(exc, ClientError)
                          else "后台资料读取中断，请手动查看所需课程。")
            # 仅预读清单失败时，仍允许用户手动查询指定课程，或使用已缓存的资料。
            if self.session.halted:
                self._stop.set()
            for job in self._loading.values():
                if self.session.halted or job.background:
                    job.cancel()
