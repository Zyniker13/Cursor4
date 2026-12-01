"""Behavior beyond the one-fixture-per-rule pairs."""

from __future__ import annotations

import copy
from pathlib import Path

from openapi_diff import SpecError, diff_documents, diff_paths, exit_code_for

from helpers import assert_shape, document, finding, json_body, operation

OK = {"200": {"description": "ok"}}


def _post(schema: dict) -> dict:
    return document(
        {
            "/pets": {
                "post": operation(request=json_body(schema)),
            }
        }
    )


def _get(schema: dict, *, status: str = "200") -> dict:
    return document(
        {
            "/pets": {
                "get": operation(
                    responses={
                        status: {
                            "description": "ok",
                            "content": {"application/json": {"schema": schema}},
                        }
                    }
                ),
            }
        }
    )


def test_identical_documents_have_no_findings() -> None:
    spec = document({"/pets": {"get": operation()}})
    assert diff_documents(spec, spec) == []
    assert exit_code_for([]) == 0


def test_documents_are_not_mutated() -> None:
    old = _post({"$ref": "#/components/schemas/Pet"})
    old["components"] = {
        "schemas": {"Pet": {"type": "object", "properties": {"name": {"type": "string"}}}},
    }
    new = copy.deepcopy(old)
    new["components"]["schemas"]["Pet"]["required"] = ["name"]
    old_snapshot = copy.deepcopy(old)
    new_snapshot = copy.deepcopy(new)
    diff_documents(old, new)
    assert old == old_snapshot
    assert new == new_snapshot


def test_non_contract_metadata_is_ignored() -> None:
    old = document(
        {
            "/pets": {
                "get": operation(
                    description="List pets",
                    operationId="listPets",
                    summary="List",
                    deprecated=False,
                )
            }
        },
        info={"title": "Demo", "version": "1.0.0"},
    )
    old["servers"] = [{"url": "https://old.example"}]
    old["tags"] = [{"name": "pets"}]
    new = copy.deepcopy(old)
    new["info"]["title"] = "Other"
    new["info"]["version"] = "2.0.0"
    new["servers"] = [{"url": "https://new.example"}]
    new["tags"] = [{"name": "animals"}]
    new["paths"]["/pets"]["get"]["operationId"] = "listAnimals"
    new["paths"]["/pets"]["get"]["summary"] = "All"
    new["paths"]["/pets"]["get"]["deprecated"] = True
    assert diff_documents(old, new) == []


def test_extension_path_keys_are_not_paths() -> None:
    old = document({"/pets": {"get": operation()}, "x-extra": {"get": operation()}})
    new = document({"/pets": {"get": operation()}})
    assert diff_documents(old, new) == []


def test_optional_parameter_and_removed_required_parameter_are_silent() -> None:
    old = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {"name": "q", "in": "query", "required": True, "schema": {"type": "string"}},
                    ]
                )
            }
        }
    )
    new = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {"name": "extra", "in": "query", "schema": {"type": "string"}},
                    ]
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_path_parameter_omitted_required_matches_explicit_required() -> None:
    old = document(
        {
            "/pets/{id}": {
                "get": operation(
                    parameters=[{"name": "id", "in": "path", "schema": {"type": "string"}}]
                )
            }
        }
    )
    new = document(
        {
            "/pets/{id}": {
                "get": operation(
                    parameters=[
                        {
                            "name": "id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ]
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_new_path_and_cookie_parameters() -> None:
    old = document({"/pets/{id}": {"get": operation()}})
    new = document(
        {
            "/pets/{id}": {
                "get": operation(
                    parameters=[
                        {"name": "id", "in": "path", "schema": {"type": "string"}},
                        {"name": "session", "in": "cookie", "required": True, "schema": {"type": "string"}},
                    ]
                )
            }
        }
    )
    findings = diff_documents(old, new)
    assert findings == [
        finding(
            "parameter-required-added",
            "GET /pets/{id} cookie.session",
            "required parameter added: cookie session",
            True,
        ),
        finding(
            "parameter-required-added",
            "GET /pets/{id} path.id",
            "required parameter added: path id",
            True,
        ),
    ]


def test_header_required_is_case_insensitive() -> None:
    old = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {
                            "name": "X-Request-Id",
                            "in": "header",
                            "required": False,
                            "schema": {"type": "string"},
                        }
                    ]
                )
            }
        }
    )
    new = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {
                            "name": "x-request-id",
                            "in": "header",
                            "required": True,
                            "schema": {"type": "integer"},
                        }
                    ]
                )
            }
        }
    )
    assert diff_documents(old, new) == [
        finding(
            "parameter-required-added",
            "GET /pets header.x-request-id",
            "parameter became required: header x-request-id",
            True,
        )
    ]


