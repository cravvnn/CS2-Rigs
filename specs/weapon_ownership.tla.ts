// Formal state-machine model of CS2 Rigs weapon ownership, material wrapping,
// stickers, charms, holstered weapons, and C4/defuser lifecycle:
// cs2_rigs/importer.py, paint.py, stickers.py, attachments.py, props.py, loadouts.py.

type WeaponState = "none" | "standalone" | "held";
type BodyKind = "current" | "legacy";
type MatStack = "base" | "paint" | "stickers_on_base" | "stickers_on_paint";
type BaseMat = "stock" | "painted";
type StickerBase = "none" | "stock" | "painted";
type ScopeGlassMat = "none" | "glass";
type CharmState = "none" | "normal" | "slab_with_sticker";
type DefuserState = "none" | "floor" | "in_hand" | "connected_c4";

let weaponState: WeaponState = "none";
let holsteredCount: 0 | 1 = 0;
let holsteredSkin = false;
let bodyKind: BodyKind = "current";
let matStack: MatStack = "base";
let baseMat: BaseMat = "stock";
let stickerBase: StickerBase = "none";
let scopeGlassMat: ScopeGlassMat = "none";
let stickerCount: 0 | 1 | 2 = 0;
let charmState: CharmState = "none";
let c4Present = false;
let c4LedAllocated = false;
let defuserState: DefuserState = "none";

const unwrapStickers = () => {
  if (matStack === "stickers_on_paint") {
    matStack = "paint";
  } else if (matStack === "stickers_on_base") {
    matStack = "base";
  }
  stickerBase = "none";
};

const wrapStickersIfAny = () => {
  if (stickerCount === 0) {
    stickerBase = "none";
    return;
  }
  if (matStack === "paint") {
    matStack = "stickers_on_paint";
    stickerBase = "painted";
  } else if (matStack === "base") {
    matStack = "stickers_on_base";
    stickerBase = "stock";
  }
};

export const importStandaloneWeapon = () => {
  if (weaponState !== "none") return;
  weaponState = "standalone";
  bodyKind = "current";
  matStack = "base";
  baseMat = "stock";
  stickerBase = "none";
  scopeGlassMat = "glass";
  stickerCount = 0;
  charmState = "none";
};

export const attachHeldWeapon = () => {
  if (weaponState === "held") return;
  weaponState = "held";
  bodyKind = "current";
  matStack = "base";
  baseMat = "stock";
  stickerBase = "none";
  scopeGlassMat = "glass";
  stickerCount = 0;
  charmState = "none";
};

export const removeWeapon = () => {
  if (weaponState === "none") return;
  weaponState = "none";
  bodyKind = "current";
  matStack = "base";
  baseMat = "stock";
  stickerBase = "none";
  scopeGlassMat = "none";
  stickerCount = 0;
  charmState = "none";
  // Holstered weapons remain completely untouched.
};

export const holsterWeapon = () => {
  if (holsteredCount === 1) return;
  holsteredCount = 1;
  holsteredSkin = false;
};

export const toggleHolsteredSkin = () => {
  if (holsteredCount === 0) return;
  holsteredSkin = !holsteredSkin;
};

export const removeHolsteredWeapon = () => {
  if (holsteredCount === 0) return;
  holsteredCount = 0;
  holsteredSkin = false;
};

export const applySkin = (legacy: boolean) => {
  if (weaponState === "none") return;
  // Unwrap stickers and any previous paint back to base before wrapping new paint.
  unwrapStickers();
  matStack = "base";
  baseMat = "painted";
  bodyKind = legacy ? "legacy" : "current";
  matStack = "paint";
  wrapStickersIfAny();
};

export const removeSkin = () => {
  if (weaponState === "none") return;
  if (matStack !== "paint" && matStack !== "stickers_on_paint") return;
  unwrapStickers();
  matStack = "base";
  baseMat = "stock";
  bodyKind = "current";
  // Scope glass stays intact and applied stickers are re-wrapped onto base.
  wrapStickersIfAny();
};

export const applySticker = () => {
  if (weaponState === "none" || stickerCount === 2) return;
  unwrapStickers();
  stickerCount = stickerCount === 0 ? 1 : 2;
  wrapStickersIfAny();
};

export const removeSticker = () => {
  if (weaponState === "none" || stickerCount === 0) return;
  unwrapStickers();
  stickerCount = stickerCount === 2 ? 1 : 0;
  wrapStickersIfAny();
};

export const attachCharm = (kind: "normal" | "slab_with_sticker") => {
  if (weaponState === "none") return;
  charmState = kind;
};

export const removeCharm = () => {
  if (charmState === "none") return;
  charmState = "none";
};

export const importC4 = () => {
  if (c4Present) return;
  c4Present = true;
  c4LedAllocated = true;
  if (defuserState === "in_hand") {
    defuserState = "connected_c4";
  }
};

export const removeC4 = () => {
  if (!c4Present) return;
  if (defuserState === "connected_c4") {
    defuserState = "in_hand";
  }
  c4Present = false;
  c4LedAllocated = false;
};

export const importDefuser = () => {
  if (defuserState !== "none") return;
  defuserState = "floor";
};

export const attachDefuserToHand = () => {
  if (defuserState !== "floor") return;
  defuserState = c4Present ? "connected_c4" : "in_hand";
};

export const detachDefuser = () => {
  if (defuserState !== "in_hand" && defuserState !== "connected_c4") return;
  defuserState = "floor";
};

export const connectDefuserToC4 = () => {
  if (!c4Present) return;
  if (defuserState !== "floor" && defuserState !== "in_hand") return;
  defuserState = "connected_c4";
};

export const disconnectDefuser = () => {
  if (defuserState !== "connected_c4") return;
  defuserState = "in_hand";
};

export const removeDefuser = () => {
  if (defuserState === "none") return;
  defuserState = "none";
};

// Safety invariants

export const noCyclicMaterialPointers = (): boolean => {
  const paintActive = matStack === "paint" || matStack === "stickers_on_paint";
  if ((baseMat === "painted") !== paintActive) return false;
  if (matStack === "stickers_on_base") return stickerBase === "stock";
  if (matStack === "stickers_on_paint") return stickerBase === "painted";
  return stickerBase === "none";
};

export const materialStackMatchesStickers = (): boolean => {
  if (weaponState === "none") {
    return (
      matStack === "base" &&
      baseMat === "stock" &&
      stickerBase === "none" &&
      stickerCount === 0 &&
      charmState === "none"
    );
  }
  const hasStickerLayer =
    matStack === "stickers_on_base" || matStack === "stickers_on_paint";
  return (stickerCount > 0) === hasStickerLayer;
};

export const scopeGlassAlwaysPreserved = (): boolean =>
  weaponState === "none" ? scopeGlassMat === "none" : scopeGlassMat === "glass";

export const noDanglingDefuserC4 = (): boolean =>
  defuserState !== "connected_c4" || c4Present;

export const holsteredIndependent = (): boolean =>
  holsteredCount === 1 || !holsteredSkin;

export const c4LedAlwaysClean = (): boolean => c4LedAllocated === c4Present;
