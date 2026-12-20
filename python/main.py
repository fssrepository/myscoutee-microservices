import os
from importlib import import_module

import uvicorn
from base.common.bootstrap import ResponseHeaders, concurrency, health, lifespan
from base.common.management import Management, serve
from base.domain.accounts.delegation import Delegation
from base.domain.platform import updates
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.routing import Route

name = os.environ["MYSCOUTEE_ASSEMBLY"]
if not name.isidentifier():
    raise ValueError("Invalid service name")
service = import_module(f"domain.{name}.assembly")
app = Starlette(
    lifespan=lifespan,
    middleware=[Middleware(Management), Middleware(Delegation, assembly=name), Middleware(ResponseHeaders)],
    routes=[Route("/health", health), *[route for module in service.modules for route in module.routes]],
)
app.state.release_check = updates.check
app.state.jobs = service.jobs(app) if hasattr(service, "jobs") else {}

if __name__ == "__main__":
    serve(
        uvicorn.Config(
            "main:app",
            host=os.getenv("SERVER_ADDRESS", "0.0.0.0"),
            port=int(os.getenv("SERVER_PORT", "8080")),
            workers=concurrency(),
            access_log=False,
            server_header=False,
        )
    )
