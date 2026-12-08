# Last Good Frame

A camera correctly passes carton 44. A conveyor controller uses that pass to release carton 45. Last Good Frame replays the inspection worker and controller in separate processes, finds the first wrong release, and removes events until an engineer can see what caused it. The tool targets QNX 8.0. The recorded runs below use Linux.

[Watch the 2-minute demo](https://youtu.be/1kklFm5-plI) · [Read the six-line input](results/reused-id/case.txt) · [Inspect the recorded decisions](results/reused-id/decisions.csv)

## Why carton 45 got through

| Tick | Observed event |
| ---: | --- |
| 20 | Carton 44 passes inspection in worker session 1, inspection number 1. |
| 25 | Carton 44 reaches its gate before the result arrives. The controller diverts it. |
| 26 | The inspection worker restarts. |
| 27 | Carton 45 fails inspection in session 2. Its inspection number is also 1. |
| 29 | Carton 44's delayed pass arrives, labeled session 1, number 1. |
| 31 | The ID-only controller releases carton 45. The controller that checks both session and number diverts it. |

At tick 31, read the `id` row in the [CSV trace](results/reused-id/decisions.csv). The gate's `carton` is 45, its evidence `source` is 44, and `released` is 1. The corresponding `pair` row records `released` as 0. A second [five-event case](results/late-result/case.txt) shows how a late pass can release the wrong carton even without a worker restart. [Five-event trace](results/late-result/decisions.csv)

## What the fix costs

All four controllers saw the same 2,400 simulated cartons across 100 seeded scenarios. A diversion sends a carton for review.

| Controller | Bad cartons released (of 635) | Good cartons diverted (of 1,765) |
| --- | ---: | ---: |
| Latest inspection result | 302 | 336 |
| Inspection number only | 33 | 836 |
| Session and number, invalidate outstanding evidence on restart | 0 | 1,124 |
| Session and number, retain evidence for pending cartons across restart | 0 | 1,057 |

On a separate batch, moving the gate from 6 to 12 logical ticks after arrival gave the inspection result more time to reach the controller. Good-carton diversions fell from 1,050 to 196 of 1,821, with zero bad releases among 579 bad cartons at either setting. A physical line would need more travel distance or buffering. These figures describe generated inputs and logical deadlines. [Per-scenario scores](results/scores.csv) · [Gate-window experiment](results/gate-windows.csv)

For the interactive reports, download the repository and open `results/index.html` locally. Expand an incident to inspect its sequence.

## Reproduce on Linux

From this directory, with a C11 compiler and Python 3.10 or newer, run

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror replay.c controller.c -o replay
python3 bench.py ./replay --out results-local
```

To replay a single policy without Python, run `./replay pair < results/headline.txt`. Choose `latest`, `id`, `qualified`, or `pair`. CSV on standard output records carton, acquisition number, worker generation, result origin, disposition, worker and controller process IDs, and a monotonic timestamp. The decision code never reads the diagnostic origin when matching evidence.

## Isolate a failure from your own scenario

Run the failing policy against the full script, then let the host tool remove unrelated events and rerun the binary. The final two runs compare the reduced input under the failing policy and the capture-pair policy. This example keeps the original gate time, carton, evidence source, acquisition number, worker sessions, and whether the source had already reached its own gate when its result arrived.

```sh
python3 isolate.py ./replay results/headline.txt --policy id --out isolated-run
./replay id < isolated-run/case.txt
./replay pair < isolated-run/case.txt
```

The first command finds the first bad carton released on another carton's inspection. If the input contains no such release, it reports that outcome without creating a case. A reduced case is minimal under individual event deletion with the specified evidence preserved. Other event sequences could demonstrate the same general problem. Use a new output directory for each case.

To run the actual candidate replays on an available QNX 8 target, use `python3 isolate.py /absolute/path/to/replay results/headline.txt --policy id --ssh your-target --out qnx-case`. The tool checks the transport label on every remote run. The Python portion stays on the host.

### Try changing the failure

Open `results/reused-id/case.txt`. At tick 26 the worker restarts. At tick 27 a bad carton arrives under acquisition number 1. At tick 29 the previous worker's result for number 1 arrives. The tick-31 gate uses that result to release the bad carton when you run the ID-only controller.

Copy the six input lines to a new file. Move `29 deliver 44` to the end, after `31 gate 45`, and change its timestamp to 32. Run the ID-only controller on the edited file. The gate now diverts carton 45 because the stale pass has yet to arrive. Restore the original order and run the capture-pair controller. It also diverts carton 45, even though the stale message arrives before the gate. In the trace, compare the epoch of carton 45's arrival with the epoch on the delayed delivery.

Run the reducer integration checks from this directory with `REPLAY=./replay python3 -B test_isolate.py` on Linux. The tests replay individual event deletions, a clean batch, and 40 previously unused scenarios under two policies.

## Run on QNX 8.0

The native backend in `replay.c` uses `ChannelCreate`, `ConnectAttach`, `MsgSend`, `MsgReceive` and `MsgReply`. The reference build uses Unix-domain sockets. Both compile the same `controller.c`. The scenario runner, controller and inspector are separate processes. Restart events replace the inspector process while preserving already-produced, buffered results. The reference results shipped here carry the label `posix-reference`. Native verification is pending.

The target's existing process policy must allow its worker and controller to create cross-process message channels. QNX documents this as the `PROCMGR_AID_PUBLIC_CHANNEL` ability. If channel creation returns a permission error, record the target environment and use a development target configured for public channels. [QNX channel creation](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/channelcreate.html)

1. Activate QNX SDP 8.0 and boot an x86-64 QNX 8.0 target using the [QNX Everywhere guide](https://qnx.com/developers/docs/qnxeverywhere/introduction.html). From the activated host environment enter this directory and run `make`, or invoke `qcc -Vgcc_ntox86_64 -D_QNX_SOURCE -std=c11 -O2 replay.c controller.c -o replay`.
2. Transfer the executable and `results/headline.txt` to a writable target directory. On the target run `chmod +x replay`, `uname -a`, and `./replay qualified < headline.txt`. The first data row should identify the transport as `qnx-native`. Keep the release/version output and observed process IDs with the trace.
3. With SSH configured to that target, run `python3 bench.py /absolute/path/to/replay --ssh your-target --out results-qnx` on the host. The Python harness sends identical event streams to the remote runner, scores its returned CSV, and writes a separately labeled report. Output completion is contingent on successful child exits, matching event counts, and agreement with the independent decision oracle. Use `--seeds 1` for a quick initial test.

## Interpreting the evidence

The simulator uses simple authored labels A and B and an exact reader. The experiment isolates the delivery and decision logic from recognition errors. The test fixture assigns each physical carton a unique positive number. A worker generation and sequence identify an inspection. Logical ticks control replay order and deadlines. The monotonic timestamps record observed process activity; they do not establish any real-time performance bound. Input is a trusted bench-generated script. New captures use unique sequence numbers within each worker session.

The global-latest baseline accepts the most recent positive result. The ID-only baseline accepts by acquisition number. The qualified controller checks the generation, ID, arrival before the cutoff, and gate timing. Restart invalidates evidence on outstanding cartons. The controller retains at most 64 in-flight records. Overflow goes to review. A result arriving at the exact deadline is too late.

The pair policy accepts an original worker's timely evidence across a restart if its immutable (generation, acquisition number) identifies the still-pending carton. Both fields are assigned at capture. The runner rejects same-session acquisition number reuse. This policy assumes buffered records retain their original generation and that carton tracking survives a worker restart. The earlier qualified policy is available for systems that cannot establish that continuity.

The default experiment has a six-carton headline case, a clean mixed batch, cutoff and duplicate checks, a restart with in-flight cartons, capacity overflow and recovery, and 100 fixed-seed stress runs for each policy. Every policy sees the same inputs. The Python scorer checks every gate ID against the physical manifest, compares both session-aware policies against separately computed expected decisions, and checks that a released carton's evidence came from that carton. The seeded generator intentionally exercises stale evidence and restart cases and does not model field failure rates.

An additional 100 seeds, starting at 100000, repeat the same arrivals and deliveries with 6, 8, 10 and 12 ticks of travel to the gate. Each window uses the pair policy. Holding the arrival rate fixed, extra ticks represent extra travel or buffering before the release decision. A longer window can legitimately receive more evidence. Missing results still cause diversions.

Output files comprise the HTML report, headline event log, replay input, per-run scores and paired gate-window scores. A good carton sent to review counts against the method. Compare it alongside the bad-carton release count.
