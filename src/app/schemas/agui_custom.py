from typing import Any, Literal

from pydantic import BaseModel


class ApprovalRequest(BaseModel):
    approval_id: str
    tool_call_id: str
    tool_name: str
    proposed_args: dict[str, Any]
    json_schema: dict[str, Any]
    ui_hints: dict[str, str] = {}


class ApprovalResponse(BaseModel):
    approval_id: str
    decision: Literal["approve", "edit", "reject"]
    edited_args: dict[str, Any] | None = None
    reason: str | None = None
