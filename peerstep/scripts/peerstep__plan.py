"""Peerstep. Read two public manifests and compute a stable-version rollout."""
import concurrent.futures
import datetime
import http.client
import importlib.util
from pathlib import Path
import json
import os
import re
import sys
from urllib.parse import quote

HOST = "registry.npmjs.org"
EXAMPLES = {
    "vite": ("Vite / CI runtime", "vite 6.3.5 7.0.0 20.18.0 sass=1.68.0"),
    "react": ("React DOM / paired release", "react-dom 18.3.1 19.0.0 22.14.0 react=18.3.1"),
    "ci": ("Vite / test new pins", "vite 6.3.5 7.0.0 20.19.0 sass=1.70.0"),
    "paired": ("React DOM / test new pins", "react-dom 18.3.1 19.0.0 22.14.0 react=19.0.0"),
    "plugin": ("Vite plugin / two constraints", "@vitejs/plugin-react 4.4.1 5.0.0 22.12.0 vite=6.3.5"),
}
USAGE = "Usage: plan PACKAGE FROM TO NODE [peer=version,peer=version]"
NAME = re.compile(r"(?:@[a-z0-9][a-z0-9_.-]*/)?[a-z0-9][a-z0-9_.-]*")
NUM = r"(?:0|[1-9][0-9]{0,8})"
STABLE = re.compile(rf"{NUM}\.{NUM}\.{NUM}")
ZERO = (0, 0, 0)
INFINITY = (10**12, 0, 0)


class Problem(Exception):
    """User-facing message, never third-party text."""


def version(value):
    if not STABLE.fullmatch(value):
        raise Problem("Use stable versions with three numbers, such as 20.19.0.")
    return tuple(map(int, value.split(".")))


def valid_name(value):
    return len(value) <= 100 and ".." not in value and bool(NAME.fullmatch(value))


def parse(words):
    if len(words) == 1 and words[0] in EXAMPLES:
        words = EXAMPLES[words[0]][1].split()
    if len(words) not in (4, 5):
        raise Problem(USAGE)
    package, old, new, node = words[:4]
    if not valid_name(package):
        raise Problem("Public package names only, such as vite or @vitejs/plugin-react.")
    if version(old) >= version(new):
        raise Problem("Choose a newer target version.")
    version(node)
    pins = {}
    if len(words) == 5:
        for pair in words[4].split(","):
            key, _, value = pair.partition("=")
            if not valid_name(key) or len(pins) >= 12:
                raise Problem("Supply up to 12 public peer pins, separated by commas.")
            if key in pins:
                raise Problem("Duplicate peer pin. Use one version per package.")
            version(value)
            pins[key] = value
    return package, old, new, node, pins


# Half-open intervals of stable triples. Unknown syntax must never imply a fit.
def bump(v, i):
    return v[:i] + (v[i] + 1,) + (0,) * (2 - i)


def interval(text):
    match = re.fullmatch(r"(<=|>=|<|>|=|\^|~)?v?([0-9xX.*]+)", text)
    if not match:
        raise ValueError()
    op, raw = match.groups()
    parts = raw.split(".")
    if len(parts) > 3:
        raise ValueError()
    while parts and parts[-1] in ("*", "x", "X"):
        parts.pop()
    if any(not re.fullmatch(NUM, p) for p in parts):
        raise ValueError()
    if not parts:
        if op:
            raise ValueError()
        return ZERO, INFINITY
    n = len(parts)
    v = tuple(map(int, parts)) + (0,) * (3 - n)
    end = bump(v, n - 1)
    if op == "^":
        i = next((i for i in range(n) if v[i]), n - 1)
        return v, bump(v, i)
    if op == "~":
        return v, bump(v, min(n - 1, 1))
    if op in (">=", ">"):
        return (v if op == ">=" else end), INFINITY
    if op in ("<=", "<"):
        return ZERO, (end if op == "<=" else v)
    return v, end


