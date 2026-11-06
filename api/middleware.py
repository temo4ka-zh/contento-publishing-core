import uuid

from starlette.responses import JSONResponse


class GatewayMiddleware:
    """Bound JSON request size, assign trace IDs, keep credentials out of logs."""

    def __init__(self, app, max_body=1_048_576):
        self.app = app
        self.max_body = max_body

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id

        async def traced_send(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).extend(
                    [
                        (b"x-request-id", request_id.encode()),
                        (b"x-content-type-options", b"nosniff"),
                        (b"cache-control", b"no-store"),
                        (b"referrer-policy", b"no-referrer"),
                        (b"x-frame-options", b"DENY"),
                    ]
                )
            await send(message)

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > self.max_body:
                response = JSONResponse(
                    {
                        "error": {
                            "code": "E_BODY_TOO_LARGE",
                            "message": "Maximum JSON body is 1 MiB.",
                            "request_id": request_id,
                        }
                    },
                    status_code=413,
                )
                return await response(scope, receive, traced_send)
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, traced_send)
