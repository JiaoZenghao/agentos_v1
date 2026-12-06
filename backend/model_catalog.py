"""Operator-approved model routes. All model traffic uses the runtime's fixed gateway."""

import os
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

Alias = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_./-]{0,127}$")]
Name = Annotated[str, Field(min_length=1, max_length=128)]
Price = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=6)]
DataClass = Literal["internal", "standard"]


class ModelDenied(ValueError):
    pass


class ConfigRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelRoute(ConfigRecord):
    alias: Alias
    model: Alias
    provider: Name
    data_class: DataClass
    price_version: str = Field(default="unpriced", min_length=1, max_length=64)
    input_per_million: Price | None = None
    output_per_million: Price | None = None
    monthly_run_limit: int | None = Field(default=None, ge=0, le=10_000_000)

    @model_validator(mode="after")
    def complete_price(self):
        if (self.input_per_million is None) != (self.output_per_million is None):
            raise ValueError("Set both input and output rates")
        if self.input_per_million is not None and self.price_version == "unpriced":
            raise ValueError("Set price_version with the rates")
        return self


class WorkspaceModelPolicy(ConfigRecord):
    tenant_id: Name
    workspace_id: Name
    data_class: DataClass
    aliases: frozenset[Alias]


@lru_cache(maxsize=4)
def _parse_catalog(raw: str) -> dict[str, ModelRoute]:
    rows = TypeAdapter(list[ModelRoute]).validate_json(raw)
    routes = {row.alias: row for row in rows}
    if not routes or len(routes) != len(rows):
        raise ValueError("Configure one unique entry per model alias")
    return routes


def catalog() -> dict[str, ModelRoute]:
    raw = os.getenv("MODEL_CATALOG_JSON")
    if raw is not None:
        return _parse_catalog(raw)
    alias = os.getenv("MODEL_ALIAS", "default")
    return {
        alias: ModelRoute(
            alias=alias,
            model=alias,
            provider="gateway",
            data_class="internal",
            price_version=os.getenv("PRICE_VERSION", "unpriced"),
        )
    }


@lru_cache(maxsize=4)
def _parse_policies(raw: str) -> dict[tuple[str, str], WorkspaceModelPolicy]:
    rows = TypeAdapter(list[WorkspaceModelPolicy]).validate_json(raw)
    policies = {(row.tenant_id, row.workspace_id): row for row in rows}
    if len(policies) != len(rows):
        raise ValueError("Configure only one model policy per workspace")
    return policies


def allowed_models(tenant_id: str, workspace_id: str) -> list[ModelRoute]:
    policies = _parse_policies(os.getenv("WORKSPACE_MODEL_POLICY_JSON", "[]"))
    policy = policies.get((tenant_id, workspace_id))
    if policy:
        aliases, data_class = policy.aliases, policy.data_class
    else:
        aliases, data_class = {os.getenv("MODEL_ALIAS", "default")}, "internal"
    return [
        route
        for route in catalog().values()
        if route.alias in aliases and (data_class == "standard" or route.data_class == "internal")
    ]


def require_model(tenant_id: str, workspace_id: str, alias: str) -> ModelRoute:
    for route in allowed_models(tenant_id, workspace_id):
        if route.alias == alias:
            return route
    raise ModelDenied("该工作区没有使用此模型的权限")


def cost_cny(snapshot: dict | None, input_tokens: int, output_tokens: int) -> Decimal | None:
    if not snapshot or snapshot.get("input_per_million") is None:
        return None
    return (
        Decimal(snapshot["input_per_million"]) * input_tokens
        + Decimal(snapshot["output_per_million"]) * output_tokens
    ) / 1_000_000
