"""Bounded crawler I/O, per-source caches, and cooperative cancellation."""
from __future__ import annotations

from collections import OrderedDict,Counter
from concurrent.futures import wait,FIRST_COMPLETED
from contextvars import ContextVar,copy_context
from functools import wraps
import re
import time
import requests

from threading import Lock, RLock
import news_transport
from public_pipeline import canonical_url

_INIT = Lock()


class CrawlDeadline(requests.exceptions.Timeout):
    pass


class CrawlCancelled(RuntimeError):
    pass


_CURRENT=ContextVar('v12_crawl_context',default=None)


class Context:
    def __init__(self,deadline=None,cancel_check=None,gate=None):
        self.gate=gate or news_transport.Gate()
        self.deadline=deadline;self.cancel_check=cancel_check;self.sessions=[];self.stats=Counter()

    def check(self):
        if callable(self.cancel_check) and self.cancel_check():raise CrawlCancelled('Crawler cancelled')
        if self.deadline is not None and time.monotonic()>=self.deadline:raise CrawlDeadline('Source time budget reached')

    def close(self):
        for session in self.sessions:
            try:session.close()
            except Exception:pass


def current():return _CURRENT.get()


def gate_for(session):
    if current() is not None:
        return current().gate
    with _INIT:
        if not isinstance(vars(session).get('_news_gate'), news_transport.Gate):
            session._news_gate = news_transport.Gate()
        return session._news_gate


def acquisition_log(session):
    if current() is None and not hasattr(session,'__dict__'):
        return news_transport.AcquisitionLog()
    return gate_for(session).log


def register(session):
    context=current()
    if context is not None:
        context.sessions.append(session)
        session._crawler_deadline=context.deadline
    return session


def run_scope(func):
    @wraps(func)
    def wrapped(*args,**kwargs):
        callback=kwargs.get('progress_callback')
        context=Context(cancel_check=getattr(callback,'cancel_check',None))
        token=_CURRENT.set(context)
        try:return func(*args,**kwargs)
        finally:context.close();_CURRENT.reset(token)
    return wrapped


def source_scope(timeout):
    def decorate(func):
        @wraps(func)
        def wrapped(*args,**kwargs):
            parent=current();deadline=time.monotonic()+float(timeout())
            if parent and parent.deadline is not None:deadline=min(deadline,parent.deadline)
            context=Context(deadline,getattr(parent,'cancel_check',None),getattr(parent,'gate',None));token=_CURRENT.set(context)
            try:
                result=func(*args,**kwargs)
                if isinstance(result,tuple) and result and hasattr(result[0],'request_count'):
                    result[0].request_count=context.stats['requests']
                    result[0].request_cache_hits=context.stats['cache_hits']
                    if time.monotonic()>=deadline and not result[1] and result[0].status in ('error','public_no_recent_articles','unsupported'):
                        result[0].status='timeout'
                        result[0].note='source time budget reached; '+result[0].note
                return result
            finally:context.close();_CURRENT.reset(token)
        return wrapped
    return decorate


def submit(executor,func,*args,**kwargs):
    context=copy_context()
    return executor.submit(context.run,func,*args,**kwargs)


def completed(futures):
    pending=set(futures)
    while pending:
        context=current()
        if context:context.check()
        done,pending=wait(pending,timeout=.25,return_when=FIRST_COMPLETED)
        yield from done


def fetch_response(session,url,timeout=20,max_bytes=6*1024*1024):
    context=current()
    gate = gate_for(session)
    deadline = getattr(session, '_crawler_deadline', None)
    end = time.monotonic() + float(timeout)
    if deadline is not None:
        end = min(end,deadline)

    def remaining():
        return end - time.monotonic()

    def check():
        if context:
            context.check()
        if remaining() <= 0:
            raise CrawlDeadline("Source time budget reached")

    check()
    with _INIT:
        lock=vars(session).setdefault('_response_lock',RLock())
        cache=vars(session).setdefault('_crawler_response_cache',OrderedDict())
    while not lock.acquire(timeout=.15):
        check()
    try:
        check()
        key=(canonical_url(url),int(max_bytes))
        if key in cache:
            if context:context.stats['cache_hits']+=1
            gate.log.count("cache_hits")
            cache.move_to_end(key)
            return cache[key]
        if context:context.stats['requests']+=1
        try:
            if isinstance(session,requests.Session):
                response=gate.fetch(session,url,max_bytes=max_bytes,check=check,remaining=remaining,
                                    timed_out=CrawlDeadline)
            else:
                # In-memory adapters have no network transport. Keep the same streaming limit.
                response=session.get(url,timeout=remaining(),allow_redirects=False,stream=True)
                raw=bytearray()
                try:
                    for chunk in response.iter_content(chunk_size=32768):
                        check()
                        if len(raw)+len(chunk)>max_bytes:
                            raise requests.RequestException("Page exceeds response size limit")
                        raw.extend(chunk)
                    response._content=bytes(raw)
                    response._content_consumed=True
                finally:
                    response.close()
        except news_transport.Deferred as exc:
            gate.log.count(exc.reason)
            if context:
                context.stats[exc.reason]+=1
            raise
        if response.status_code==200:
            cache[key]=response
            while len(cache)>12 or sum(len(r.content) for r in cache.values())>8*1024*1024:
                cache.popitem(last=False)
        return response
    finally:
        lock.release()
