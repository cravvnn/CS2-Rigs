import { TLA } from "tla";

// Formal state-machine model of CS2 Rigs background jobs:
// FinishJob (cs2_rigs/paint.py), GloveJob (cs2_rigs/gloves.py),
// BuildJob (cs2_rigs/maps.py), PreviewJob (cs2_rigs/clip_previews.py),
// and their modal operators + load_pre/load_post handlers (cs2_rigs/__init__.py).

type JobPhase =
  | "idle"
  | "prepare"
  | "read_textures"
  | "compose"
  | "apply"
  | "done"
  | "cancelled"
  | "error";

type TargetState = "present" | "renamed" | "deleted";
type StagingState = "none" | "active" | "committed" | "cleaned";

let phase: JobPhase = "idle";
let targetState: TargetState = "present";
let stagingDir: StagingState = "none";
let workerBusy = false;
let modalActive = false;
let cancelRequested = false;
let activeSlotCount: 0 | 1 | 2 = 0;
let fileReloaded = false;

const isInFlight = () =>
  phase === "prepare" ||
  phase === "read_textures" ||
  phase === "compose" ||
  phase === "apply";

const isTerminal = () =>
  phase === "done" || phase === "cancelled" || phase === "error";

export const startJob = () => {
  if (phase !== "idle" || workerBusy || modalActive || fileReloaded) return;
  if (targetState === "deleted" || activeSlotCount !== 0) return;
  phase = "prepare";
  stagingDir = "active";
  workerBusy = true;
  modalActive = true;
  cancelRequested = false;
  activeSlotCount = 1;
};

export const workerFinishPrepare = (ok: boolean) => {
  if (phase !== "prepare" || !workerBusy) return;
  workerBusy = false;
  if (cancelRequested) {
    stagingDir = "cleaned";
    phase = "cancelled";
    if (!modalActive) {
      activeSlotCount = 0;
    }
    return;
  }
  if (!ok) {
    stagingDir = "cleaned";
    phase = "error";
    if (!modalActive) {
      activeSlotCount = 0;
    }
    return;
  }
  phase = "read_textures";
};
TLA.fair(workerFinishPrepare);

export const modalStepReadTextures = () => {
  if (phase !== "read_textures" || workerBusy || !modalActive || fileReloaded) return;
  if (cancelRequested) {
    stagingDir = "cleaned";
    phase = "cancelled";
    modalActive = false;
    activeSlotCount = 0;
    return;
  }
  phase = "compose";
  workerBusy = true;
};
TLA.fair(modalStepReadTextures);

export const workerFinishCompose = (ok: boolean) => {
  if (phase !== "compose" || !workerBusy) return;
  workerBusy = false;
  if (cancelRequested) {
    stagingDir = "cleaned";
    phase = "cancelled";
    if (!modalActive) {
      activeSlotCount = 0;
    }
    return;
  }
  if (!ok) {
    stagingDir = "cleaned";
    phase = "error";
    if (!modalActive) {
      activeSlotCount = 0;
    }
    return;
  }
  stagingDir = "committed";
  phase = "apply";
};
TLA.fair(workerFinishCompose);

export const modalStepApply = () => {
  if (phase !== "apply" || workerBusy || !modalActive || fileReloaded) return;
  if (cancelRequested) {
    if (stagingDir === "active") {
      stagingDir = "cleaned";
    }
    phase = "cancelled";
    modalActive = false;
    activeSlotCount = 0;
    return;
  }
  if (targetState === "deleted") {
    phase = "error";
    modalActive = false;
    activeSlotCount = 0;
    return;
  }
  phase = "done";
  modalActive = false;
  activeSlotCount = 0;
};
TLA.fair(modalStepApply);

export const modalFinishTerminal = () => {
  if (!modalActive || workerBusy || !isTerminal()) return;
  modalActive = false;
  activeSlotCount = 0;
};
TLA.fair(modalFinishTerminal);

export const userCancel = () => {
  if (!isInFlight() || cancelRequested) return;
  cancelRequested = true;
  if (!workerBusy) {
    if (stagingDir === "active") {
      stagingDir = "cleaned";
    }
    phase = "cancelled";
    modalActive = false;
    activeSlotCount = 0;
  }
};

export const renameTarget = () => {
  if (targetState !== "present" || fileReloaded) return;
  targetState = "renamed";
};

export const deleteTarget = () => {
  if (targetState === "deleted" || fileReloaded) return;
  targetState = "deleted";
};

export const loadPre = () => {
  if (fileReloaded) return;
  fileReloaded = true;
  modalActive = false;
  activeSlotCount = 0;
  if (isInFlight()) {
    cancelRequested = true;
    if (!workerBusy) {
      if (stagingDir === "active") {
        stagingDir = "cleaned";
      }
      phase = "cancelled";
    }
  }
};

export const loadPost = () => {
  if (!fileReloaded) return;
  fileReloaded = false;
  targetState = "present";
  if (!workerBusy) {
    phase = "idle";
    stagingDir = "none";
    cancelRequested = false;
    activeSlotCount = 0;
  }
};
TLA.fair(loadPost);

export const resetIdle = () => {
  if (!isTerminal() || workerBusy || modalActive || fileReloaded) return;
  phase = "idle";
  stagingDir = "none";
  cancelRequested = false;
  targetState = "present";
};

// Safety invariants & action properties

export const noApplyToStaleTarget = TLA.always(
  (before: { phase: JobPhase; targetState: TargetState }) =>
    !(before.phase !== "done" && phase === "done") || before.targetState !== "deleted",
);

export const noLeakedStagingDirWhenTerminal = (): boolean =>
  !(
    (phase === "cancelled" || phase === "error") &&
    !workerBusy &&
    stagingDir === "active"
  );

export const noActiveModalAfterLoadPre = (): boolean =>
  !fileReloaded || (!modalActive && activeSlotCount === 0);

export const noDoubleRunningJob = (): boolean => activeSlotCount <= 1;

export const busyImpliesWorkerPhase = (): boolean =>
  !workerBusy || phase === "prepare" || phase === "compose";

export const doneImpliesCommittedAndClosed = (): boolean =>
  phase !== "done" || (stagingDir === "committed" && !workerBusy && !modalActive && activeSlotCount === 0);

// Liveness: every started job eventually settles into a terminal or idle state.
export const jobEventuallySettles = TLA.leadsTo(
  () => isInFlight(),
  () => isTerminal() || phase === "idle",
);
