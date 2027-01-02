# Architectural defaults

These are the user's shared preferences for arranging, explaining and running
programs. Apply them when designing a new system or changing an existing
boundary. Preserve the target's explicit contracts and supported compatibility;
an unrelated task does not authorize a repository-wide migration.

## 1. Semantic ownership

Directories express the concept or responsibility they own. Keep related
implementation, data contracts, tests and explanation near that owner. A concept
can span Python, Rust and native code. Build graphs and package managers project
onto the architecture rather than partitioning it by language or execution stage.

Give each invariant one owner and make dependency direction explicit. Prefer
cohesive modules with small interfaces over pass-through layers or arbitrary
file-size splits. Module tests belong beside their source; repository-policy and
cross-boundary integration tests may have a shared home. Keep established import
roots and public identities stable through a deliberate migration.

## 2. Insula execution

Start engineering work in a Linux Insula, not on the host. This applies to
source inspection through commands, worktree edits (including documentation),
prototypes, dependency and tool builds, formatting, tests, benchmarks, and
candidate verification before landing. It applies to every phi9t method and
delegated worker, even for a one-line edit.

Discover the supported Insula launcher or an admitted existing session before
the first engineering command. Use the task's pinned Bundle, private writable
Estate/worktree, declared tools, dependencies, mounts, network and devices, and
lifecycle owner. Reuse the same owned session for successive commands. Build
and run uv, Python and Rust tools inside Insula, including dependency builds
and uv-managed environments. None is a host execution exemption. For Rust builds, inspect free space and cache sizes
inside the admitted environment, reuse compatible artifacts and bound resource
growth. Preserve other tasks' state.

The Linux host runs Bubblewrap itself, and only the minimal substrate needed
to admit, start, supervise and stop Insulas. Control-plane discovery, staging
immutable inputs/tool artifacts and publishing the already verified candidate
may use the authorized external control plane. These operations do not authorize
host-side editing, dependency builds, tests, or arbitrary payloads. Build the
launcher and other tools inside an Insula; invoking the necessary launcher on
the host to start Bubblewrap is not a general Rust or Python exception.

