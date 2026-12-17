from fastapi import Depends, FastAPI

from src.web.dependencies import get_current_user


def create_app(settings, routers, **params):
    app_params = {**settings.app.model_dump(), **params}
    app = FastAPI(**app_params)
    app.state.settings = settings
    for router in routers:
        protected = any(route.path != "/api/v1/health" for route in router.routes)
        app.include_router(router, dependencies=[Depends(get_current_user)] if protected else [])
    return app
