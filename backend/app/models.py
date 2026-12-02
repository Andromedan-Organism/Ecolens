from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class PromptIntent(str, Enum):
    PERSONAL_EDIT = "personal_edit"
    COMMONLY_DEPICTED = "commonly_depicted"
    NOVEL = "novel"


class PromptRequest(BaseModel):
    """Validated input for prompt classification and improvement."""

    prompt: str = Field(min_length=1, max_length=300)


class PromptImprovementResponse(BaseModel):
    """Structured prompt suggestion and whether source search should run."""

    original_prompt: str
    intent: PromptIntent
    template_id: str
    template_label: str
    improved_prompt: str
    should_search: bool


class SearchRequest(BaseModel):
    """Validated input boundary for a search and its selected providers."""

    query: str = Field(min_length=1, max_length=300)
    sources: list[Literal["openverse", "wikimedia", "clevelandart"]] = Field(
        default_factory=lambda: ["openverse", "wikimedia", "clevelandart"],
        min_length=1,
        max_length=3,
    )


class ImageResult(BaseModel):
    """Normalized, validated image metadata shared across providers."""

    id: str
    title: str
    thumbnail: str
    source_url: str
    image_url: str
    creator: str
    license: str
    license_version: str
    license_url: str
    attribution: str
    source: str = "Openverse"
    width: int | None
    height: int | None


class SearchResponse(BaseModel):
    """Search results plus visible warnings for partially failed searches."""

    results: list[ImageResult]
    warnings: list[str] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    search_filters: list[str] = Field(default_factory=list)
