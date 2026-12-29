import json
import re
from pathlib import Path
from typing import List, Tuple

# Matches $hostConfig.key and ($hostConfig).key
HOST_KEY = re.compile(r"\$hostConfig\)?\.(\w+)")


def host_key_mismatches(chart_dir: Path) -> Tuple[List[str], List[str]]:
    """Compare the hosts.<host> keys read by templates with those in the schema.

    Returns the keys missing from the schema and the keys no template reads.
    """
    schema = json.loads((chart_dir / "values.schema.json").read_text())
    workload = schema["properties"]["workloads"]["additionalProperties"]
    host = workload["properties"]["hosts"]["additionalProperties"]
    schema_keys = set(host["properties"])

    template_keys = set()
    for path in (chart_dir / "templates").rglob("*"):
        if path.is_file():
            template_keys.update(HOST_KEY.findall(path.read_text()))

    return sorted(template_keys - schema_keys), sorted(schema_keys - template_keys)
