from fastapi import APIRouter, HTTPException

webhooks_router = APIRouter(prefix="/api/v1/webhooks", tags=["Webhooks"])


@webhooks_router.post("/check-events")
async def check_event():
    raise HTTPException(501, detail="NOT_IMPLEMENTED",
                        headers={"Retry-After": "60"})


@webhooks_router.post("/similarity-events")
async def similarity_event():
    raise HTTPException(501, detail="NOT_IMPLEMENTED",
                        headers={"Retry-After": "60"})
