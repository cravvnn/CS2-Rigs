<div align="center">

<img src="docs/hero.gif" alt="CS2 Rigs in Blender: SAS agent with an AK-47 | Case Hardened and Driver Gloves | Black Tie on Mirage, with the CS2 Rigs panel and Clip Browser">

# CS2 Rigs

**Counter-Strike 2 agents, weapons, finishes, animations and maps in Blender — built offline from your own game install.**

[![Download](https://img.shields.io/badge/Download-Releases-2ea44f?logo=github&logoColor=white)](https://github.com/cravvnn/CS2-Rigs/releases)
[![Sponsor](https://img.shields.io/badge/Sponsor-db61a2?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/cravvnn)
[![Report an issue](https://img.shields.io/badge/Report%20an%20issue-6e7781?logo=github&logoColor=white)](https://github.com/cravvnn/CS2-Rigs/issues/new/choose)

![Platform](https://img.shields.io/badge/platform-Windows%20x64-0078D4)
![Blender](https://img.shields.io/badge/Blender-5.3-E87D0D?logo=blender&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-2ea44f)
[![Latest release](https://img.shields.io/github/v/release/cravvnn/CS2-Rigs?include_prereleases&label=latest%20release&color=orange)](https://github.com/cravvnn/CS2-Rigs/releases)

</div>

Import any CT or T agent with a 71-control full-body rig (or first-person viewmodel arms with a 52-control pose rig and calibrated POV camera), apply any finish with render-time pearlescence, gloves with cloth sheen and anisotropy, glitter/holo/foil/lenticular stickers, charms, StatTrak, Name Tags, agent patches, weapon combat VFX, utility grenade FX, dynamic weather or any of 13,000+ in-game CS2 world props — or paste a `!gen` code to build a loadout in one click — chain the game's own animation clips, and drop the scene into a real CS2 map with live view-distance cropping, spawns, camera paths, real skies and lighting. Everything is converted from the game files on your disk, offline.

**Current release: 0.10.0-alpha · Windows x64 · Blender 5.3.**

> **Alpha.** Expect rough edges and report what breaks. CS2 Rigs only reads the
> game files on disk. It never opens, injects into or talks to the running game.
> Not affiliated with or endorsed by Valve.

[Showcase](#showcase) · [Quick start](#quick-start) · [Features](#features) · [Compatibility](#compatibility) · [Known issues](#known-issues) · [Support](#support) · [Credits](#credits)

## Showcase

<table>
  <tr>
    <td width="50%"><img src="docs/live-maps-hybrid.png" alt="Dust II with toggleable Hybrid Lightmaps, live wetness puddles and dynamic CT agent sun shadow"></td>
    <td width="50%"><img src="docs/defuser-c4-cables.png" alt="CT agent holding the Defuse Multimeter with live gravity-hanging coiled cables plugged into the glowing 7355608 C4"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Toggleable Hybrid Lightmaps & Live Wetness</b> · Real CS2 GI, live Sun shadows & puddles on linked maps</sub></td>
    <td align="center"><sub><b>Handheld Defuser & Live C4 Cables</b> · In-hand multimeter with live Spline IK cables into the C4</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/fp-rig.png" alt="First-person control rig posed with AK-47 | Inheritance, Sport Gloves | Vice and SAS sleeves"></td>
    <td width="50%"><img src="docs/pearlescent-printstream.png" alt="Desert Eagle | Printstream with render-time pearlescence shader"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>First-Person Control Rig & POV Camera</b> · 52 IK/FK & finger controls, sleeves & gloves</sub></td>
    <td align="center"><sub><b>Render-Time Pearlescence</b> · Printstream & anodized Doppler iridescence</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/stickers-glitter-holo.png" alt="M4A4 with Glitter, Holo, Foil and Lenticular stickers layered on native UVs"></td>
    <td width="50%"><img src="docs/weapon-parts.png" alt="AK-47 with posed magazine and bolt alongside Butterfly Knife with part controls"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Glitter, Holo, Foil & Lenticular Stickers</b> · 11,918 stickers with live UV transforms</sub></td>
    <td align="center"><sub><b>Weapon Part Controls</b> · Magazines, bolts, slides, triggers, silencers & knife blades</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/c4-closeup.png" alt="C4 Explosive prop with glowing 7355608 dot-matrix LED readout"></td>
    <td width="50%"><img src="docs/map-crop.png" alt="Dust II Bombsite A cropped cleanly to a 25 m diorama with real CS2 HDR sky"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Utility Props & Live C4 LED</b> · C4, grenades, defuse kit, Zeus x27 & chicken</sub></td>
    <td align="center"><sub><b>Map Area Cropping & Live View</b> · Crop Around View, Live View streaming & Map Locations</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/agent-patches.png" alt="FBI agent wearing Crazy Banana and Howl embroidered patches"></td>
    <td width="50%"><img src="docs/eye-world-lock.png" alt="FBI agent with head turned while world-locked eyes stay fixed on the camera lens"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Agent Patches</b> · Real outfit patch slots with embroidered normal relief</sub></td>
    <td align="center"><sub><b>World-Locked Eyes & Auto-Rig</b> · Head turns freely while eyes stay pinned</sub></td>
  </tr>
</table>

## Quick start

1. Download `CS2_Rigs_<version>_Windows_x64.zip` from [Releases](https://github.com/cravvnn/CS2-Rigs/releases). Don't unzip it.
2. Drag the zip into Blender, or use **Edit > Preferences > Get Extensions > Install from Disk**.
3. In the 3D View press **N** and open the **CS2 Rigs** tab. Press **Download Converter** (65 MB, once — future converter updates download automatically in the background). Blender's
   online access must be allowed under **Preferences > System**.
4. Press **Read Game Files**. The first time it reads the game's catalogue and finishes, which takes about half a minute.
   After that, opening a saved file fills the lists and matches them to the agent in it.
5. Choose an agent and press **Import Agent** (or **Import First-Person**), then **Hold Weapon**, **Apply Finish**, **Load Clip** and **Add Pose Controls**.

The tab is split into **Agent**, **Weapon** *(with `!gen`, Part Controls & Holster on Agent)*, **Loadouts** *(saved presets)*, **Stickers**, **Attachments** *(with Slab Sticker & Agent Patch)*, **Gloves**, **Animation**, **POV Camera** *(first-person)*, **Pose Controls**, **FX** *(Combat VFX, Utility Grenades, Weather & Live FX Browser)*, **Props** *(Utility Props & 13,000+ World Prop Browser)*, **Map** *(with Cropping & Live View)*, **Studio** and **Tools**.
Collapsed section headers show what is in them, such as the held weapon and its finish, and the top of the tab says
what to do next. A failed step stays at the top with **Open Log Folder** until the next step works.

The game is found through Steam. If it is somewhere unusual, set **Game Folder** in the add-on preferences.

| First time | About |
| --- | --- |
| Download Converter | 65 MB, once |
| Read Game Files | about 30 s, then instant |
| Import an agent, hold a weapon or load a clip | a few seconds each, then from the cache |
| Apply a finish | about 10 s, then from the cache |
| Add a map | 3 to 5 minutes and about 1 GB, then seconds |

## Features

- **Agents & first-person arms.** All 80 third-person agents (with **Auto-Add Pose Controls** enabled by default, authentic `F_CLOTH_SHADING` cloth/skin materials, and translucent tinted glass for visors, aviator sunglasses and spectacles) plus first-person viewmodel arms with agent sleeves, custom gloves, a calibrated Source 2 POV camera, and a 52-control first-person IK/FK + finger pose rig.
- **Weapons, part controls & props.** Every weapon and knife (held, standalone, or stacked on **Back / Hip / Belt** holsters) with non-destructive **Part Controls** for magazines, bolts, slides, triggers, silencers and knife blades; all 143 charms (with surface-aligned `KeychainMarkup` mounts including pistol rear slides, live **Pattern `0–100000`** recoloring, live gravity hang & pendulum **Physics** with keyframe baking, and Sticker Slab charms displaying real wrapped stickers inside), native dot-matrix StatTrak LEDs, engraved Name Tags, Dual Berettas left-hand tracking, **Agent Patches**, and standalone **Props** (C4 with live `7355608` LED readout, grenades, defuse kit, handheld defuser with live cables & **Defuse Pose**, Zeus x27 and all 6 CS2 chicken props).
- **Render-time shader fidelity.** Real pearlescence for Printstream and anodized Doppler/Gamma Doppler finishes, glitter micro-flake / holo / foil / lenticular sticker shaders across 11,918 kits, cloth sheen and anisotropic gloss for gloves, `!gen` / `!gengl` code paste & copy, and complete **Loadout Presets** capturing the full agent + weapon + attachments + patches setup.
- **Animation clips & NLA chaining.** Every third-person and viewmodel game clip with a visual Clip Browser, **Append to NLA** clip chaining with smooth crossfades, and an **In-Place** horizontal root-motion lock.
- **Full-body & first-person pose controls.** 71 controls on third-person agents (root, pelvis, spine, neck, head, IK/FK arms and legs, 38 finger curls, clamped eye tracking with **Eye Target Locked to World** and **Eye Blink**, weapon/hand follow switches) and 52 controls on first-person arms, both with **Rig Mode / Clip Mode** pose capture.
- **Weapon Combat VFX, Utility FX & Weather System.** Game-accurate firing FX across all 35 CS2 firearms (parsed from `weapons.vdata_c`) with real CS2 `.vtex_c` muzzle flashes, tracers, AWP vapor wisps, shotgun spreads, continuous Zeus x27 arcs, barrel smoke, synced fire light, and 8 real 3D PBR shell casings (in both **Freeze Frame** and **Animated Burst** modes); 5 **Utility Grenade FX** (Volumetric & Sprite-Cloud Smoke Grenades with Neutral / CT / T tints, Molotov, blue-base CT Incendiary, HE Blast, and Flashbang); 6 Geometry-Nodes & Volumetric **Weather** presets (`Rain`, `Heavy Storm`, `Snowfall`, `Blizzard`, `Atmospheric Fog`, `Embers`) with live wind, rain ground splashes, and auto-wetness linking to Live Maps; a unified **Live FX Browser** popout playing real 12-frame animated EEVEE contact-sheet strips on a pure-black gridless stage; and shared binary `.blend` asset pooling + zero-rebuild live sliders (< 0.5 ms updates) across Cycles and EEVEE.
- **Full CS2 World Prop Browser (13,000+ in-game props).** Indexes all 13,000+ CS2 world props across `pak01_dir.vpk` and map-exclusive packages (such as `ar_pool_day.vpk`) by theme and map, filters in under 10 ms, renders lazy 3D EEVEE previews on a pure-black gridless stage with a persistent warm background worker + smart neighbor prefetch, pre-bakes props into floor-zeroed binary `.blend` caches (~8 ms reload), automatically instances repeated placements in-scene (~0.4 ms/prop with shared VRAM), and offers an optional **Link Cache** toggle for lightweight custom-map scenes.
- **Maps, live environments, hybrid lightmaps, cropping, studio & HDRIs.** Game maps with real HDR `.exr` skyboxes, calibrated lights, indoor cubemap probes, **Toggleable Hybrid Map Lightmaps** (CS2 `irradiance` + `directional_irradiance` + live Sun), **Live Environment** controls (Time of Day presets, synced Sun/sky rotation, real CS2 Distance Fog, animated `prop_dynamic` fans/flags/cloth, live Wetness & Puddles, and 3–4 s **Map Environment Only** mode), non-destructive **Crop Around View**, **Live View** real-time distance streaming, **Crop to Location**, spawn/bombsite/callout **Teleport**, **HLAE & SourceMVM camera path import**, plus a full **Studio & HDRI** suite with 9 lighting presets, 4 backdrop modes (including Cycles + EEVEE reflective floor & shadow catcher), 5 camera framings with DoF, saved custom studio looks, 31 CS2 HDRIs + custom `.exr`/`.hdr` folder support, and a visual **Look & HDRI Browser** popout.

### Agents, clips and NLA chaining

Press **Read Game Files**, choose an agent and press **Import Agent**. With the agent selected,
search for a clip and press **Load Clip** (or open **Browse Clips** to preview clips visually by category).

**Hold Weapon** puts the chosen weapon on the agent's weapon bone and automatically loads its matching idle clip so it sits in the hands. A clip made for the held weapon also moves its parts: slides, bolts, magazines and knife blades. **Append to NLA** chains multiple clips end-to-end on Blender's NLA stack with configurable **Blend Frames** crossfades (syncing weapon-part clips too), and **In-Place** locks horizontal pelvis movement so run/walk loops stay centered on a turntable while keeping vertical bob and stride intact.

![SAS agent running with an AK-47](docs/agent-with-weapon.png)

### First-person arms and POV camera

In **Agent**, press **Import First-Person** to bring in the game's viewmodel arms with the chosen agent's sleeves and gloves plus a calibrated Source 2 POV camera. **Hold Weapon**, **Apply Finish**, **Apply Gloves**, **Stickers**, **Attachments** and **Animation** (all 678 `viewmodel/` clips) work the same way as on third-person agents. Use **POV Camera** to switch between `Classic (68°)`, `Desktop (60°)` and custom FOV/offset sliders, or press **Look Through POV Camera**.

![First-person arms with Sport Gloves | Vice and AK-47 | Inheritance](docs/fp-pov.png)

### Finishes, gloves, stickers and `!gen` loadouts

- **Finishes & Gloves:** 1,384 weapon/knife finishes (with searchable Doppler `(Ruby)`, `(Sapphire)`, `(Black Pearl)`, `(Emerald)` and `(Phase 1–4)` labels) and all 94 glove finishes are built from the game's own pattern, wear, grime and normal textures with matching pattern seeds (Case Hardened, Fade, etc.). Older finishes automatically switch the weapon to its legacy body.
- **Stickers:** Pick a slot (1–5), search across all 11,918 stickers and press **Apply Sticker**. Stickers are layered live in the shader on native weapon UVs so **Scrape**, **Offset X/Y**, **Scale** and **Rotation** update immediately and survive finish swaps and save/reopen.
- **Weapon `!gen` & Loadout Presets:** Paste codes or links from `cs-gencodes.com`, `skinweb.io` (`G2:...`), `cs2inspects.com` (`!g` / `!gens` / `!i`), or `steam://rungame/730/.../+csgo_econ_action_preview` right inside **Weapon** and press **Apply !gen** (or **Import Standalone** / **Holster !gen** to place a `!gen` weapon directly in the scene or onto **Back / Hip / Belt** without changing your agent's pose) to import the weapon and apply its finish, wear, seed, all 5 custom-placed stickers (including 5-slot suppressor and legacy anchors), charm (with wrapped Sticker Slab sticker at its exact model position), StatTrak, name tag, or gloves in one click. Use **Copy !gen** to export the active weapon, and **Loadouts** to **Save / Load** full named loadout presets (including stacked holstered weapons with their finishes, stickers, charms and moved positions).

<table>
  <tr>
    <td width="50%"><img src="docs/finish.png" alt="AK-47 with the Bloodsport finish"></td>
    <td width="50%"><img src="docs/finish-worn.png" alt="AK-47 Jungle Spray, battle-scarred"></td>
  </tr>
</table>

### Charms, StatTrak, Name Tags, holsters and Dual Berettas

Open **Attachments** on any held, first-person or standalone weapon:

- **Charms:** hang any of the 143 CS2 charms on the weapon's real keychain point with live **Pattern (`0–100000`)** recoloring, **Offset X/Y/Z**, **Scale**, and live gravity + pendulum **Physics** (**Bake Physics** / **Reset Hang**) — and when using a **Sticker Slab**, pick any CS2 sticker with the **Slab Sticker** selector (or import it automatically from `!gen`/`!gens`/`steam://`) to render it inside the case.
- **StatTrak:** mount the game's real StatTrak module with its native glowing `0–999,999` dot-matrix LED display.
- **Name Tag:** mount the game's plaque with live engraved custom text (up to 20 characters).
- **Stackable Holstered Weapons (in Weapon):** hang or move customized weapons onto a third-person agent's real **Back**, **Hip** or **Belt** holster points, stack multiple weapons per slot, click any holstered weapon to move it or edit its finish/`!gen`/stickers/charms, and save the full stack inside **Loadouts** presets.
- **Dual Berettas:** the left pistol automatically tracks the agent's left hand across clips.

<table>
  <tr>
    <td width="50%"><img src="docs/agent-holstered.png" alt="SAS agent with holstered AWP on back and Desert Eagle on hip"></td>
    <td width="50%"><img src="docs/dual-berettas.png" alt="SAS agent holding Dual Berettas cleanly in both hands"></td>
  </tr>
</table>

### Full-body pose controls

**Add Pose Controls** builds a 71-control full-body rig on any CT or T agent:

- **Body & limbs:** root, pelvis, spine, neck, head, arm and leg FK/IK controls with calibrated elbow and knee poles, and toe controls. Each limb has a 0 to 1 switch with seamless **IK** and **FK** snapping.
- **Fingers & eyes:** 38 per-finger curl controls, an eye-aim target (`CTL_eye_target`) with anatomically clamped eyeball tracking, and an **Eye Blink** slider on agents with eye geometry.
- **Rig Mode / Clip Mode:** loading a clip or appending to NLA enters **Clip Mode** so game clips play untouched on the raw skeleton; switching to **Rig Mode** captures the current clip or NLA frame onto the controls so you can pose on top of it.
- **Follow switches & twists:** **Weapon Follows Right Hand** and **Left Hand Follows Weapon**, plus always-on forearm/wrist twist distribution.

**Select Controls** selects all `CTL_` bones in Pose Mode, and **Remove Pose Controls** restores the agent's original skeleton and eyeball weights cleanly.

<table>
  <tr>
    <td width="50%"><img src="docs/t-agent-rigged.png" alt="Phoenix T-side agent posed with the 71-control full-body rig"></td>
    <td width="50%"><img src="docs/rig-eyes.png" alt="FBI agent close-up showing clamped eye-target tracking"></td>
  </tr>
</table>

### Maps, live environments, hybrid lightmaps, teleport & campaths

Choose a map and press **Add Map** (3–5 minutes and ~1 GB the first time, seconds after), or press **Add Map Environment** to drop just the map's real HDR `.exr` skybox, calibrated sun, interior lights, distance fog, 4 indoor cubemap probes and teleport spots in ~3–4 seconds with zero geometry build.

- **Toggleable Hybrid Lightmaps:** Toggle **Baked Lightmaps** live on linked maps in Cycles and EEVEE (using CS2's real `irradiance` + `directional_irradiance` normal-aware shading + contact AO paired with Blender's live Sun so agents still cast crisp shadows), upgrade older cached maps in place in ~10 seconds, or flip **Off** for untouched custom lighting.
- **Live Environment Controls:** Switch 1-click **Time of Day** presets (`Default`, `Golden Hour`, `Overcast`, `Night`), rotate **Sun Azimuth** in sync with the HDR sky, toggle real CS2 **Distance Fog** (`env_gradient_fog` / `env_cubemap_fog`), dial live **Wetness & Puddles** right through linked map materials, and toggle or scale speed (`0.1x–4.0x`) on real animated `prop_dynamic` fans, flags, cloth, vents and seagulls.
- **Cropping, Teleport & Map Cameras:** Use **Crop Around View**, **Live View** real-time distance streaming (works in Walk/Fly mode and Camera View), **Crop to Location**, and **Teleport** to any CT/T/deathmatch spawn, bombsite, map camera or callout.
- **Camera Paths:** **Import Camera Path** imports HLAE `.xml`/`.bvh` and SourceMVM `.campath.json` camera paths keyframed at the scene's FPS with matching Source Hor+ FOV.
- **Studio & CS2 HDRIs:** open **Studio** (or the visual **Browse Looks & HDRIs** popout) to light any scene with 31 real CS2 HDRIs (21 skies, 9 hidden inspect/interior/sunset EXRs, `ar_pool_day`, plus your own custom `.exr`/`.hdr` folder) with live **Strength**, **Rotation**, **Kelvin Temperature**, and **Camera Background** (`HDRI`, `Blurred`, `Solid`, `Transparent`), or build a 1-click **Studio** with 9 presets (`Studio`, `Dark`, `Rim`, `Inspect`, `Showcase`, `Esports`, `Neon`, `Warm`, `High Key`), 4 backdrops (`Seamless Bowl`, `Reflective Floor`, `Shadow Catcher`, `Solid`), 5 camera framings with optional DoF, turntable, and reusable saved presets — matched across Cycles and EEVEE.

<table>
  <tr>
    <td width="50%"><img src="docs/live-maps-golden-fog.png" alt="Dust II in Golden Hour preset with real CS2 distance fog"></td>
    <td width="50%"><img src="docs/hdri-night.png" alt="Standalone AK-47 | Bloodsport lit by the Rain Night CS2 HDRI"></td>
  </tr>
</table>

### Combat VFX, Utility FX, Weather & World Props

- **Combat VFX (`FX` section):** select any held, first-person, or standalone firearm and apply muzzle flash, fire light, real 3D tumbling shell casings, tracers/pellet spread/AWP vapor/Zeus arc, and barrel smoke in **Freeze Frame** (hero stills) or **Animated Burst** (keyframed fire sequences with **Sync to Fire Clip**). Adjust **Intensity**, **Scale**, **Shot Phase**, and presets live without rebuilding scene geometry.
- **Utility Grenades & Weather (`FX` section):** drop Volumetric or CS2 Sprite-Cloud **Smoke Grenades** (Neutral, CT Blue, T Amber), **Molotovs**, **Incendiaries**, **HE Explosions**, and **Flashbangs** at the 3D cursor, or enable **Rain**, **Heavy Storm**, **Snowfall**, **Blizzard**, **Atmospheric Fog**, and **Floating Embers** with live Geometry Nodes wind/density/bounds controls and automatic **Live Map Wetness** integration. Open **Browse Live FX** to preview weapon presets, firearms, utilities, and weather as real looping 12-frame EEVEE animations.
- **CS2 World Prop Browser (`Props` section):** open **Browse World Props** to search 13,000+ in-game CS2 props by theme or map with live 3D previews and **Import at Cursor** / **Snap Floor** / **Link Cache** toggles. Previously previewed or placed props load from native binary `.blend` caches in milliseconds and auto-instance repeated objects cleanly with zero orphan datablocks on removal.

### Cache, updates and logs

- **Cache:** converted files live in `%LOCALAPPDATA%\cs2-rigs\cache` (one folder per game version) and built maps live in `%LOCALAPPDATA%\cs2-rigs\maps` so game updates don't strand built maps.
- **Updates:** with Blender online access enabled, CS2 Rigs checks GitHub once on startup, offers one-click add-on updates in the panel, and downloads pinned `Source2Viewer-CLI` updates quietly in the background (with automatic offline fallback to a previously installed converter).
- **Logs:** every step writes to `cs2-rigs.log`; open it anytime via **Open Log Folder** in **Tools**.

## Compatibility

- Blender 5.3 or newer, Windows x64.
- Counter-Strike 2 installed through Steam.
- Source2Viewer-CLI 21.2 is pinned and verified by SHA-256 on download (or set a custom path in Preferences / `CS2RIG_S2V_CLI`).

**Sharing .blend files.** Applied finishes are packed into the `.blend`, and a map copied in (**Link to Map File** unticked) is stored in it. Sending such a file passes on Valve's assets with it; share renders, or files with linked maps and no finish.

## Known issues

This is an alpha. Current limitations:

- **Long paths:** Blender cannot open paths over 259 characters; set a short **Cache Folder** such as `C:\cs2-rigs` if your Windows username is long.

## Support

Contact **@Cravvnn on Discord**, or [report an issue](https://github.com/cravvnn/CS2-Rigs/issues/new/choose).
Include the CS2 Rigs version, what you chose and pressed, and `cs2-rigs.log` (**Open Log Folder**).

## Development

`cs2_rigs/core` has no Blender imports and is covered by 837 unit tests in `tests/` (plus 4 formal TLA+ state models in `specs/`):

    .venv\Scripts\python -m pytest -q tests

Headless Blender checks live in `tools/` (`panel_check.py`, `rig_check.py`, `fp_rig_check.py`, `eyes_check.py`, `shader_check.py`, `parts_props_check.py`, `glove_check.py`, `studio_v090_check.py`, `combat_vfx_check.py`, `world_fx_check.py`, `world_props_check.py`, `fx_preview_check.py`, `mapcrop_check.py`, `livemaps_check.py`, `lightmaps_check.py`, `mapbuild_live_check.py`, `weapon_check.py`, `reopen_check.py`, `map_check.py`, `smoke_blender.py`). Build the extension zip with:

    blender --command extension build --source-dir cs2_rigs --output-dir dist

## Credits

- Inspired by [deadlockrigs](https://github.com/Sirsyorrz/deadlockrigs).
- Full-body control rig built on Spooky's CS2 control rig.
- [Source 2 Viewer](https://github.com/ValveResourceFormat/ValveResourceFormat) (MIT), whose command-line converter reads the game files.
- [Valve](https://www.valvesoftware.com/), for Counter-Strike 2 and Source 2. Game assets are not included and remain Valve's.

## Licence

MIT. See [LICENSE](LICENSE).