def ranges(text):
    if not isinstance(text, str) or len(text) > 240 or not text.strip():
        return None
    out = []
    try:
        for clause in text.split("||"):
            terms = re.sub(r"([<>=~^]) +", r"\1", clause).split()
            if not terms:
                return None
            if len(terms) == 3 and terms[1] == "-":
                terms = [">=" + terms[0], "<=" + terms[2]]
            bounds = [interval(t) for t in terms]
            lo, hi = max(a for a, _ in bounds), min(b for _, b in bounds)
            if lo < hi:
                out.append((lo, hi))
    except ValueError:
        return None
    return out


def fetch(package, release):
    path = "/" + quote(package, safe="@") + "/" + release
    conn = http.client.HTTPSConnection(HOST, timeout=5)
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "User-Agent": "Peerstep/1"})
        response = conn.getresponse()
        if response.status == 404:
            raise Problem(f"Release {release} not found. Check the public name and version.")
        if response.status == 429:
            raise Problem("npm rate limit. Wait before trying again.")
        if response.status != 200:
            raise Problem(f"npm returned HTTP {response.status}. Retry later.")
        data = response.read(1048577)
        if len(data) > 1048576:
            raise Problem("Manifest exceeds 1 MiB. No comparison made.")
        doc = json.loads(data)
        if not isinstance(doc, dict) or doc.get("name") != package or doc.get("version") != release:
            raise Problem("Registry identity mismatch. No comparison made.")
        return doc
    finally:
        conn.close()


def requirements(doc):
    peers = doc.get("peerDependencies", {})
    meta = doc.get("peerDependenciesMeta", {})
    engines = doc.get("engines", {})
    if not all(isinstance(d, dict) for d in (peers, meta, engines)):
        raise Problem("Unexpected manifest structure. Check the published release.")
    result = {}
    if "node" in engines:
        result["Node"] = engines["node"], False
    for key, spec in peers.items():
        settings = meta.get(key, {})
        if not valid_name(key) or not isinstance(settings, dict) or type(settings.get("optional", False)) is not bool:
            raise Problem("Unexpected peer metadata. No comparison made.")
        result[key] = spec, settings.get("optional", False)
    return result


def describe(req):
    if req is None:
        return "Not declared"
    text, optional = req
    if not isinstance(text, str) or not re.fullmatch(r"[0-9xXv.*^~|<>= +\-]{1,240}", text):
        text = "Unsupported range"
    return text + (" (optional)" if optional else "")


def status(req, pin):
    if req is None:
        return "Undeclared"
    bounds = ranges(req[0])
    if bounds is None:
        return "Review"
    if req[1] and not pin:
        return "Optional"
    if not bounds:
        return "Conflict"
    if not pin:
        return "Check pin"
    return "Fits" if any(a <= version(pin) < b for a, b in bounds) else "Conflict"


def candidate(before, after, pin):
    """Prefer a stable overlap without downgrades. A lower bound is not a published version."""
    target = ranges(after[0]) if after else None
    source = ranges(before[0]) if before else [(ZERO, INFINITY)]
    if not target or source is None:
        return None, None
    floor = version(pin) if pin else ZERO
    overlap = [max(a, c, floor) for a, b in source for c, d in target if max(a, c, floor) < min(b, d)]
    target_only = [max(c, floor) for c, d in target if max(c, floor) < d]
    if not target_only:
        return None, None
    low = ".".join(map(str, min(overlap or target_only)))
    if not STABLE.fullmatch(low):
        return None, None
    return low, bool(overlap)


def advice(key, before, after, pin):
    old, new = status(before, pin), status(after, pin)
    if after is None:
        return "Inspect", "No target constraint. Check release notes before removing anything."
    if new == "Optional":
        return "If installed", "Supply this peer's exact version if you use it."
    if new == "Review" or old == "Review":
        return "Review", "Range outside the stable subset. Verify manually in the package manager."
    if new == "Fits":
        if old == "Conflict":
            return "Together", "The proposed pin fits only the target. Change both in the same tested revision."
        return "Keep", "Keep this pin. Test both releases against it."
    low, shared = candidate(before, after, pin)
    if not low:
        return "Review", "No stable candidate at or above the supplied pin. Review the release choice."
    if shared:
        return "First", f"Shared floor {low}. Check a published {key} version in both ranges, then test it on the old release first."
    return "Together", f"No shared version at or above the pin. Target floor {low}. Check availability and test both changes together."


