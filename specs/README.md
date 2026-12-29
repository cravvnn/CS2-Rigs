# CS2 Rigs Formal Models (TLA-ts)

Finite-state TLA+ specifications written in TypeScript for [`tla-ts`](https://tla-ts.com) (`npx --yes tla`).
Each model captures the state transitions and safety/liveness invariants of a core CS2 Rigs subsystem, paired with Python `hypothesis.stateful.RuleBasedStateMachine` tests in `tests/test_formal_models.py`.

## Running the Model Checker

Run all four specifications with deadlock checking enabled:

```powershell
npx --yes tla -checkDeadlock specs/async_jobs.tla.ts
npx --yes tla -checkDeadlock specs/rig_modes.tla.ts
npx --yes tla -checkDeadlock specs/map_lifecycle.tla.ts
npx --yes tla -checkDeadlock specs/weapon_ownership.tla.ts
```

## Specifications

### 1. `specs/async_jobs.tla.ts`
- **Codebase mapping**: `cs2_rigs/paint.py` (`FinishJob`), `cs2_rigs/gloves.py` (`GloveJob`), `cs2_rigs/maps.py` (`BuildJob`), `cs2_rigs/clip_previews.py` (`PreviewJob`), and modal operators + `load_pre`/`load_post` handlers in `cs2_rigs/__init__.py`.
- **State**: `phase` (`idle`/`prepare`/`read_textures`/`compose`/`apply`/`done`/`cancelled`/`error`), `targetState` (`present`/`renamed`/`deleted`), `stagingDir` (`none`/`active`/`committed`/`cleaned`), `workerBusy`, `modalActive`, `cancelRequested`, `activeSlotCount`, `fileReloaded`.
- **Properties**:
  - `noApplyToStaleTarget`: applying never mutates a deleted target (renames remain valid via `instance_id`).
  - `noLeakedStagingDirWhenTerminal`: cancelled/errored jobs never leave an active staging directory once the worker thread exits.
  - `noActiveModalAfterLoadPre`: `File > Open` (`load_pre`) immediately detaches the modal timer and clears the active slot.
  - `noDoubleRunningJob`: at most one job occupies a slot at a time.
  - `busyImpliesWorkerPhase` & `doneImpliesCommittedAndClosed`: worker thread and commit state stay in lockstep with job phase.
  - `jobEventuallySettles` (liveness under weak fairness of worker/modal/load completion): every started job reaches a terminal or idle state.

### 2. `specs/rig_modes.tla.ts`
- **Codebase mapping**: `cs2_rigs/rig.py`, `cs2_rigs/fp_rig.py`, `cs2_rigs/weapon_rig.py`, `cs2_rigs/nla.py`, and `cs2_rigs/importer.py` (`attach_weapon`, `load_clip`, `load_weapon_clip`).
- **State**: `hasRig`, `mode` (`none`/`rig_mode`/`clip_mode`), `rigConstraintsMuted`, `controlsVisible`, `activeClip`, `nlaChainLen` (`0..2`), `inPlace`, `inPlaceConstraintActive`, `eyeWorldLock`, `eyeChildOfInfluence` (`0 | 1`), `heldWeapon`, `weaponHasClip`, `weaponPartRig` (`none`/`rig_mode`/`clip_mode`), `weaponConstraintsMuted`.
- **Properties**:
  - `controlsNeverFrozenInRigMode`: Rig Mode always has unmuted constraints and visible controls.
  - `clipNeverBlockedInClipMode`: Clip Mode always mutes control constraints and hides controls.
  - `noRigHasCleanState`: unrigged armatures never carry stale clip-mode or eye-lock state.
  - `eyeWorldLockMatchesInfluence`: `eye_world_lock` is always inverted relative to `CHILD_OF` influence (`1 - eye_world_lock`).
  - `inPlaceConsistent`: `cs2rig_in_place` always matches the `LIMIT_LOCATION` constraint state.
  - `weaponPartRigConsistent`: weapon part controls sync cleanly with clip loading, NLA chaining/clearing, and weapon attachment/removal.
  - `saveReopenPreservesMode`: save/reopen maintains mode consistency.

### 3. `specs/map_lifecycle.tla.ts`
- **Codebase mapping**: `cs2_rigs/maps.py`, `cs2_rigs/mapcrop.py`, `cs2_rigs/maplive.py`, `cs2_rigs/core/maplive.py`, `cs2_rigs/core/mapcrop.py`.
- **State**: `mapKind` (`none`/`linked`/`copied`/`env_only`), `cropMode` (`full`/`static_crop`/`live_view`), `liveTimerActive`, `worldMode` (`default`/`map_sky`/`probe`/`live_world`/`studio_hdri`), `lightsVisible`, `liveLightsActive`, `origLightsActive`, `fogCompositorActive`, `wetness`, `lightmapReady`, `lightmapOn`.
- **Properties**:
  - `envOnlyNeverCropped`: environment-only maps never enter `static_crop` or `live_view`.
  - `liveTimerNeverOrphaned`: the Live View timer is registered if and only if `cropMode === "live_view"`.
  - `removedMapIsCompletelyClean`: removing a map clears crop, live timer, live lights, original lights, fog compositor, wetness, lightmap state, and map-owned worlds (while preserving any independent `studio_hdri`).
  - `neverDoubleLit`: `liveLightsActive` and `origLightsActive` are never simultaneously true.
  - `lightmapRequiresReadyGeometry`: baked lightmaps can only be enabled on geometry maps (`linked`/`copied`) with `lightmapReady`.
  - `liveWorldRequiresMap`: a `live_world` never outlives its map.

### 4. `specs/weapon_ownership.tla.ts`
- **Codebase mapping**: `cs2_rigs/importer.py`, `cs2_rigs/paint.py`, `cs2_rigs/stickers.py`, `cs2_rigs/attachments.py`, `cs2_rigs/props.py`, `cs2_rigs/loadouts.py`.
- **State**: `weaponState` (`none`/`standalone`/`held`), `holsteredCount` (`0..1`), `holsteredSkin`, `bodyKind` (`current`/`legacy`), `matStack` (`base`/`paint`/`stickers_on_base`/`stickers_on_paint`), `basePtrCyclic`, `stickerPtrCyclic`, `scopeGlassIntact`, `stickerCount` (`0..2`), `charmState` (`none`/`normal`/`slab_with_sticker`), `c4Present`, `c4LedClean`, `defuserState` (`none`/`floor`/`in_hand`/`connected_c4`).
- **Properties**:
  - `noCyclicMaterialPointers`: `BASE_MATERIAL_PROP` and `STICKER_BASE_MATERIAL_PROP` never form cycles or dangle.
  - `materialStackMatchesStickers`: material wrapping strictly matches applied sticker count and weapon presence.
  - `scopeGlassAlwaysPreserved`: applying/removing finishes never clobbers scope lens glass.
  - `noDanglingDefuserC4`: removing C4 always releases any connected defuser.
  - `holsteredIndependent`: holstered weapon state is independent of held weapon operations.
  - `c4LedAlwaysClean`: removing C4 leaves no leaked LED materials or images.
