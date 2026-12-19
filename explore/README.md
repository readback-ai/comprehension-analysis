# Oversight map prototype (throwaway)

`project_map.py` reads your own local agent sessions for one project and shows
how much of the code on `origin/main` you engaged with, and how. It writes
three pages: an area scorecard, oversight by feature and a code reader.

This is prototype code. The judge's labels are uncalibrated, so treat the
numbers as a rough picture, not a measurement.

The definitions the judge works from and the rules that turn its answers into
bands are in `docs/oversight-map-codebook.md`. `uv run pytest explore/tests` checks
the script against them on a small made-up project.

## What you need

- **Claude Code**, signed in. The tool calls `claude -p` with Haiku for
  judging, under your own login.
- **uv**, for running the script.
- **gh**, signed in, for the pull-request data.
- **A local checkout of the project to map**, with `origin/main` fetched. It is
  only read.
- **Your own Claude Code sessions for that project** on the same machine, in
  `~/.claude/projects`. Codex threads are picked up from `~/.codex` if you have
  any.

## Run it

1. Check out this branch:

   ```bash
   git fetch origin && git worktree add local-env-analysis origin/local-env-analysis
   cd local-env-analysis
   ```

2. Run the map against your project, with an output folder outside any git
   repository:

   ```bash
   uv run python explore/project_map.py \
     --repo /path/to/your/project/checkout \
     --out ~/oversight-map/<project-name>
   ```

3. Serve the output folder and open the scorecard:

   ```bash
   cd ~/oversight-map/<project-name> && python3 -m http.server 8771 --bind 127.0.0.1
   ```

   Open http://127.0.0.1:8771/scorecard.html. Oversight by feature and the reader
   are linked from there.

## Options

- `--sessions '<glob>'`: which Claude Code transcripts to read. The default is
  every folder in `~/.claude/projects` whose name contains the project name.
- `--name`: the project name. The default is the repository's name on its
  remote.
- `--ref`: the snapshot to map. The default is `origin/main`.
- `MAP_MODEL=sonnet`: judge with a different model. The default is `haiku`.
- `MAP_CODEX=0`: leave out Codex threads.
- `MAP_PAGES_ONLY=1`: copy the pages again without rebuilding the data.

## Cost and privacy

- **Cost.** A run over 11 sessions with about 660 human turns cost about $6 on
  Haiku. Judge calls are cached in the output folder, so a rerun pays only for
  new sessions.
- **What leaves your machine.** Session text goes to Anthropic for judging,
  under your login. Nothing else is uploaded.
- **Keep the output private.** The output folder holds your transcript text and
  the judge's output. Keep it out of git and do not share it. Only the headline
  numbers are safe to pass around.

## Blind spots

- Reading you did outside the sessions, such as in GitHub's diff view, is
  invisible to it.
- The grouping into feature areas is one unchecked judge call.
- A part's lines are often scattered through a file, and some parts have no
  lines left on the snapshot.

## Feedback that helps most

- Do the feature areas look sensible for your project?
- Under Oversight by feature, are the parts listed first really code you have not looked at?