def test_operation_parameter_overrides_path_parameter() -> None:
    path_param = {"name": "limit", "in": "query", "required": True, "schema": {"type": "integer"}}
    old = document(
        {
            "/pets": {
                "parameters": [path_param],
                "get": operation(),
            }
        }
    )
    new = document(
        {
            "/pets": {
                "parameters": [path_param],
                "get": operation(
                    parameters=[
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer"},
                        }
                    ]
                ),
            }
        }
    )
    assert diff_documents(old, new) == []

    tightened = document(
        {
            "/pets": {
                "parameters": [
                    {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer"}}
                ],
                "get": operation(),
            }
        }
    )
    findings = diff_documents(tightened, old)
    assert findings == [
        finding(
            "parameter-required-added",
            "GET /pets query.limit",
            "parameter became required: query limit",
            True,
        )
    ]


def test_parameter_ref_required_change() -> None:
    def spec(required: bool) -> dict:
        return document(
            {"/pets": {"get": operation(parameters=[{"$ref": "#/components/parameters/Limit"}])}},
            components={
                "parameters": {
                    "Limit": {
                        "name": "limit",
                        "in": "query",
                        "required": required,
                        "schema": {"type": "integer"},
                    }
                }
            },
        )

    findings = diff_documents(spec(False), spec(True))
    assert findings == [
        finding(
            "parameter-required-added",
            "GET /pets query.limit",
            "parameter became required: query limit",
            True,
        )
    ]


def test_response_and_request_body_refs() -> None:
    def response_spec(properties: dict) -> dict:
        return document(
            {"/pets": {"get": {"responses": {"200": {"$ref": "#/components/responses/Pet"}}}}},
            components={
                "responses": {
                    "Pet": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Pet"},
                            }
                        },
                    }
                },
                "schemas": {"Pet": {"type": "object", "properties": properties}},
            },
        )

    old_props = {"id": {"type": "string"}, "name": {"type": "string"}}
    new_props = {"name": {"type": "string"}}
    assert diff_documents(response_spec(old_props), response_spec(new_props)) == [
        finding("response-property-removed", "GET /pets 200 id", "property removed: id", True)
    ]

    def request_spec(required: list[str] | None) -> dict:
        schema: dict = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
        }
        if required:
            schema["required"] = required
        return document(
            {
                "/pets": {
                    "post": operation(
                        request={"$ref": "#/components/requestBodies/Pet"},
                    )
                }
            },
            components={
                "requestBodies": {
                    "Pet": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Pet"},
                            }
                        }
                    }
                },
                "schemas": {"Pet": schema},
            },
        )

    findings = diff_documents(request_spec(None), request_spec(["name"]))
    assert findings == [
        finding(
            "request-property-required-added",
            "POST /pets request application/json name",
            "property became required: name",
            True,
        )
    ]


def test_nested_and_new_required_request_fields() -> None:
    old = _post(
        {
            "type": "object",
            "properties": {
                "address": {
                    "type": "object",
                    "properties": {"zip": {"type": "string"}},
                }
            },
        }
    )
    new = _post(
        {
            "type": "object",
            "required": ["address"],
            "properties": {
                "address": {
                    "type": "object",
                    "required": ["zip"],
                    "properties": {"zip": {"type": "string"}},
                }
            },
        }
    )
    assert diff_documents(old, new) == [
        finding(
            "request-property-required-added",
            "POST /pets request application/json address",
            "property became required: address",
            True,
        ),
        finding(
            "request-property-required-added",
            "POST /pets request application/json address.zip",
            "property became required: zip",
            True,
        ),
    ]

    added = _post(
        {
            "type": "object",
            "required": ["tags"],
            "properties": {
                "tags": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["name"],
                        "properties": {"name": {"type": "string"}},
                    },
                }
            },
        }
    )
    findings = diff_documents(_post({"type": "object"}), added)
    assert findings == [
        finding(
            "request-property-required-added",
            "POST /pets request application/json tags",
            "required property added: tags",
            True,
        ),
        finding(
            "request-property-required-added",
            "POST /pets request application/json tags[].name",
            "required property added: name",
            True,
        ),
    ]


