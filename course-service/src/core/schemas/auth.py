from pydantic import BaseModel


class CurrentUser(BaseModel):
    subject: str
    roles: set[str]
