"""Where shipped code hands its model calls to the v2 gateway.

Two levels of context, both ContextVars (so they follow asyncio tasks):

- **Run level**: `hook.use(gateway)`, set once at the top of every task the v2 pipeline starts.
  `hook.active()` returns it. Outside a v2 run it is None and every shipped call site keeps
  its exact old behaviour.
- **Step level**: `hook.scope(...)` / `hook.scoped(...)`, saying what the next calls are for
  (purpose, registry step, version, try) and where to record them (`sink`). The gateway raises
  `ScopeMissing` if it is called while a run is active but no step scope is set, so a call can
  never be made unrecorded.

Each shipped call site keeps its own retry loop, timeout and semaphore and swaps only the
transport line inside the loop:

    gw = hook.active()
    for attempt in range(N):                      # the site's own retry policy
        try:
            data = await (gw.chat_json(...) if gw else <shipped client call>)
        except hook.NoRetry:
            raise                                 # no recording / no scope / no route: retrying can't help
        except Exception:
            ...                                   # the site's own handling, as today

`asyncio.gather` copies the context when it wraps a coroutine in a task, not when the coroutine
object is created, so set a step scope INSIDE the coroutine: `gather(hook.scoped(...), ...)`, never
`with hook.scope(...): coro = f()` followed by `gather(coro)`.

This module imports nothing from the backend, so any module can import it without cycles.
"""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

T = TypeVar("T")


class ModelGateway(Protocol):
    async def chat_json(self, messages: list[dict], *, timeout: float | None = None,
                        model_hint: str = "flash") -> dict:
        """One chat call, one attempt. messages: OpenAI chat messages (images as data URLs).
        Returns the parsed JSON reply; raises on a transport error or an unparsable reply
        (the call site's retry loop decides what to do). model_hint is the shipped model name
        ("flash" | "pro"); routing uses the step scope, the hint is only recorded."""
        ...

    async def image_edit(self, images: list[tuple[str, Any]], prompt: str, *, size: str,
                         background: str | None = None, timeout: float | None = None) -> Any:
        """One image-edit call. images: (name, PIL.Image) pairs. A live call may retry inside the SDK
        (models.json params.max_retries: 2 for picture/compose, 0 for layers, which has its own loop).
        background: "transparent" for cut-outs. Returns a PIL.Image."""
        ...


# Something every gateway call is handed: the finished ModelCall (schema.ModelCall) to store on its step.
CallSink = Callable[[Any], Awaitable[None]]


class NoRetry(Exception):
    """A gateway error that retrying cannot fix. Call sites re-raise it before their generic except."""


class ScopeMissing(NoRetry):
    """A model call was made inside a v2 run with no step scope set (a pipeline bug)."""


class ReplayMiss(NoRetry):
    """Replay has no recorded answer for this call (e.g. a picture the recording never made)."""


class RouteMissing(NoRetry):
    """models.json has no model for this step and call kind (chat | image)."""


@dataclass(frozen=True)
class Scope:
    purpose: str  # one of schema.PURPOSES, e.g. "compose"
    step: str  # registry step that picks the model: director | copy | picture | compose | layers | review
    sink: CallSink  # where the gateway records the finished call
    version: int | None = None  # 0-based version index
    attempt: int | None = None  # try n (1-based)
    note: str = ""  # replay stamp text: what changed in this try, e.g. "background → background_template-09"


_gateway: ContextVar[ModelGateway | None] = ContextVar("makeit_gateway", default=None)
_scope: ContextVar[Scope | None] = ContextVar("makeit_scope", default=None)


def active() -> ModelGateway | None:
    """The run's gateway, or None outside a v2 run (shipped behaviour)."""
    return _gateway.get()


def current() -> Scope | None:
    """The step scope the next call belongs to, or None."""
    return _scope.get()


@contextmanager
def use(gateway: ModelGateway) -> Iterator[ModelGateway]:
    """Route every model call made in this context (and tasks started from it) to `gateway`."""
    token = _gateway.set(gateway)
    try:
        yield gateway
    finally:
        _gateway.reset(token)


@contextmanager
def scope(purpose: str, step: str, sink: CallSink, *, version: int | None = None,
          attempt: int | None = None, note: str = "") -> Iterator[Scope]:
    """Say what the calls made in this block are for. Nested scopes replace the outer one."""
    entered = Scope(purpose, step, sink, version, attempt, note)
    token = _scope.set(entered)
    try:
        yield entered
    finally:
        _scope.reset(token)


async def scoped(purpose: str, step: str, sink: CallSink, fn: Callable[..., Awaitable[T]], *args: Any,
                 version: int | None = None, attempt: int | None = None, note: str = "", **kwargs: Any) -> T:
    """`await fn(*args, **kwargs)` inside a step scope. Safe to pass straight to asyncio.gather."""
    with scope(purpose, step, sink, version=version, attempt=attempt, note=note):
        return await fn(*args, **kwargs)
