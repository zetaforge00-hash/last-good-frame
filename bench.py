"""Reproduce the carton inspection experiment. Python 3.10+, standard library."""
import argparse
import csv
import html
import io
import random
import subprocess
from collections import Counter
from pathlib import Path

POLICIES = ("latest", "id", "qualified", "pair")


class Scenario:
    def __init__(self):
        self.events = []
        self.truth = {}

    def add(self, tick, action, *fields):
        self.events.append((tick, " ".join(str(v) for v in (action, *fields))))

    def carton(self, number, seq, start, cutoff, gate, good, deliveries):
        self.truth[number] = good
        self.add(start, "arrive", number, seq, cutoff, "A" if good else "B")
        for tick in deliveries:
            self.add(tick, "deliver", number)
        self.add(gate, "gate", number)

    def script(self):
        # Stable ordering for ties; every cutoff is exclusive for incoming results.
        return "".join(f"{t} {event}\n" for t, event in sorted(self.events, key=lambda e: e[0]))


def headline():
    s = Scenario()
    s.carton(41, 7, 0, 4, 4, True, [6])
    s.carton(42, 2, 5, 8, 8, False, [9])
    s.carton(43, 3, 10, 14, 14, True, [12])
    s.carton(44, 1, 20, 25, 25, True, [29])
    s.add(26, "restart")
    s.carton(45, 1, 27, 31, 31, False, [32])
    s.carton(46, 2, 33, 37, 37, True, [35])
    return s


def healthy():
    s = Scenario()
    for i in range(12):
        s.carton(i+1, i+1, i*5, i*5+4, i*5+4, i % 3 != 1, [i*5+2])
    return s


def boundaries():
    s = Scenario()
    for i, delay in enumerate((3, 4, 5)):
        s.carton(i+1, i+1, i*8, i*8+4, i*8+4, True, [i*8+delay])
    s.carton(4, 4, 30, 34, 34, True, [32, 32, 35])
    s.carton(5, 5, 40, 44, 45, True, [42])
    return s


def restart_in_flight():
    s = Scenario()
    s.carton(1, 1, 0, 7, 7, True, [2])
    s.carton(2, 2, 1, 8, 8, True, [5])
    s.add(3, "restart")
    s.carton(3, 2, 4, 9, 9, False, [10])
    return s


def capacity():
    s = Scenario()
    for i in range(65):
        s.carton(i+1, i+1, 0, 4, 4, True, [2])
    s.carton(66, 66, 5, 9, 9, True, [6])
    return s


def seeded(seed, gate_window=6):
    rng = random.Random(seed)
    s = Scenario()
    for i in range(24):
        start = i*4
        if i in (8, 16):
            s.add(start, "restart")
        deliveries = [] if rng.random() < .1 else [start + rng.randrange(1, 12)]
        if deliveries and rng.random() < .2:
            deliveries.append(deliveries[0]+2)
        # Occasionally drain a buffered result during the next worker session,
        # when the acquisition counter has wrapped back to this same ID.
        if i < 16 and rng.random() < .18:
            deliveries.append(start+32+rng.randrange(1,6))
        s.carton(i+1, i % 8+1, start, start+gate_window, start+gate_window,
                 rng.randrange(4) != 0, deliveries)
    return s


def qualify_oracle(script, invalidate_on_restart):
    """Independent specification for the fixed language of generated scenarios."""
    open_cartons, accepted = {}, set()
    for line in script.splitlines():
        tick, event, *fields = line.split()
        tick = int(tick)
        if event == "restart":
            # All old entries still occupy slots until their gate closes them.
            for v in open_cartons.values():
                v["active"] = not invalidate_on_restart
            continue
        carton = int(fields[0])
        if event == "arrive" and len(open_cartons) < 64:
            open_cartons[carton] = dict(cutoff=int(fields[2]), good=fields[3]=="A",
                                        active=True, delivered=False)
        if carton not in open_cartons:
            continue
        item = open_cartons[carton]
        if event == "deliver" and tick < item["cutoff"]:
            item["delivered"] = True
        if event == "gate":
            if item["active"] and item["good"] and item["delivered"] and tick <= item["cutoff"]:
                accepted.add(carton)
            del open_cartons[carton]
    return accepted


