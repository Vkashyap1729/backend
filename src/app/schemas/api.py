from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    thread_id: str = Field(..., description="Stable conversation ID (client-generated)")
    message: str = Field(..., description="User message text")


class ResumeRequest(BaseModel):
    approval_id: str
    decision: Literal["approve", "edit", "reject"]
    edited_args: dict[str, Any] | None = None
    reason: str | None = None
