# comprehension-analysis

See how much of your agent-written code you have checked. Comprehension analysis reads your
Claude Code sessions and your project's code, then builds an oversight map. The map labels
each part of the code as checked by you, checked by AI only, or unchecked.

Coming soon: Codex and Antigravity support.

![The sample oversight map: 8% of the agent-written code checked by you, 0% checked by AI only and 92% unchecked, then a row for each feature area](docs/images/sample-oversight-map.png)

The same repository holds the research pipeline behind it. The pipeline reads human-agent
coding transcripts from SWE-chat and measures how much the human engaged with and oversaw
the agent's work (Project Elephant deliverable I6). What is measured and why is in
[comprehension-metrics-spec.md](comprehension-metrics-spec.md).

The code is open source under the [MIT License](LICENSE). To contribute, see
[CONTRIBUTING.md](CONTRIBUTING.md); new contributors start with [ONBOARDING.md](ONBOARDING.md).

## Try it on your own code

You need:

- macOS or Linux, with `git` and [uv](https://docs.astral.sh/uv/). uv installs Python and
  everything else.
- [Claude Code](https://code.claude.com/docs/en/setup) installed and signed in. Run `claude`
  in a terminal once to check. The Claude desktop app alone doesn't add that command.
- A project you have used Claude Code on, in a git repository on this computer.

You don't need a Docent key, a Hugging Face token or a `.env` file. Those are for the study
(below).

```sh
git clone https://github.com/readback-ai/comprehension-analysis.git
cd comprehension-analysis
uv run judge-ui
```

Open <http://127.0.0.1:8010/> in a browser. The first page takes you through three steps:
choose a project, click **Analyze**, and read the map. To look around first, open the sample
map. It needs no Claude Code.

Before you click Analyze:

- **Cost.** The analysis runs through Claude Code under your login. On a Claude plan it
  counts against your plan's usage. A login billed per token is charged for each call. The
  analysis stops by itself at $50 at list price (`--max-usd` changes the limit). For scale,
  11 sessions with about 660 human turns cost about $6 at list price on Haiku.
- **Privacy.** Your session text, with the code written in those sessions, is sent to
  Anthropic under that login and nowhere else. Nothing in a session is redacted, so anything
  typed or printed in it is sent too. Results are saved on your computer, in
  `~/comprehension-analysis-data`. That folder holds your session text, so keep it private.
- **Accuracy.** The analysis isn't calibrated yet. Treat its numbers as rough estimates.

[docs/judge-ui.md](docs/judge-ui.md) has the details.

## Set up for the study

This section and the ones after it are for people working on the study. To try the tool on
your own code, the section above is all you need.

You need macOS or Linux with `git`, `make` and [uv](https://docs.astral.sh/uv/). On a Mac,
`xcode-select --install` provides `git` and `make`. Install uv with:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

uv installs the right Python (see `.python-version`) and the exact dependency versions in
`uv.lock`, so you don't install Python yourself.

1. **Clone with worktrees**, as described in ONBOARDING.md section 4, and work in a worktree.

2. **Install dependencies.** From the worktree:

   ```sh
   make setup
   ```

3. **Get access to the data and Docent.**
   - Hugging Face: create an account, accept the SWE-chat terms at
     <https://huggingface.co/datasets/SALT-NLP/SWE-chat> (the dataset is gated), and create a
     read-access token under Settings → Access Tokens.
   - Docent: ask the PI for an API key.

4. **Create your `.env`.** Copy `.env.example` to the folder that holds `.bare/` and your
   worktrees, name it `.env`, and fill in the values. The code searches upward from where you
   run it, so that one file serves every worktree. Never commit, paste or print it.

   ```sh
   cp .env.example ../.env
   open -e ../.env      # or any editor
   ```

   | Variable | What it is |
   | --- | --- |
   | `HF_TOKEN` | Hugging Face read token |
   | `DOCENT_API_KEY` | Docent API key |
   | `CA_DATA_DIR` | Data folder, outside every worktree (default `~/comprehension-analysis-data`) |

5. **Check your access.** Convert one session and upload it to a new scratch collection in
   Docent. This reads the October release with your Hugging Face token and writes to Docent
   with your key:

   ```sh
   uv run convert-sessions --all --limit 1 --docent
   ```

   It ends with a link to the scratch collection, where the session opens as one agent run.

## Everyday commands

| Command | What it does |
| --- | --- |
| `make check` | Lint and tests; CI runs the same command on every PR |
| `make format` | Auto-fix lint issues and reformat code |
| `make test` | Tests only (`uv run pytest -k name` to run some) |
| `uv run convert-sessions ID ...` | Convert sessions of the October release to intermediate files in `$CA_DATA_DIR/intermediate-df393df5/`, or of the April release, which the calibration and pilot sessions are from, to `$CA_DATA_DIR/intermediate/` with `--release april` (messages and session fields; `--ids-file FILE` instead of IDs, or `--all` for every session whose transcript is a Claude Code log; `--limit N` stops after N; `--docent` also uploads one agent run per session, in batches, to a new collection unless `--collection ID`). A full `--all` run also writes `manifest.parquet`, one row per session in the release |
| `uv run reconcile-converter` | After a full `--all` run: compare the study population with the parquet proxy and Transluce's runs, and report rendered sizes and data quirks (counts only; also written to `reconciliation.md` beside them; `--release april` for the April release, whose results are explained in [docs/converter-reconciliation.md](docs/converter-reconciliation.md)) |
| `uv run rater-tool` | Our rater tool on this machine: the calibration pick and a transcript viewer over converted sessions ([docs/rater-tool.md](docs/rater-tool.md)) |
| `uv run export-transluce` | Export Transluce's published overselling results to `$CA_DATA_DIR/transluce/` (anonymous reads, no LLM calls; about half an hour the first time; `--refresh` re-downloads the results). It also keys each Docent message (tool-call IDs and a text hash) so the rater tool can link Transluce's citations to our messages |
| `uv run cluster-split` | Rebuild the cluster split (`sampling/cluster_split.csv`) from the April release and the committed seed, and print its report |
| `uv run calibration-shortlist --sessions … --transcripts …` | Redraw the calibration shortlist (`sampling/calibration_shortlist.csv` and its note) from the April release and the Transluce export |
| `uv run pilot-draw` | Check the calibration pick against the converter's frame, then draw the pilot sample's other 45 sessions (`sampling/pilot_sample.csv` and its note, with inclusion probabilities) |
| `uv run run-judge --candidate NAME --prompts VERSION ... --episodes gold\|own` | Read sessions with a judge candidate's prompt version and write the run's tables: through Docent, or for a `claude-code-...` candidate through Claude Code on this machine, under its own login. It sizes the run and asks first, and `--dry-run` stops there; it reads the April release's sessions unless given `--release october` ([docs/judge-runner.md](docs/judge-runner.md)) |
| `uv run judge-ui` | Comprehension analysis in a browser, on this computer: choose a project, analyze it and read its oversight map ([Try it on your own code](#try-it-on-your-own-code)). Your own work needs no Docent key and no Hugging Face token, because the analysis runs through Claude Code. Also a sample map, public datasets (SWE-chat, a public GitHub repo's Entire.io sessions) and the study's runs, the same as `run-judge` and `score-judge` from a form ([docs/judge-ui.md](docs/judge-ui.md)) |
| `uv run write-judge-prompts --candidate NAME --version v0` | Write a prompt version for a judge candidate from the codebook as it stands (`judge-prompts/`) |
| `uv run score-judge --judge RUN_DIR` | Score a judge run's labels against the gold labels from `uv run export-labels`: segmentation, each metric's kappa, the weighted kappa and cost per session ([docs/judge-scoring.md](docs/judge-scoring.md)) |
| `uv run --group collect collect-sessions --repos FILE` | Collect, redact and convert the Entire.io sessions of public GitHub repos SWE-chat doesn't have, into `$CA_DATA_DIR/collected/`; needs TruffleHog ([docs/ai-rnd-corpus.md](docs/ai-rnd-corpus.md)) |
| `uv run --group collect download-sessions --list FILE` | Download the AI R&D corpus's sessions from the public GitHub repos they are in, checked against the list's hashes and redacted ([docs/ai-rnd-corpus.md](docs/ai-rnd-corpus.md)) |
| `uv run ai-rnd-corpus` | Select the AI R&D corpus from labelled sessions and report its counts ([docs/ai-rnd-corpus.md](docs/ai-rnd-corpus.md)) |
| `uv add <package>` | Add a dependency (updates `pyproject.toml` and `uv.lock`; commit both) |

## Where things live

| Path | Contents |
| --- | --- |
| `src/comprehension_analysis/` | The package |
| `src/comprehension_analysis/config.py` | Settings, data paths and the two pinned releases (`RELEASES`) |
| `tests/` | Tests |
| `sampling/cluster_split.csv` | The cluster split: hashed cluster IDs and their side (pilot or full) |
| `sampling/calibration_shortlist.csv` | Candidates for the 5 calibration sessions, with the note beside it |
| `judge-prompts/` | Each judge candidate's prompt versions, one prompt per reading, and its version log |
| `$CA_DATA_DIR/swe-chat/df393df5/`, `…/f66cca95/` | Downloaded SWE-chat files, October and April release |
| `$CA_DATA_DIR/transluce/` | Transluce exports |
| `$CA_DATA_DIR/judge-runs/` | Judge runs: a folder per run with its tables, raw outputs and record ([docs/judge-runner.md](docs/judge-runner.md)) |
| `$CA_DATA_DIR/intermediate-df393df5/` (October), `$CA_DATA_DIR/intermediate/` (April) | Converter output: `messages/` and `sessions/`, one file per session each, and `manifest.parquet`; [docs/intermediate-format.md](docs/intermediate-format.md) describes them |

Nothing from SWE-chat, Transluce or Docent is committed: data stays in `CA_DATA_DIR`, and
`.gitignore` also blocks `.env`, `data/` and `*.parquet` inside the repository. Report counts,
never user names, emails, repository names or session identifiers.

SWE-chat data carries ODC-By attribution: SALT-NLP/SWE-chat, arXiv 2604.20779.
