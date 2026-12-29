import { TLA } from "tla";

// Formal state-machine model of CS2 Rigs control rigs and animation modes:
// cs2_rigs/rig.py, cs2_rigs/fp_rig.py, cs2_rigs/weapon_rig.py,
// cs2_rigs/nla.py, and cs2_rigs/importer.py (attach_weapon, load_clip, load_weapon_clip).

type RigMode = "none" | "rig_mode" | "clip_mode";
type HeldWeapon = "none" | "gun";
type WeaponPartMode = "none" | "rig_mode" | "clip_mode";

let hasRig = false;
let mode: RigMode = "none";
let rigConstraintsMuted = false;
let controlsVisible = false;
let activeClip = false;
let nlaChainLen: 0 | 1 | 2 = 0;
let inPlace = false;
let inPlaceConstraintActive = false;
let eyeWorldLock = false;
let eyeChildOfInfluence: 0 | 1 = 1;
let heldWeapon: HeldWeapon = "none";
let weaponHasClip = false;
let weaponPartRig: WeaponPartMode = "none";
let weaponConstraintsMuted = false;
let reopenToggle = false;

const syncWeaponPartMode = () => {
  if (heldWeapon === "none" || weaponPartRig === "none") {
    weaponConstraintsMuted = false;
    return;
  }
  if (weaponHasClip) {
    weaponPartRig = "clip_mode";
    weaponConstraintsMuted = true;
  } else {
    weaponPartRig = "rig_mode";
    weaponConstraintsMuted = false;
  }
};

export const buildRig = () => {
  if (hasRig) return;
  hasRig = true;
  mode = "rig_mode";
  rigConstraintsMuted = false;
  controlsVisible = true;
  eyeWorldLock = false;
  eyeChildOfInfluence = 1;
};

export const removeRig = () => {
  if (!hasRig) return;
  hasRig = false;
  mode = "none";
  rigConstraintsMuted = false;
  controlsVisible = false;
  eyeWorldLock = false;
  eyeChildOfInfluence = 1;
};

export const enterRigMode = () => {
  if (!hasRig || mode === "rig_mode") return;
  mode = "rig_mode";
  rigConstraintsMuted = false;
  controlsVisible = true;
};

export const enterClipMode = () => {
  if (!hasRig || mode === "clip_mode") return;
  mode = "clip_mode";
  rigConstraintsMuted = true;
  controlsVisible = false;
};

export const loadClip = (hasWeaponTrack: boolean) => {
  activeClip = true;
  if (hasRig) {
    mode = "clip_mode";
    rigConstraintsMuted = true;
    controlsVisible = false;
  }
  if (heldWeapon === "gun") {
    weaponHasClip = hasWeaponTrack || nlaChainLen > 0;
    syncWeaponPartMode();
  }
};

export const appendNlaClip = (hasWeaponTrack: boolean) => {
  if (nlaChainLen === 2) return;
  nlaChainLen = nlaChainLen === 0 ? 1 : 2;
  activeClip = false;
  if (hasRig) {
    mode = "clip_mode";
    rigConstraintsMuted = true;
    controlsVisible = false;
  }
  if (heldWeapon === "gun") {
    weaponHasClip = weaponHasClip || hasWeaponTrack;
    syncWeaponPartMode();
  }
};

export const clearNlaChain = (firstHasWeaponTrack: boolean) => {
  if (nlaChainLen === 0) return;
  nlaChainLen = 0;
  activeClip = true;
  if (heldWeapon === "gun") {
    weaponHasClip = firstHasWeaponTrack;
    syncWeaponPartMode();
  }
};

export const toggleInPlace = () => {
  inPlace = !inPlace;
  inPlaceConstraintActive = inPlace;
};

export const toggleEyeWorldLock = () => {
  if (!hasRig) return;
  eyeWorldLock = !eyeWorldLock;
  eyeChildOfInfluence = eyeWorldLock ? 0 : 1;
};