def card(title, subtitle, **fields):
    row = dict(title=title, subtitle=subtitle, heading=title, context=subtitle, old="-", new="-",
               pin="-", order="-", next_step=subtitle, source=HOST, icon="package", actions=[])
    return {**row, **fields}


def home():
    rows = []
    for key, (label, query) in EXAMPLES.items():
        name, old, new, node, pins = parse([key])
        rows.append(card(label, f"{name} {old} to {new} / Node {node}", old=old, new=new,
                         pin=query.split()[-1], order="Enter for live npm data",
                         next_step="=peerstep plan " + query, nav={"view": "plan", "arg": key}))
    rows.append(card("Plan your own upgrade", USAGE, order="Public names only",
                     next_step="Only the package and two versions go to npm. Pins stay local."))
    return rows


def nav_token(words):
    if len(words) == 1:
        return words[0]
    if any("_" in word for word in words):
        return None
    encoded = "_".join(words).replace("@", "_A").replace("/", "_S").replace("=", "_E").replace(",", "_C")
    return "q" + encoded if len(encoded) < 64 else None


def compare(view, words, docs, stamp):
    package, old, new, node, pins = parse(words)
    left, right = map(requirements, docs)
    keys = {"Node", *left, *right, *pins}
    if len(keys) > 44:
        raise Problem("More than 44 constraints. Use a full project resolver.")
    context = f"{package} {old} to {new}"
    source = HOST + " / " + stamp
    rows = []
    proposed = {"Node": node, **pins}
    for key in sorted(keys):
        prev, req = left.get(key), right.get(key)
        pin = node if key == "Node" else pins.get(key)
        prior, result = status(prev, pin), status(req, pin)
        order, tip = advice(key, prev, req, pin)
        if result == "Conflict" and pin and order in ("First", "Together"):
            proposed[key], _ = candidate(prev, req, pin)
        change = "Added" if not prev else "Removed" if not req else "Changed" if prev != req else "Same"
        if not prev and not req:
            change = "No declaration"
            tip = "Not constrained by either release. Confirm this pin separately."
        label = "New conflict" if result == "Conflict" and prior == "Fits" else result
        tone = {"Conflict": "danger", "Fits": "success", "Review": "warn", "Check pin": "warn"}.get(result, "info")
        rows.append(card(f"{key} / {label}", f"{change} | {describe(req)}"[:196],
                         badges=[{"label": order, "tone": tone}],
                         item=key, heading=key, context=context, prior=prior, result=result,
                         old=describe(prev), new=describe(req), pin=pin or "Not supplied",
                         order=order, next_step=tip, source=source,
                         icon="AlertCircle" if result == "Conflict" else "CheckCircle2" if result == "Fits" else "List"))
    priority = ["Conflict", "Review", "Check pin", "Fits", "Undeclared", "Optional"]
    rows.sort(key=lambda r: priority.index(r["result"]))
    if view == "matrix":
        for row in rows:
            row["nav"] = {"back": True}
            row["subtitle"] = f"{row['prior']} to {row['result']} | {stamp} | Left to return"
        return rows
    conflicts = sum(r["result"] == "Conflict" for r in rows)
    checks = sum(r["result"] in ("Review", "Check pin") or r["order"] == "Review" for r in rows)
    optional = sum(r["result"] == "Optional" for r in rows)
    together = sum(r["order"] == "Together" for r in rows)
    deprecated = bool(docs[1].get("deprecated"))
    verdict = "Deprecated target" if deprecated else "Resolve pins" if conflicts else "Review pins" if checks else "Test together" if together else "Test proposed pins"
    link = nav_token(words)
    tip = "Enter for the before/after matrix." if link else "Replace plan with matrix in this query to compare all rows."
    if deprecated:
        tip = "Choose another release. npm marks this target deprecated. " + tip
    count = "1 conflict" if conflicts == 1 else f"{conflicts} conflicts"
    coupled = "1 coupled change" if together == 1 else f"{together} coupled changes"
    summary = card(f"{package} / {verdict}", f"{count} | {checks} to check | {optional} optional unpinned",
                   heading=verdict, context=context, old=old, new=new, pin="Node " + node,
                   order=f"{coupled}. Check 'First' rows before 'Together'.",
                   next_step=tip, source=source, icon="GitMerge")
    if link:
        summary["nav"] = {"view": "matrix", "arg": link}
    finish = card("Verify in CI", "Test the clean install and keep a rollback point.",
                  context=context, old=old, new=new, pin="Node " + node, order="Last", source=source,
                  next_step="Review release notes. Regenerate and review the lockfile in a branch. Run CI on each supported Node version.")
    # A second live query tests changed pins. No project or manifest is edited.
    alternatives = []
    if proposed != {"Node": node, **pins} and not deprecated:
        trial = [package, old, new, proposed.pop("Node")]
        if proposed:
            trial.append(",".join(f"{k}={v}" for k, v in proposed.items()))
        token = nav_token(trial)
        detail = " / ".join(trial[3:])
        action = card("Recheck with proposed pins" if token else "Proposed pins", detail[:195],
                      context=context, old=old, new=new, pin=detail,
                      order="What if / floors only, check availability", source=source,
                      next_step="=peerstep plan " + " ".join(trial), icon="ArrowLeftRight")
        if token:
            action["nav"] = {"view": "plan", "arg": token}
        alternatives.append(action)
    return [summary, *alternatives, *rows, finish]