def test_optional_new_request_property_is_not_breaking() -> None:
    old = _post({"type": "object"})
    new = _post(
        {
            "type": "object",
            "properties": {
                "address": {
                    "type": "object",
                    "required": ["zip"],
                    "properties": {"zip": {"type": "string"}},
                }
            },
        }
    )
    assert diff_documents(old, new) == []


def test_allof_merges_ref_required() -> None:
    def spec(required: list[str] | None) -> dict:
        named: dict = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
        }
        if required:
            named["required"] = required
        return document(
            {
                "/pets": {
                    "post": operation(
                        request=json_body(
                            {
                                "allOf": [
                                    {"$ref": "#/components/schemas/Named"},
                                    {
                                        "type": "object",
                                        "properties": {"age": {"type": "integer"}},
                                    },
                                ]
                            }
                        )
                    )
                }
            },
            components={"schemas": {"Named": named}},
        )

    findings = diff_documents(spec(None), spec(["name"]))
    assert findings == [
        finding(
            "request-property-required-added",
            "POST /pets request application/json name",
            "property became required: name",
            True,
        )
    ]


def test_response_property_rules_follow_success_codes() -> None:
    def spec(status: str, properties: dict) -> dict:
        return _get({"type": "object", "properties": properties}, status=status)

    removed = diff_documents(
        spec("404", {"id": {"type": "string"}}),
        spec("404", {}),
    )
    assert removed == []

    removed_201 = diff_documents(
        spec("201", {"id": {"type": "string"}, "name": {"type": "string"}}),
        spec("201", {}),
    )
    assert removed_201 == [
        finding("response-property-removed", "GET /pets 201 id", "property removed: id", True),
        finding("response-property-removed", "GET /pets 201 name", "property removed: name", True),
    ]

    removed_range = diff_documents(
        spec("2XX", {"id": {"type": "string"}}),
        spec("2XX", {}),
    )
    assert removed_range == [
        finding("response-property-removed", "GET /pets 2XX id", "property removed: id", True)
    ]


def test_array_item_property_removed_through_ref() -> None:
    def spec(properties: dict) -> dict:
        return document(
            {
                "/pets": {
                    "get": operation(
                        responses={
                            "200": {
                                "description": "ok",
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "array",
                                            "items": {"$ref": "#/components/schemas/Pet"},
                                        }
                                    }
                                },
                            }
                        }
                    )
                }
            },
            components={"schemas": {"Pet": {"type": "object", "properties": properties}}},
        )

    findings = diff_documents(
        spec({"id": {"type": "string"}, "name": {"type": "string"}}),
        spec({"name": {"type": "string"}}),
    )
    assert findings == [
        finding(
            "response-property-removed",
            "GET /pets 200 [].id",
            "property removed: id",
            True,
        )
    ]


def test_dropped_json_content_removes_success_properties() -> None:
    old = _get({"type": "object", "properties": {"id": {"type": "string"}}})
    new = document({"/pets": {"get": operation()}})
    assert diff_documents(old, new) == [
        finding("response-property-removed", "GET /pets 200 id", "property removed: id", True)
    ]


