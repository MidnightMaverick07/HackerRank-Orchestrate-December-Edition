# Campaign decision engine

Development checkpoint for Python 3.12. Run from the repository root with the supplied dataset in place.
Install FFmpeg with ffprobe for video extraction. No model key or network connection is needed for inference.

```sh
python3 -m pip install -r code/requirements.txt
python3 code/main.py --mode inspect
python3 code/main.py --mode sample
python3 code/main.py --mode diagnose --traces runs/numeric-01
python3 code/main.py --mode diagnose --case case_71 --review-dir runs/jbl-01
python3 -m unittest discover -s code/tests -t code
```

Use new trace and review directories on each run. For a sample case use
`--mode sample --case case_34`. The default inspect command checks all eight
SQLite sources, linked assets, brief IDs, scopes and named references. The
worked plans enter only the sample checker.

## Reading the results

* Each trace includes the evidence available at the cutoff, a numerical proposal and checker findings.
* A null allocation list means the planner deferred authorization. An empty list means the numerical rules support no spend. Review flags can accompany a numerical proposal.
* Divisible spending uses integer cents and assumes constant marginal qualifying outcomes per historical dollar. Net-value requests subtract media once. Signed blocks use whole projections. The two-market parser supports the release's specific standalone and bundle format.
* The evaluator independently queries original records to check funded lines and budget constraints. The sample comparison checks placements, balances and reported metrics. It does not grade narratives or prove scored optimality.
* The comparison tool groups assignments by test and arm. The copy-only screen checks recorded differences and controls. A positive screen still requires assignment, interpretation and outcome review.
* Review exports contain a JSON manifest with ordered asset paths, hashes and segment IDs. FFmpeg extracts first, middle and last frames of each recorded interval using original presentation timestamps. A missing interval leaves coverage unknown. Sampled frames cannot establish that a brief cue was absent. Copy and CTA are preserved verbatim. Audience language is a separate field.
* The run is deterministic apart from possible solver ties and decoder differences across versions. No LLM calls are made.

## Remaining release work

Extend visual and audio adjudication, proposed test feasibility, evidence-backed explanations, output serialization, full agent verdicts and usage reporting. No submission CSV or final reports are produced by these development commands.

## Reviewed assets and pooled results

The diagnostic CLI uses a local annotation catalog in `campaign/observations.json`.
These are manually reviewed visual observations of release media, indexed by ordered
SHA-256 digests and recorded coverage. Timestamps are approximate seek positions
in the original video. Empty coverage describes the source asset only.
To reproduce the review, export frames with `--review-dir` and inspect the
manifest, linked stills and original video around the cited positions.
For a new asset, review the relevant windows or gallery order before adding
a new observation. An unknown asset in a gated placement defers the proposal.

The placement rules combine signed wording, copy and CTA with the catalog.
They cover the current release templates. This version does not automatically
interpret unseen media. A matching visual cue cannot override a failed metric.
The checker verifies the presence of approval but does not independently judge
the visual interpretation.

Repeated deliveries require matching assignment records. The planner uses the
combined spend and qualifying counts of a supported arm and weights the secondary
rate by cohort size. The checker separately retrieves the arm membership and
latest reports from the SQLite files. Unsettled treatments stay unfunded.
