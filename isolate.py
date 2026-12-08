"""Isolate the first wrong-carton release in a Last Good Frame event script."""
import argparse
import csv
import html
from dataclasses import dataclass
from pathlib import Path

from bench import replay_events, runner_command


@dataclass(frozen=True)
class Failure:
    tick: int
    carton: int
    source: int
    sequence: int
    source_session: int
    carton_session: int
    source_already_gated: bool


def first_failure(lines, rows):
    labels, sessions, delivery_after_gate = {}, {}, {}
    closed = set()
    for index, (line, row) in enumerate(zip(lines, rows)):
        carton = int(row["carton"])
        if row["event"] == "arrive":
            labels[carton] = line.split()[-1]
            sessions[carton] = int(row["epoch"])
        elif row["event"] == "deliver":
            delivery_after_gate[carton] = carton in closed
        elif row["event"] == "gate":
            source = int(row["source"])
            if row["released"] == "1" and labels[carton] == "B" and source != carton:
                return index, Failure(int(row["tick"]), carton, source, int(row["seq"]),
                                      int(row["epoch"]), sessions[carton], delivery_after_gate[source])
            closed.add(carton)
    return None


def valid_subsequence(lines):
    # Removing arrivals or restarts may orphan a delivery or reuse a live acquisition ID.
    captures, identities = set(), set()
    for line in lines:
        _, event, *fields = line.split()
        if event == "restart":
            identities.clear()
        elif event == "arrive":
            carton, seq = fields[:2]
            if seq in identities or carton in captures:
                return False
            identities.add(seq)
            captures.add(carton)
        elif fields[0] not in captures:
            return False
    return True


def shrink(lines, reproduces):
    # Remove blocks first, then try single events until no further deletion works.
    block = max(1, len(lines) // 2)
    while block:
        start = 0
        while start < len(lines):
            remaining = lines[:start] + lines[start + block:]
            if reproduces(remaining):
                lines = remaining
                start = 0
            else:
                start += block
        block //= 2
    return lines


def save_case(folder, original_count, lines, policy, target, bad_rows, fixed_rows, attempts):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "case.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    with (folder / "decisions.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, bad_rows[0].keys())
        writer.writeheader()
        writer.writerows(bad_rows + fixed_rows)
    body = []
    for line, bad, fixed in zip(lines, bad_rows, fixed_rows):
        def describe(r):
            if r["event"] != "gate":
                return "—"
            if r["released"] != "1":
                return "Divert"
            return f"Release using carton {r['source']}"
        body.append("<tr>" + "".join(f"<td>{html.escape(x)}</td>" for x in
                    (line, describe(bad), describe(fixed))) + "</tr>")
    late = ("The source carton had already reached its gate when its inspection arrived."
            if target.source_already_gated else "The source carton was still in flight when its inspection arrived.")
    title = f"Carton {target.carton} passed on carton {target.source}’s inspection"
    comparison = (f"Both captures were in session {target.source_session}."
                  if target.source_session == target.carton_session else
                  f"The evidence came from session {target.source_session}. Carton {target.carton} arrived in session {target.carton_session}.")
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>body{{max-width:58rem;margin:3rem auto;padding:0 1.2rem;font:18px/1.5 system-ui;color:#19312e}}
h1{{font:clamp(2.1rem,5vw,3.2rem)/1.14 Georgia,serif}}small{{color:#45645b}}table{{border-collapse:collapse;width:100%}}
th,td{{padding:.6rem;text-align:left;border-bottom:1px solid #ccd8ce}}th{{background:#eaf2ec}}
td:first-child,code{{font:15px/1.5 monospace}}a{{color:#006957}}section{{overflow:auto}}</style>
<small>Last Good Frame · {html.escape(bad_rows[0]['backend'])}</small><h1>{title}</h1>
<p>At tick {target.tick}, the <strong>{html.escape(policy)}</strong> policy released a carton marked B.
The recorded pass belongs to acquisition {target.sequence} on carton {target.source}. {late} {comparison}</p>
<p>Both controllers below ran the same {len(lines)} events. The original recording contained {original_count} events.
Removing any one additional event either invalidates the scenario or loses this specific failure.</p>
<section><table><thead><tr><th>Replay command</th><th>{html.escape(policy)} controller</th><th>Capture-pair controller</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></section>
<p><a href="case.txt">Replay input</a> · <a href="decisions.csv">Recorded decisions and process IDs</a></p>
<p><code>./replay {html.escape(policy)} &lt; case.txt</code><br><code>./replay pair &lt; case.txt</code></p>
<small>{attempts} candidate replays executed during reduction. Event times are simulation ticks.</small></html>"""
    (folder / "index.html").write_text(page, encoding="utf-8")


def isolate(command, lines, policy, out):
    def run(subset, selected):
        return replay_events(command, "\n".join(subset) + "\n", selected, "isolate")

    original_rows = run(lines, policy)
    first = first_failure(lines, original_rows)
    if first is None:
        return None
    index, target = first
    prefix = lines[:index + 1]
    attempts = 0

    def reproduces(subset):
        nonlocal attempts
        if not subset or subset[-1] != prefix[-1] or not valid_subsequence(subset):
            return False
        attempts += 1
        issue = first_failure(subset, run(subset, policy))
        return issue is not None and issue[1] == target

    # Large scripts often reduce directly to the two cartons and intervening restarts.
    ids = {str(target.carton), str(target.source)}
    focused = [line for line in prefix if line.split()[1] == "restart" or line.split()[2] in ids]
    reduced = shrink(focused if reproduces(focused) else prefix, reproduces)
    bad_rows, fixed_rows = run(reduced, policy), run(reduced, "pair")
    if first_failure(reduced, bad_rows) != (len(reduced)-1, target) or fixed_rows[-1]["released"] != "0":
        raise ValueError("The reduced failure or corrected decision did not reproduce")
    if any(r["backend"] != original_rows[0]["backend"] for r in bad_rows + fixed_rows):
        raise ValueError("Backend changed during verification")
    save_case(out, len(lines), reduced, policy, target, bad_rows, fixed_rows, attempts)
    return target, len(reduced), attempts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("executable")
    p.add_argument("input", type=Path)
    p.add_argument("--policy", choices=("latest","id"), required=True)
    p.add_argument("--out", type=Path, required=True, help="New output directory for a verified case")
    p.add_argument("--ssh", help="Run the candidates on a configured QNX SSH target")
    args = p.parse_args()
    if args.out.exists():
        p.error("Choose a new output directory to keep earlier case results separate")
    lines = args.input.read_text(encoding="ascii").splitlines()
    if not lines:
        p.error("Input contains no events")
    result = isolate(runner_command(args.executable, args.ssh), lines, args.policy, args.out)
    if result is None:
        print("No bad carton was released using another carton's inspection.")
    else:
        failure, length, attempts = result
        print(f"Carton {failure.carton} released using {failure.source}: {len(lines)} -> {length} events; "
              f"{attempts} candidate replays. Verified pair diversion.")


if __name__ == "__main__":
    main()