def run(args):
    while args and args[-1] == "none":
        args.pop()
    if not args or args == ["home"]:
        return home()
    view, *words = args
    if view not in ("plan", "matrix"):
        raise Problem(USAGE)
    if len(words) == 1 and words[0].startswith("q"):
        raw = words[0][1:]
        words = raw.replace("_A", "@").replace("_S", "/").replace("_E", "=").replace("_C", ",").split("_")
    package, old, new, _, _ = parse(words)
    if os.environ.get("BOLT_APP_FIXTURE") == "1":
        # Offline author checks only. No recordings are packed or used by default.
        source = Path(__file__).parent.parent / "fixtures" / "npm.json"
        if source.parent.parent.name != "peerstep" or not source.is_file():
            raise Problem("No author test data. Turn off sample mode.")
        samples = json.loads(source.read_text(encoding="utf-8"))
        docs = [samples.get(package + "@" + release) for release in (old, new)]
        if not all(docs):
            raise Problem("No sample for these releases.")
        result = compare(view, words, docs, "SAMPLE / offline")
        result[0]["title"] = "Sample data | " + result[0]["title"]
        return result
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        docs = list(pool.map(lambda v: fetch(package, v), (old, new)))
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return compare(view, words, docs, now)


def main(args):
    try:
        return run(args)
    except Problem as error:
        detail = str(error)
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        detail = "Could not read both npm releases. Check connectivity and retry."
    return [card("Comparison unavailable", detail, item="Unavailable", prior="-", result="No verdict",
                 order="Retry", source="No verdict", next_step=USAGE, icon="AlertCircle",
                 nav={"view": "home"})]


if __name__ == "__main__":
    # Only the adjacent, namespaced authoring kit is loaded. Boltex also
    # receives this file in the command so its approval covers both scripts.
    kit_path = Path(__file__).with_name("peerstep__bolt_app_kit.py")
    spec = importlib.util.spec_from_file_location("bolt_app_kit", kit_path)
    kit = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = kit
    spec.loader.exec_module(kit)
    args = sys.argv[1:]
    if args and Path(args[-1]) == kit_path:
        args.pop()
    kit.emit(main(args))
