from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from src.core.errors import DomainError
from src.core.ports import StorageConflictError
from src.core.schemas import Error
from src.web.dependencies import enforce_rate_limit
from src.web.errors import (
    RequestContextMiddleware,
    domain_error,
    http_error,
    storage_error,
    validation_error,
)


def create_app(settings, routers, **params):
    app_params = {**settings.app.model_dump(), **params}
    app = FastAPI(**app_params)
    app.state.settings = settings
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(DomainError, domain_error)
    app.add_exception_handler(StorageConflictError, storage_error)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    for router in routers:
        protected = any(
            route.path != "/api/v1/health" and not route.path.startswith(
                "/api/v1/webhooks/")
            for route in router.routes
        )
        if protected:
            app.include_router(
                router,
                dependencies=[Depends(enforce_rate_limit)],
                responses={
                    429: {
                        "model": Error,
                        "description": "Превышен лимит запросов",
                        "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
                    }
                },
            )
        else:
            app.include_router(router)
    return app
