import math

_BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"


def geohash_cell(lat: float, lng: float, precision: int = 5) -> str:
    lat_range = [-90.0, 90.0]
    lng_range = [-180.0, 180.0]
    bits = [16, 8, 4, 2, 1]
    output = []
    bit = 0
    value = 0
    even = True
    while len(output) < precision:
        interval = lng_range if even else lat_range
        coordinate = lng if even else lat
        midpoint = (interval[0] + interval[1]) / 2
        if coordinate >= midpoint:
            value |= bits[bit]
            interval[0] = midpoint
        else:
            interval[1] = midpoint
        even = not even
        if bit < 4:
            bit += 1
        else:
            output.append(_BASE32[value])
            bit = 0
            value = 0
    return "".join(output)


async def record_demand(redis, lat: float, lng: float) -> float:
    cell = geohash_cell(lat, lng)
    server_time = await redis.time()
    now_ms = int(server_time[0] * 1000 + server_time[1] / 1000)
    key = f"surge:demand:{cell}"
    pipe = redis.pipeline(transaction=True)
    pipe.zadd(key, {str(now_ms): now_ms})
    pipe.zremrangebyscore(key, 0, now_ms - 300_000)
    pipe.expire(key, 360)
    pipe.zcard(key)
    pipe.zcard(f"surge:supply:{cell}")
    demand, supply = (await pipe.execute())[-2:]
    ratio = demand / max(supply, 1)
    return round(min(3.0, max(1.0, 1.0 + math.log1p(ratio) * 0.25)), 2)


async def surge_snapshot(redis, lat: float, lng: float) -> dict:
    cell = geohash_cell(lat, lng)
    demand = await redis.zcard(f"surge:demand:{cell}")
    supply = await redis.zcard(f"surge:supply:{cell}")
    ratio = demand / max(supply, 1)
    return {
        "cell": cell,
        "demand": demand,
        "supply": supply,
        "surge_multiplier": round(min(3.0, max(1.0, 1.0 + math.log1p(ratio) * 0.25)), 2),
    }
