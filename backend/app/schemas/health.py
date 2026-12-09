from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Schema for the health check endpoint response."""

    status: str
    service: str
    environment: str
    database: str = "ok"