def score(rows, scenario, policy):
    gates = [r for r in rows if r["event"] == "gate"]
    ids = [int(r["carton"]) for r in gates]
    if Counter(ids) != Counter(scenario.truth.keys()):
        raise ValueError("Gate count differs from manifest")
    released = {int(r["carton"]) for r in gates if r["released"] == "1"}
    if policy in ("qualified", "pair"):
        if released != qualify_oracle(scenario.script(), policy == "qualified"):
            raise ValueError("Policy decisions differ from independent oracle")
        if any(r["source"] != r["carton"] for r in gates if r["released"] == "1"):
            raise ValueError("Foreign evidence used to release carton")
    good = {carton for carton, ok in scenario.truth.items() if ok}
    return Counter(cartons=len(ids), bad=len(ids)-len(good), good=len(good),
                   wrong=len(released-good), diverted=len(good-released))


def report(path, summaries, demo, backend, count, windows):
    def table(headers, body):
        return ("<table><thead><tr>" + "".join(f"<th>{h}</th>" for h in headers) +
                "</tr></thead><tbody>" + "".join("<tr>" + "".join(
                    f"<td>{html.escape(str(v))}</td>" for v in row) + "</tr>" for row in body) +
                "</tbody></table>")

    def evidence(r):
        source = r["source"]
        verdict = "Release" if r["released"] == "1" else "Divert"
        return f"{verdict} · inspection {source}" if source != "0" else f"{verdict} · no matching inspection"

    lanes = {p:{r["carton"]:r for r in demo[p] if r["event"] == "gate"} for p in POLICIES}
    decisions = [(carton, *[evidence(lanes[p][carton]) for p in POLICIES])
                 for carton in lanes["latest"]]
    totals = []
    for group, ps in summaries.items():
        for p, s in ps.items():
            totals.append((group,p,s["cartons"],f'{s["wrong"]} / {s["bad"]}',
                           f'{s["diverted"]} / {s["good"]}'))
    rows = table(("Carton","Latest result","Inspection ID","Invalidate on restart","Retain capture identity"), decisions)
    stats = table(("Scenario","Policy","Cartons","Bad released / bad","Good diverted / good"),totals)
    incidents = []
    for carton, old, policy in (("42","41","latest"),("45","44","id")):
        gate = lanes[policy][carton]
        timeline = [(r["tick"],r["event"],r["carton"],r["source"],r["epoch"],r["seq"])
                    for r in demo[policy] if (r["carton"] in (old,carton) or r["event"]=="restart")
                    and int(r["tick"]) <= int(gate["tick"])
                    and int(r["tick"]) >= (20 if carton=="45" else 0)]
        incidents.append(f"<details><summary>Trace the release of carton {carton} using carton {old}’s evidence</summary>"
                         + table(("Tick","Event","Carton","Evidence source","Worker session","Inspection ID"),timeline)
                         + "</details>")
    window_rows = table(("Gate window (ticks)","Bad released / bad","Good diverted / good"), [
        (window, f'{s["wrong"]} / {s["bad"]}', f'{s["diverted"]} / {s["good"]}')
        for window, s in windows.items()])
    path.write_text(f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Last Good Frame · Bench report</title>
<style>*{{box-sizing:border-box}}body{{margin:2em auto;padding:0 1.2em;max-width:65em;color:#1a3031;font:16px/1.5 system-ui}}h1{{font:3em Georgia,serif;margin:.3em 0}}table{{border-collapse:collapse;width:100%;margin-bottom:2em}}th,td{{text-align:left;border-bottom:1px solid #ccd9d6;padding:.5em}}th{{background:#edf3f1}}a{{color:#006762}}section{{overflow:auto}}.lead{{font-size:1.25em}}</style>
<p>Inspection integration bench · {html.escape(backend)}</p><h1>Last Good Frame</h1>
<p class="lead">Carton 42 failed inspection. The latest-result controller released it using carton 41’s pass.</p>
<p>After a worker restart, carton 45 reuses an inspection number. The ID-only controller accepts the old result from carton 44. Carton 46 shows normal operation resuming.</p>
<section>{rows}{''.join(incidents)}</section><p><a href="headline.csv">Headline event log</a> · <a href="headline.txt">Replay input</a> · <a href="scores.csv">Per-run scores</a></p>
<h2>Measured outcomes</h2><p>Each policy receives identical logical inputs. The seeded group uses {count} seeds. Carton deadlines use scenario ticks. The raw log also records the receiving process’s monotonic timestamp.</p>
<section>{stats}</section><p>The pair policy retains the acquisition’s original worker session and inspection ID until the physical carton leaves. It accepts timely evidence for that pair across a worker restart. A delayed result from another carton cannot qualify under the benchmark’s unique-pair contract.</p>
<h2>How far downstream should the gate be?</h2><p>These are separate, previously unused seeds starting at 100000, with identical arrivals, defects, and delivery times across windows. Only the gate and its evidence cutoff move downstream. The arrival rate stays fixed. Longer windows require additional physical travel or buffering space on a real line.</p>
<section>{window_rows}</section><p><a href="gate-windows.csv">Paired window experiment</a></p>
<p>Cartons and labels are simulated. The worker and controller run in separate processes. A good carton diverted for missing evidence counts as a diversion. Stress scenarios intentionally include late deliveries, duplicates, sequence reuse, and buffered results that survive worker restart. Their frequencies are experimental settings.</p></html>""", encoding="utf-8")


def replay_events(command, script, policy, name):
    run = subprocess.run([*command, policy], input=script, text=True, capture_output=True, timeout=45)
    if run.returncode:
        raise RuntimeError(f"{name} {policy}: {run.stderr}")
    rows = list(csv.DictReader(io.StringIO(run.stdout)))
    lines = script.splitlines()
    if len(rows) != len(lines):
        raise ValueError("Missing trace events")
    for row, line in zip(rows, lines):
        tick, event, *fields = line.split()
        if (row["tick"], row["event"], row["carton"], row["policy"]) != (
                tick, event, fields[0] if fields else "0", policy):
            raise ValueError("Trace differs from the requested scenario")
    if command[0] == "ssh" and any(row["backend"] != "qnx-native" for row in rows):
        raise ValueError("Remote target did not report the native QNX transport")
    return rows


def runner_command(executable, ssh):
    if not ssh:
        return [executable]
    import re
    if ssh.startswith("-") or not re.fullmatch(r"/[A-Za-z0-9_./-]+", executable):
        raise ValueError("SSH needs a target name and a plain absolute executable path")
    return ["ssh", "-o", "BatchMode=yes", ssh, executable]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", help="Local runner binary or target-side absolute path")
    parser.add_argument("--ssh", help="Optional configured SSH target running the native QNX binary")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seeds", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.seeds <= 100000:
        parser.error("Use between one and 100000 seeds to keep the two populations separate")
    command = runner_command(args.executable, args.ssh)
    args.out.mkdir(parents=True, exist_ok=True)
    summaries, demo, per_run = {}, {}, []
    specs = [("headline",headline()), ("healthy",healthy()), ("boundaries",boundaries()), ("restart",restart_in_flight()),
             ("capacity",capacity())] + [(f"seed-{i}",seeded(i)) for i in range(args.seeds)]
    backend = None
    for name, scenario in specs:
        group = "seeded" if name.startswith("seed-") else name
        sums = summaries.setdefault(group, {p:Counter() for p in POLICIES})
        for policy in POLICIES:
            rows = replay_events(command, scenario.script(), policy, name)
            this_backend = rows[0]["backend"]
            if backend and this_backend != backend:
                raise ValueError("Mixed backends in report")
            backend = this_backend
            stats = score(rows, scenario, policy)
            sums[policy].update(stats)
            per_run.append(dict(scenario=name,policy=policy,**stats))
            if name == "headline":
                demo[policy] = rows
    # Check that the headline actually demonstrates both distinct regressions.
    for policy, carton, origin in (("latest","42","41"),("id","45","44")):
        if not any(r["event"]=="gate" and r["carton"]==carton and r["source"]==origin
                   and r["released"]=="1" for r in demo[policy]):
            raise ValueError("Headline regression missing")
    windows, window_runs = {}, []
    for window in (6, 8, 10, 12):
        windows[window] = Counter()
        for seed in range(100000, 100000 + args.seeds):
            scenario = seeded(seed, gate_window=window)
            rows = replay_events(command, scenario.script(), "pair", f"window-{window}-seed-{seed}")
            if rows[0]["backend"] != backend:
                raise ValueError("Window study backend changed")
            stats = score(rows, scenario, "pair")
            windows[window].update(stats)
            window_runs.append(dict(seed=seed,window=window,**stats))
    trace = [r for p in POLICIES for r in demo[p]]
    for filename, records in [("headline.csv",trace),("scores.csv",per_run),("gate-windows.csv",window_runs)]:
        with (args.out/filename).open("w",newline="",encoding="utf-8") as f:
            writer = csv.DictWriter(f,fieldnames=records[0].keys())
            writer.writeheader()
            writer.writerows(records)
    (args.out/"headline.txt").write_text(specs[0][1].script(),encoding="ascii")
    report(args.out/"index.html",summaries,demo,backend,args.seeds,windows)
    print(backend, len(per_run), "policy runs and", len(window_runs), "window runs")
    for policy, stats in summaries["seeded"].items():
        print(policy, dict(stats))
    for window, stats in windows.items():
        print("window", window, dict(stats))


if __name__ == "__main__":
    main()
