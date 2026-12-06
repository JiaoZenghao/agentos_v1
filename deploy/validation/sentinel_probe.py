"""Run only inside the temporary Redis Sentinel drill network."""

import asyncio
import os
import time

from agno.os.event_streams import RedisEventStream, get_event_stream
from agno.run.agent import RunContentEvent
from agno.run.cancel import get_cancellation_manager
from agno.run.cancellation_management import RedisRunCancellationManager
from redis import Redis
from redis.exceptions import RedisError

from backend.runtime import app, redis_coordination


async def drill():
    async with app.router.lifespan_context(app):
        events, cancel = get_event_stream(), get_cancellation_manager()
        assert isinstance(events, RedisEventStream)
        assert isinstance(cancel, RedisRunCancellationManager)
        coordination = redis_coordination()
        client = coordination.sync_client
        initial_id = client.info("server")["run_id"]
        run = "sentinel-drill"
        cancel.register_run(run)
        await events.register_run(run)
        first = await events.add_event(run, RunContentEvent(content="before failover"))

        # Confirm the receipt on both replicas before killing the primary.
        # This check controls the input; Redis replication is asynchronous.
        replicated_offset = client.info("replication")["master_repl_offset"]
        deadline = time.monotonic() + 90
        for host in ("replica1", "replica2"):
            replica = Redis(host=host, password=os.environ["REDIS_PASSWORD"])
            while replica.info("replication")["slave_repl_offset"] < replicated_offset:
                if time.monotonic() > deadline:
                    raise TimeoutError("Replicas did not receive the event and cancellation marker")
                await asyncio.sleep(0.2)
        print("READY_TO_STOP_TEST_LEADER", flush=True)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                if (
                    client.info("server")["run_id"] != initial_id
                    and await coordination.async_client.ping()
                ):
                    break
            except RedisError:
                pass
            await asyncio.sleep(0.3)
        else:
            raise TimeoutError("Sentinel did not promote a replica")
        assert "before failover" in (await events.replay(run))[0][1]
        second = await events.add_event(run, RunContentEvent(content="after failover"))
        replay = await events.replay(run, last_event_index=first)
        assert [index for index, _ in replay] == [second]
        assert "after failover" in replay[0][1]
        assert await cancel.acancel_run(run) and cancel.is_cancelled(run)
        print("PASS: elected a new primary, resumed Agno events after cursor and cancelled the run")
        await coordination.async_client.aclose()
        client.close()


asyncio.run(drill())
