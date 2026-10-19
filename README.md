# comprehension-analysis

A pipeline that reads human-agent coding transcripts from SWE-chat and measures how much the
human engaged with and oversaw the agent's work (Project Elephant deliverable I6). What is
measured and why is in [comprehension-metrics-spec.md](comprehension-metrics-spec.md).

This repository is private and unreleased; see [LICENSE](LICENSE) and
[CONTRIBUTING.md](CONTRIBUTING.md). New contributors start with [ONBOARDING.md](ONBOARDING.md).

## Set up your environment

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

5. **Run the smoke test.**

   ```sh
   make smoke
   ```

   It downloads `sessions.parquet` (about 2 MB) from the pinned release, prints the session
   counts and checks that your Docent key works. On the pinned release you should see:

   ```
   SWE-chat: SALT-NLP/SWE-chat @ f66cca95
     OK: 5,851 sessions, 4,852 labelled Claude Code
   Docent: OK: connected to https://api.docent.transluce.org/rest, N collections visible
   ```

   "Labelled Claude Code" is SWE-chat's own agent label. The study population is defined by
   transcript format (spec §3), which the converter applies.

## Everyday commands

| Command | What it does |
| --- | --- |
| `make check` | Lint and tests; CI runs the same command on every PR |
| `make format` | Auto-fix lint issues and reformat code |
| `make test` | Tests only (`uv run pytest -k name` to run some) |
| `make smoke` | Smoke test against SWE-chat and Docent |
| `uv run export-transluce` | Export Transluce's published overselling results to `$CA_DATA_DIR/transluce/` (anonymous reads, no LLM calls; about half an hour the first time; `--refresh` re-downloads the results) |
| `uv run cluster-split` | Rebuild the cluster split (`sampling/cluster_split.csv`) from the pinned release and the committed seed, and print its report |
| `uv run calibration-shortlist --sessions … --transcripts …` | Redraw the calibration shortlist (`sampling/calibration_shortlist.csv` and its note) from the pinned release and the Transluce export |
| `uv add <package>` | Add a dependency (updates `pyproject.toml` and `uv.lock`; commit both) |

## Where things live

| Path | Contents |
| --- | --- |
| `src/comprehension_analysis/` | The package |
| `src/comprehension_analysis/config.py` | Settings, data paths and the pinned release (`SWE_CHAT_REVISION`) |
| `tests/` | Tests |
| `sampling/cluster_split.csv` | The cluster split: hashed cluster IDs and their side (pilot or full) |
| `sampling/calibration_shortlist.csv` | Candidates for the 5 calibration sessions, with the note beside it |
| `$CA_DATA_DIR/swe-chat/f66cca95/` | Downloaded SWE-chat files |
| `$CA_DATA_DIR/transluce/` | Transluce exports |
| `$CA_DATA_DIR/intermediate/` | Converter output |

Nothing from SWE-chat, Transluce or Docent is committed: data stays in `CA_DATA_DIR`, and
`.gitignore` also blocks `.env`, `data/` and `*.parquet` inside the repository. Report counts,
never user names, emails, repository names or session identifiers.

SWE-chat data carries ODC-By attribution: SALT-NLP/SWE-chat, arXiv 2604.20779.
