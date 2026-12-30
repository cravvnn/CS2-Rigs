// Formal state-machine model of CS2 Rigs map lifecycle:
// cs2_rigs/maps.py, cs2_rigs/mapcrop.py, cs2_rigs/maplive.py,
// cs2_rigs/core/maplive.py, cs2_rigs/core/mapcrop.py.

type MapKind = "none" | "linked" | "copied" | "env_only";
type CropMode = "full" | "static_crop" | "live_view";
type WorldMode = "default" | "map_sky" | "probe" | "live_world" | "studio_hdri";

let mapKind: MapKind = "none";
let cropMode: CropMode = "full";
let liveTimerActive = false;
let worldMode: WorldMode = "default";
let lightsVisible = false;
let liveLightsActive = false;
let origLightsActive = false;
let fogCompositorActive = false;
let wetness: 0 | 1 = 0;
let lightmapReady = false;
let lightmapOn = false;
let mutedLampCount: 0 | 1 | 2 = 0;
let soloLampActive = false;
let lampScaleOverride = false;

const hasLampOverrides = (): boolean =>
  mutedLampCount > 0 || soloLampActive || lampScaleOverride;

const syncLightSources = () => {
  if (mapKind === "none") {
    lightsVisible = false;
    liveLightsActive = false;
    origLightsActive = false;
    return;
  }
  if (hasLampOverrides() && !lightmapOn) {
    liveLightsActive = true;
  }
  if (liveLightsActive) {
    origLightsActive = false;
  } else {
    origLightsActive = lightsVisible;
  }
};

export const addMap = (
  kind: "linked" | "copied" | "env_only",
  withLightmap: boolean,
  useMapSky: boolean,
) => {
  if (mapKind !== "none") return;
  mapKind = kind;
  cropMode = "full";
  liveTimerActive = false;
  lightmapReady = kind !== "env_only" && withLightmap;
  lightmapOn = false;
  fogCompositorActive = false;
  wetness = 0;
  liveLightsActive = false;
  mutedLampCount = 0;
  soloLampActive = false;
  lampScaleOverride = false;
  lightsVisible = useMapSky;
  if (useMapSky && worldMode !== "studio_hdri") {
    worldMode = "map_sky";
  }
  syncLightSources();
};

export const applyStaticCrop = () => {
  if (mapKind === "none" || mapKind === "env_only") return;
  if (cropMode === "live_view") {
    liveTimerActive = false;
  }
  cropMode = "static_crop";
  syncLightSources();
};

export const startLiveView = () => {
  if (mapKind === "none" || mapKind === "env_only") return;
  cropMode = "live_view";
  liveTimerActive = true;
  syncLightSources();
};

export const stopLiveView = (restore: boolean) => {
  if (cropMode !== "live_view") return;
  liveTimerActive = false;
  cropMode = restore ? "full" : "static_crop";
  syncLightSources();
};

export const resetCrop = () => {
  if (cropMode === "full") return;
  liveTimerActive = false;
  cropMode = "full";
  syncLightSources();
};

export const applyMapSky = () => {
  if (mapKind === "none") return;
  fogCompositorActive = false;
  liveLightsActive = false;
  mutedLampCount = 0;
  soloLampActive = false;
  lampScaleOverride = false;
  wetness = 0;
  lightmapOn = false;
  worldMode = "map_sky";
  lightsVisible = true;
  syncLightSources();
};

export const applyProbeWorld = () => {
  if (mapKind === "none") return;
  fogCompositorActive = false;
  liveLightsActive = false;
  mutedLampCount = 0;
  soloLampActive = false;
  lampScaleOverride = false;
  wetness = 0;
  lightmapOn = false;
  worldMode = "probe";
  lightsVisible = true;
  syncLightSources();
};

export const applyStudioHdri = () => {
  worldMode = "studio_hdri";
};

export const removeStudioHdri = () => {
  if (worldMode !== "studio_hdri") return;
  worldMode = mapKind === "none" ? "default" : "map_sky";
};

export const toggleLights = () => {
  if (mapKind === "none") return;
  lightsVisible = !lightsVisible;
  if (liveLightsActive && !lightsVisible && !hasLampOverrides()) {
    liveLightsActive = false;
  }
  syncLightSources();
};

export const applyLiveControls = (
  skyDirty: boolean,
  lightsDirty: boolean,
  fogOn: boolean,
) => {
  if (mapKind === "none") return;
  fogCompositorActive = fogOn;
  if (skyDirty || fogOn) {
    worldMode = "live_world";
  } else if (worldMode === "live_world") {
    worldMode = "map_sky";
  }
  if (hasLampOverrides() && !lightmapOn) {
    liveLightsActive = true;
  } else if (lightsDirty || lightmapOn) {
    liveLightsActive = lightsVisible;
  } else {
    liveLightsActive = false;
  }
  syncLightSources();
};

export const muteLamp = () => {
  if (mapKind === "none" || lightmapOn || mutedLampCount >= 2) return;
  mutedLampCount = (mutedLampCount + 1) as 0 | 1 | 2;
  liveLightsActive = true;
  origLightsActive = false;
  syncLightSources();
};