def test_json_media_type_parameters_still_compare() -> None:
    old = _get({"type": "object", "properties": {"id": {"type": "string"}}})
    new = document(
        {
            "/pets": {
                "get": operation(
                    responses={
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json; charset=utf-8": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"id": {"type": "string"}},
                                    }
                                }
                            },
                        }
                    }
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_non_json_content_is_ignored() -> None:
    old = document(
        {
            "/pets": {
                "post": operation(
                    request={
                        "content": {
                            "application/xml": {"schema": {"type": "object", "required": ["id"]}}
                        }
                    }
                )
            }
        }
    )
    new = document(
        {
            "/pets": {
                "post": operation(
                    request={
                        "content": {
                            "application/xml": {
                                "schema": {"type": "string"},
                            }
                        }
                    }
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_type_lattice() -> None:
    def changed(old_schema: dict, new_schema: dict) -> list[dict]:
        return diff_documents(_get(old_schema), _get(new_schema))

    assert changed({"type": "integer"}, {"type": "number"}) == []
    assert changed({"type": "string"}, {"type": ["string", "null"]}) == []
    assert changed(
        {"type": "string", "nullable": True},
        {"type": "string", "nullable": True},
    ) == []
    assert changed({"type": "string", "nullable": False}, {"type": "string", "nullable": True}) == []

    assert changed({"type": "number"}, {"type": "integer"}) == [
        finding(
            "type-narrowed",
            "GET /pets 200",
            "type changed from number to integer",
            True,
        )
    ]
    assert changed({"type": ["string", "null"]}, {"type": "string"}) == [
        finding(
            "type-narrowed",
            "GET /pets 200",
            "type changed from string, null to string",
            True,
        )
    ]
    assert changed({"type": "string", "nullable": True}, {"type": "string"}) == [
        finding(
            "type-narrowed",
            "GET /pets 200",
            "type changed from string, null to string",
            True,
        )
    ]
    assert changed({"type": ["string", "integer"]}, {"type": "string"}) == [
        finding(
            "type-narrowed",
            "GET /pets 200",
            "type changed from string, integer to string",
            True,
        )
    ]
    assert changed({"type": ["string", "integer"]}, {"type": ["integer", "boolean"]}) == [
        finding(
            "type-narrowed",
            "GET /pets 200",
            "type changed from string, integer to integer, boolean",
            True,
        )
    ]
    assert changed(
        {"type": "string", "format": "date"},
        {"type": "string", "format": "date-time"},
    ) == []

    narrowed = diff_documents(
        document(
            {
                "/pets": {
                    "post": operation(
                        request=json_body({"$ref": "#/components/schemas/Id"}),
                    )
                }
            },
            components={"schemas": {"Id": {"type": "string"}}},
        ),
        document(
            {
                "/pets": {
                    "post": operation(
                        request=json_body({"$ref": "#/components/schemas/Id"}),
                    )
                }
            },
            components={"schemas": {"Id": {"type": "integer"}}},
        ),
    )
    assert narrowed == [
        finding(
            "type-narrowed",
            "POST /pets request application/json",
            "type changed from string to integer",
            True,
        )
    ]


def test_enum_rules_are_symmetric_except_new_request_constraints() -> None:
    def request(schema: dict) -> dict:
        return _post({"type": "object", "properties": {"status": schema}})

    def response(schema: dict) -> dict:
        return _get({"type": "object", "properties": {"status": schema}})

    removed = diff_documents(
        response({"type": "string", "enum": ["a", "b"]}),
        response({"type": "string", "enum": ["a"]}),
    )
    assert removed == [
        finding(
            "enum-value-removed",
            "GET /pets 200 status",
            'enum values removed: "b"',
            True,
        )
    ]
    assert diff_documents(
        request({"type": "string", "enum": ["a"]}),
        request({"type": "string", "enum": ["a", "b"]}),
    ) == []
    assert diff_documents(
        response({"type": "string", "enum": ["a"]}),
        response({"type": "string", "enum": ["a", "b"]}),
    ) == []
    assert diff_documents(
        request({"type": "string", "enum": ["a", "b"]}),
        request({"type": "string"}),
    ) == []
    assert diff_documents(
        response({"type": "string", "enum": ["a"]}),
        response({"type": "string"}),
    ) == []

    introduced = diff_documents(
        request({"type": "string"}),
        request({"type": "string", "enum": ["a", "b"]}),
    )
    assert introduced == [
        finding(
            "enum-value-removed",
            "POST /pets request application/json status",
            'enum constraint added: "a", "b"',
            True,
        )
    ]
    assert diff_documents(
        response({"type": "string"}),
        response({"type": "string", "enum": ["a"]}),
    ) == []

    several = diff_documents(
        request({"type": "string", "enum": ["b", "a", "c"]}),
        request({"type": "string", "enum": ["c"]}),
    )
    assert several == [
        finding(
            "enum-value-removed",
            "POST /pets request application/json status",
            'enum values removed: "a", "b"',
            True,
        )
    ]


def test_security_alternatives_scopes_and_global() -> None:
    base = {"/pets": {"get": operation()}}
    old = document(base)
    new = document(base, security=[{"api_key": []}])
    findings = diff_documents(old, new)
    detail = "security requirement added (was none, now api_key)"
    assert findings == [
        finding("security-requirement-added", "GET /pets", detail, True),
        finding("security-requirement-added", "security", detail, True),
    ]
    assert exit_code_for(findings) == 1

    opted_out = {
        "/pets": {"get": operation(security=[])},
    }
    only_global = diff_documents(
        document(opted_out, security=[]),
        document(opted_out, security=[{"api_key": []}]),
    )
    assert only_global == [
        finding("security-requirement-added", "security", detail, True),
    ]

    inherited = diff_documents(
        document(base, security=[{"api_key": []}]),
        document({"/pets": {"get": operation(security=[])}}, security=[{"api_key": []}]),
    )
    assert inherited == []

    tightened = diff_documents(
        document({"/pets": {"get": operation(security=[{"oauth": ["read"]}])}}),
        document({"/pets": {"get": operation(security=[{"oauth": ["read", "write"]}])}}),
    )
    assert tightened == [
        finding(
            "security-requirement-added",
            "GET /pets",
            "security requirement added (was oauth[read], now oauth[read,write])",
            True,
        )
    ]

    alternative_removed = diff_documents(
        document(
            {
                "/pets": {
                    "get": operation(security=[{"api_key": []}, {"oauth": ["read"]}]),
                }
            }
        ),
        document({"/pets": {"get": operation(security=[{"api_key": []}])}}),
    )
    assert alternative_removed == [
        finding(
            "security-requirement-added",
            "GET /pets",
            "security requirement added (was api_key or oauth[read], now api_key)",
            True,
        )
    ]

    alternative_added = diff_documents(
        document({"/pets": {"get": operation(security=[{"api_key": []}])}}),
        document(
            {
                "/pets": {
                    "get": operation(security=[{"api_key": []}, {"oauth": ["read"]}]),
                }
            }
        ),
    )
    assert alternative_added == []

    dropped = diff_documents(
        document(base, security=[{"api_key": []}]),
        document(base, security=[]),
    )
    assert dropped == []


def test_descriptions_on_info_path_and_schema() -> None:
    old = document(
        {"/pets": {"get": operation(description="same")}},
        info={"title": "Demo", "version": "1.0.0", "description": "before"},
    )
    old["paths"]["/pets"]["description"] = "path before"
    new = copy.deepcopy(old)
    new["info"]["description"] = "after"
    new["paths"]["/pets"]["description"] = "path after"
    findings = diff_documents(old, new)
    assert findings == [
        finding("description-changed", "/pets", "description changed", False),
        finding("description-changed", "info", "description changed", False),
    ]
    assert exit_code_for(findings) == 0

    schema_old = _get(
        {"type": "object", "properties": {"id": {"type": "string", "description": "old"}}}
    )
    schema_new = _get(
        {"type": "object", "properties": {"id": {"type": "string", "description": "new"}}}
    )
    assert diff_documents(schema_old, schema_new) == [
        finding("description-changed", "GET /pets 200 id", "description changed", False)
    ]


def test_added_response_is_not_reported() -> None:
    old = document({"/pets": {"get": operation()}})
    new = document(
        {
            "/pets": {
                "get": operation(
                    responses={
                        "200": {"description": "ok"},
                        "404": {"description": "missing"},
                    }
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_yaml_integer_status_codes_match_strings(tmp_path: Path) -> None:
    old = tmp_path / "old.yaml"
    new = tmp_path / "new.yaml"
    old.write_text(
        "openapi: 3.0.3\ninfo:\n  title: Demo\n  version: 1.0.0\npaths:\n"
        "  /pets:\n    get:\n      responses:\n        200:\n          description: ok\n",
        encoding="utf-8",
    )
    new.write_text(
        'openapi: "3.0.3"\ninfo:\n  title: Demo\n  version: "1.0.0"\npaths:\n'
        '  /pets:\n    get:\n      responses:\n        "200":\n          description: ok\n',
        encoding="utf-8",
    )
    assert diff_paths(old, new) == []


def test_default_response_removal() -> None:
    old = document(
        {
            "/pets": {
                "get": operation(
                    responses={"200": {"description": "ok"}, "default": {"description": "err"}}
                )
            }
        }
    )
    new = document({"/pets": {"get": operation()}})
    assert diff_documents(old, new) == [
        finding("response-removed", "GET /pets default", "response removed: default", True)
    ]


def test_deferred_constructs_are_not_findings() -> None:
    old = document(
        {"/pets": {"get": operation(parameters=[
            {
                "name": "limit",
                "in": "query",
                "style": "form",
                "explode": True,
                "allowReserved": False,
                "schema": {"type": "integer"},
            }
        ])}},
        openapi="3.1.0",
    )
    old["paths"]["/pets"]["get"]["callbacks"] = {"onDone": {"$ref": "https://example.com/cb"}}
    old["webhooks"] = {"newPet": {"post": operation()}}
    old["paths"]["/pets"]["get"]["responses"]["200"]["content"] = {
        "application/json": {
            "schema": {
                "oneOf": [
                    {"type": "object", "properties": {"id": {"type": "string"}}},
                    {"type": "object", "properties": {"name": {"type": "string"}}},
                ],
                "discriminator": {"propertyName": "kind"},
            }
        }
    }
    new = copy.deepcopy(old)
    new["paths"]["/pets"]["get"]["parameters"][0]["allowReserved"] = True
    new["paths"]["/pets"]["get"]["callbacks"] = {"onDone": {"$ref": "https://example.com/other"}}
    new["webhooks"] = {}
    new["paths"]["/pets"]["get"]["responses"]["200"]["content"]["application/json"]["schema"][
        "discriminator"
    ]["propertyName"] = "type"
    assert diff_documents(old, new) == []


def test_explicit_parameter_style_defaults_are_not_changes() -> None:
    old = document(
        {
            "/pets/{id}": {
                "get": operation(
                    parameters=[
                        {"name": "id", "in": "path", "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                        {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
                        {"name": "session", "in": "cookie", "schema": {"type": "string"}},
                    ]
                )
            }
        }
    )
    new = document(
        {
            "/pets/{id}": {
                "get": operation(
                    parameters=[
                        {
                            "name": "id",
                            "in": "path",
                            "style": "simple",
                            "explode": False,
                            "schema": {"type": "string"},
                        },
                        {
                            "name": "limit",
                            "in": "query",
                            "style": "form",
                            "explode": True,
                            "schema": {"type": "integer"},
                        },
                        {
                            "name": "X-Trace",
                            "in": "header",
                            "style": "simple",
                            "explode": False,
                            "schema": {"type": "string"},
                        },
                        {
                            "name": "session",
                            "in": "cookie",
                            "style": "form",
                            "explode": True,
                            "schema": {"type": "string"},
                        },
                    ]
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_parameter_style_change_keeps_unchanged_explode() -> None:
    old = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {
                            "name": "limit",
                            "in": "query",
                            "style": "form",
                            "explode": False,
                            "schema": {"type": "array", "items": {"type": "integer"}},
                        }
                    ]
                )
            }
        }
    )
    new = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {
                            "name": "limit",
                            "in": "query",
                            "style": "spaceDelimited",
                            "explode": False,
                            "schema": {"type": "array", "items": {"type": "integer"}},
                        }
                    ]
                )
            }
        }
    )
    assert diff_documents(old, new) == [
        finding(
            "parameter-style-changed",
            "GET /pets query.limit",
            "style changed from form to spaceDelimited",
            True,
        )
    ]


def test_parameter_explode_change() -> None:
    old = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {
                            "name": "limit",
                            "in": "query",
                            "style": "form",
                            "explode": True,
                            "schema": {"type": "array", "items": {"type": "integer"}},
                        }
                    ]
                )
            }
        }
    )
    new = document(
        {
            "/pets": {
                "get": operation(
                    parameters=[
                        {
                            "name": "limit",
                            "in": "query",
                            "style": "form",
                            "explode": False,
                            "schema": {"type": "array", "items": {"type": "integer"}},
                        }
                    ]
                )
            }
        }
    )
    assert diff_documents(old, new) == [
        finding(
            "parameter-style-changed",
            "GET /pets query.limit",
            "explode changed from true to false",
            True,
        )
    ]


