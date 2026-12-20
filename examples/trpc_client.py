"""Call a tRPC procedure whose router uses the superjson transformer.

tRPC (v10/v11) with `transformer: superjson` wraps inputs and outputs in
superjson payloads. This script builds the request for a query and reads a
response, without a network call, so it runs anywhere:

    python examples/trpc_client.py
"""

from __future__ import annotations

import json
import urllib.parse
from datetime import datetime, timezone

import pysuperjson

# GET /api/trpc/post.list?input=... : the input is a superjson payload.
query_input = {"since": datetime(2026, 12, 1, tzinfo=timezone.utc), "tags": {"python", "trpc"}}
url = "/api/trpc/post.list?input=" + urllib.parse.quote(pysuperjson.json_dumps(pysuperjson.serialize(query_input)))
print("request:", url)

# The server answers {"result": {"data": <superjson payload>}}.
response_body = """{"result":{"data":{"json":[{"id":"12345678901234567890","title":"Hi",
"createdAt":"2026-12-02T10:00:00.000Z","views":"NaN"}],"meta":{"values":{"0.id":["bigint"],
"0.createdAt":["Date"],"0.views":["number"]},"v":1}}}}"""
posts = pysuperjson.deserialize(json.loads(response_body)["result"]["data"])
for post in posts:
    print(post["title"], post["id"] + 1, post["createdAt"].isoformat(), post["views"])
