"""Single source of truth for all skill taxonomy Pydantic models.

Tool args schemas serve triple duty:
  1. LangChain tool spec (bound to LLM)
  2. Input validation
  3. model_json_schema() → ApprovalRequest.json_schema for auto-generated React form
"""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Domain read models (returned from repos)
# ---------------------------------------------------------------------------


class Category(BaseModel):
    id: UUID
    name: str
    description: str | None = None


class Skill(BaseModel):
    id: UUID
    name: str
    description: str | None = None
    category_id: UUID
    status: str
    version: int
    is_latest: bool


class ProficiencyLevel(BaseModel):
    id: int
    skill_id: UUID
    level: str
    definitions: str | None = None
    examples: list[Any] | None = None
    version: int
    is_latest: bool


# ---------------------------------------------------------------------------
# Tool args schemas
# ---------------------------------------------------------------------------


class GetCategoriesArgs(BaseModel):
    name: str | None = Field(None, description="Filter by category name (exact or partial)")


class CreateCategoryArgs(BaseModel):
    name: str = Field(..., description="Category name (must be unique)")
    description: str | None = Field(None, description="Optional description")


class GetSkillsArgs(BaseModel):
    category_id: UUID | None = Field(None, description="Filter by category UUID")
    status: Literal["ACTIVE", "INACTIVE", "DRAFT"] | None = Field(
        None, description="Filter by status"
    )


class SearchSkillsArgs(BaseModel):
    query: str = Field(..., description="Natural language search query")
    k: int = Field(20, ge=1, le=100, description="Max results to return")
    category_id: UUID | None = Field(None, description="Restrict search to this category")
    status: Literal["ACTIVE", "INACTIVE", "DRAFT"] | None = Field(
        None, description="Restrict search to this status"
    )


class ExtractSkillsArgs(BaseModel):
    text: str = Field(..., description="Free text (e.g. job description) to extract skills from")
    k_per_phrase: int = Field(5, ge=1, le=20, description="Max skill matches per extracted phrase")


class CreateSkillArgs(BaseModel):
    name: str = Field(..., description="Skill name")
    description: str = Field(..., description="Skill description")
    category_id: UUID = Field(..., description="Category UUID")
    status: Literal["ACTIVE", "INACTIVE", "DRAFT"] = Field("ACTIVE", description="Initial status")


class UpdateSkillArgs(BaseModel):
    skill_id: UUID = Field(..., description="UUID of skill to update")
    name: str | None = Field(None, description="New name (optional)")
    description: str | None = Field(None, description="New description (optional)")


class ChangeSkillStatusArgs(BaseModel):
    skill_id: UUID = Field(..., description="UUID of skill")
    status: Literal["ACTIVE", "INACTIVE", "DRAFT"] = Field(..., description="New status")


class GetProficiencyArgs(BaseModel):
    skill_id: UUID = Field(..., description="UUID of the parent skill")


class CreateProficiencyArgs(BaseModel):
    skill_id: UUID = Field(..., description="UUID of the parent skill")
    level: Literal["Beginner", "Intermediate", "Advanced", "Expert"] = Field(
        ..., description="Proficiency level (Beginner, Intermediate, Advanced, or Expert)"
    )
    definitions: str = Field(..., description="Behavioural definition of this level")
    examples: list[str] | None = Field(None, description="Concrete examples")


class UpdateProficiencyArgs(BaseModel):
    proficiency_id: int = Field(..., description="ID of the proficiency level to update")
    level: Literal["Beginner", "Intermediate", "Advanced", "Expert"] | None = Field(
        None, description="New proficiency level (optional)"
    )
    definitions: str | None = Field(None, description="New definitions (optional)")
    examples: list[str] | None = Field(None, description="New examples (optional)")
