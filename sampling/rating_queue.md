# Rating queue

`rating_queue.csv` is the order raters take the pilot sessions in (spec §6), written by
`uv run seed-queue` from `pilot_sample.csv`. Its first 5 rows are the calibration sessions
(`calibration` true), which all raters label together and the queue never serves. The other
45 are the drawn sessions, sorted by ID and then shuffled with seed 20261104
(Python's `random.Random`), so **Next session** serves them in that order. Rerunning
`seed-queue` on the same pilot sample writes the same file.
