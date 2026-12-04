# How AI was used in this repository

This project was built in a pair-programming session with an AI assistant (Claude, Anthropic), working from the repository owner's goals; the commit history declares it with `Co-Authored-By` trailers.

**What the AI did:** proposed the design, wrote the contract engine, the baseline, the incident workflow, the lineage events, the fault injection and the evaluation, ran them on the real warehouse and interpreted what they showed (the stalled CPI series, the blind spot for slow drift, the date-dependent minimum detectable size).

**What the owner did:** chose the project and scope (contracts, quality and lineage on top of the lakehouse), the constraints (zero cost, local, public repository) and reviewed the results.

**How correctness is checked, independently of who wrote the code:** every check has unit tests on synthetic tables (including the cases that must not pass silently); the contracts run against the real warehouse; and the measured claims in the README are asserted by tests, so a change that alters the detection matrix or the false-alarm rate fails CI until the README is updated. If you are evaluating this repository, run `python -m dq evaluate`, read `docs/DECISIONS.md`, and ask the owner why a slow drift is invisible to every check.
