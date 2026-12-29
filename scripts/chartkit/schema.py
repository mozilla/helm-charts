import json
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Set, Tuple

from ruamel.yaml import YAML

COMMENT = re.compile(r"\{\{-?\s*/\*.*?\*/\s*-?\}\}", re.DOTALL)
ACTION = re.compile(r"\{\{-?(.*?)-?\}\}", re.DOTALL)

# Stripped so that deepCopy (default dict $x) reads as $x
WRAPPER = re.compile(r"\b(?:deepCopy|default dict|mergeOverwrite) ")
PARENS = re.compile(r"\((\$[\w.]+)\)")

ASSIGN = re.compile(r"^(\$\w+) :?= ((?:\$.*)?)")
LOOP = re.compile(r'^range (\$\w+) := list((?: "\w+")+)')

# $dict.key, index $dict "key", index $dict $field and dig "key" default $dict
DOT = re.compile(r"\$[\w.]+")
LOOKUP = re.compile(r'\b(?:get|hasKey|index) (\$[\w.]+)((?: "\w+")+| \$\w+)')
DIG = re.compile(r'\bdig ((?:"\w+" )+)\S+ (\$[\w.]+)')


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


def values_missing_from_schema(chart_dir: Path) -> List[str]:
    """Return keys set in values.yaml that the schema does not define."""
    schema = load_schema(chart_dir)
    values = YAML(typ="safe").load(chart_dir / "values.yaml")
    missing = []

    def walk(value: Any, node: Dict[str, Any], path: str) -> None:
        nodes = list(expand(schema, node))
        if isinstance(value, list):
            items = [n["items"] for n in nodes if "items" in n]
            for item in value if items else []:
                walk(item, {"anyOf": items}, f"{path}[]")
        elif isinstance(value, dict):
            for key, child in value.items():
                child_path = f"{path}.{key}" if path else key
                found = [
                    n["properties"][key]
                    for n in nodes
                    if key in n.get("properties", {})
                ]
                # Names chosen by the user, such as workloads.<name>
                found = found or [
                    n["additionalProperties"]
                    for n in nodes
                    if n.get("additionalProperties")
                ]
                if True in found:
                    continue
                if found:
                    walk(child, {"anyOf": found}, child_path)
                else:
                    missing.append(child_path)

    walk(values, schema, "")
    return missing


def host_schema_keys(chart_dir: Path) -> Set[str]:
    """Return the host keys in the schema, e.g. api or options.timeoutSec."""
    schema = load_schema(chart_dir)
    workload = schema["properties"]["workloads"]["additionalProperties"]
    host = workload["properties"]["hosts"]["additionalProperties"]
    keys = set(host["properties"])

    def walk(node: Dict[str, Any], path: str) -> None:
        for n in expand(schema, node):
            for key, child in n.get("properties", {}).items():
                keys.add(f"{path}.{key}")
                walk(child, f"{path}.{key}")

    walk(host["properties"]["options"], "options")
    return keys


def host_template_keys(template: str) -> Set[str]:
    """Return the host keys a template reads, e.g. api or options.timeoutSec."""
    # Where each variable points, e.g. $iap -> options.iap
    variables: Dict[str, List[str]] = {"$hostConfig": []}
    loops: Dict[str, List[str]] = {}
    keys = set()

    def resolve(reference: str) -> Any:
        name, *path = reference.split(".")
        return variables[name] + path if name in variables else None

    def add(reference: str, path: List[str]) -> None:
        base = resolve(reference)
        if base is None:
            return
        full = base + path
        # Only options is compared below the top level
        depth = len(full) if full[:1] == ["options"] else 1
        keys.update(".".join(full[:i]) for i in range(1, depth + 1) if full)

    for action in ACTION.findall(COMMENT.sub("", template)):
        action = WRAPPER.sub("", " ".join(action.split()))
        while PARENS.search(action):
            action = PARENS.sub(r"\1", action)

        for reference in DOT.findall(action):
            add(reference, [])
        for reference, args in LOOKUP.findall(action):
            if '"' in args:
                add(reference, re.findall(r"\w+", args))
            else:
                for key in loops.get(args.strip(), []):
                    add(reference, [key])
        for path, reference in DIG.findall(action):
            add(reference, re.findall(r"\w+", path))

        if loop := LOOP.match(action):
            loops[loop[1]] = re.findall(r"\w+", loop[2])
        if assign := ASSIGN.match(action):
            bases = [resolve(r) for r in DOT.findall(assign[2])]
            bases = [b for b in bases if b is not None]
            if bases:
                variables[assign[1]] = bases[0]
            else:
                variables.pop(assign[1], None)

    return keys


def host_key_mismatches(chart_dir: Path) -> Tuple[List[str], List[str]]:
    """Return host keys missing from the schema and host keys no template reads."""
    schema_keys = host_schema_keys(chart_dir)
    template_keys = set()
    for path in (chart_dir / "templates").rglob("*"):
        if path.is_file():
            template_keys |= host_template_keys(path.read_text())

    return sorted(template_keys - schema_keys), sorted(schema_keys - template_keys)
