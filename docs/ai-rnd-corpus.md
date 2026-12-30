# The AI R&D corpus

The sessions in which people do AI research with a coding agent, and the work next to it (#31). It
draws on SWE-chat v2 and on public GitHub repos that SWE-chat doesn't have. It is a selection for
studying AI R&D, not a sample of all agent use.

Session IDs, repo names and transcripts stay in `$CA_DATA_DIR`, outside git. Only counts go in
issues, PRs and docs.

## Which sessions are in it

Each session was read, as excerpts of its prompts, by one or two Claude agents. Each gave one label:

| Label | Meaning |
| --- | --- |
| R | The session does AI research: experiments, training, evaluations, research data or methods |
| I | Support work in a project whose purpose is AI research |
| E | AI engineering in a project that isn't research |
| N | Neither |
| U | Can't tell |

From the labels, `src/comprehension_analysis/ai_rnd.py` makes two tiers:

- **Core:** every labeller who read the session said R.
- **Adjacent:** one of two said R; or either said I; or it is any other session with a human prompt
  in an AI research project.

A project is a research project if its description was labelled so (SWE-chat only), if a labeller
said so when reading any of its sessions, or if at least a quarter of its labelled sessions are core
(cutoff agreed by the PI, Dec 22).

AI engineering outside research projects is left out, even where it builds evaluations.

## Building it

```bash
# 1. The SWE-chat session IDs, then their conversions
uv run ai-rnd-corpus --ids
uv run convert-sessions --release october --ids-file "$CA_DATA_DIR/ai-rnd/swe_chat_ids.txt"

# 2. The other repos' sessions: a file with a repo a line
brew install trufflehog
uv run --group collect collect-sessions --repos "$CA_DATA_DIR/ai-rnd/repos.txt"

# 3. The corpus, and its counts
uv run ai-rnd-corpus
```

It needs `$CA_DATA_DIR/ai-rnd/labels.csv`, which isn't in the repo because it names sessions. Its
columns are `source`, `session_id`, `project`, `project_label`, `agent`, `prompts`, `label_1`,
`topic_1`, `label_2`, `topic_2` and `in_project`.

Step 3 writes `corpus.csv`, a row a session, `corpus.md`, counts only, and `download_list.csv`, where
each session from the other repos is on GitHub.

## Getting the other repos' sessions

We don't release sessions from repos whose license doesn't let us, and that is most of them (PI
decision, Dec 22). Instead, anyone with the download list can get the sessions from where their authors
put them:

```bash
brew install trufflehog
uv run --group collect download-sessions --list download_list.csv
```

It fetches each listed session from its public GitHub repo, checks its log against the hash in the
list, and redacts and converts it as `collect-sessions` does, into `$CA_DATA_DIR/collected/`. A
session that has changed or whose repo is gone is left out and counted. Downloading a session gives
nobody a license to it: those marked `may_pass_on: False` are to be kept, not passed on.

**Check the licenses when you download.** The list has each repo's license as it was when we listed it,
and owners can add or change one. The command looks each license up again and writes it to the `license`
column of the new `manifest.csv`, but doesn't tell you if it differs from the list. So compare the two,
read any license that is new or changed in the repo itself, and follow its terms. If it restricts what
you plan to do, such as sending a session to an LLM, leave those sessions out.

The list holds repo names, checkpoint and session IDs, hashes and licenses, and nothing a session says.
It does name repos, so it isn't in this repo. The PI keeps it: ask the PI for it.

## Sessions from other repos

`collect-sessions` reads the repos it is given; it doesn't look for more.

- **Pinned:** `collected/manifest.csv` has each session's repo, checkpoint, ref, commit and the hash
  of its log before redaction.
- **Licensed:** by default only repos whose license lets their content be passed on are collected.
  `--any-license` takes the others and marks them `may_pass_on: False`. Those aren't passed on: not in
  a release, a shared Docent collection or anyone else's copy.
- **Read by an LLM:** a session from a public repo may be sent to an LLM to be labeled or judged, with
  or without a license, unless the repo's license restricts that (PI decision, Dec 22). None of the
  corpus's does: its sessions are from repos with no license or a BSD one. `may_pass_on: False` also
  covers licenses the collector doesn't know, so read those before sending a session.
- **Redacted before anything is written:** see below.
- **Converted** only if the log is Claude Code's. Other agents' logs are kept and not converted.

### What redaction takes out

| What | How | Where |
| --- | --- | --- |
| People's names | Presidio, with spaCy's large English model | What the human and the agent wrote, and git's author lines |
| Emails, phone numbers, user names in home folders | Patterns | Every string |
| Secrets | TruffleHog, never verifying one | The whole log |
| Pasted images | Dropped | The whole log |

The result is scanned for secrets again until none is found; a log that never comes clean isn't kept.

It misses things. Names in code, tool output and commit messages can remain, as can GitHub handles,
organisations, and names the model doesn't know, more so in languages other than English. Treat a
redacted log as still about a person.

## Limits

- **Labels:** made by Claude agents from excerpts. No person has checked them.
- **Concentration:** a few projects hold most of the sessions, so results describe a few people's
  habits. Report by project or user cluster as well as in total.
- **Other agents:** the converter reads Claude Code's logs only, so sessions of other agents are in the
  corpus but not yet in any measurement. Support for them is planned.
- **Coverage:** the search for other repos found only part of the public ones that use Entire.
- **Ethics review:** nobody in these sessions agreed to be studied, and whether the outside sessions
  need review is still open (#31).
