# Onboarding

How to get from "just joined" to picking up your first ticket or rating your first session. Read it top to bottom once; after that, use it as a checklist.

## 1. Sign the contributor agreement

Before you submit anything (code, prompts, labels, documents, issues or review comments), sign the Readback Labs Individual Contributor Assignment Agreement. [`legal/CONTRIBUTOR_AGREEMENT.md`](legal/CONTRIBUTOR_AGREEMENT.md) explains what it does and how to sign. Students and employees: check your institution's IP policy first. [`CONTRIBUTING.md`](CONTRIBUTING.md) has the licensing rules.

## 2. Get access

Ask the PI for:

- **GitHub:** write access to readback-ai/comprehension-analysis. The code is released under the MIT License; the project's data, transcripts and unpublished findings are not part of the release and stay confidential.
- **Docent:** access to the project's collections, for judge readings and replication runs.
- **Rater tool:** a login, if you'll rate. Raters label in our own rater tool, which shows no judge output.
- **Keys:** the API keys you need, for your local `.env`.

## 3. Handle data and secrets safely

These rules apply to everything you do in the project, including agent sessions you run:

- **Never identify SWE-chat users.** Report counts, not user names, emails, repository names or session identifiers, in issues, PRs, chat or papers.
- **Keep data out of git.** SWE-chat files, Transluce exports, Docent exports and intermediate files live outside the repository or in git-ignored paths. Only code, prompts, schemas, documents and aggregate results are committed.
- **Keep secrets in `.env`.** It is git-ignored. Never commit it, paste it or print its values.
- **Credit sources.** SWE-chat data carries ODC-By attribution ([SALT-NLP/SWE-chat](https://huggingface.co/datasets/SALT-NLP/SWE-chat), arXiv 2604.20779), and third-party material must be identified in your submission (see `CONTRIBUTING.md`).

## 4. Set up locally

**Clone and worktrees.** Many people and agent sessions work at once, so give each piece of work its own git worktree:

```sh
git clone --bare https://github.com/readback-ai/comprehension-analysis.git comprehension-analysis/.bare
cd comprehension-analysis
echo "gitdir: ./.bare" > .git
git config remote.origin.fetch "+refs/heads/*:refs/remotes/origin/*"
git fetch origin
git worktree add main main
```

- Start each new piece of work in a new worktree off `origin/main`: `git worktree add <dir> -b <branch> origin/main`.
- Never switch the branch of an existing worktree; another session may be using it.
- Remove a worktree once its branch is merged: `git worktree remove <dir>`, then `git branch -D <branch>`.

**Python environment and data.** The "Repo scaffold" ticket sets up the package, tests, lint, `.env` handling and data paths. Once it lands, its README section is the setup guide, ending with a check that converts one session from the pinned SWE-chat release and uploads it to Docent. The dataset is SWE-chat on Hugging Face, at two pinned releases: October 2026 (`df393df5`) for the study population, and April 2026 (`f66cca95`) for the sessions raters label and everything drawn with them. Every count and result says which release it is from.

**Claude Code.** Contributors work with Claude Code. The repo's `AGENTS.md` and `docs/agents/` configure the issue tracker, triage labels and domain docs for agent sessions, and `.claude/settings.json` enables the skills the project uses.

## 5. Read up on the domain

In this order:

1. [`GLOSSARY.md`](GLOSSARY.md) for the project's vocabulary. Use these terms in issues, PRs and code.
2. [`comprehension-metrics-spec.md`](comprehension-metrics-spec.md): sections 1–7 for what is measured and how it is validated, then section 10 for the decisions behind it.
3. The map, [Wayfinder: comprehension metrics spec v0.1 to build-ready v1.0](https://github.com/readback-ai/comprehension-analysis/issues/2): its Notes for how the project runs, and Decisions so far for links to each decision's full discussion.
4. [`docent-assessment.md`](docent-assessment.md) for why the project uses Docent and what it can and can't do.

## 6. Pick up a ticket

Nobody owns a lane: any contributor can take any ticket.

1. **Find one.** Open issues that are unassigned and have no open blockers are available. GitHub shows "Blocked by" on each issue. The `ready-for-agent` label marks tickets an agent can carry through; `ready-for-human` marks ones that need a person's judgment.
2. **Claim it** by assigning yourself, before you start, so nobody duplicates the work.
3. **Work it** in a new worktree, against the ticket's acceptance criteria. If you get stuck or the ticket turns out wrong, comment on the issue; if you stop, unassign yourself.
4. **Open a PR** that links the ticket (`Closes #N`). Codex reviews every PR.
5. **Get it reviewed.** A different contributor reviews and merges it. A change to the spec also needs the PI's approval. Decisions that set scope or method stay with the PI; raise them on the ticket rather than settling them in code.

## 7. Review someone else's PR

Reviewing is as much part of the job as writing. Pick any open PR you didn't write and check it against its ticket's acceptance criteria, the glossary's terms and the data rules above. Read Codex's comments too. Merge when it's ready; if it changes the spec, wait for the PI's approval.

## 8. Rate sessions

All contributors are raters. Each session in the pilot and the full sample is labeled by two raters, blind to each other and to the judges' output. Spec section 6 has the protocol.

- **Codebook.** Label against the codebook (the metric definitions turned into rater instructions with worked examples). Read it before your first session.
- **Calibration.** The pilot starts with 5 calibration sessions that all raters label together, revising the codebook as they go. Those sessions don't count toward agreement figures.
- **The rating queue.** Raters aren't assigned fixed pairs. When you're ready to rate, take the next session from the queue. It hands you the next session, in a fixed random order, that has fewer than two raters and that you haven't labeled, so nobody picks sessions by length or content. A claim not labeled within a week is released.
- **Effort.** Budget roughly 45–60 minutes per session.
- **Disagreements.** In the pilot, a session's two raters resolve their disagreements together, and the PI decides when they can't agree. In the full sample, disagreements are adjudicated blind.
- **Rater check.** After the pilot, each rater's labels are scored against the adjudicated labels. A rater below 0.5 re-reads the codebook and retests on 3 sessions; below 0.5 again, they stop rating (spec section 6).

The codebook and the queue tooling are still being built (the "Codebook v0" and "Rater tool" tickets). Once they land, this section will link to them.
