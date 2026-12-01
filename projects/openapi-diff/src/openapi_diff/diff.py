"""Compare two OpenAPI documents and report compatibility findings.

Findings cover paths and operations that already existed. A new path or
operation is reported on its own and is not also mined for breaking rules,
because existing clients do not call it. Schemas are compared only for
``application/json`` (parameters on the media type are accepted). Request
content types are compared for every media type. Parameter ``style`` and
``explode`` are compared using OpenAPI defaults. A callback name that
disappears is reported; the callback body is not walked. Local ``$ref``
values are resolved in each document before parameters, request bodies,
responses, and schemas are compared.
"""

from __future__ import annotations

import json
from typing import Any

from openapi_diff.loader import SpecError, load_spec
from openapi_diff.refs import deref_node, is_marker
from openapi_diff.schema import display_types, flatten_schema, types_narrowed

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_METHOD_INDEX = {method: index for index, method in enumerate(METHODS)}

BREAKING_RULES = frozenset(
    {
        "path-removed",
        "operation-removed",
        "callback-removed",
        "parameter-required-added",
        "parameter-style-changed",
        "response-removed",
        "request-property-required-added",
        "request-content-type-removed",
        "response-property-removed",
        "type-narrowed",
        "enum-value-removed",
        "security-requirement-added",
    }
)
NON_BREAKING_RULES = frozenset(
    {
        "path-added",
        "operation-added",
        "response-property-added",
        "description-changed",
    }
)


def diff_paths(old_path: str | Any, new_path: str | Any) -> list[dict[str, Any]]:
    """Load two documents and return their findings."""
    return diff_documents(load_spec(old_path), load_spec(new_path))


def diff_documents(old: Any, new: Any) -> list[dict[str, Any]]:
    """Return findings for two already-parsed OpenAPI 3.x documents."""
    old_doc = _require_document(old, "old")
    new_doc = _require_document(new, "new")
    differ = _Differ(old_doc, new_doc)
    return differ.run()


def exit_code_for(findings: list[dict[str, Any]]) -> int:
    """Return ``1`` when any finding is breaking, otherwise ``0``."""
    return 1 if any(bool(item.get("breaking")) for item in findings) else 0


def _require_document(document: Any, label: str) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise SpecError(f"{label} document must be a mapping")
    version = document.get("openapi")
    if isinstance(version, str):
        version_text = version
    elif isinstance(version, (int, float)):
        version_text = str(version)
    else:
        version_text = ""
    if not version_text.startswith("3."):
        raise SpecError(f"{label} document: expected OpenAPI 3.x, got {version!r}")
    return document