export const unmuteLamp = () => {
  if (mapKind === "none" || mutedLampCount <= 0) return;
  mutedLampCount = (mutedLampCount - 1) as 0 | 1 | 2;
  if (!hasLampOverrides() && !lightmapOn) {
    liveLightsActive = false;
  }
  syncLightSources();
};

export const toggleSoloLamp = () => {
  if (mapKind === "none" || lightmapOn) return;
  soloLampActive = !soloLampActive;
  if (hasLampOverrides()) {
    liveLightsActive = true;
    origLightsActive = false;
  } else if (!lightmapOn) {
    liveLightsActive = false;
  }
  syncLightSources();
};

export const setLampScaleOverride = (on: boolean) => {
  if (mapKind === "none" || lightmapOn) return;
  lampScaleOverride = on;
  if (hasLampOverrides()) {
    liveLightsActive = true;
    origLightsActive = false;
  } else if (!lightmapOn) {
    liveLightsActive = false;
  }
  syncLightSources();
};

export const unmuteAllLamps = () => {
  if (mapKind === "none" || !hasLampOverrides()) return;
  mutedLampCount = 0;
  soloLampActive = false;
  lampScaleOverride = false;
  if (!lightmapOn) {
    liveLightsActive = false;
  }
  syncLightSources();
};

export const resetLiveControls = () => {
  if (mapKind === "none") return;
  fogCompositorActive = false;
  liveLightsActive = false;
  mutedLampCount = 0;
  soloLampActive = false;
  lampScaleOverride = false;
  wetness = 0;
  lightmapOn = false;
  if (worldMode === "live_world") {
    worldMode = "map_sky";
  }
  syncLightSources();
};

export const setWetness = (value: 0 | 1) => {
  if (mapKind === "none" || mapKind === "env_only") return;
  wetness = value;
};

export const setLightmap = (on: boolean) => {
  if (mapKind === "none" || mapKind === "env_only" || !lightmapReady) return;
  lightmapOn = on;
  if (on && lightsVisible) {
    liveLightsActive = true;
  }
  syncLightSources();
};

export const upgradeLightmaps = () => {
  if (mapKind !== "linked" && mapKind !== "copied") return;
  lightmapReady = true;
};

export const rebuildMap = (withLightmap: boolean) => {
  if (mapKind !== "linked" && mapKind !== "copied") return;
  lightmapReady = withLightmap;
  if (!lightmapReady) {
    lightmapOn = false;
  }
  syncLightSources();
};

export const saveReopen = () => {
  // load_pre stops the Live View timer; reopening settles a live crop to static_crop.
  if (liveTimerActive || cropMode === "live_view") {
    liveTimerActive = false;
    cropMode = "static_crop";
  }
  if (mapKind === "none" || mapKind === "env_only" || !lightmapReady) {
    lightmapOn = false;
  }
  syncLightSources();
};

export const removeMap = () => {
  if (mapKind === "none") return;
  mapKind = "none";
  cropMode = "full";
  liveTimerActive = false;
  fogCompositorActive = false;
  liveLightsActive = false;
  origLightsActive = false;
  lightsVisible = false;
  wetness = 0;
  lightmapReady = false;
  lightmapOn = false;
  mutedLampCount = 0;
  soloLampActive = false;
  lampScaleOverride = false;
  if (worldMode === "map_sky" || worldMode === "probe" || worldMode === "live_world") {
    worldMode = "default";
  }
};

// Safety invariants

export const envOnlyNeverCropped = (): boolean =>
  mapKind !== "env_only" || cropMode === "full";

export const liveTimerNeverOrphaned = (): boolean =>
  liveTimerActive === (cropMode === "live_view");

export const removedMapIsCompletelyClean = (): boolean =>
  mapKind !== "none" ||
  (cropMode === "full" &&
    !liveTimerActive &&
    !liveLightsActive &&
    !origLightsActive &&
    !fogCompositorActive &&
    wetness === 0 &&
    !lightmapReady &&
    !lightmapOn &&
    mutedLampCount === 0 &&
    !soloLampActive &&
    !lampScaleOverride &&
    (worldMode === "default" || worldMode === "studio_hdri"));

export const neverDoubleLit = (): boolean =>
  !(liveLightsActive && origLightsActive);

export const lightmapRequiresReadyGeometry = (): boolean =>
  !lightmapOn || (lightmapReady && (mapKind === "linked" || mapKind === "copied"));

export const liveWorldRequiresMap = (): boolean =>
  worldMode !== "live_world" || mapKind !== "none";

export const lampOverridesRequireMap = (): boolean =>
  !(mutedLampCount > 0 || soloLampActive || lampScaleOverride) || mapKind !== "none";

export const lampOverridesActivateLiveLights = (): boolean =>
  !((mutedLampCount > 0 || soloLampActive || lampScaleOverride) && !lightmapOn) ||
  (liveLightsActive && !origLightsActive);
