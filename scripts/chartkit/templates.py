import re
from pathlib import Path
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Set, Tuple

COMMENT = re.compile(r"\{\{-?\s*/\*.*?\*/\s*-?\}\}", re.DOTALL)
ACTION = re.compile(r"\{\{-?(.*?)-?\}\}", re.DOTALL)
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|:=|\)(?:\.[\w.]+)?|[(|,=]|[^\s()|,="]+')

# Functions that return one of their arguments
PASS_THROUGH = {"deepCopy", "default", "mergeOverwrite", "omit"}

# A path in values.yaml. "*" is any list item or any name chosen by the user.
Key = Tuple[str, ...]


class Value(NamedTuple):
    """Where a template expression can point, plus any plain strings in it."""

    paths: FrozenSet[Key] = frozenset()
    words: Tuple[str, ...] = ()


class Reads:
    """The values.yaml paths a template reads."""

    def __init__(self) -> None:
        # Each read lists its alternatives, since merged dicts have several sources
        self.keys: Set[FrozenSet[Key]] = set()
        # Passed on in full, so everything below is used
        self.whole: Set[Key] = set()
        # Set by the template itself
        self.assigned: Set[Key] = set()


class TemplateReader:
    def __init__(self) -> None:
        self.reads = Reads()
        self.scopes: List[Dict[str, Value]] = [{}]
        # The variable being changed by set
        self.target = ""

    def read(self, template: str) -> Reads:
        for action in ACTION.findall(COMMENT.sub("", template)):
            if tokens := TOKEN.findall(action):
                self.run(tokens)
        return self.reads

    def run(self, tokens: List[str]) -> None:
        keyword = tokens[0]
        if keyword in ("end", "else") and len(self.scopes) > 1:
            self.scopes.pop()
        if keyword == "else":
            self.scopes.append({})
            tokens = tokens[1:]
        elif keyword in ("if", "range", "with", "define", "block"):
            self.scopes.append({})
        if tokens and tokens[0] in ("if", "range", "with"):
            tokens = tokens[1:]

        names: List[str] = []
        operator = next((t for t in tokens[:4] if t in (":=", "=")), None)
        if operator:
            split = tokens.index(operator)
            names = [t for t in tokens[:split] if t != ","]
            tokens = tokens[split + 1 :]

        value = self.evaluate(list(tokens))
        if keyword == "range":
            value = self.items(value)
        if operator == "=":
            self.reassign(names[0], value)
        elif names:
            self.scopes[-1][names[-1]] = value

    def lookup(self, name: str) -> Optional[Value]:
        return next((s[name] for s in reversed(self.scopes) if name in s), None)

    def reassign(self, name: str, value: Value) -> None:
        """Keep the old paths too, since the assignment may be inside an if."""
        scope = next((s for s in reversed(self.scopes) if name in s), self.scopes[-1])
        old = scope.get(name, Value())
        scope[name] = Value(old.paths | value.paths, value.words)

    def child(self, value: Value, key: str) -> Value:
        paths = frozenset(p + (key,) for p in value.paths)
        if paths:
            self.reads.keys.add(paths)
        return Value(paths)

    def items(self, value: Value) -> Value:
        return Value(frozenset(p + ("*",) for p in value.paths), value.words)

    def evaluate(self, tokens: List[str]) -> Value:
        """Evaluate tokens up to the closing parenthesis or the end."""
        function, args, piped = "", [], []
        while tokens:
            token = tokens.pop(0)
            if token == "(":
                args.append(self.evaluate(tokens))
            elif token.startswith(")"):
                value = self.call(function, args + piped)
                for key in token[2:].split(".") if len(token) > 1 else []:
                    value = self.child(value, key)
                return value
            elif token == "|":
                piped = [self.call(function, args + piped)]
                function, args = "", []
            elif token[0] in '"$.':
                if function == "set" and not args:
                    self.target = token
                args.append(self.operand(token))
            elif not function and not args:
                function = token
            else:
                args.append(Value())
        return self.call(function, args + piped)

    def operand(self, token: str) -> Value:
        if token.startswith('"'):
            return Value(words=(token.strip('"'),))
        name, *keys = token.split(".")
        keys = [k for k in keys if k]
        if "Values" in keys:
            value = Value(frozenset([()]))
            keys = keys[keys.index("Values") + 1 :]
        elif not name and keys[:1] == ["workloads"]:
            # Helpers are given the formatted workloads as .workloads
            value = Value(frozenset([()]))
        else:
            value = self.lookup(name) or Value()
        for key in keys:
            value = self.child(value, key)
        return value

    def call(self, function: str, args: List[Value]) -> Value:
        if not args:
            return Value()
        if not function:
            return args[0]
        if function in PASS_THROUGH:
            return Value(frozenset().union(*(a.paths for a in args)))
        if function in ("index", "get", "hasKey"):
            value = args[0]
            for key in args[1:]:
                value = self.children(value, key)
            return value if function != "hasKey" else Value()
        if function == "dig":
            value = args[-1]
            for key in args[:-2]:
                value = self.children(value, key)
            return value
        if function == "list":
            return Value(words=tuple(w for a in args for w in a.words))
        if function == "include" and "mozcloud.formatter.workloads" in args[0].words:
            return Value(frozenset([("workloads",)]))
        if function == "fromYaml":
            return args[0]
        if function == "toYaml":
            self.reads.whole |= args[0].paths
        if function == "set" and args[1].words:
            self.reads.whole |= args[2].paths
            self.reads.assigned |= {
                p + (w,) for p in args[0].paths for w in args[1].words
            }
        elif function == "set":
            # Collects items in another dict, e.g. only the enabled backends
            parents = {p[:-1] for p in args[2].paths if p[-1:] == ("*",)}
            self.reassign(self.target, Value(frozenset(parents)))
        return Value()

    def children(self, value: Value, key: Value) -> Value:
        """Look up a key given as a string, a loop variable or an unknown name."""
        if not key.words:
            return self.items(value)
        found = [self.child(value, word) for word in key.words]
        return Value(frozenset().union(*(f.paths for f in found)))


def template_reads(chart_dir: Path) -> List[Reads]:
    """Return what each template in the chart reads from values.yaml."""
    return [
        TemplateReader().read(path.read_text())
        for path in sorted((chart_dir / "templates").rglob("*"))
        if path.is_file()
    ]
