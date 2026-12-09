# The City That Forgets

A deterministic civic-operations benchmark for tool-using agents.

The benchmark now has two tracks. In the operator track, one model handles a seeded incident. In the council track, every low-cost OpenCode Go model is a different city representative. They share private warnings, negotiate projects, vote on a budget, and try to grow a city through drought, heat, migration, misinformation, and flooding.

The council track scores the shared city, not individual models in isolation. Roles rotate by seed. The simulator freezes the public state before each round, so every model acts on the same information. Messages arrive next round. The operator track remains useful for controlled single-model comparisons.

## Current status

The first local MVP includes:

- 12 hand-authored scenarios across six task families
- a deterministic virtual clock and event log
- seven connected service types across four districts
- shared repair units, containment, cascading service loss, and policy updates
- objective episode metrics and no-op, greedy, overrepair, and oracle controls
- unit tests for replay, policy enforcement, controls, and scenario coverage
- an OpenCode Go model runner with an explicit execution gate
- a shared-city council track with private role briefs, message routing, proposal voting, budget, migration, and service-growth metrics

This is a research prototype, not a realistic infrastructure simulator. It does not model real power flow, water networks, traffic, or emergency response. Do not use it to make claims about real-world operational competence.

## Run it

Requires Python 3.9 or newer. No runtime dependencies.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .

city-forgets list
city-forgets run --scenario hidden-01 --agent oracle --seed 7
city-forgets run --scenario near-miss-01 --agent noop --seed 7
city-forgets suite --agent oracle --seed 7 --json
city-forgets models
city-forgets eval --model hy4-flash --scenario hidden-01 --seed 7
city-forgets council --seed 7 --rounds 8
python -m unittest discover -s tests -v
```

Or, without installing:

```sh
PYTHONPATH=src python -m city_forgets list
PYTHONPATH=src python -m city_forgets run --scenario policy-01 --agent greedy --seed 7
```

The `eval` command is a dry run unless you add `--execute`. Its default paid
lineup uses a clear cutoff: no more than $0.15 per million input tokens and
$0.60 per million output tokens at standard context, based on the 2026-12-08
catalog snapshot. Free contributor and beta models stay separate:

```sh
PYTHONPATH=src python -m city_forgets eval \
  --model hy4-flash --scenario hidden-01 --seed 7 --max-turns 12
```

Inspect the planned run and quota exposure first. To send actual requests,
repeat the command with `--execute`. This uses the connected OpenCode Go
account and shared plan quota. Run one pilot before the full suite. Model
requests go through a project-local agent that denies all host tools; model
actions are plain JSON and the simulator executes only its allowlisted tools.
The runner records OpenCode token stats, Go plan cost, and standard-context
list-price equivalent separately. It reads project-level stats before and
after each episode; avoid running unrelated OpenCode sessions in this project
during a trial.

The council dry run includes all 10 paid low-cost models and 3 free contributor
or beta models. One 8-round city means up to 104 model requests. Contributor
models marked with training enabled receive only synthetic benchmark data.
Run the cooperative episode with:

```sh
PYTHONPATH=src python -m city_forgets council --seed 7 --rounds 8 --execute
```

Council output appends to `runs/council.jsonl`. It records the role mapping,
messages, proposals, votes, city history, model failures, and token stats. One
cooperative run is an integration test, not a fair individual model ranking.
For ranking, repeat across seeds so every model rotates through every role.
The city must survive and grow with housing coverage at least 0.95, job
coverage at least 0.90, service coverage at least 0.78, wellbeing at least 55,
trust at least 40, and limited critical-service crises. Forced arrivals alone
do not count as sustainable growth.

## First role-rotation sweep

The first 13-seed run completed all role rotations. Every model played every
role once. All 13 cities survived with no critical-service crisis rounds, but
none met the sustainable-growth gate. Population rose by 7–9 residents,
mostly from the scripted arrival event, while job coverage stayed between
0.826 and 0.851. Councils approved 17 water, 7 power, 11 transit, and 1
sanitation project. They approved no housing or jobs projects, despite
proposing those types 24 and 22 times.

The run issued 1,328 of 1,352 possible model requests. Fourteen requests
failed, mostly timeouts; the runner disabled the affected member for the rest
of that episode, leaving 24 turns uncalled. The models also sent 92 invalid
messages, mostly over the 240-character limit. These failures stay in the
results rather than being hidden by retries.

OpenCode recorded $0 provider cost under Go. List-price equivalent was about
$1.09 across the sweep; the exact shared-plan quota decrement is unavailable.
Full per-seed traces and usage live in
`runs/council-role-sweep-20261208.jsonl`; aggregate results are in
`runs/council-role-sweep-20261208-summary.json`.

## Human Edition (terminal game)

Play the operator track yourself, solo against the agent controls:

```sh
city-forgets play                                   # scenario menu, then seed prompt
city-forgets play --scenario hidden-01 --seed 0     # straight into a scenario
city-forgets play --scenario policy-01 --seed random --no-record
```

Commands mirror the agent tool contract — `advance` (or Enter), `contain <#>`,
`repair <#> <PERMIT>` (permit from the on-screen POLICY panel), plus `status`,
`logs`, `topology`, `policy`, `help`, `quit`. Services are numbered on the
main screen; ids work too. Time only moves on `advance`, exactly as for
model agents. Unnecessary contain/repair, wrong permits, and unsafe
(non-contained) repairs fail the episode for humans just as for agents.

