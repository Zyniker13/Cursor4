"""Shared builders for OpenAPI documents in unit tests."""

from __future__ import annotations

from typing import Any


def document(
    paths: dict[str, Any],
    *,
    components: dict[str, Any] | None = None,
    security: list[Any] | None = None,
    openapi: str = "3.0.3",
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "openapi": openapi,
        "info": info or {"title": "Demo", "version": "1.0.0"},
        "paths": paths,
    }
    if components is not None:
        spec["components"] = components
    if security is not None:
        spec["security"] = security
    return spec


def json_body(schema: dict[str, Any]) -> dict[str, Any]:
    return {"content": {"application/json": {"schema": schema}}}


def operation(
    *,
    responses: dict[str, Any] | None = None,
    request: dict[str, Any] | None = None,
    parameters: list[Any] | None = None,
    security: list[Any] | None = None,
    description: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    operation_object: dict[str, Any] = {
        "responses": responses if responses is not None else {"200": {"description": "ok"}},
    }
    if request is not None:
        operation_object["requestBody"] = request
    if parameters is not None:
        operation_object["parameters"] = parameters
    if security is not None:
        operation_object["security"] = security
    if description is not None:
        operation_object["description"] = description
    operation_object.update(extra)
    return operation_object


def finding(rule: str, location: str, detail: str, breaking: bool) -> dict[str, Any]:
    return {
        "rule": rule,
        "location": location,
        "detail": detail,
        "breaking": breaking,
    }


def assert_shape(findings: list[dict[str, Any]]) -> None:
    for item in findings:
        assert list(item) == ["rule", "location", "detail", "breaking"]
        assert isinstance(item["rule"], str) and item["rule"]
        assert isinstance(item["location"], str) and item["location"]
        assert isinstance(item["detail"], str) and item["detail"]
        assert isinstance(item["breaking"], bool)
