"""A watch that is cancelled ends, also when a change comes in the same moment."""

from __future__ import annotations

import asyncio
from pathlib import Path

from noeta.backends.stores.sqlite import SqliteStore
from noeta.core.client import Client


async def test_a_watch_cancelled_as_its_task_changes_ends(tmp_path: Path) -> None:
    store = SqliteStore(str(tmp_path / "t.db"))
    client = Client(store, poll_interval=30)
    task_id = await client.create("main", "hello")

    async def follow() -> None:
        async for _ in client.watch(task_id):
            pass

    try:
        # Between the change and the watch waking up lie a few turns of the
        # loop; the cancellation comes in each of them once.
        for turns in range(8):
            watching = asyncio.create_task(follow())
            await asyncio.sleep(0.05)
            store._notify([(task_id, "posted")])  # pyright: ignore[reportPrivateUsage]
            for _ in range(turns):
                await asyncio.sleep(0)
            watching.cancel()
            done, _ = await asyncio.wait({watching}, timeout=2)
            assert done, f"it goes on after a cancellation {turns} turns later"
    finally:
        await store.close()
