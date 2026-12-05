"""Builds and prints the result of a conformance run (CPython only)."""

import datetime
import json

from . import client_side, requirements
from .broker import SCRIPT
from .perf import platform_info


def _pct(sorted_values, q):
    return sorted_values[min(len(sorted_values) - 1, int(q * len(sorted_values)))]


def _stats(values):
    v = sorted(values)
    return {
        "n": len(v),
        "min_us": v[0],
        "p50_us": _pct(v, 0.50),
        "p95_us": _pct(v, 0.95),
        "max_us": v[-1],
    }


def build(broker, dut_results, dut_info, names):
    """Merges the broker's view with what the DUT measured on its side."""
    dut = {r["scenario"]: r for r in dut_results}
    scenarios = []
    for name in names:
        run = broker.runs.get(name)
        d = dut.get(name)
        s = {"scenario": name, "client_side": d}
        if run is None:
            s.update(
                ok=False,
                error="the client never connected for this scenario",
                checks={},
            )
        else:
            error = run.error
            if not run.done.is_set():
                error = "broker script did not finish"
            s.update(
                ok=run.ok and error is None,
                error=error,
                checks=run.checks,
                wire={
                    "duration_us": run.duration_us,
                    "rx_bytes": run.rx_bytes,
                    "tx_bytes": run.tx_bytes,
                    "metrics": {k: _stats(v) for k, v in run.metrics.items()},
                    "values": run.values,
                },
                trace=run.trace,
            )
        for req, ok, detail in (d or {}).get("checks", []):
            c = s["checks"].setdefault(
                req, {"pass": 0, "fail": 0, "warn": 0, "details": []}
            )
            c["pass" if ok else "fail"] += 1
            if detail:
                c["details"].append(detail)
            if not ok:
                s["ok"] = False
        if d is not None and not d["ok"]:
            s["ok"] = False
        scenarios.append(s)

    requirements = {}
    for s in scenarios:
        for req, c in s["checks"].items():
            r = requirements.setdefault(
                req,
                {"pass": 0, "fail": 0, "warn": 0, "scenarios": [], "missed_in": []},
            )
            r["pass"] += c["pass"]
            r["fail"] += c["fail"]
            r["warn"] += c.get("warn", 0)
            r["scenarios"].append(s["scenario"])
            if c["fail"] or c.get("warn"):
                r["missed_in"].append(s["scenario"])
    return {
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "dut": dut_info,
        "host": platform_info(),
        "ok": all(s["ok"] for s in scenarios) and not broker.orphans,
        "orphans": broker.orphans,
        "scenarios": scenarios,
        "requirements": requirements,
    }


def _ms(us):
    return "%.2f" % (us / 1000)


def _req_key(req):
    kind = 0 if req.startswith("MQTT-") else 1 if req.startswith("§") else 2
    nums = [int(x) for x in req[5:].replace("-", ".").split(".")] if kind == 0 else []
    return (kind, nums, req)


