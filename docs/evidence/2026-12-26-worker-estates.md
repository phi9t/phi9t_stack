# Supervised worker launch on macOS

The first live launch reached its private working directory, run identity
and temporary directory. The wrapper reset the XDG cache setting before
the worker invoked its tool shell. Passing the XDG paths in the shell
configuration fixed that difference.

A second live launch through `automata delegate` checked six properties
inside the worker. Its working directory ended in `estate`, agreed with
`AUTOMATA_ESTATE_ROOT` and had a parent matching `AUTOMATA_RUN_ID`.
Python selected the private temporary directory. XDG cache and state
both resolved inside the same Estate. All six passed. The resulting
artifact had mode 0600 and the Estate had mode 0700.

A subsequent report task wrote its output inside its own `artifacts/`.
The file matched the sanitized response after trimming surrounding
whitespace. The thread query returned both probes and the report.
Offline fixtures cover the collection handoff and thread filter.
The live checks covered paimodex only. They did not test another
transport, filesystem confinement or ingestion by a trajectory service.
