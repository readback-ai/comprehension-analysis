"""Our rater tool (spec §6): a local web app over the converter's intermediate files.

It has a transcript viewer and the page where the PI picks the 5 calibration sessions (#71),
labeling: the rating queue, pass 1 on the proposal, agreeing boundaries and pass 2 (#88), and
adjudicating pass 2, blind for the full sample, with the label export (#89). Run it with
`uv run rater-tool` and export with `uv run export-labels`. `rater-tool-server` hosts it for
every contributor (#74); docs/rater-tool.md has the details.
"""