def print_report(rep, verbose=False):
    dut = rep["dut"]
    p = dut.get("platform", {})
    print(
        "client: %s %s on %s %s (%s)"
        % (
            dut.get("client", "?"),
            dut.get("client_version", "?"),
            p.get("implementation", "?"),
            p.get("version", "?"),
            p.get("machine") or p.get("platform", "?"),
        )
    )
    print()
    print("SCENARIOS")
    for s in rep["scenarios"]:
        npass = sum(c["pass"] for c in s["checks"].values())
        nfail = sum(c["fail"] for c in s["checks"].values())
        nwarn = sum(c.get("warn", 0) for c in s["checks"].values())
        print(
            "  %-4s %-30s %3d checks passed, %d failed%s"
            % (
                "pass" if s["ok"] else "FAIL",
                s["scenario"],
                npass,
                nfail,
                ", %d warning" % nwarn if nwarn else "",
            )
        )
        if s.get("error"):
            print("       broker: " + s["error"].strip().replace("\n", "\n       "))
        d = s["client_side"]
        if d is None:
            print("       client: no result reported")
        elif d["error"]:
            print("       client: " + d["error"])
        for req, c in sorted(s["checks"].items(), key=lambda kv: _req_key(kv[0])):
            if c["fail"] or c.get("warn"):
                print(
                    "       %s%s: %s"
                    % (
                        "" if c["fail"] else "warning, ",
                        req,
                        "; ".join(c["details"]) or "failed",
                    )
                )
    for o in rep["orphans"]:
        print("  FAIL connection outside any scenario: " + o)

    reqs = rep["requirements"]
    numbered = [r for r in reqs if r.startswith("MQTT-")]
    failed = [r for r in reqs if reqs[r]["fail"] and r != SCRIPT]
    print()
    print(
        "REQUIREMENTS  %d numbered statements exercised, %d checks failing"
        % (len(numbered), len(failed))
    )
    for req in sorted(reqs, key=_req_key):
        if req == SCRIPT:
            continue
        r = reqs[req]
        if verbose or r["fail"] or r["warn"]:
            status = "FAIL" if r["fail"] else "warn" if r["warn"] else "pass"
            where = r["missed_in"] or r["scenarios"]
            print("  %-4s %-40s %s" % (status, req, ", ".join(where)))

    print()
    print("PERFORMANCE, client side (ms)")
    print(
        "  %-30s %-24s %5s %9s %9s %9s"
        % ("scenario", "operation", "n", "min", "avg", "max")
    )
    for s in rep["scenarios"]:
        d = s["client_side"]
        if not d:
            continue
        for op, o in d["ops"].items():
            print(
                "  %-30s %-24s %5d %9s %9s %9s"
                % (
                    s["scenario"],
                    op,
                    o["n"],
                    _ms(o["min_us"]),
                    _ms(o["avg_us"]),
                    _ms(o["max_us"]),
                )
            )
        if d.get("mem_start") is not None:
            print(
                "  %-30s heap bytes: %d before, %d after, %s free"
                % (s["scenario"], d["mem_start"], d["mem_end"], d.get("mem_free"))
            )

    print()
    print("PERFORMANCE, on the wire, measured by the broker (ms)")
    print(
        "  %-30s %-30s %5s %9s %9s %9s %9s"
        % ("scenario", "metric", "n", "min", "p50", "p95", "max")
    )
    for s in rep["scenarios"]:
        w = s.get("wire")
        if not w:
            continue
        for m, o in w["metrics"].items():
            print(
                "  %-30s %-30s %5d %9s %9s %9s %9s"
                % (
                    s["scenario"],
                    m[:-3] if m.endswith("_us") else m,
                    o["n"],
                    _ms(o["min_us"]),
                    _ms(o["p50_us"]),
                    _ms(o["p95_us"]),
                    _ms(o["max_us"]),
                )
            )
        for k, v in w["values"].items():
            print("  %-30s %-30s %s" % (s["scenario"], k, v))
    print()
    print("RESULT: " + ("pass" if rep["ok"] else "FAIL"))


def unknown_requirements(rep):
    """Numbered statements the suite reports but the specification lacks."""
    known = {"MQTT-" + r[0] for r in requirements.REQUIREMENTS}
    return sorted(
        r for r in rep["requirements"] if r.startswith("MQTT-") and r not in known
    )


def _where(names, total):
    if len(names) == total:
        return "all"
    if len(names) > 4:
        return ", ".join(names[:3]) + " and %d more" % (len(names) - 3)
    return ", ".join(names)


def _status(r, total):
    if r is None:
        return "not covered", ""
    where = _where(r["missed_in"] or r["scenarios"], total)
    if r["fail"]:
        return "**FAIL**", where
    if r["warn"]:
        return "warning", where
    return "pass", where