def test_parameter_style_sibling_overrides_ref() -> None:
    def spec(style: str) -> dict:
        return document(
            {
                "/pets": {
                    "get": operation(
                        parameters=[{"$ref": "#/components/parameters/Limit", "style": style}]
                    )
                }
            },
            components={
                "parameters": {
                    "Limit": {
                        "name": "limit",
                        "in": "query",
                        "style": "form",
                        "explode": False,
                        "schema": {"type": "integer"},
                    }
                }
            },
            openapi="3.1.0",
        )

    assert diff_documents(spec("form"), spec("spaceDelimited")) == [
        finding(
            "parameter-style-changed",
            "GET /pets query.limit",
            "style changed from form to spaceDelimited",
            True,
        )
    ]


def test_callback_removal_ignores_extensions_and_does_not_walk() -> None:
    old = document({"/pets": {"post": operation()}})
    old["paths"]["/pets"]["post"]["callbacks"] = {
        "onDone": {"$ref": "https://example.com/cb"},
        "x-trace": {"/cb": {"post": operation()}},
    }
    new = document({"/pets": {"post": operation()}})
    assert diff_documents(old, new) == [
        finding(
            "callback-removed",
            "POST /pets callback.onDone",
            "callback removed: onDone",
            True,
        )
    ]


def test_added_callback_is_not_reported() -> None:
    old = document({"/pets": {"post": operation()}})
    new = document({"/pets": {"post": operation()}})
    new["paths"]["/pets"]["post"]["callbacks"] = {
        "onDone": {"/cb": {"post": operation()}},
    }
    assert diff_documents(old, new) == []


