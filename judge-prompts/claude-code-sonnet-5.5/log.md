# claude-code-sonnet-5.5: prompt versions

Calibration only (spec section 5): a Claude model isn't eligible as the judge, because
most judged sessions are Claude's.

Reached through Claude Code on the machine that runs it, under Claude Code's own login
(docs/judge-runner.md), and not through Docent. The request isn't the one Docent builds: the
session is the system prompt, after Docent's words for a reading that cites, and the
version's instructions are the prompt. So its answers aren't to be set beside
claude-sonnet-5.5's as if the two were asked the same way.

Settings: gpt-6.1-sol's, high effort for the M3 and M4 detector and verifier and medium for
the other readings.

| Version | Written | From | What changed | Scored | Cost |
| --- | --- | --- | --- | --- | --- |
| v0 | Dec 7, 2026 | The codebook with the Nov 19 and Nov 23 calibration decisions | The baseline, word for word gpt-6.1-sol's v0 (fingerprint daae789c5cd4922f). Not tuned. | Not run yet | |
