<div align="center">

<img src="docs/hero.gif" alt="CS2 Rigs in Blender: SAS agent with an AK-47 | Case Hardened and Driver Gloves | Black Tie on Mirage, with the CS2 Rigs panel and Clip Browser">

# CS2 Rigs

**Counter-Strike 2 agents, weapons, animations, VFX and maps in Blender.**<br>
Built offline from your own Steam install — zero external asset packs, zero telemetry, MIT licensed.

[![Download](https://img.shields.io/badge/Download-Releases-2ea44f?logo=github&logoColor=white)](https://github.com/cravvnn/CS2-Rigs/releases)
[![Sponsor](https://img.shields.io/badge/Sponsor-db61a2?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/cravvnn)
[![Report an issue](https://img.shields.io/badge/Report%20an%20issue-6e7781?logo=github&logoColor=white)](https://github.com/cravvnn/CS2-Rigs/issues/new/choose)

[![Latest release](https://img.shields.io/github/v/release/cravvnn/CS2-Rigs?include_prereleases&label=latest%20release&color=orange)](https://github.com/cravvnn/CS2-Rigs/releases)
![Platform](https://img.shields.io/badge/platform-Windows%20x64-0078D4)
![Blender](https://img.shields.io/badge/Blender-5.3-E87D0D?logo=blender&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-2ea44f)

</div>

---

**CS2 Rigs** brings Counter-Strike 2's agents, weapons, finishes, stickers, charms, animation clips, combat VFX, weather, world props and maps straight into Blender 5.3 from the game files already on your disk.

Browse 14,300+ real assets and 13,000+ world props across 7 unified floating in-viewport popout browsers, pose full-body or first-person rigs with always-posable 3D eyes, chain and layer game clips, and drop everything into official or Steam Workshop CS2 maps with calibrated lighting and radar cropping.

**Current release: 0.13.2-alpha · Windows x64 · Blender 5.3**

> **Alpha.** Expect rough edges and report what breaks. CS2 Rigs only reads game files on disk — it never opens, injects into, or talks to the running game. Not affiliated with or endorsed by Valve.

[Showcase](#showcase) · [Quick Start](#quick-start) · [Workspace & Popouts](#workspace--7-floating-popouts) · [What's Included](#whats-included) · [Workflow Guides](#workflow-guides) · [Compatibility](#compatibility-cache--updates) · [Support](#support)

## Showcase

<table>
  <tr>
    <td width="50%"><img src="docs/showcase-asset-browser.png" alt="Live Blender 5.3 screenshot of the Floating Editorial Noir Visual Asset & Loadout Browser with real CS2 econ icons, Live 3D Loadout Preview on pure black, 7-slot floating Loadout Dock, and CS2L1 share codes"></td>
    <td width="50%"><img src="docs/showcase-popout-browsers.png" alt="Four-way live Blender 5.3 showcase of the unified Floating Editorial Noir popout browsers: CS2 Maps with 1080p filmstrip, Live FX with EEVEE animated strip, 13,000+ World Props with 3D preview, and Browse Clips with live skeleton preview"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Visual Asset & Loadout Browser</b> · 14,300+ real econ icons, Live 3D Loadout, 7-slot dock & <code>CS2L1:</code> share codes</sub></td>
    <td align="center"><sub><b>Unified Floating Popout Browsers</b> · Maps 1080p filmstrip, Live EEVEE FX, 13,000+ 3D Props & Skeleton Clips</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-radar-workshop.png" alt="Live Blender 5.3 CS2 Radar Minimap popout for de_dust2 with Shift+Drag box crop around Bombsite A alongside the Cycles Bombsite A render"></td>
    <td width="50%"><img src="docs/showcase-inferno-anubis.png" alt="Side-by-side Cycles showcase of de_inferno with 83 multi-layer blends and calibrated exposure alongside de_anubis with VRF fancy canal water and glass"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Clickable Radar Minimap & Workshop Maps</b> · Click to teleport, Shift+Drag box crop & Upper/Lower levels</sub></td>
    <td align="center"><sub><b>Multi-Layer Blends, Calibrated Exposure & VRF Water</b> · <code>de_inferno</code> terrain blends & <code>de_anubis</code> fancy canal water</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/live-maps-hybrid.png" alt="Dust II with toggleable Hybrid Lightmaps, live wetness puddles and dynamic CT agent sun shadow"></td>
    <td width="50%"><img src="docs/showcase-studio-looks.png" alt="Four-way Studio and HDRI comparison showing Rim Reflective Floor, Esports Preset, Inspect Softbox and Blurred CS2 HDRI"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Hybrid Lightmaps, Wetness & Per-Lamp Controls</b> · Real CS2 GI, dynamic Sun shadows, puddles & Mute/Solo/Dim lamps</sub></td>
    <td align="center"><sub><b>Studio Lighting & 31 CS2 HDRIs</b> · 9 studio presets, reflective floor, shadow catcher & blurred HDRI backgrounds</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-rain-droplets.png" alt="D Squadron CT agent holding USP-S Printstream in CS2 de_train rain with glistening 3D beaded water droplets across the suppressor, slide, visor and wet gloves"></td>
    <td width="50%"><img src="docs/showcase-snow-weather.png" alt="D Squadron Officer holding AK-47 Bloodsport in snowfall weather with live top-surface snow dusting on helmet, shoulders, vest and rifle"></td>
  </tr>
  <tr>
    <td align="center"><sub><b><code>de_train</code> Rain & Live Surface Droplets</b> · Glossy 3D beaded water droplets & wet sheen on agents and weapons</sub></td>
    <td align="center"><sub><b>Live Snow Dusting & Snowfall</b> · Non-destructive top-surface snow buildup across armor, cloth & weapons</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-combat-vfx.png" alt="Phoenix agent wearing Sport Gloves Slingshot firing AK-47 Bloodsport with CS2 muzzle flash, synced fire light, midair 3D brass shell casing and tracer"></td>
    <td width="50%"><img src="docs/showcase-reactive-smoke-molotov.png" alt="CT agent on Dust II Bombsite A inside an agent-reactive billowing smoke grenade cutout next to a grounded Molotov"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>RPM-Synced Combat VFX (All 35 Firearms)</b> · Real CS2 muzzle flashes, fire light, 3D brass shells & recoil kick</sub></td>
    <td align="center"><sub><b>Agent-Reactive Smoke & Grounded Molotovs</b> · Live silhouette cutout tracking posed agents + ground-anchored flames</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-world-props-fog.png" alt="Crouched Frogman CT agent taking cover among 8 CS2 World Props with golden backlight cutting through Volumetric Fog"></td>
    <td width="50%"><img src="docs/showcase-gloves-fit.png" alt="Four-way glove fit comparison showing Little Kev Slingshot, Bloody Darryl Gold Bracelets, Crasswater Hand Wraps and D Squadron Sleeved Cuff"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>13,000+ World Props & Volumetric Fog</b> · Binary <code>.blend</code> cached props, auto-instancing & volumetric light shafts</sub></td>
    <td align="center"><sub><b>All 80 Agents & 94 Glove Finishes</b> · Exact bare-wrist, watch/bracelet & sleeved-cuff fit across all 8 glove families</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/fp-rig.png" alt="First-person control rig posed with AK-47 Inheritance, Sport Gloves Vice and SAS sleeves"></td>
    <td width="50%"><img src="docs/pearlescent-printstream.png" alt="Desert Eagle Printstream with render-time pearlescence shader"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>First-Person Control Rig & POV Camera</b> · 52 IK/FK & finger controls, agent sleeves & calibrated Source 2 FOV</sub></td>
    <td align="center"><sub><b>Render-Time Pearlescence</b> · Printstream & anodized Doppler / Gamma Doppler iridescence</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/stickers-glitter-holo.png" alt="M4A4 with Glitter, Holo, Foil and Lenticular stickers layered on native UVs"></td>
    <td width="50%"><img src="docs/defuser-c4-cables.png" alt="CT agent holding the Defuse Multimeter with live gravity-hanging coiled cables plugged into the glowing 7355608 C4"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Stickers, Sticker Slabs & Physics Charms</b> · 11,938 glitter/holo/foil/lenticular stickers & Pattern <code>0–100000</code> charms</sub></td>
    <td align="center"><sub><b>Handheld Defuser & Live C4 Cables</b> · In-hand multimeter with live Spline IK cables into the <code>7355608</code> C4</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/weapon-parts.png" alt="AK-47 with posed magazine and bolt alongside Butterfly Knife with part controls"></td>
    <td width="50%"><img src="docs/rig-eyes.png" alt="FBI agent close-up showing clamped eye-target tracking"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Weapon Part Controls & Auto-Animation</b> · Posed and clip-synced magazines, bolts, slides, silencers & knife blades</sub></td>
    <td align="center"><sub><b>Always-Posable 3D Eyes & 71-Control Rig</b> · Clamped eyeball aim, Look at Camera & Pose Eyes Over Clip</sub></td>
  </tr>
</table>

## Quick Start

1. Download `CS2_Rigs_<version>_Windows_x64.zip` from [Releases](https://github.com/cravvnn/CS2-Rigs/releases) (don't unzip it).
2. Drag the zip into Blender, or use **Edit → Preferences → Get Extensions → Install from Disk**.
3. In the 3D View press **`N`** → **CS2 Rigs**, then click **Download Converter** (65 MB once; future updates download quietly in the background). Allow **Preferences → System → Network → Allow Online Access**.
4. Click **Read Game Files** (~30 s once; instant from cache afterward).
5. Use the 4 workspace pills (**Character**, **Animate**, **FX & Studio**, **World**) or open **Browse Assets** right from the top strip to assemble a loadout, animate clips, drop in FX, and stage a CS2 map or studio.

> Steam installs are detected automatically. If CS2 is installed in a custom path, set **Game Folder** in add-on preferences.

| First-time action | Typical time | After caching |
| --- | --- | --- |
| **Download Converter** | 65 MB (once) | Auto-updates in background |
| **Read Game Files** | ~30 s | Instant |
| **Import agent, weapon, prop or clip** | 1–3 s | Milliseconds (`.blend` / auto-instanced) |
| **Apply weapon or glove finish** | ~8–10 s | Instant |
| **Add map (official or Workshop)** | 3–5 min (~1 GB) | Seconds (or ~3 s for **Env Only**) |

## Workspace & 7 Floating Popouts

The **N → CS2 Rigs** sidebar stays clean with **4 focused workspace modes** (**Character**, **Animate**, **FX & Studio**, **World**), optional **Show All** / **Tools** toggles, a context-aware jump banner, and a 1-click **Quick Browsers** strip launching 7 unified **Floating Editorial Noir** popouts over the 3D Viewport:

| Popout Browser | Highlights |
| --- | --- |
| **Assets** | Visual gallery of **80** agents, **65** weapons, **2,154** finishes, **94** gloves, **11,938** stickers & **143** charms with real CS2 econ icons, **Live 3D Loadout Preview** (orbit & zoom on `#000000`), 7-slot floating **Loadout Dock**, direct holster picking, and **Copy / Paste `CS2L1:`** share codes. |
| **Clips** | Browse **2,589** third-person & viewmodel clips by weapon family or **5 Tactical Action Categories**, with live skeleton previews and 1-click **Load**, **Append NLA**, and **Layer Upper** bone-masked layering. |
| **Live FX** | Real looping 12-frame EEVEE animated strips for all **35** firearm combat VFX profiles, **5** utility grenades, and **6** dynamic weather presets. |
| **World Props** | Sub-10 ms search across **13,000+** CS2 props by theme or map — plus **Utility & Gear** and **Chickens & Skins** (all **41** real VPK skins) — with 3D EEVEE previews, binary `.blend` caching, auto-instancing & **Link Cache**. |
| **Looks & HDRIs** | Visual picker for **9** Cycles/EEVEE studio setups, saved custom presets, and **31** real CS2 HDRIs (plus your own `.exr` / `.hdr` folder). |
| **Maps** | Official, vanity & Steam Workshop maps with native **1080p** screenshots, clickable multi-angle filmstrip (`[`/`]`), build status card, and 1-click **Add Map** or **Env Only**. |
| **Map Radar** | Clickable overhead CS2 radar with callout pins, camera & agent markers, **Upper / Lower** level switching, click-to-teleport, and **Shift+Drag** box cropping. |

## What's Included

| Area | Highlights |
| --- | --- |
| **Assets, Loadouts & Share Codes** | 100% real VPK econ icons across 14,300+ items, 7-slot CT/T loadout board, full saved presets, **`CS2L1:`** share codes, and direct `steam://` inspect link / `!gen` / `G2:` / `!gens` pasting. |
| **Agents, Gloves & First-Person Arms** | All 80 agents with native Source 2 LBS skinning, cloth/skin shaders, tinted eyewear glass, and exact wrist/watch/sleeve glove fitting across all 8 families & 94 finishes — plus viewmodel arms with agent sleeves, `30°–120°` POV camera, and a 52-control pose rig. |
| **Weapons, Skins, Stickers & Charms** | Held, standalone & stackable **Back / Hip / Belt** holstered weapons, Dual Berettas left-hand tracking, non-destructive **Part Controls**, render-time **Pearlescence** (Printstream & Doppler), live UV-layered Glitter/Holo/Foil/Lenticular stickers, 143 physics charms (**Pattern `0–100000`** + **Sticker Slabs**), glowing StatTrak LEDs, engraved Name Tags & Agent Patches. |
| **Animation, NLA & Full-Body Rig** | 71-control IK/FK rig with 38 finger curls, **Always-Posable 3D Eyes** (working in Rig Mode, Clip Mode & unrigged agents with **Pose Eyes Over Clip**), automatic weapon-part clip sync, **Append to NLA** crossfades, **Upper / Lower / Arms / Head** bone-masked layering, and weapon-locked **In-Place** root motion. |
| **Combat VFX, Utility & Weather** | All 35 firearms parsed from `weapons.vdata_c` (**Freeze Frame** stills + **RPM-Synced Burst/Full-Auto** up to 30 pooled 3D casings & procedural recoil kick), **Agent-Reactive Smoke Grenades**, grounded Molotovs/Incendiaries, HE & Flashbangs, `de_train` Rain, Snowfall, Blizzard, Volumetric Fog, Embers, and live **Character & Weapon Surface Weather Shaders** (beaded water droplets & top-surface snow dusting). |
| **13,000+ World Props & Gear** | Every `pak01_dir.vpk` and map-VPK prop pre-baked into floor-zeroed binary `.blend` caches (~8 ms reload) with automatic datablock instancing, plus C4 (`7355608` LED), grenades, handheld Defuser with live Spline IK cables & weapon-aware Defuse Pose, and 6 chicken breeds with 41 VPK skins. |
| **Maps, Radar & Live Environments** | Official + Steam Workshop maps with `csgo_environment_blend` multi-layer terrain, VRF canal water, glass & snow glint, **Khronos PBR Neutral** calibrated exposure, toggleable **Hybrid Lightmaps**, **Time of Day** presets, synced Sun/Sky rotation, CS2 Distance Fog, Wetness & Puddles, **Per-Lamp Mute / Solo / Dim**, Radar Teleport/Box Crop, **Live View** streaming & HLAE/SourceMVM camera import. |
| **Studio Looks & CS2 HDRIs** | 9 one-click Cycles/EEVEE studio setups, 4 backdrops (`Seamless Bowl`, `Reflective Floor`, `Shadow Catcher`, `Solid`), 5 DoF camera framings, 360° turntable, saved custom presets, and 31 real CS2 HDRIs with Kelvin tint & blurred camera backgrounds. |

## Workflow Guides

Expand any section below for quick controls and additional shots.

<details>
<summary><b>Agents, Clips, NLA Layering & First-Person POV</b></summary>
<br>

- **Hold & animate:** **Hold Weapon** mounts a weapon to the agent's weapon bone and loads its matching idle. Game clips automatically drive weapon parts (bolts, slides, magazines, knife blades — including static third-person draws like AK-47, M249 and Negev).
- **NLA chaining & layering:** **Append to NLA** chains clips with configurable **Blend Frames** crossfades. **Layer Clip** (or **Layer Upper** in Browse Clips) masks any clip onto `Upper Body`, `Lower Body`, `Arms & Weapon`, or `Head & Neck` with a live **Influence** slider so an agent can jump or run while reloading or shooting. **In-Place** locks horizontal pelvis travel while keeping weapons locked to the hands.
- **First-person arms:** Click **Import First-Person** for viewmodel arms wearing the selected agent's sleeves and gloves plus a calibrated Source 2 POV camera (`Classic 68°`, `Desktop 60°`, or custom `30°–120°` FOV).

<table>
  <tr>
    <td width="50%"><img src="docs/agent-with-weapon.png" alt="SAS agent running with an AK-47"></td>
    <td width="50%"><img src="docs/fp-pov.png" alt="First-person arms with Sport Gloves | Vice and AK-47 | Inheritance"></td>
  </tr>
</table>

</details>

<details>
<summary><b>Finishes, Stickers, Charms, Holsters & Inspect Links / !gen</b></summary>
<br>

- **Finishes & Gloves:** 1,384 weapon/knife finishes (including searchable Doppler phases/gems) and 94 glove finishes built from real game wear, grime, pattern and normal textures. Legacy finishes switch bodies automatically.
- **Stickers & Attachments:** Layer up to 5 live UV stickers (**Scrape**, **Offset**, **Scale**, **Rotation**), hang physics-enabled **Charms** (**Pattern `0–100000`** + **Sticker Slabs**), glowing **StatTrak** counters, and engraved **Name Tags**.
- **Holsters & Dual Berettas:** Stack customized weapons on **Back / Hip / Belt** holster points and swap them into hands in 1 click from the Loadout Board or dock. Dual Berettas automatically track both hands across clips.
- **Inspect Links & Share Codes:** Paste `steam://` inspect links, `!gen` / `G2:` / `!gens` codes, or full-agent **`CS2L1:`** codes straight into **Weapon** or the **Asset Browser** header.

<table>
  <tr>
    <td width="50%"><img src="docs/finish.png" alt="AK-47 with the Bloodsport finish"></td>
    <td width="50%"><img src="docs/finish-worn.png" alt="AK-47 Jungle Spray, battle-scarred"></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/agent-holstered.png" alt="SAS agent with holstered AWP on back and Desert Eagle on hip"></td>
    <td width="50%"><img src="docs/dual-berettas.png" alt="SAS agent holding Dual Berettas cleanly in both hands"></td>
  </tr>
</table>

</details>

<details>
<summary><b>Full-Body Pose Controls & Always-Posable 3D Eyes</b></summary>
<br>

- **71-control rig:** Root, pelvis, spine, neck, head, IK/FK arms and legs with calibrated elbow/knee poles, seamless IK/FK snapping, 38 finger curls, and **Weapon Follows Right Hand** / **Left Hand Follows Weapon** switches.
- **Rig Mode ↔ Clip Mode:** Loading a clip enters **Clip Mode** so animations play untouched; switching to **Rig Mode** captures the current frame onto controls so you can pose over any clip.
- **Always-Posable 3D Eyes:** Use `CTL_eye_target` or live **Look Left/Right**, **Look Up/Down**, **Eye Blink**, **Look at Camera**, and **Pose Eyes Over Clip** across Rig Mode, Clip Mode, and unrigged agents.

<p align="center"><img src="docs/t-agent-rigged.png" width="70%" alt="Phoenix T-side agent posed with the 71-control full-body rig"></p>

</details>

<details>
<summary><b>Maps, Radar Minimap, Live Environments & Studio HDRIs</b></summary>
<br>

- **Official & Workshop maps:** Build any official map or subscribed Steam Workshop map (`workshop/content/730`) once into a reusable `.blend`, or click **Add Map Environment** for just the HDR skybox, calibrated sun, lights, distance fog, indoor cubemap probes and teleport spots in ~3–4 s.
- **Live controls:** Toggle **Baked Lightmaps**, switch **Time of Day** (`Default`, `Golden Hour`, `Overcast`, `Night`), rotate **Sun Azimuth**, dial **Distance Fog** and **Wetness & Puddles**, or select any viewport lamp to **Mute / Solo / Dim (`0–400%`)** live.
- **Radar & streaming:** Click **Radar Minimap** to teleport or **Shift+Drag** crop boxes (with **Upper / Lower** level switching), or enable **Live View** real-time streaming.

<table>
  <tr>
    <td width="50%"><img src="docs/live-maps-golden-fog.png" alt="Dust II in Golden Hour preset with real CS2 distance fog"></td>
    <td width="50%"><img src="docs/hdri-night.png" alt="Standalone AK-47 Bloodsport lit by the Rain Night CS2 HDRI"></td>
  </tr>
</table>

</details>

## Compatibility, Cache & Updates

- **Requirements:** Blender **5.3+**, Windows x64, and Counter-Strike 2 installed via Steam (official + subscribed Steam Workshop maps). `Source2Viewer-CLI 21.2` is pinned and SHA-256 verified on download (or set a custom path in Preferences / `CS2RIG_S2V_CLI`).
- **Cache & logs:** Converted assets cache under `%LOCALAPPDATA%\cs2-rigs\cache` (per game version) and built maps live under `%LOCALAPPDATA%\cs2-rigs\maps` so game updates never strand built maps. Open `cs2-rigs.log` anytime via **Tools → Open Log Folder**.
- **Updates & sharing `.blend` files:** With online access enabled, CS2 Rigs checks GitHub Releases once on startup and downloads pinned converter updates quietly in the background. Note that packed finishes and unlinked maps embed Valve assets inside your `.blend` — share renders, or files with linked maps and no packed finishes.

## Known Issues

- **Windows 259-character path limit:** If your Windows username is very long, set a short **Cache Folder** (such as `C:\cs2-rigs`) in add-on preferences.

## Support

Reach **@Cravvnn on Discord** or [open an issue](https://github.com/cravvnn/CS2-Rigs/issues/new/choose). Include your CS2 Rigs version, what you clicked, and `cs2-rigs.log` (**Open Log Folder**).

## Development

`cs2_rigs/core` has zero Blender or NumPy imports and is covered by **990 unit tests** in `tests/` plus **4 formal TLA+ models** in `specs/`:

```powershell
.venv\Scripts\python -m pytest -q tests
```

Headless Blender verification scripts live in `tools/` (`panel_check.py`, `clip_browser_check.py`, `studio_v090_check.py`, `rig_check.py`, `fp_rig_check.py`, `eyes_check.py`, `glove_check.py`, `combat_vfx_check.py`, `world_fx_check.py`, `world_props_check.py`, `fx_preview_check.py`, `mapshaders_check.py`, `livemaps_check.py`, `lightmaps_check.py`, `parts_props_check.py`, `reopen_check.py`). Build the extension zip with:

```powershell
blender --command extension build --source-dir cs2_rigs --output-dir dist
```

## Credits

- Inspired by [deadlockrigs](https://github.com/Sirsyorrz/deadlockrigs).
- Full-body control rig built on Spooky's CS2 control rig.
- [Source 2 Viewer](https://github.com/ValveResourceFormat/ValveResourceFormat) (MIT) for offline Source 2 asset extraction.
- [Valve](https://www.valvesoftware.com/) for Counter-Strike 2 and Source 2. No game assets are included and all game assets remain Valve's.

## License

MIT. See [LICENSE](LICENSE).
