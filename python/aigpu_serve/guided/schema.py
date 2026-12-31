# SPDX-License-Identifier: Apache-2.0
"""Compile a finite, explicitly supported subset of JSON Schema 2020-12."""

from __future__ import annotations

import json
import re

from ..errors import InvalidRequest, ResourceLimit, check, integer
from ..tokenizer import text
from .expressions import either, optional, separated, sequence
from .json_values import BOOLEAN, choices, integers, numbers, quote, strings


_TYPES = {
    "null": set(),
    "boolean": set(),
    "string": {"minLength", "maxLength"},
    "integer": {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"},
    "number": set(),
    "array": {"items", "minItems", "maxItems"},
    "object": {"properties", "required", "additionalProperties"},
}
_DESCRIPTIVE = {"title", "description"}
_DIALECT = "https://json-schema.org/draft/2020-12/schema"


def _shape(obj, *, depth=0):
    check(depth <= 64, "schema JSON nesting limit", ResourceLimit)
    if type(obj) is dict:
        for key, value in obj.items():
            check(type(key) is str, "schema keys must be strings")
            _shape(value, depth=depth + 1)
    elif type(obj) is list:
        for value in obj:
            _shape(value, depth=depth + 1)
    else:
        check(obj is None or type(obj) in (bool, int, float, str), "expected JSON schema data")


def schema_source(value):
    """Snapshot JSON data in insertion order. Property order affects the grammar."""
    check(type(value) is dict, "expected a JSON schema object")
    try:
        _shape(value)
        data = quote(value)
    except InvalidRequest:
        raise
    except (ValueError, OverflowError, RecursionError, RuntimeError) as exc:
        raise InvalidRequest("invalid JSON schema document") from exc
    return text(data, "JSON schema", maximum=65536)


def _only(schema, allowed):
    unknown = schema.keys() - allowed - _DESCRIPTIVE
    if unknown:
        name = min(unknown)
        name = name if name.isascii() and name.isprintable() and len(name) <= 80 else "(key)"
        raise InvalidRequest(f"unsupported JSON schema keyword {name}")


def _def_name(value):
    check(type(value) is str and re.fullmatch(r"[A-Za-z_][-A-Za-z0-9_.]{0,127}", value),
          "invalid schema definition name")
    return value


class _Compiler:
    def __init__(self, schema):
        self.definitions = schema.pop("$defs", {})
        check(type(self.definitions) is dict and len(self.definitions) <= 256,
              "expected at most 256 local definitions")
        check(schema.pop("$schema", _DIALECT) == _DIALECT, "unsupported JSON schema dialect")
        for name, definition in self.definitions.items():
            _def_name(name)
            check(type(definition) is dict, "definition must be a schema")
        self.nodes = 0
        self.active = set()
        self.compiled = {}
        self.root = schema

    def _reference(self, key, depth):
        check(type(key) is str and key.startswith("#/$defs/"), "only local $defs references are supported")
        name = _def_name(key.removeprefix("#/$defs/"))
        check(name in self.definitions, "unresolved local schema definition")
        check(name not in self.active, "recursive schema definitions are unsupported")
        if name not in self.compiled:
            self.active.add(name)
            try:
                self.compiled[name] = self._visit(self.definitions[name], depth + 1)
            finally:
                self.active.remove(name)
        return self.compiled[name]

    def compile(self):
        result = self._visit(self.root, 0)
        # Validate unused definitions too, so unsupported constraints
        # never appear to have been accepted by this interpreter.
        for name in self.definitions:
            self._reference("#/$defs/" + name, 0)
        return result

    def _visit(self, schema, depth):
        self.nodes += 1
        check(self.nodes <= 1024 and depth <= 24, "schema expansion limit", ResourceLimit)
        check(type(schema) is dict, "expected an object schema")
        for field in _DESCRIPTIVE & schema.keys():
            text(schema[field], field, maximum=8192, empty=True)
        if "$ref" in schema:
            _only(schema, {"$ref"})
            return self._reference(schema["$ref"], depth)
        if "enum" in schema or "const" in schema:
            _only(schema, {"type", "const", "enum"})
            return choices(schema)
        if "anyOf" in schema:
            _only(schema, {"anyOf"})
            branches = schema["anyOf"]
            check(type(branches) is list and 1 <= len(branches) <= 64, "expected 1 to 64 schema alternatives")
            return either(*(self._visit(item, depth + 1) for item in branches))
        kind = schema.get("type")
        if type(kind) is list:
            check(len(kind) == 2 and "null" in kind, "only nullable type pairs are supported")
            other = kind[0] if kind[1] == "null" else kind[1]
            check(other != "null" and type(other) is str, "invalid nullable type")
            return either("null", self._visit({**schema, "type": other}, depth + 1))
        check(type(kind) is str and kind in _TYPES, "missing or unsupported JSON schema type")
        _only(schema, _TYPES[kind] | {"type"})
        if kind == "null":
            return "null"
        if kind == "boolean":
            return BOOLEAN
        if kind == "integer":
            return integers(schema)
        if kind == "number":
            return numbers()
        if kind == "string":
            return strings(schema)
        if kind == "array":
            return self._array(schema, depth)
        return self._object(schema, depth)

    def _array(self, schema, depth):
        check("items" in schema, "array schema requires items")
        child = self._visit(schema["items"], depth + 1)
        low = integer(schema.get("minItems", 0), "minItems", 0, 65536)
        high = None
        if "maxItems" in schema:
            high = integer(schema["maxItems"], "maxItems", low, 65536)
        return sequence("[", separated(child, ",", low, high), "]")

    def _object(self, schema, depth):
        check(schema.get("additionalProperties", False) is False,
              "only closed object shapes are supported")
        fields = schema.get("properties")
        check(type(fields) is dict and len(fields) <= 128, "object needs at most 128 properties")
        required = schema.get("required", [])
        check(type(required) is list and all(type(name) is str for name in required),
              "required must be a list of property names")
        names = set(required)
        check(len(names) == len(required) and names <= fields.keys(),
              "duplicate or unknown required property")
        entries = []
        for name, spec in fields.items():
            text(name, "property name", maximum=2048, empty=True)
            entries.append((sequence(quote(name), ":", self._visit(spec, depth + 1)), name in names))
        if not entries:
            return "{}"
        if names:
            middle = self._anchored(entries)
        else:
            middle = self._optional(entries)
        return sequence("{", middle, "}")

    @staticmethod
    def _anchored(entries):
        # Properties before the first required member own their trailing
        # comma. Every later member owns its leading comma.
        parts = []
        started = False
        for field, required in entries:
            if not started:
                if required:
                    started = True
                    parts.append(field)
                else:
                    parts.append(optional(sequence(field, ",")))
            else:
                suffix = sequence(",", field)
                parts.append(suffix if required else optional(suffix))
        return sequence(*parts)

    @staticmethod
    def _optional(entries):
        # Maintain a nonempty prefix language. The next field can be
        # the first selected property, or can extend a nonempty prefix.
        # Each new step mentions the previous prefix exactly once.
        nonempty = entries[0][0]
        for field, _ in entries[1:]:
            nonempty = either(field, sequence(nonempty, optional(sequence(",", field))))
        return optional(nonempty)


def compile_source(source):
    return _Compiler(json.loads(source)).compile()


def json_schema(value):
    """Return a language of compact serializations satisfying a supported schema."""
    return compile_source(schema_source(value))
