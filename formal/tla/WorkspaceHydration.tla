---- MODULE WorkspaceHydration ----
EXTENDS Naturals

\* SM3: Offline multi-repository workspace hydration

VARIABLES
  phase,             \* "init" | "staging" | "published" | "aborted"
  outputState,       \* "absent" | "existing_dir" | "dangling_symlink" | "published_clean" | "partial_corrupt"
  tempExists,        \* BOOLEAN: staging directory exists
  checkoutsValid,    \* BOOLEAN: all requested checkouts and branches are valid
  examplesValid,     \* BOOLEAN: catalog schema, containment and SHA-256 are valid
  clobberedExisting, \* violation latch
  escapedExamples    \* violation latch

vars == <<phase, outputState, tempExists, checkoutsValid, examplesValid, clobberedExisting, escapedExamples>>

Init ==
  /\ phase = "init"
  /\ outputState \in {"absent", "existing_dir", "dangling_symlink"}
  /\ tempExists = FALSE
  /\ checkoutsValid \in {FALSE, TRUE}
  /\ examplesValid \in {FALSE, TRUE}
  /\ clobberedExisting = FALSE
  /\ escapedExamples = FALSE

ValidateAndStage ==
  /\ phase = "init"
  /\ IF outputState = "absent" /\ checkoutsValid /\ examplesValid
     THEN /\ phase' = "staging"
          /\ tempExists' = TRUE
          /\ UNCHANGED <<outputState, checkoutsValid, examplesValid, clobberedExisting, escapedExamples>>
     ELSE /\ phase' = "aborted"
          /\ UNCHANGED <<outputState, tempExists, checkoutsValid, examplesValid, clobberedExisting, escapedExamples>>

ConcurrentOutputAppear ==
  /\ phase = "staging"
  /\ outputState = "absent"
  /\ outputState' = "existing_dir"
  /\ UNCHANGED <<phase, tempExists, checkoutsValid, examplesValid, clobberedExisting, escapedExamples>>

PublishAtomic ==
  /\ phase = "staging"
  /\ tempExists = TRUE
  /\ IF outputState = "absent"
     THEN /\ outputState' = "published_clean"
          /\ tempExists' = FALSE
          /\ phase' = "published"
          /\ UNCHANGED <<checkoutsValid, examplesValid, clobberedExisting, escapedExamples>>
     ELSE /\ tempExists' = FALSE
          /\ phase' = "aborted"
          /\ UNCHANGED <<outputState, checkoutsValid, examplesValid, clobberedExisting, escapedExamples>>

CrashDuringStage ==
  /\ phase = "staging"
  /\ tempExists' = FALSE
  /\ phase' = "aborted"
  /\ UNCHANGED <<outputState, checkoutsValid, examplesValid, clobberedExisting, escapedExamples>>

Terminated ==
  /\ phase \in {"published", "aborted"}
  /\ UNCHANGED vars

Next ==
  \/ ValidateAndStage
  \/ ConcurrentOutputAppear
  \/ PublishAtomic
  \/ CrashDuringStage
  \/ Terminated

Spec == Init /\ [][Next]_vars

INV_S11_AtomicOutputAndNoClobber ==
  /\ outputState # "partial_corrupt"
  /\ ~clobberedExisting
  /\ ~escapedExamples

INV_S11b_NoLeakedTempOnTerminal ==
  (phase \in {"published", "aborted"}) => ~tempExists

====