export const attachWeapon = (needsIdle: boolean, idleHasWeaponTrack: boolean) => {
  const keepRigMode = hasRig && mode === "rig_mode";
  heldWeapon = "gun";
  weaponPartRig = "none";
  weaponConstraintsMuted = false;
  if (needsIdle) {
    activeClip = true;
    weaponHasClip = idleHasWeaponTrack;
    if (hasRig) {
      if (keepRigMode) {
        mode = "rig_mode";
        rigConstraintsMuted = false;
        controlsVisible = true;
      } else {
        mode = "clip_mode";
        rigConstraintsMuted = true;
        controlsVisible = false;
      }
    }
  } else {
    weaponHasClip = activeClip && idleHasWeaponTrack;
  }
};

export const removeWeapon = () => {
  if (heldWeapon === "none") return;
  heldWeapon = "none";
  weaponHasClip = false;
  weaponPartRig = "none";
  weaponConstraintsMuted = false;
};

export const buildWeaponPartRig = () => {
  if (heldWeapon !== "gun" || weaponPartRig !== "none") return;
  weaponPartRig = "rig_mode";
  weaponConstraintsMuted = false;
};

export const removeWeaponPartRig = () => {
  if (weaponPartRig === "none") return;
  weaponPartRig = "none";
  weaponConstraintsMuted = false;
};

export const setWeaponPartClipMode = (clip: boolean) => {
  if (heldWeapon !== "gun" || weaponPartRig === "none") return;
  weaponPartRig = clip ? "clip_mode" : "rig_mode";
  weaponConstraintsMuted = clip;
};

export const saveReopen = () => {
  // Reopening a saved .blend syncs in-place and preserves exact rig/clip modes.
  reopenToggle = !reopenToggle;
  inPlaceConstraintActive = inPlace;
  if (hasRig) {
    eyeChildOfInfluence = eyeWorldLock ? 0 : 1;
    rigConstraintsMuted = mode === "clip_mode";
    controlsVisible = mode === "rig_mode";
  }
  if (weaponPartRig !== "none") {
    weaponConstraintsMuted = weaponPartRig === "clip_mode";
  }
};

// Safety invariants

export const controlsNeverFrozenInRigMode = (): boolean =>
  mode !== "rig_mode" || (hasRig && !rigConstraintsMuted && controlsVisible);

export const clipNeverBlockedInClipMode = (): boolean =>
  mode !== "clip_mode" || (hasRig && rigConstraintsMuted && !controlsVisible);

export const noRigHasCleanState = (): boolean =>
  hasRig || (mode === "none" && !rigConstraintsMuted && !controlsVisible && !eyeWorldLock && eyeChildOfInfluence === 1);

export const eyeWorldLockMatchesInfluence = (): boolean =>
  !hasRig || (eyeWorldLock ? eyeChildOfInfluence === 0 : eyeChildOfInfluence === 1);

export const inPlaceConsistent = (): boolean => inPlace === inPlaceConstraintActive;

export const weaponPartRigConsistent = (): boolean => {
  if (heldWeapon === "none") {
    return weaponPartRig === "none" && !weaponHasClip && !weaponConstraintsMuted;
  }
  if (weaponPartRig === "none") return !weaponConstraintsMuted;
  if (weaponPartRig === "clip_mode") return weaponConstraintsMuted;
  return !weaponConstraintsMuted;
};

export const nlaChainBounded = (): boolean => nlaChainLen >= 0 && nlaChainLen <= 2;

export const removeRigClearsMode = TLA.always(
  (before: { hasRig: boolean }) => !(before.hasRig && !hasRig) || mode === "none",
);

export const saveReopenPreservesMode = TLA.always(
  (before: {
    reopenToggle: boolean;
    hasRig: boolean;
    mode: RigMode;
    eyeWorldLock: boolean;
    inPlace: boolean;
    weaponPartRig: WeaponPartMode;
  }) =>
    before.reopenToggle === reopenToggle ||
    (hasRig === before.hasRig &&
      mode === before.mode &&
      eyeWorldLock === before.eyeWorldLock &&
      inPlace === before.inPlace &&
      weaponPartRig === before.weaponPartRig),
);