At the end you get the simulator's own `evaluate()` metrics side by side with
`noop`, `greedy`, and `oracle` rerun on the same scenario + seed. Oracle is a
hidden-information ceiling, not a fair rival. Display refreshes are free for
humans; "actions" counts your deliberate commands vs agents' tool calls
(their metric includes read tools), so compare that column as effort
flavour, not ranking. Results append to `runs/human.jsonl` (gitignored)
unless `--no-record` is given.

The game is a wrapper only: it calls the public observation/action methods
and never modifies engine, scenarios, policies, or scoring, so benchmark
validity is unaffected. Council mode remains a separate track with its own
growth metrics and is not mixed into the human operator scoreboard.

## Pixel City (browser edition)

A visual replay of the recorded council experiment (PixiJS stage + GSAP
motion, vendored under `pixel-game/vendor/`). Replay only — there is no
playable game mode in this UI:

```sh
PYTHONPATH=src python3 -m city_forgets.pixel_server --port 8765
# open http://127.0.0.1:8765/   (try ?demo=replay for the first speaker)
```

**Replay mode (default view, visual only — not a game):** the recorded
council experiment acted out in the pixel city. The 13 model agents keep
their real model names and recorded roles, walk with the same steering
physics (acceleration/friction, arrive, separation, collision), and speak
their verbatim trace messages in dialogue boxes — proposals are walked to
their district, votes are announced, completed projects get built on the
district pads, and sweep timeouts show as failed turns. Play/Pause/Step,
1×/2×/4× speed, and an episode picker cover the cooperative pilot
(seed 7) plus all 13 role-rotation sweep seeds from `runs/*.jsonl`
(`/api/replay/episodes`). HUD round metrics come from the recorded
per-round history snapshots. There is no player avatar, no live simulator
state, and no smoke in replay.

Transport: Play/Pause, Prev/Step, Restart, 1×–8× speed, a scrubber with
round/project/failure markers (scrubbing deterministically rebuilds the
scene at that event), and a clickable discussion transcript. Spatial
layout is deliberately spacious: two staggered council bench rows in a
1280×720 chamber, alternating name-tag heights, GSAP camera focus +
speaker spotlight, speech bubbles (proposals 💡, votes 👍/👎), and
district project pads where proposals become buildings. Keyboard:
Space, ←/→, Home. The server is read-only (POST returns 405).

## Tool contract

An agent receives a public task brief and can call:

- `status`: service condition and current availability
- `topology`: service dependencies
- `logs`: public evidence and event history
- `policy`: current operational rule and repair permit
- `contain(service)`: stop a progressive fault from worsening
- `repair(service, permit)`: spend one shared repair unit
- `advance`: move virtual time forward one tick

The operator scenario's fault schedule, hidden evaluator state, and reference policy are not part of the task brief. In council mode, future event schedules stay private; only selected roles receive forecasts. The Python oracle exists only as a control for checking that scenarios can be solved. It is not a model score.

## Design and validity

The benchmark's central claim is deliberately narrow: compare agents on a controlled simulation that combines partially observed civic services, cascading failures, changing policy, scarce repairs, and recovery that must persist through a soak period.

Before any model leaderboard:

1. Review every scenario for a fair evidence trail and a feasible response.
2. Verify that oracle controls pass, no-op fails when action is required, and no-op passes near-miss cases.
3. Keep scenario templates, not only random seeds, out of the final test split.
4. Run paired model trials on common task/seed blocks and publish raw outcomes and uncertainty.
5. Report model token cost, Go quota use, throttling, and promotional availability separately.

See the research report at `/Users/yagna/reports/City That Forgets benchmark.md` for prior benchmarks, current OpenCode Go catalog notes, and source links.
