"""Bounded, non-executing hints about the plugin's reporting period.

Keep a small vocabulary of period/date tokens. All other names are local
placeholders, and no recovered expression is ever used in a request.
"""

import re

_TOKEN = re.compile(
    r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|\x60(?:\\.|[^\x60\\])*\x60"""
    r"|[a-zA-Z_$][a-zA-Z0-9_$]*|[0-9]+(?:\.[0-9]+)?"
    r"|===?|!==?|=>|\|\||&&|\?\?|\?\.|[^\s]"
)
_NAME = re.compile(r"[a-zA-Z_$][a-zA-Z0-9_$]*")
_PERIOD = re.compile(
    r"day|week|month|year|daily|weekly|monthly|yearly|today|[dwmy]|[0-9]|"
    r"yyyy(?:[-/]?mm(?:[-/]?dd)?)?|yyyy[-/]?ww|wh|kwh",
    re.IGNORECASE | re.ASCII,
)
_KEYS = ("type", "week", "month", "year", "date", "startDate", "endDate")
_WORDS = frozenset(
    [
        "this",
        "new",
        "Date",
        "String",
        "Number",
        "parseInt",
        "Math",
        "floor",
        "ceil",
        "round",
        "moment",
        "dayjs",
        "true",
        "false",
        "null",
        "undefined",
        "getDay",
        "getUTCDay",
        "getDate",
        "getMonth",
        "getFullYear",
        "getWeek",
        "weekday",
        "isoWeek",
        "day",
        "week",
        "month",
        "year",
        "WEEK",
        "MONTH",
        "YEAR",
        "startOf",
        "endOf",
        "format",
        "dateFormat",
        "valueOf",
        "toString",
        "toUpperCase",
        "toLowerCase",
        "type",
        "index",
        "activeIndex",
        "selectedIndex",
        "tabIndex",
        "currentIndex",
        "currentTab",
        "state",
        "props",
        "dateType",
        "period",
        "timeType",
        "startDate",
        "endDate",
        "locale",
    ]
)
_OPERATORS = frozenset(
    [
        "(",
        ")",
        "[",
        "]",
        "{",
        "}",
        ",",
        ".",
        "?.",
        "?",
        ":",
        "!",
        "+",
        "-",
        "/",
        "*",
        "%",
        "<",
        ">",
        "==",
        "===",
        "!=",
        "!==",
        "||",
        "&&",
        "??",
    ]
)
_SMALL = frozenset(
    [
        "0",
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
        "9",
        "10",
        "12",
        "24",
        "31",
        "52",
        "53",
        "100",
        "1000",
    ]
)


def _value(tokens, start):
    """Return one expression, keeping commas inside calls and array indexes."""
    depth = 0
    for pos in range(start, min(len(tokens), start + 70)):
        token = tokens[pos]
        if depth == 0 and token in (",", ";", ")", "]", "}"):
            return tokens[start:pos]
        if token in ("(", "[", "{"):
            depth += 1
        elif token in (")", "]", "}"):
            depth -= 1
    return tokens[start : start + 70]


def _render(tokens, aliases):
    """Show the shape and allowlisted literals, never arbitrary identifiers."""
    out = []
    for token in tokens[:48]:
        if token in _OPERATORS or token in _WORDS or token in _SMALL:
            out.append(token)
        elif token[0] in ("'", '"', chr(96)):
            literal = token[1:-1]
            out.append(
                '"' + literal + '"' if _PERIOD.fullmatch(literal) else "<string>"
            )
        elif _NAME.fullmatch(token):
            out.append(aliases.setdefault(token, f"v{len(aliases)}"))
        else:
            out.append("<number>" if token[0].isdigit() else "?")
    return " ".join(out)


def _properties(body):
    tokens = _TOKEN.findall(body)
    pos = 0
    while pos < len(tokens):
        key = tokens[pos].strip("'\"")
        if tokens[pos + 1 : pos + 2] == [":"]:
            pos += 2
            value = _value(tokens, pos)
            pos += len(value)
        else:
            value = [tokens[pos]]
            pos += 1
        if key in _KEYS and value:
            yield key, value
        if tokens[pos : pos + 1] != [","]:
            break
        pos += 1


def _bindings(before, roots, aliases):
    """Show possible assignments, without claiming to resolve JavaScript scope."""
    result = []
    seen = set()
    for pos in range(len(before) - 3, -1, -1):
        name = before[pos]
        if name not in roots or name in seen or before[pos + 1] not in ("=", ":"):
            continue
        value = _value(before, pos + 2)
        if not value or "{" in value:
            continue
        seen.add(name)
        result.append(_render([name], aliases) + " = " + _render(value, aliases))
        roots.update(t for t in value if _NAME.fullmatch(t) and t not in _WORDS)
        if len(result) >= 6:
            break
    return result


def call_argument(text, start):
    """Find short scalar/array arguments even in a different UI module."""
    tokens = _TOKEN.findall(text[start : start + 260])
    value = _value(tokens, 0)
    if not value or "{" in value or len(value) >= len(tokens):
        return None
    if tokens[len(value)] not in (",", ")") or tokens[
        len(value) + 1 : len(value) + 2
    ] == ["{"]:
        return None
    if not any(
        token in _SMALL or token in _WORDS or _PERIOD.fullmatch(token.strip("'\""))
        for token in value
    ):
        return None
    return _render(value, {})


def _week_assignments(before, after, prop, aliases):
    """Look for writes to the week property without inferring defaults."""
    results = []
    for tokens in (before, after):
        for pos, token in enumerate(tokens[:-2]):
            if token.strip("'\"") != "week" or tokens[pos + 1] not in ("=", ":"):
                continue
            right = _value(tokens, pos + 2)
            if not right or "{" in right:
                continue
            same = (
                prop
                and prop[-1] == "week"
                and pos + 1 >= len(prop)
                and tokens[pos + 1 - len(prop) : pos + 1] == prop
            )
            label = "same_path" if same and len(prop) > 1 else "nearby_key"
            hint = {"relation": label, "value": _render(right, aliases)}
            if hint not in results:
                results.append(hint)
    return sorted(results, key=lambda item: item["relation"] != "same_path")[:8]


def period_hints(text, offset, obj, symbol, relation):
    """Summarize fields for a possible actual argument in the current window."""
    aliases = {}
    props = dict(_properties(obj[1]))
    if "type" not in props:
        return None
    fields = {k: _render(v, aliases) for k, v in props.items()}
    roots = {
        t
        for value in props.values()
        for t in value
        if _NAME.fullmatch(t) and t != "this"
    }
    start, end = offset + obj.start(), offset + obj.end()
    before = _TOKEN.findall(text[max(0, start - 1350) : start])
    after = _TOKEN.findall(text[end : end + 1100])
    bindings = _bindings(before, roots, aliases)
    comparisons = []
    for tokens in (before, after):
        for i, op in enumerate(tokens[1:-1], start=1):
            if op not in ("==", "===", "!=", "!=="):
                continue
            left, right = i - 1, i + 1
            while left >= 2 and tokens[left - 1] in (".", "?.") and i - left < 9:
                left -= 2
            while (
                right + 2 < len(tokens)
                and tokens[right + 1] in (".", "?.")
                and right - i < 9
            ):
                right += 2
            if tokens[i - 1] not in roots and tokens[right] not in roots:
                continue
            if not any(
                t in _SMALL or _PERIOD.fullmatch(t.strip("'\""))
                for t in (tokens[i - 1], tokens[i + 1])
            ):
                continue
            rendered = _render(tokens[left : right + 1], aliases)
            if rendered not in comparisons and len(comparisons) < 8:
                comparisons.append(rendered)
    return {
        "symbol": symbol,
        "relation": relation,
        "fields": fields,
        "possible_bindings": bindings,
        "nearby_comparisons": comparisons,
        "week_assignments": _week_assignments(
            _TOKEN.findall(text[max(0, start - 6000) : start]),
            _TOKEN.findall(text[end : end + 6000]),
            props["week"],
            aliases,
        )
        if "week" in props
        else [],
    }