On Apple Silicon macOS, default to the
[Insula Workbench native VZ route](https://github.com/phi9t/insula-workbench/tree/main/deployments/03-macos-vz):
Lima-managed ARM64 Linux, 2 vCPUs, 2 GiB RAM and a sparse 4 GiB OS disk.
Mount only a dedicated home-backed directory (default `~/.insula/home`) using
VirtioFS; allocate an explicit private Estate per task there. Keep source,
uv/Cargo caches and build outputs in that Estate. Keep the guest's immutable
Bundle store and runtime state on Linux storage. Never project the whole host
home, credentials or agents. The VM shares its guest network with native
Insula; offline dependency resolution is not network isolation.

Keep macOS as the client/control plane; Bubblewrap executes natively in Linux.
Discover the existing VM and admitted Insula before creating another. Use an
authorized remote Linux Insula for Intel Macs, unavailable local virtualization,
or workloads exceeding the local profile, with explicit placement. Do not silently substitute a local shell or another runtime for Insula. A macOS-specific workload that cannot run
on Linux requires an explicit platform-specific execution decision; Linux
verification does not establish macOS compatibility. Report failed admission
and request an approved route if needed.
Pure reasoning and external read-only research do not need a shell.

| Term | Meaning |
|---|---|
| Insula | The complete bwrap-based hermetic/capsulated execution mechanism |
| Insula contract | The resolved specification for its inputs, projections and runtime policy |
| Insula instance | One live realization of that contract |
| Rootfs | The frozen base filesystem artifact |
| Estate | The filesystem layout/projection contract: backing, access, ownership, persistence and sharing |
| Hermetic/capsulated | Required tools and dependencies are explicitly captured; network access is a separate policy |

Insulas can align with program delivery boundaries and can nest. Declare each
child's dependencies, writable state, resources and lifecycle. One Insula may
host cooperating processes; a larger system may compose several Insulas. Choose
the arrangement around ownership, delivery and fault domains.

### Hermetic inputs and builds

The repository owns the complete build and runtime dependency closure: declared
tools, pinned toolchains, interpreters, packages, rootfs and runtime files.
Version the declarations, locks and digests in the repository. Materialize
large immutable artifacts by verified identity rather than committing redundant
copies to Git. Never resolve missing inputs from host PATH, global packages,
configuration or developer-specific caches. Fetch declared inputs explicitly
when authorized; demonstrate that the materialized closure builds without
undeclared dependencies or network access.

Prefer Bazel for build and release graphs: pinned toolchains and external
repositories, explicit action inputs/outputs and runtime dependencies.
Use repository-managed uv for Python and declared Rust toolchains inside Insula.
Integrate with existing build owners; do not migrate unrelated projects merely
to satisfy a tool preference.

### Estate stewardship

Inspect free space and actual allocated bytes for the Bundle store, Estate,
dependency caches, build outputs and temporary state before expensive work.
Use the smallest sufficient allocation; distinguish logical size from physical
disk usage. Reuse compatible immutable Bundles and dependency artifacts across
tasks; keep mutable worktree, build and output state explicitly owned, scoped
and bounded. Avoid duplicate rootfs images, redundant checkout copies and
unbounded caches. Retain necessary evidence and release artifacts; reclaim only
owned, unneeded state after checking live users and retention requirements.
Never silently expand disk allocations or clean another task's Estate.

### Co-evolve the toolchain

Use Insula for hermetic execution, [Vignette](https://github.com/phi9t/vignette)
for algorithm and system invariants, and
[AUTOMATA](https://github.com/phi9t/automata) for durable coordinated work.
Phi9t owns intent and engineering judgment. Prefer their real, qualified
entrypoints when useful; simple work stays direct. Pin tools and dependencies
in the consuming repository; run them inside Insula. A model check is not
implementation conformance, and an attempt is not accepted work.

Dogfood on real tasks. Record reproducible capability gaps in the owning
repository's TASK.org, fix within authority, and feed qualified interfaces
back into Phi9t. Never hide unavailable tools or bypass failed gates.

## 3. Program contracts

Prefer programs that compose through the data they accept and produce: CLI
requests/results, pipes, files, versioned artifacts or service contracts. A
consumer learns the provider's contract rather than importing private internals
or depending on the layout of its storage.

Make the high-level data model explicit: meaning, identity, valid states, errors
and compatibility. Keep state and failures within their owner; define how an
uncertain or failed result crosses the boundary. Data contracts support fault
isolation, but a schema alone does not contain processes or shared state.

Use a program boundary when it separates a meaningful responsibility, delivery
unit, lifecycle or fault domain. Ordinary internal functions need not become
CLIs or services. Shell and CLI entrypoints remain thin; substantive policy lives
in the owning importable modules.

### Ship runnable releases

Design the release boundary with the program. Prefer runnable Bazel binary
targets (including py_binary) or their existing build-system equivalent.
Package the executable, runtime dependency closure and pinned Insula
contract/Bundle identity as the delivery unit. Reuse verified shared rootfs
artifacts rather than embedding duplicate rootfs bytes in every program.
A release must not require the source checkout, development toolchain, host
interpreter or ambient dependency cache. Provide a simple supported launch
entrypoint and declare platform, architecture, version and artifact identities.

Build and qualify the actual deliverable inside Insula. Run its shipped
entrypoint in a fresh owned Estate with only declared runtime inputs; verify
a real success, relevant failure and lifecycle cleanup. Distinguish development
tests, artifact qualification, mainline landing and release publication;
publication remains subject to authority. A source commit or green build is
not evidence that a runnable release works.

## 4. MTS legibility

An MTS, a member of technical staff, should understand the architecture first
through its programs, CLIs, services and data models. Provide a newcomer map of
owners, inputs/outputs, execution boundaries and useful compositions. Trace one
real operation, including where failure is owned, before touring implementation.

Owner documentation explains contracts, invariants, entrypoints and tests. Keep
that map current with structural changes. Put accepted decisions, maintained
facts and historical run evidence in their distinct existing homes. Use the
project's glossary; detailed source remains discoverable beneath the map.

## 5. Unix composition and durable coordination

Start with focused programs that can work together. Ordinary pipes, CLI calls,
artifacts and service requests are sufficient for simple compositions.

Use durable workflow coordination when persisted progress, dependencies,
parallelism, retries, timers, cancellation or recovery are actual requirements.
Programs own the work, Insulas provide execution and workflows coordinate
progress. A unit of work declares its input, output, identity, effects, resources
and completion/failure behavior. Workflow and activity code can cross languages
through those contracts.

Recovery distinguishes completed, pending, failed and uncertain work. Reuse
recorded results where valid; give retries stable identities and reconcile or
deduplicate external effects. A result file's presence alone is not authoritative
completion. An activity attempt, an Insula instance and a logical work unit have
different identities. Specify their relationship rather than assuming one-to-one.

A Temporal-like model does not require Temporal infrastructure. Use an existing
coordinator when needed; a local single-binary/SQLite design is one possible
deployment, not a dependency every program must acquire. Documentation or a
design reference does not establish that a particular engine is production-ready.

## Python engineering

Python should meet a high standard of readability, correctness and maintainability.
Start with explicit data models and compose small functions and collaborating
objects around them. Prefer composition over inheritance. Use inheritance when
a genuine substitutable relationship or required framework contract justifies
it, rather than to share a few methods or create a configurable base class.
Avoid deep class hierarchies, mixin stacks and speculative extension frameworks.

Model domain concepts and valid states directly. Use typed records, dataclasses,
enums or the project's established modeling tools where they make the contract
clearer. Keep data structures proportionate to the problem; do not wrap every
value in a class. Use precise type annotations at meaningful interfaces and
keep unvalidated dictionaries or dynamic attributes at external boundaries.

Keep policy in cohesive modules and functions, with I/O and resource ownership
explicit. Pass dependencies directly instead of hiding them in mutable globals,
service locators or import-time effects. Make pure transformations easy to test.
Validate external data once at its boundary; catch specific exceptions where
recovery or useful context belongs. Use deterministic resource cleanup and
explicit cancellation/lifetime handling for concurrent work.

Use clear names, straightforward control flow and the repository's formatting,
linting and type-checking conventions. Test observable behavior, failure paths
and composed operations rather than incidental implementation shape. Run Python
in uv-managed environments inside Insula as specified above.

Follow standard Python conventions and the
[Google Python Style Guide](https://google.github.io/styleguide/pyguide.html),
subject to the user's explicit rules here. Use four-space indentation. Use
[PEP 420 implicit namespace packages](https://peps.python.org/pep-0420/) for
namespace layout; do not add boilerplate `__init__.py` files merely to make
directories importable. Configure package discovery and tooling for the actual
repository roots. Preserve intentional package initialization and public APIs
when changing existing code rather than deleting them mechanically.

Use [Ruff](https://docs.astral.sh/ruff/) for both formatting and linting, including
import ordering. Keep its configuration in the project's existing configuration
owner. Run `uv run ruff format --check .` and `uv run ruff check .` from the
repository root, or the repository's equivalent scoped check entrypoints.
Use `uv run ruff format` to apply formatting. Formatter output governs mechanical
layout; lint fixes must preserve behavior and the unconditional-import policy.
Do not enable competing formatters or lint rules that fight the formatter.

Use additional checks where they detect meaningful defects: the repository's
static type checker, security checks and dependency audits as appropriate.
Declare their dependencies through uv and integrate relevant checks into the
normal verification path. Reuse established tools and choose complementary
coverage instead of accumulating redundant linters or blanket suppressions.

Imports are unconditional and absolute, based on the repository root and its
established package roots. Do not use conditional imports, import fallbacks,
optional-dependency probes or `TYPE_CHECKING` import branches. Do not modify
`sys.path`, inject `PYTHONPATH` or use file-location import tricks to make code
load. Use uv to declare, resolve and install dependencies, including development
dependencies, and run through the repository's supported environment and entrypoints.
A missing dependency or broken package layout is a setup defect to fix at its
owner, not a reason to add an import workaround. This applies to scripts and
tests as well as production modules.

Exploratory recipes retain their
freedom of form; codification brings useful behavior up to this production bar
without imposing a class architecture on the original experiment.

## Bash engineering

Bash is an allowed implementation language. Follow conventional Bash coding
style and the repository's established conventions. Use an explicit Bash
shebang, clear names and functions, quoted expansions, and arrays for commands
and argument lists. Handle exit statuses deliberately; make pipeline failures,
temporary state and cleanup behavior explicit. Keep scripts readable and avoid
shell quoting tricks that hide data flow or change argument boundaries.

Lint Bash scripts with ShellCheck, using the repository's check entrypoint or
`shellcheck path/to/script.sh`. Resolve findings; keep any necessary suppression
narrow and explain its reason. Use existing shell formatting tools when the
repository provides them. Linting gives early feedback; exercise actual script
behavior and relevant failure paths before accepting executable changes.

Permission to write Bash does not change command execution policy: Bash scripts
and their payloads run inside Insula. Only the narrow host control-plane
boundary in the Insula execution policy applies. Exploratory scripts retain
freedom of form while preserving correct quoting, argument handling and
resource ownership.
