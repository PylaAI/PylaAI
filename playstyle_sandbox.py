"""What a playstyle script may contain. Pyla checks every .pyla file with this before running it, and the API runs the same
file on every playstyle uploaded to the Community tab, so it only uses the standard library.

Playstyles run with no builtins, but the helpers hand them live objects (`walls` holds numpy arrays, whose tofile / dump
write files). So attributes are an allow list: a script may only read the names below. Scripts have no getattr, so every
attribute they use is written in the source, as `x.name` or in a match pattern (`case str(name=x)`).

content_hash is how a playstyle version is recognised: by the matches it plays, and on the Community tab."""
import ast
import hashlib
import math

# str.format reaches private attributes through its format string. f-strings are fine: their expressions are checked.
_UNSAFE_STR_METHODS = {"format", "format_map"}

_RANDOM_ATTRIBUTES = {
    "random", "uniform", "randint", "randrange", "choice", "choices", "shuffle", "sample", "seed", "getrandbits",
    "triangular", "gauss", "normalvariate", "lognormvariate", "expovariate", "betavariate", "gammavariate",
    "vonmisesvariate", "paretovariate", "weibullvariate",
}
_TIME_ATTRIBUTES = {
    "time", "time_ns", "perf_counter", "perf_counter_ns", "monotonic", "monotonic_ns", "process_time", "sleep",
}
# compute_enemy_movement's result (gameplay/tracking.py EnemyMotion)
_HELPER_RESULT_ATTRIBUTES = {"velocity", "confidence"}


def _public(*owners):
    return {name for owner in owners for name in dir(owner) if not name.startswith("_")}


ALLOWED_ATTRIBUTES = frozenset(
    (_public(math, str, list, dict, set, frozenset, tuple, int, float) - _UNSAFE_STR_METHODS)
    | _RANDOM_ATTRIBUTES | _TIME_ATTRIBUTES | _HELPER_RESULT_ATTRIBUTES
)

_FORBIDDEN_NAMES = frozenset({
    "exec", "eval", "compile", "getattr", "setattr", "delattr", "__import__", "open", "globals", "locals", "vars",
    "breakpoint",
})


def content_hash(text):
    """SHA-256 of a .pyla file's text, the same after a copy that changed line endings or the end of the file."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").rstrip()
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _bound_names(node):
    """Names a node gives to something without an ast.Name (parameters, `except ... as x`, match captures...)."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ExceptHandler)):
        return [node.name]
    if isinstance(node, (ast.arg, ast.keyword)):
        return [node.arg]
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return node.names
    if isinstance(node, (ast.MatchAs, ast.MatchStar)):
        return [node.name]
    if isinstance(node, ast.MatchMapping):
        return [node.rest]
    return []


def is_safe_ast(code_str):
    """(True, None), or (False, why the script is refused)."""
    try:
        tree = ast.parse(code_str)
    except SyntaxError as e:
        return False, f"Syntax Error: {e}"
    except (ValueError, RecursionError, MemoryError):
        return False, "The script cannot be read (null characters, or nested too deeply)."

    for node in ast.walk(tree):
        # 1. Only known attributes
        attributes = [node.attr] if isinstance(node, ast.Attribute) else (
            node.kwd_attrs if isinstance(node, ast.MatchClass) else [])
        for name in attributes:
            if name not in ALLOWED_ATTRIBUTES:
                return False, f"Attribute '{name}' is not available to playstyle scripts."
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
            return False, "Changing object attributes is not allowed in playstyle scripts."

        # 2. No imports and no class definitions
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return False, "Imports are not allowed in playstyle scripts."
        if isinstance(node, ast.ClassDef):
            return False, "Class definitions are not allowed in playstyle scripts."

        # 3. No interpreter internals, no eval, exec, compile, etc.
        if isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            return False, f"Call to '{node.id}' is forbidden."
        for name in [node.id] if isinstance(node, ast.Name) else _bound_names(node):
            if name and name.startswith("__"):
                return False, "Interpreter internals are not available to playstyle scripts."

    return True, None
