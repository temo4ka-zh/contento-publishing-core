"""Document the same auth, error and idempotency contract for all API routes."""

from fastapi.openapi.utils import get_openapi

ERROR_SCHEMA = {
    "type": "object",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["code", "message", "request_id"],
            "properties": {key: {"type": "string"} for key in ("code", "message", "request_id")},
        }
    },
}


def install(app, resource_routers):
    def schema():
        if app.openapi_schema:
            return app.openapi_schema
        value = get_openapi(title=app.title, version=app.version, routes=app.routes)
        value["info"]["description"] = (
            "Stage 1 local foundation and panel; external actions are not executed."
        )
        value["components"]["schemas"]["ErrorEnvelope"] = ERROR_SCHEMA
        # FastAPI may retain included routers as lazy wrappers. Inspect our owned
        # APIRouter instances rather than relying on private wrapper attributes.
        routes = [*app.routes, *(route for router in resource_routers for route in router.routes)]
        for route in routes:
            if not getattr(route, "path", "").startswith("/v1/"):
                continue
            for method in route.methods:
                operation = value["paths"][route.path][method.lower()]
                scopes = {
                    getattr(dep.call, "required_scope", None)
                    for dep in route.dependant.dependencies
                }
                operation["x-required-scopes"] = sorted(s for s in scopes if s)
                for param in operation.get("parameters", []):
                    if param["name"].lower() == "idempotency-key":
                        param["required"] = True
                        param["schema"] = {"type": "string", "pattern": "^[A-Za-z0-9._:-]{8,128}$"}
                for code in (400, 401, 403, 404, 409, 422, 503):
                    operation["responses"][str(code)] = {
                        "description": "Error envelope (no input or credential values)",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ErrorEnvelope"}
                            }
                        },
                    }
        app.openapi_schema = value
        return value

    app.openapi = schema
