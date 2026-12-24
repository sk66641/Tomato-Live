import json
import time
from collections.abc import AsyncIterator


async def tracking_events(redis, order_id: str, snapshot: dict) -> AsyncIterator[str]:
    pubsub = redis.pubsub()
    await pubsub.subscribe(f"order:{order_id}:track")
    last_heartbeat = time.monotonic()
    try:
        yield f"event: snapshot\ndata: {json.dumps(snapshot)}\n\n"
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message and message["type"] == "message":
                payload = json.loads(message["data"])
                event = payload.pop("event", "status_update")
                yield f"event: {event}\ndata: {json.dumps(payload)}\n\n"
            elif time.monotonic() - last_heartbeat >= 15:
                yield ": keepalive\n\n"
                last_heartbeat = time.monotonic()
    finally:
        await pubsub.unsubscribe(f"order:{order_id}:track")
        await pubsub.aclose()
