import json
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from ruamel.yaml import YAML

from .templates import Key, read_templates

HOST = ("workloads", "*", "hosts", "*")


def load_schema(chart_dir: Path) -> Dict[str, Any]:
    return json.loads((chart_dir / "values.schema.json").read_text())


def expand(schema: Dict[str, Any], node: Any) -> Iterator[Dict[str, Any]]:
    """Yield a schema node and the nodes behind its $ref, allOf, anyOf and oneOf."""
    if not isinstance(node, dict):
        return
    yield node
    if "$ref" in node:
        target = schema
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        yield from expand(schema, target)
    for keyword in ("allOf", "anyOf", "oneOf"):
        for option in node.get(keyword, []):
            yield from expand(schema, option)


def schema_key(schema: Dict[str, Any], path: Key) -> Optional[Key]:
    """Return a path as the schema names it, or None if it is not defined."""
    nodes = list(expand(schema, schema))
    result: Key = ()
    for key in path:
        found = [n["properties"][key] for n in nodes if key in n.get("properties", {})]
        if not found:
            # Names chosen by the user, such as workloads.<name>, and list items
            key = "*"
            keywords = ("additionalProperties", "items")
            found = [n[k] for n in nodes for k in keywords if n.get(k)]
        # An object that lists no properties accepts anything
        if True in found or not (found or any("properties" in n for n in nodes)):
            return result + (key,)
        if not found:
            return None
        result += (key,)
        nodes = list(expand(schema, {"anyOf": found}))
    return result


def values_missing_from_schema(chart_dir: Path) -> List[str]:
    """Return keys set in values.yaml that the schema does not define."""
    schema = load_schema(chart_dir)
    missing = []

    def walk(value: Any, path: Key) -> None:
        if schema_key(schema, path) is None:
            missing.append(".".join(path))
        elif isinstance(value, dict):
            for key, child in value.items():
                walk(child, path + (key,))
        elif isinstance(value, list):
            for item in value:
                walk(item, path + ("*",))

    walk(YAML(typ="safe").load(chart_dir / "values.yaml"), ())
    return missing


def host_schema_keys(schema: Dict[str, Any]) -> Set[Key]:
    """Return every key the schema defines for a host, at any depth."""
    keys = set()

    def walk(node: Any, path: Key) -> None:
        for n in expand(schema, node):
            children = dict(n.get("properties", {}))
            for keyword in ("additionalProperties", "items"):
                if isinstance(n.get(keyword), dict):
                    children["*"] = n[keyword]
            for key, child in children.items():
                keys.add(path + (key,))
                walk(child, path + (key,))

    workload = schema["properties"]["workloads"]["additionalProperties"]
    walk(workload["properties"]["hosts"]["additionalProperties"], HOST)
    return keys


def template_mismatches(chart_dir: Path) -> Tuple[List[str], List[str]]:
    """Return keys templates read that the schema does not define, and host keys
    in the schema that no template reads."""
    schema = load_schema(chart_dir)
    missing, used, whole = set(), set(), set()
    for reads in read_templates(chart_dir):
        for paths in reads.keys - {frozenset([p]) for p in reads.assigned}:
            found = {schema_key(schema, p) for p in paths} - {None}
            used |= found
            if not found:
                missing.add(" or ".join(sorted(".".join(p) for p in paths)))
        whole |= {schema_key(schema, p) for p in reads.whole} - {None}

    def is_used(key: Key) -> bool:
        parents = (key[:i] for i in range(len(HOST) + 1, len(key)))
        return key in used or key[-1] == "*" or any(p in whole for p in parents)

    unused = {k for k in host_schema_keys(schema) if not is_used(k)}
    return sorted(missing), sorted(".".join(k) for k in unused)
