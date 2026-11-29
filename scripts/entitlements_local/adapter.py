"""Commercial decision probes for the disposable Reserve and Performance environments."""

import http.client
import json
from uuid import UUID

ROUTES = {
    "reserve": ("reserve", "workspace"),
    "performance": ("performance", "workspace"),
    "personal": ("synthetic_fixture", "personal_demo"),
}


def decide(port, product, target, access_token, publishable_key):
    expected, capability = ROUTES[product]
    target = str(UUID(target))
    if port not in (58921, 59021):
        raise ValueError("disposable loopback port required")
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        c.request(
            "POST",
            "/rest/v1/rpc/c25_demo_" + product,
            json.dumps({"target_id": target}),
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + access_token,
                "apikey": publishable_key,
            },
        )
        response = c.getresponse()
        if response.status in (401, 403):
            return {"status": "DENIED"}
        if response.status != 200:
            return {"status": "UNKNOWN"}
        raw = response.read(4097)
        if len(raw) > 4096:
            return {"status": "UNKNOWN"}
        value = json.loads(raw)
        if not isinstance(value, dict):
            return {"status": "UNKNOWN"}
        if (value.get("product"), value.get("capability"), value.get("target")) != (
            expected,
            capability,
            target,
        ) or value.get("status") not in ("ALLOWED", "DENIED"):
            return {"status": "UNKNOWN"}
        return {
            "decision": str(UUID(value["decision"])),
            "product": expected,
            "capability": capability,
            "target": target,
            "status": value["status"],
        }
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
        return {"status": "UNKNOWN"}
    finally:
        c.close()