def matrix(rep):
    """The conformance matrix as Markdown: statement, result, where tested."""
    reqs = rep["requirements"]
    dut = rep["dut"]
    p = dut.get("platform", {})
    table = requirements.REQUIREMENTS
    in_scope = [r for r in table if not r[2]]
    total = len(rep["scenarios"])
    rows = [(r, _status(reqs.get("MQTT-" + r[0]), total)) for r in in_scope]
    count = {}
    for _, (status, _where) in rows:
        count[status] = count.get(status, 0) + 1
    out = [
        "# MQTT 3.1.1 conformance: %s %s"
        % (dut.get("client", "?"), dut.get("client_version", "?")),
        "",
        "Generated by `run_conformance.py --matrix` on %s. Do not edit." % rep["date"],
        "",
        "- Client runtime: %s %s (%s)"
        % (
            p.get("implementation", "?"),
            p.get("version", "?"),
            p.get("machine") or p.get("platform", "?"),
        ),
        "- Result of the run: **%s**" % ("pass" if rep["ok"] else "FAIL"),
        "- Specification: [MQTT Version 3.1.1, OASIS Standard](%s)"
        % requirements.SPEC_URL,
        "",
        "This is a self-assessment, not a certification: no body certifies MQTT",
        "clients. A scripted broker checks every packet the client sends against",
        "the numbered normative statements of the specification.",
        "",
        "## Summary",
        "",
        "The specification has %d numbered statements."
        % (len(table) + len(requirements.SERVER_ONLY)),
        "",
        "| Statements | Count |",
        "|---|---|",
        "| Bind a client, in the scope of this suite | %d |" % len(in_scope),
    ]
    for status in ("pass", "**FAIL**", "warning", "not covered"):
        out.append("| ...of which %s | %d |" % (status, count.get(status, 0)))
    for scope, why in requirements.SCOPES.items():
        n = len([r for r in table if r[2] == scope])
        out.append("| Out of scope: %s | %d |" % (why, n))
    out.append("| Bind only a server | %d |" % len(requirements.SERVER_ONLY))
    out += [
        "",
        "\"Not covered\" means no scenario exercises the statement yet; it says",
        "nothing about the client. Where a statement binds both sides, \"pass\"",
        "is about what the client sends, unless a scenario makes the broker",
        "misbehave to see how the client receives it.",
        "",
        "## Statements that bind a client",
        "",
        "| Statement | Binds | Summary | Result | Scenarios |",
        "|---|---|---|---|---|",
    ]
    for r, (status, where) in rows:
        out.append(
            "| MQTT-%s | %s | %s | %s | %s |" % (r[0], r[1], r[3], status, where)
        )
    out += ["", "## Out of scope", "", "| Statement | Summary | Why |", "|---|---|---|"]
    for r in table:
        if r[2]:
            out.append(
                "| MQTT-%s | %s | %s |" % (r[0], r[3], requirements.SCOPES[r[2]])
            )
    others = [
        r
        for r in sorted(reqs, key=_req_key)
        if not r.startswith("MQTT-") and r != SCRIPT
    ]
    out += [
        "",
        "## Other checks",
        "",
        "Rules of the specification that have no number (`§`), and whether a",
        "value given to the client API reached the wire unchanged (`api:`).",
        "",
        "| Check | Result | Scenarios |",
        "|---|---|---|",
    ]
    for req in others:
        status, where = _status(reqs[req], total)
        out.append("| %s | %s | %s |" % (req, status, where))
    out += [
        "",
        "## Statements that bind only a server",
        "",
        ", ".join("MQTT-" + r for r in requirements.SERVER_ONLY),
        "",
        "## Performance of this run",
        "",
        "Client side: duration of each call, in milliseconds.",
        "",
        "| Scenario | Operation | n | min | avg | max |",
        "|---|---|---|---|---|---|",
    ]
    for s in rep["scenarios"]:
        d = s["client_side"]
        for op, o in (d["ops"] if d else {}).items():
            out.append(
                "| %s | %s | %d | %s | %s | %s |"
                % (
                    s["scenario"],
                    op,
                    o["n"],
                    _ms(o["min_us"]),
                    _ms(o["avg_us"]),
                    _ms(o["max_us"]),
                )
            )
    out += [
        "",
        "On the wire, timed by the broker, in milliseconds.",
        "",
        "| Scenario | Metric | n | min | p50 | p95 | max |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in rep["scenarios"]:
        w = s.get("wire") or {"metrics": {}, "values": {}}
        for m, o in w["metrics"].items():
            out.append(
                "| %s | %s | %d | %s | %s | %s | %s |"
                % (
                    s["scenario"],
                    m[:-3] if m.endswith("_us") else m,
                    o["n"],
                    _ms(o["min_us"]),
                    _ms(o["p50_us"]),
                    _ms(o["p95_us"]),
                    _ms(o["max_us"]),
                )
            )
        for k, v in w["values"].items():
            out.append("| %s | %s | | | %s | | |" % (s["scenario"], k, v))
    return "\n".join(out) + "\n"


def save(rep, path):
    with open(path, "w") as f:
        json.dump(rep, f, indent=1)


def scenario_names(only=None):
    names = [n for n, _ in client_side.SCENARIOS]
    return [n for n in names if not only or n in only]
