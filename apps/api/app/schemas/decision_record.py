import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class DecisionRecordCreate(BaseModel):
    title: str = Field(max_length=500)
    description: str | None = None
    environment: str | None = Field(default=None, max_length=100)
    service_name: str | None = Field(default=None, max_length=200)
    repository: str | None = Field(default=None, max_length=500)
    pr_number: int | None = Field(default=None, ge=0, lt=2**31)
    pr_url: str | None = Field(default=None, max_length=1000)
    author: str | None = Field(default=None, max_length=200)
    commit_sha: str | None = Field(default=None, max_length=40)
    jira_issues: list[str] = Field(default_factory=list)
    status: str = Field(default="open", max_length=50)


class DecisionRecordUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    description: str | None = None
    environment: str | None = Field(default=None, max_length=100)
    service_name: str | None = Field(default=None, max_length=200)
    repository: str | None = Field(default=None, max_length=500)
    pr_number: int | None = Field(default=None, ge=0, lt=2**31)
    pr_url: str | None = Field(default=None, max_length=1000)
    author: str | None = Field(default=None, max_length=200)
    commit_sha: str | None = Field(default=None, max_length=40)
    jira_issues: list[str] | None = None
    status: str | None = Field(default=None, max_length=50)

    @field_validator("title", "status", "jira_issues")
    @classmethod
    def _reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("field cannot be set to null")
        return value


class DecisionRecordSummary(BaseModel):
    id: uuid.UUID
    title: str
    environment: str | None
    service_name: str | None
    repository: str | None
    author: str | None
    jira_issues: list[str]
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DecisionRecordDetail(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    environment: str | None
    service_name: str | None
    repository: str | None
    pr_number: int | None
    pr_url: str | None
    author: str | None
    commit_sha: str | None
    jira_issues: list[str]
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
