# Judge prompts

The instructions each judge candidate's readings are sent, by version (spec section 5; #115
to #118). [docs/judge-runner.md](../docs/judge-runner.md) says how a version is run.

```
judge-prompts/<candidate>/<version>/<reading>.md
judge-prompts/<candidate>/log.md
```

- A version holds ten prompts, one per reading: `segmentation`, `m1`, `m6`, `m5`, `m7`,
  `m2`, `m3_detector`, `m3_verifier`, `m4_detector` and `m4_verifier`.
- A prompt is the text sent between the session and the session's list of units. It names
  no message of its own.
- A version stays as it was once a run has used it. To change a prompt, copy the version to
  the next one and change it there.
- The candidate's `log.md` has a row per version: what it changed, how it scored against the
  gold labels, and what it cost (#115: every version is logged).

`uv run write-judge-prompts --candidate NAME --version v0` writes a version from the codebook
as it stands.

A candidate reached through Claude Code (`claude-code-...`) has a folder of its own even
where its model also has one: the request it is sent isn't the one Docent builds, so its
versions are tuned and scored apart.