def test_removed_operation_does_not_report_its_callbacks() -> None:
    old = document({"/pets": {"get": operation(), "delete": operation()}})
    old["paths"]["/pets"]["delete"]["callbacks"] = {
        "onDone": {"/cb": {"post": operation()}},
    }
    new = document({"/pets": {"get": operation()}})
    assert diff_documents(old, new) == [
        finding("operation-removed", "DELETE /pets", "operation removed", True)
    ]


def test_request_content_type_case_and_parameters_are_not_removal() -> None:
    schema = {"type": "object", "properties": {"id": {"type": "string"}}}
    old = document(
        {
            "/pets": {
                "post": operation(
                    request={"content": {"Application/JSON": {"schema": schema}}}
                )
            }
        }
    )
    new = document(
        {
            "/pets": {
                "post": operation(
                    request={
                        "content": {"application/json; charset=utf-8": {"schema": schema}}
                    }
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_added_request_content_type_is_not_breaking() -> None:
    old = _post({"type": "object"})
    new = document(
        {
            "/pets": {
                "post": operation(
                    request={
                        "content": {
                            "application/json": {"schema": {"type": "object"}},
                            "application/xml": {"schema": {"type": "object"}},
                        }
                    }
                )
            }
        }
    )
    assert diff_documents(old, new) == []


def test_removed_request_body_reports_each_content_type() -> None:
    old = document(
        {
            "/pets": {
                "post": operation(
                    request={
                        "content": {
                            "application/json": {"schema": {"type": "string"}},
                            "text/plain": {"schema": {"type": "string"}},
                        }
                    }
                )
            }
        }
    )
    new = document({"/pets": {"post": operation()}})
    assert diff_documents(old, new) == [
        finding(
            "request-content-type-removed",
            "POST /pets request application/json",
            "request content type removed: application/json",
            True,
        ),
        finding(
            "request-content-type-removed",
            "POST /pets request text/plain",
            "request content type removed: text/plain",
            True,
        ),
    ]


def test_unresolved_request_body_does_not_invent_content_type_removal() -> None:
    old = document(
        {
            "/pets": {
                "post": operation(request={"$ref": "#/components/requestBodies/Missing"})
            }
        }
    )
    new = document({"/pets": {"post": operation()}})
    assert diff_documents(old, new) == []


def test_circular_refs_terminate() -> None:
    def spec(required: bool) -> dict:
        schema: dict = {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "child": {"$ref": "#/components/schemas/Node"},
            },
        }
        if required:
            schema["required"] = ["name"]
        return document(
            {
                "/pets": {
                    "post": operation(
                        request=json_body({"$ref": "#/components/schemas/Node"}),
                    )
                }
            },
            components={"schemas": {"Node": schema}},
        )

    findings = diff_documents(spec(False), spec(True))
    assert findings == [
        finding(
            "request-property-required-added",
            "POST /pets request application/json name",
            "property became required: name",
            True,
        )
    ]
    assert_shape(findings)


def test_allof_cycle_does_not_repeat_findings() -> None:
    def spec(required: bool) -> dict:
        node: dict = {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "child": {"allOf": [{"$ref": "#/components/schemas/Node"}]},
            },
        }
        if required:
            node["required"] = ["name"]
        return document(
            {
                "/pets": {
                    "post": operation(
                        request=json_body({"allOf": [{"$ref": "#/components/schemas/Node"}]}),
                    )
                }
            },
            components={"schemas": {"Node": node}},
        )

    findings = diff_documents(spec(False), spec(True))
    assert findings == [
        finding(
            "request-property-required-added",
            "POST /pets request application/json name",
            "property became required: name",
            True,
        )
    ]


def test_path_item_ref_and_cycles() -> None:
    old = document(
        {
            "/pets": {"get": operation()},
            "/alias": {"$ref": "#/paths/~1pets"},
        }
    )
    new = document(
        {
            "/pets": {"post": operation()},
            "/alias": {"$ref": "#/paths/~1pets"},
        }
    )
    findings = diff_documents(old, new)
    assert [(item["rule"], item["location"]) for item in findings] == [
        ("operation-removed", "GET /alias"),
        ("operation-removed", "GET /pets"),
        ("operation-added", "POST /alias"),
        ("operation-added", "POST /pets"),
    ]

    cyclic = document(
        {
            "/a": {"$ref": "#/paths/~1b"},
            "/b": {"$ref": "#/paths/~1a"},
        }
    )
    assert diff_documents(cyclic, cyclic) == []


def test_remote_and_unresolved_refs_do_not_raise() -> None:
    remote = _post({"$ref": "https://example.com/pet.json"})
    assert diff_documents(remote, remote) == []
    inline = _post(
        {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}}
    )
    assert diff_documents(remote, inline) == []

    missing = _post({"$ref": "#/components/schemas/Missing"})
    assert diff_documents(missing, missing) == []


def test_sibling_keywords_override_ref_target() -> None:
    def spec(description: str) -> dict:
        return document(
            {
                "/pets": {
                    "get": operation(
                        responses={
                            "200": {
                                "description": "ok",
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "$ref": "#/components/schemas/Pet",
                                            "description": description,
                                        }
                                    }
                                },
                            }
                        }
                    )
                }
            },
            components={"schemas": {"Pet": {"type": "string"}}},
            openapi="3.1.0",
        )

    findings = diff_documents(spec("one"), spec("two"))
    assert findings == [
        finding("description-changed", "GET /pets 200", "description changed", False)
    ]


def test_json_documents(tmp_path: Path) -> None:
    old = {
        "openapi": "3.0.3",
        "info": {"title": "Demo", "version": "1.0.0"},
        "paths": {"/pets": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    new = copy.deepcopy(old)
    del new["paths"]["/pets"]
    old_path = tmp_path / "old.json"
    new_path = tmp_path / "new.json"
    old_path.write_text(__import__("json").dumps(old), encoding="utf-8")
    new_path.write_text(__import__("json").dumps(new), encoding="utf-8")
    assert diff_paths(old_path, new_path) == [
        finding("path-removed", "/pets", "path removed", True)
    ]


def test_rejects_non_documents() -> None:
    try:
        diff_documents(["nope"], {"openapi": "3.0.3", "info": {"title": "T", "version": "1"}})
    except SpecError as exc:
        assert "mapping" in str(exc)
    else:
        raise AssertionError("expected SpecError")
