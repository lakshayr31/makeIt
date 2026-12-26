"""Choose the gateway and trailing steps for live and replayed runs."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import breaker
import config
from v2.gateway import Gateway
from v2.hook import ModelGateway
from v2.ports import RunStorePort
from v2.registry import Registry
from v2.replay import Recording, ReplayProvider, replay_layers, replay_review
from v2.schema import Review, RunRecord, VersionPlan
from v2.shipped import breaker_plan


@dataclass
class Toolkit:
    gateway: ModelGateway
    split: Callable[[str, VersionPlan, int], Awaitable[dict | None]]
    review: Callable[[str, int], Awaitable[Review | None]]
    recording: Recording | None = None


async def _live_split(design_id: str, vp: VersionPlan, slot: int) -> dict:
    return await asyncio.wait_for(breaker.split(design_id, breaker_plan(vp)), 120)


async def _live_review(design_id: str, slot: int) -> Review:
    from jobs import REVIEW_TIMEOUT, escalate, review_flat

    path = config.GENERATED_DIR / "ads" / f"{design_id}.png"
    _, _, checked, _ = await asyncio.wait_for(review_flat(path), REVIEW_TIMEOUT)
    found = escalate([f for f in checked if f.get("verified") == "true"])
    return Review(issues=[f["message"] for f in found if f["tier"] == "issue"],
                  suggestions=[f["message"] for f in found if f["tier"] == "suggestion"])


def make_toolkit(run: RunRecord, store: RunStorePort) -> Toolkit:
    registry = Registry.shared()
    sink = store.artifacts(run.id)
    if run.settings.replay is None:
        return Toolkit(Gateway(registry, run.settings, sink), _live_split, _live_review)

    recording = Recording(run.settings.replay)

    async def split(design_id: str, vp: VersionPlan, slot: int) -> dict | None:
        return await asyncio.to_thread(replay_layers, recording, slot, design_id)

    async def review(design_id: str, slot: int) -> Review | None:
        return await asyncio.to_thread(replay_review, recording, slot)

    gateway = Gateway(registry, run.settings, sink, ReplayProvider(recording))
    return Toolkit(gateway, split, review, recording)