class _Differ:
    def __init__(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        self.old = old
        self.new = new
        self.findings: list[dict[str, Any]] = []
        self._seen: set[tuple[str, str, str, bool]] = set()

    def add(self, rule: str, location: str, detail: str, breaking: bool) -> None:
        item = {
            "rule": rule,
            "location": location,
            "detail": detail,
            "breaking": breaking,
        }
        key = (rule, location, detail, breaking)
        if key in self._seen:
            return
        self._seen.add(key)
        self.findings.append(item)

    def run(self) -> list[dict[str, Any]]:
        self._diff_info()
        self._diff_global_security()
        self._diff_paths()
        self.findings.sort(key=lambda item: (item["location"], item["rule"], item["detail"]))
        return self.findings

    def _diff_info(self) -> None:
        old_info = self.old.get("info") if isinstance(self.old.get("info"), dict) else {}
        new_info = self.new.get("info") if isinstance(self.new.get("info"), dict) else {}
        self._descriptions(old_info, new_info, "info")

    def _diff_global_security(self) -> None:
        old_sec = _security_list(self.old.get("security"))
        new_sec = _security_list(self.new.get("security"))
        if _more_restrictive(old_sec, new_sec):
            self.add(
                "security-requirement-added",
                "security",
                _security_detail(old_sec, new_sec),
                True,
            )

    def _diff_paths(self) -> None:
        old_paths = _paths(self.old)
        new_paths = _paths(self.new)
        for path in sorted(set(old_paths) - set(new_paths)):
            self.add("path-removed", path, "path removed", True)
        for path in sorted(set(new_paths) - set(old_paths)):
            self.add("path-added", path, "path added", False)
        for path in sorted(set(old_paths) & set(new_paths)):
            self._diff_path(path, old_paths[path], new_paths[path])

    def _diff_path(self, path: str, old_item: Any, new_item: Any) -> None:
        old_resolved = _concrete(old_item, self.old)
        new_resolved = _concrete(new_item, self.new)
        if old_resolved is None or new_resolved is None:
            return
        self._descriptions(old_resolved, new_resolved, path)
        old_ops = _methods(old_resolved)
        new_ops = _methods(new_resolved)
        for method in _sorted_methods(set(old_ops) - set(new_ops)):
            self.add(
                "operation-removed",
                _operation_location(method, path),
                "operation removed",
                True,
            )
        for method in _sorted_methods(set(new_ops) - set(old_ops)):
            self.add(
                "operation-added",
                _operation_location(method, path),
                "operation added",
                False,
            )
        for method in _sorted_methods(set(old_ops) & set(new_ops)):
            old_op = old_ops[method]
            new_op = new_ops[method]
            if not isinstance(old_op, dict) or not isinstance(new_op, dict):
                continue
            self._diff_operation(path, method, old_resolved, new_resolved, old_op, new_op)

    def _diff_operation(
        self,
        path: str,
        method: str,
        old_item: dict[str, Any],
        new_item: dict[str, Any],
        old_op: dict[str, Any],
        new_op: dict[str, Any],
    ) -> None:
        location = _operation_location(method, path)
        self._descriptions(old_op, new_op, location)
        self._diff_parameters(location, old_item, new_item, old_op, new_op)
        self._diff_request(location, old_op, new_op)
        self._diff_responses(location, old_op, new_op)
        self._diff_callbacks(location, old_op, new_op)
        self._diff_operation_security(location, old_op, new_op)

    def _diff_parameters(
        self,
        location: str,
        old_item: dict[str, Any],
        new_item: dict[str, Any],
        old_op: dict[str, Any],
        new_op: dict[str, Any],
    ) -> None:
        old_params = _parameters(old_item, old_op, self.old)
        new_params = _parameters(new_item, new_op, self.new)
        for key in sorted(set(old_params) & set(new_params)):
            label = _param_label(new_params[key])
            place = f"{location} {label}"
            self._descriptions(old_params[key], new_params[key], place)
            self._diff_parameter_style(place, old_params[key], new_params[key])
        for key in sorted(new_params):
            new_param = new_params[key]
            if not _is_required(new_param):
                continue
            old_param = old_params.get(key)
            if old_param is not None and _is_required(old_param):
                continue
            phrase = _param_phrase(new_param)
            label = _param_label(new_param)
            if old_param is None:
                detail = f"required parameter added: {phrase}"
            else:
                detail = f"parameter became required: {phrase}"
            self.add("parameter-required-added", f"{location} {label}", detail, True)

    def _diff_parameter_style(
        self,
        location: str,
        old_param: dict[str, Any],
        new_param: dict[str, Any],
    ) -> None:
        old_style = _effective_style(old_param)
        new_style = _effective_style(new_param)
        if old_style != new_style:
            self.add(
                "parameter-style-changed",
                location,
                f"style changed from {_style_text(old_style)} to {_style_text(new_style)}",
                True,
            )
        old_explode = _effective_explode(old_param, old_style)
        new_explode = _effective_explode(new_param, new_style)
        if old_explode != new_explode:
            self.add(
                "parameter-style-changed",
                location,
                (
                    f"explode changed from {_explode_text(old_explode)} "
                    f"to {_explode_text(new_explode)}"
                ),
                True,
            )

    def _diff_request(self, location: str, old_op: dict[str, Any], new_op: dict[str, Any]) -> None:
        old_status, old_body = _deref_dict(old_op.get("requestBody"), self.old)
        new_status, new_body = _deref_dict(new_op.get("requestBody"), self.new)
        if old_status == "skip" or new_status == "skip":
            return
        if old_status == "ok" and new_status == "ok":
            self._descriptions(old_body, new_body, f"{location} request")
        self._diff_request_content_types(
            location,
            old_body if old_status == "ok" else {},
            new_body if new_status == "ok" else {},
        )
        old_schema = _json_schema(old_body) if old_status == "ok" else None
        new_schema = _json_schema(new_body) if new_status == "ok" else None
        if old_schema is None and new_schema is None:
            return
        self._compare_schema(
            {} if old_schema is None else old_schema,
            {} if new_schema is None else new_schema,
            base=f"{location} request application/json",
            suffix="",
            kind="request",
            report_properties=False,
        )

    def _diff_responses(self, location: str, old_op: dict[str, Any], new_op: dict[str, Any]) -> None:
        old_resps = _response_map(old_op)
        new_resps = _response_map(new_op)
        for code in sorted(set(old_resps) - set(new_resps)):
            self.add(
                "response-removed",
                f"{location} {code}",
                f"response removed: {code}",
                True,
            )
        for code in sorted(set(old_resps) & set(new_resps)):
            self._diff_response(location, code, old_resps[code], new_resps[code])

    def _diff_response(self, location: str, code: str, old_resp: Any, new_resp: Any) -> None:
        old_status, old_body = _deref_dict(old_resp, self.old)
        new_status, new_body = _deref_dict(new_resp, self.new)
        if old_status == "skip" or new_status == "skip":
            return
        place = f"{location} {code}"
        if old_status == "ok" and new_status == "ok":
            self._descriptions(old_body, new_body, place)
        old_schema = _json_schema(old_body) if old_status == "ok" else None
        new_schema = _json_schema(new_body) if new_status == "ok" else None
        if old_schema is None and new_schema is None:
            return
        self._compare_schema(
            {} if old_schema is None else old_schema,
            {} if new_schema is None else new_schema,
            base=place,
            suffix="",
            kind="response",
            report_properties=_is_success(code),
        )

    def _diff_operation_security(
        self,
        location: str,
        old_op: dict[str, Any],
        new_op: dict[str, Any],
    ) -> None:
        old_sec = _effective_security(old_op, self.old)
        new_sec = _effective_security(new_op, self.new)
        if _more_restrictive(old_sec, new_sec):
            self.add(
                "security-requirement-added",
                location,
                _security_detail(old_sec, new_sec),
                True,
            )

    def _diff_callbacks(
        self,
        location: str,
        old_op: dict[str, Any],
        new_op: dict[str, Any],
    ) -> None:
        old_callbacks = _callback_names(old_op.get("callbacks"))
        new_callbacks = _callback_names(new_op.get("callbacks"))
        for name in sorted(old_callbacks - new_callbacks):
            self.add(
                "callback-removed",
                f"{location} callback.{name}",
                f"callback removed: {name}",
                True,
            )

    def _diff_request_content_types(
        self,
        location: str,
        old_body: dict[str, Any],
        new_body: dict[str, Any],
    ) -> None:
        old_types = _content_type_names(old_body)
        new_types = _content_type_names(new_body)
        removed = sorted(set(old_types) - set(new_types), key=lambda base: old_types[base])
        for base in removed:
            original = old_types[base]
            self.add(
                "request-content-type-removed",
                f"{location} request {original}",
                f"request content type removed: {original}",
                True,
            )

    def _descriptions(self, old: Any, new: Any, location: str) -> None:
        if not isinstance(old, dict) or not isinstance(new, dict):
            return
        old_desc = old.get("description") if isinstance(old.get("description"), str) else None
        new_desc = new.get("description") if isinstance(new.get("description"), str) else None
        if old_desc == new_desc:
            return
        self.add("description-changed", location, "description changed", False)

    def _compare_schema(
        self,
        old_schema: Any,
        new_schema: Any,
        *,
        base: str,
        suffix: str,
        kind: str,
        report_properties: bool,
        scope: str = "full",
        stack_old: tuple[str, ...] = (),
        stack_new: tuple[str, ...] = (),
        depth: int = 0,
    ) -> None:
        if depth > 64:
            return
        old_flat = flatten_schema(old_schema, self.old, stack_old)
        new_flat = flatten_schema(new_schema, self.new, stack_new)
        if old_flat.skipped or new_flat.skipped:
            return
        location = base if not suffix else f"{base} {suffix}"

        if scope == "full":
            if old_flat.description != new_flat.description:
                self.add("description-changed", location, "description changed", False)
            old_types = old_flat.known_types()
            new_types = new_flat.known_types()
            if types_narrowed(old_types, new_types):
                self.add(
                    "type-narrowed",
                    location,
                    (
                        f"type changed from {display_types(old_types)} "
                        f"to {display_types(new_types)}"
                    ),
                    True,
                )
            self._diff_enum(old_flat.enum, new_flat.enum, location, kind)

        if kind == "request":
            self._diff_request_required(old_flat, new_flat, base, suffix)

        if scope == "full" and report_properties:
            old_names = set(old_flat.properties)
            new_names = set(new_flat.properties)
            for name in sorted(old_names - new_names):
                child = _join_suffix(suffix, name)
                self.add(
                    "response-property-removed",
                    f"{base} {child}",
                    f"property removed: {name}",
                    True,
                )
            for name in sorted(new_names - old_names):
                child = _join_suffix(suffix, name)
                self.add(
                    "response-property-added",
                    f"{base} {child}",
                    f"property added: {name}",
                    False,
                )

        if scope == "full":
            shared = set(old_flat.properties) & set(new_flat.properties)
            for name in sorted(shared):
                self._compare_schema(
                    old_flat.properties[name],
                    new_flat.properties[name],
                    base=base,
                    suffix=_join_suffix(suffix, name),
                    kind=kind,
                    report_properties=report_properties,
                    scope="full",
                    stack_old=old_flat.stack,
                    stack_new=new_flat.stack,
                    depth=depth + 1,
                )
            if old_flat.items is not None or new_flat.items is not None:
                self._compare_schema(
                    {} if old_flat.items is None else old_flat.items,
                    {} if new_flat.items is None else new_flat.items,
                    base=base,
                    suffix=_join_items(suffix),
                    kind=kind,
                    report_properties=report_properties,
                    scope="full",
                    stack_old=old_flat.stack,
                    stack_new=new_flat.stack,
                    depth=depth + 1,
                )
            if kind == "request":
                fresh = set(new_flat.properties) - set(old_flat.properties)
                for name in sorted(fresh):
                    if name not in new_flat.required:
                        continue
                    prop_schema = new_flat.properties.get(name)
                    if prop_schema is None:
                        continue
                    self._compare_schema(
                        {},
                        prop_schema,
                        base=base,
                        suffix=_join_suffix(suffix, name),
                        kind="request",
                        report_properties=False,
                        scope="request-required-only",
                        stack_old=(),
                        stack_new=new_flat.stack,
                        depth=depth + 1,
                    )
            return

        for name in sorted(new_flat.required):
            prop_schema = new_flat.properties.get(name)
            if prop_schema is None:
                continue
            self._compare_schema(
                {},
                prop_schema,
                base=base,
                suffix=_join_suffix(suffix, name),
                kind="request",
                report_properties=False,
                scope="request-required-only",
                stack_old=(),
                stack_new=new_flat.stack,
                depth=depth + 1,
            )
        if new_flat.items is not None:
            self._compare_schema(
                {},
                new_flat.items,
                base=base,
                suffix=_join_items(suffix),
                kind="request",
                report_properties=False,
                scope="request-required-only",
                stack_old=(),
                stack_new=new_flat.stack,
                depth=depth + 1,
            )

    def _diff_request_required(self, old_flat: Any, new_flat: Any, base: str, suffix: str) -> None:
        added = new_flat.required - old_flat.required
        for name in sorted(added):
            child = _join_suffix(suffix, name)
            existed = name in old_flat.properties or name in old_flat.required
            if existed:
                detail = f"property became required: {name}"
            else:
                detail = f"required property added: {name}"
            self.add(
                "request-property-required-added",
                f"{base} {child}",
                detail,
                True,
            )

    def _diff_enum(self, old_enum: list[Any] | None, new_enum: list[Any] | None, location: str, kind: str) -> None:
        if old_enum is not None and new_enum is not None:
            removed = [value for value in old_enum if value not in new_enum]
            if not removed:
                return
            removed.sort(key=_enum_sort)
            rendered = ", ".join(_enum_text(value) for value in removed)
            self.add(
                "enum-value-removed",
                location,
                f"enum values removed: {rendered}",
                True,
            )
            return
        if kind == "request" and old_enum is None and new_enum is not None:
            rendered = ", ".join(_enum_text(value) for value in new_enum)
            self.add(
                "enum-value-removed",
                location,
                f"enum constraint added: {rendered}",
                True,
            )


def _join_suffix(suffix: str, name: str) -> str:
    if not suffix:
        return name
    return f"{suffix}.{name}"


def _join_items(suffix: str) -> str:
    if not suffix:
        return "[]"
    return f"{suffix}[]"


def _enum_sort(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _enum_text(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _paths(document: dict[str, Any]) -> dict[str, Any]:
    paths = document.get("paths")
    if not isinstance(paths, dict):
        return {}
    return {
        key: value
        for key, value in paths.items()
        if isinstance(key, str) and key.startswith("/")
    }


def _concrete(item: Any, root: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return {}
    resolved, _stack = deref_node(item, root, ())
    if is_marker(resolved) or not isinstance(resolved, dict):
        return None
    return resolved


def _methods(path_item: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in path_item.items():
        if isinstance(key, str) and key.lower() in _METHOD_INDEX:
            found[key.lower()] = value
    return found


def _sorted_methods(methods: set[str]) -> list[str]:
    return sorted(methods, key=lambda method: _METHOD_INDEX[method])


def _operation_location(method: str, path: str) -> str:
    return f"{method.upper()} {path}"


def _deref_dict(value: Any, root: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return "missing", {}
    resolved, _stack = deref_node(value, root, ())
    if is_marker(resolved) or not isinstance(resolved, dict):
        return "skip", {}
    return "ok", resolved


def _parameters(
    path_item: dict[str, Any],
    operation: dict[str, Any],
    root: dict[str, Any],
) -> dict[tuple[str, str], dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (path_item.get("parameters"), operation.get("parameters")):
        if not isinstance(source, list):
            continue
        for param in source:
            if not isinstance(param, dict):
                continue
            resolved, _stack = deref_node(param, root, ())
            if not isinstance(resolved, dict) or is_marker(resolved):
                continue
            if "name" not in resolved or "in" not in resolved:
                continue
            merged[_param_key(resolved)] = resolved
    return merged


def _param_key(param: dict[str, Any]) -> tuple[str, str]:
    where = str(param.get("in") or "").lower()
    name = str(param.get("name") or "")
    if where == "header":
        name = name.lower()
    return where, name


def _param_where_name(param: dict[str, Any]) -> tuple[str, str]:
    where = str(param.get("in") or "").lower()
    name = str(param.get("name") or "")
    return where, name


def _param_label(param: dict[str, Any]) -> str:
    where, name = _param_where_name(param)
    return f"{where}.{name}"


def _param_phrase(param: dict[str, Any]) -> str:
    where, name = _param_where_name(param)
    return f"{where} {name}"


def _is_required(param: dict[str, Any]) -> bool:
    if str(param.get("in") or "").lower() == "path":
        return True
    return param.get("required") is True


_DEFAULT_STYLE = {
    "query": "form",
    "path": "simple",
    "header": "simple",
    "cookie": "form",
}


def _effective_style(param: dict[str, Any]) -> str | None:
    """Return ``style``, or the OpenAPI default for ``in`` when it is omitted."""
    style = param.get("style")
    if isinstance(style, str) and style:
        return style
    return _DEFAULT_STYLE.get(str(param.get("in") or "").lower())


def _effective_explode(param: dict[str, Any], style: str | None) -> bool | None:
    """Return ``explode``. Omitted values are true only for style ``form``."""
    explode = param.get("explode")
    if isinstance(explode, bool):
        return explode
    if style is None:
        return None
    return style == "form"


def _style_text(style: str | None) -> str:
    return style if style is not None else "unspecified"


def _explode_text(explode: bool | None) -> str:
    if explode is None:
        return "unspecified"
    return "true" if explode else "false"


def _callback_names(value: Any) -> set[str]:
    if not isinstance(value, dict):
        return set()
    return {key for key in value if isinstance(key, str) and not key.startswith("x-")}


def _response_map(operation: dict[str, Any]) -> dict[str, Any]:
    responses = operation.get("responses")
    if not isinstance(responses, dict):
        return {}
    return {str(code): value for code, value in responses.items()}


def _is_success(code: str) -> bool:
    text = str(code).upper()
    if len(text) != 3 or text[0] != "2":
        return False
    rest = text[1:]
    return rest.isdigit() or rest == "XX"


def _media_base(media_type: str) -> str:
    """Return the type/subtype, ignoring parameters and letter case."""
    return media_type.split(";", 1)[0].strip().lower()


def _json_media(media_type: str) -> bool:
    return _media_base(media_type) == "application/json"


def _content_type_names(body: dict[str, Any]) -> dict[str, str]:
    """Map a normalized media type to the original key used in findings.

    When several keys share a type, the lexicographically first original key
    is the one reported.
    """
    content = body.get("content")
    if not isinstance(content, dict):
        return {}
    names: dict[str, str] = {}
    for key in content:
        if not isinstance(key, str):
            continue
        base = _media_base(key)
        if not base:
            continue
        current = names.get(base)
        if current is None or key < current:
            names[base] = key
    return names


def _json_schema(container: dict[str, Any]) -> Any:
    content = container.get("content")
    if not isinstance(content, dict):
        return None
    exact = content.get("application/json")
    if isinstance(exact, dict) and "schema" in exact:
        return exact.get("schema")
    for key, media in content.items():
        if (
            isinstance(key, str)
            and _json_media(key)
            and isinstance(media, dict)
            and "schema" in media
        ):
            return media.get("schema")
    return None


def _security_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _effective_security(operation: dict[str, Any], root: dict[str, Any]) -> list[Any]:
    if "security" in operation:
        return _security_list(operation.get("security"))
    return _security_list(root.get("security"))


def _normalize_requirements(security: Any) -> list[dict[str, tuple[str, ...]]]:
    if not isinstance(security, list):
        return []
    normalized: list[dict[str, tuple[str, ...]]] = []
    for requirement in security:
        if not isinstance(requirement, dict):
            continue
        schemes: dict[str, tuple[str, ...]] = {}
        for name, scopes in requirement.items():
            if not isinstance(name, str) or name.startswith("x-"):
                continue
            if isinstance(scopes, list):
                schemes[name] = tuple(str(scope) for scope in scopes)
            else:
                schemes[name] = ()
        normalized.append(schemes)
    return normalized


def _allows_anonymous(requirements: list[dict[str, tuple[str, ...]]]) -> bool:
    if not requirements:
        return True
    return any(len(requirement) == 0 for requirement in requirements)


def _requirement_satisfied(
    required: dict[str, tuple[str, ...]],
    provided: dict[str, tuple[str, ...]],
) -> bool:
    """True when a client that satisfied ``provided`` also satisfies ``required``."""
    for scheme, scopes in required.items():
        if scheme not in provided:
            return False
        if not set(scopes).issubset(set(provided[scheme])):
            return False
    return True


def _more_restrictive(old: Any, new: Any) -> bool:
    """True when a client that could call the old API may be rejected now.

    Security is an OR of requirements. Each requirement is an AND of schemes.
    An empty list, a missing list, or an empty requirement object allows
    anonymous calls. Adding an alternative is not more restrictive. Removing
    an alternative, adding a scheme, or adding a scope is.
    """
    old_reqs = _normalize_requirements(old)
    new_reqs = _normalize_requirements(new)
    if _allows_anonymous(new_reqs):
        return False
    if _allows_anonymous(old_reqs):
        return True
    concrete_old = [req for req in old_reqs if req]
    concrete_new = [req for req in new_reqs if req]
    for old_req in concrete_old:
        if not any(_requirement_satisfied(new_req, old_req) for new_req in concrete_new):
            return True
    return False


def _summarize_security(security: Any) -> str:
    if not isinstance(security, list) or not security:
        return "none"
    parts: list[str] = []
    for requirement in security:
        if not isinstance(requirement, dict) or not requirement:
            parts.append("anonymous")
            continue
        bits: list[str] = []
        for name, scopes in requirement.items():
            if not isinstance(name, str) or name.startswith("x-"):
                continue
            if isinstance(scopes, list) and scopes:
                rendered = ",".join(str(scope) for scope in scopes)
                bits.append(f"{name}[{rendered}]")
            else:
                bits.append(name)
        parts.append(" and ".join(bits) if bits else "anonymous")
    if not parts or all(part == "anonymous" for part in parts):
        return "none"
    return " or ".join(parts)


def _security_detail(old: Any, new: Any) -> str:
    return (
        "security requirement added "
        f"(was {_summarize_security(old)}, now {_summarize_security(new)})"
    )
