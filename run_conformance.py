"""MQTT 3.1.1 client conformance and performance run.

A scripted broker checks every packet the client sends against the normative
statements of the specification and times it on the wire; the client side
times its own calls. See tests/conformance/.

Everything on this machine (CPython), broker and client in one process:
    python run_conformance.py [--json out.json] [--only a,b] [-v]

The conformance matrix (statement, result, scenarios) as Markdown:
    python run_conformance.py --matrix CONFORMANCE.md

Same scenarios against Eclipse Paho, the reference client. It checks the
scripted broker itself and gives a baseline for the numbers:
    uv run --with paho-mqtt python run_conformance.py --client paho

Client on another runtime or on a board. Start the broker here; it prints the
results once the client has handed in its report (or after --wait seconds):
    python run_conformance.py --serve [--port 18830] [--wait 120] [--json out.json]
then run the client half against it, from the repo root:
    micropython run_conformance.py --dut 192.168.1.10 18830
or, on a board, from the REPL:
    import run_conformance; run_conformance.dut("192.168.1.10", 18830)

Against a real broker (mosquitto, the Paho Testing broker, ...), from any
runtime. No scripted broker here: the client publishes, subscribes and checks
what comes back. See tests/conformance/interop.py:
    mosquitto -p 18831 &
    python run_conformance.py --interop 127.0.0.1 18831 [--json out.json]
    micropython run_conformance.py --interop 127.0.0.1 18831

Other clients, with --client: paho (CPython), umqtt.simple and umqtt.robust
(MicroPython, "micropython -m mip install umqtt.simple umqtt.robust"):
    micropython run_conformance.py --dut 127.0.0.1 18830 --client umqtt.simple
    micropython run_conformance.py --interop 127.0.0.1 18831 --client umqtt.robust

--serve listens on all interfaces, with no authentication, while it runs.
Exit code is 0 only when every scenario passes.
"""

import asyncio
import sys

from tests.conformance import adapters, client_side
from tests.conformance.perf import platform_info


def _options(argv):
    opts = {
        "mode": "local",
        "port": 18830,
        "wait": 120,
        "timeout": 5.0,
        "client": "aiomqttc",
        "json": None,
        "matrix": None,
        "only": None,
        "verbose": False,
    }
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--serve":
            opts["mode"] = "serve"
        elif a in ("--dut", "--interop"):
            opts["mode"] = a[2:]
            opts["host"] = argv[i + 1]
            opts["port"] = int(argv[i + 2])
            i += 2
        elif a in ("--port", "--wait"):
            opts[a[2:]] = int(argv[i + 1])
            i += 1
        elif a == "--timeout":
            opts["timeout"] = float(argv[i + 1])
            i += 1
        elif a in ("--json", "--client", "--matrix"):
            opts[a[2:]] = argv[i + 1]
            i += 1
        elif a == "--only":
            opts["only"] = argv[i + 1].split(",")
            i += 1
        elif a == "-v":
            opts["verbose"] = True
        else:
            raise SystemExit("unknown option " + a + "\n" + __doc__)
        i += 1
    return opts


def _maker(client, verbose=False):
    cls = adapters.ADAPTERS[client]
    return lambda perf: cls(perf, verbose)


def _echo(result):
    print(
        "  %s %s" % ("ok  " if result["ok"] else "FAIL", result["scenario"]),
        result["error"] or "",
    )


def dut(host, port, client="aiomqttc", only=None, verbose=False):
    """Client half only, against a broker started with --serve."""
    print("conformance DUT:", client, "->", host, port)
    results = asyncio.run(
        client_side.run_dut(_maker(client, verbose), host, port, only, True, _echo)
    )
    return 0 if all(r["ok"] for r in results) else 1


def interop(host, port, client="aiomqttc", only=None, verbose=False, json_path=None):
    """Interoperability scenarios against a real broker, on any runtime."""
    from tests.conformance import interop as ix

    print("interop:", client, "->", host, port)
    make = _maker(client, verbose)
    results = asyncio.run(ix.run(make, host, port, only, _echo))
    info = platform_info()
    title = "%s %s on %s %s" % (
        client,
        getattr(make(None), "version", "?"),
        info["implementation"],
        info["version"],
    )
    ok = ix.print_results(results, title)
    if json_path:
        import json

        with open(json_path, "w") as f:
            json.dump({"platform": info, "client": client, "results": results}, f)
        print("saved " + json_path)
    return 0 if ok else 1


async def _local(opts, names):
    from tests.conformance import broker, broker_side

    b = broker.Broker(broker_side.SCRIPTS, "127.0.0.1", 0, opts["timeout"])
    port = await b.start()
    make = _maker(opts["client"], opts["verbose"])
    results = await client_side.run_dut(make, "127.0.0.1", port, names)
    await b.wait(names, opts["timeout"] + 10)
    await b.stop()
    info = {
        "platform": platform_info(),
        "client": opts["client"],
        "client_version": getattr(make(None), "version", "?"),
    }
    return b, results, info


async def _serve(opts, names):
    from tests.conformance import broker, broker_side

    b = broker.Broker(broker_side.SCRIPTS, "0.0.0.0", opts["port"], opts["timeout"])
    port = await b.start()
    print(
        "scripted broker listening on port %d, waiting up to %ds for the client"
        % (port, opts["wait"])
    )
    try:
        await asyncio.wait_for(b.report_done.wait(), opts["wait"])
    except asyncio.TimeoutError:
        print("no report from the client; showing what the broker saw")
    await b.wait(names, opts["timeout"] + 10)
    await b.stop()
    info = b.report[0] if b.report else {}
    return b, b.report[1:], info


def local_report(client="aiomqttc", only=None, timeout=5.0):
    """Runs broker and client in this process; returns the report (CPython)."""
    from tests.conformance import report

    opts = {"client": client, "timeout": timeout, "verbose": False}
    names = report.scenario_names(only)
    b, results, info = asyncio.run(_local(opts, names))
    return report.build(b, results, info, names)


def main(argv):
    opts = _options(argv)
    if opts["mode"] == "dut":
        return dut(
            opts["host"], opts["port"], opts["client"], opts["only"], opts["verbose"]
        )
    if opts["mode"] == "interop":
        return interop(
            opts["host"],
            opts["port"],
            opts["client"],
            opts["only"],
            opts["verbose"],
            opts["json"],
        )

    from tests.conformance import report

    names = report.scenario_names(opts["only"])
    b, results, info = asyncio.run(
        (_serve if opts["mode"] == "serve" else _local)(opts, names)
    )
    if opts["mode"] == "serve" and results:
        names = [n for n in names if n in {r["scenario"] for r in results}]
    rep = report.build(b, results, info, names)
    report.print_report(rep, opts["verbose"])
    for req in report.unknown_requirements(rep):
        print("unknown statement checked by the suite: " + req)
    if opts["matrix"]:
        with open(opts["matrix"], "w") as f:
            f.write(report.matrix(rep))
        print("saved " + opts["matrix"])
    if opts["json"]:
        report.save(rep, opts["json"])
        print("saved " + opts["json"])
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
