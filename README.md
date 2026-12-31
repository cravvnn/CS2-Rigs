<div align="center">

<img src="docs/hero.gif" alt="CS2 Rigs in Blender: SAS agent with an AK-47 | Case Hardened and Driver Gloves | Black Tie on Mirage, with the CS2 Rigs panel and Clip Browser">

# CS2 Rigs

**Counter-Strike 2 agents, weapons, finishes, animations, VFX and maps in Blender — built offline from your own game install.**

[![Download](https://img.shields.io/badge/Download-Releases-2ea44f?logo=github&logoColor=white)](https://github.com/cravvnn/CS2-Rigs/releases)
[![Sponsor](https://img.shields.io/badge/Sponsor-db61a2?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/cravvnn)
[![Report an issue](https://img.shields.io/badge/Report%20an%20issue-6e7781?logo=github&logoColor=white)](https://github.com/cravvnn/CS2-Rigs/issues/new/choose)

![Platform](https://img.shields.io/badge/platform-Windows%20x64-0078D4)
![Blender](https://img.shields.io/badge/Blender-5.3-E87D0D?logo=blender&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-2ea44f)
[![Latest release](https://img.shields.io/github/v/release/cravvnn/CS2-Rigs?include_prereleases&label=latest%20release&color=orange)](https://github.com/cravvnn/CS2-Rigs/releases)

</div>

Import any CT or T agent with a 71-control full-body rig (or first-person viewmodel arms with a 52-control pose rig and calibrated POV camera), browse 14,300+ real CS2 assets visually with in-game econ icons and shareable `CS2L1:` loadout codes, apply any finish with render-time pearlescence, gloves with exact wrist/watch/sleeve fitting, glitter/holo/foil/lenticular stickers, charms with live pendulum physics, StatTrak, Name Tags, agent patches, weapon combat VFX, agent-reactive utility grenades, dynamic weather with live character/weapon rain droplets and snow dusting, or any of 13,000+ in-game CS2 world props — chain the game's own animation clips, and drop the scene into any official or Steam Workshop CS2 map with clickable radar teleport/box-cropping, multi-layer terrain blends, VRF water/glass/snow shaders, hybrid lightmaps, per-lamp controls, and live skies. Everything is converted from the game files on your disk, offline, under an open MIT license.

**Current release: 0.12.1-alpha · Windows x64 · Blender 5.3.**

> **Alpha.** Expect rough edges and report what breaks. CS2 Rigs only reads the
> game files on disk. It never opens, injects into or talks to the running game.
> Not affiliated with or endorsed by Valve.

[Showcase](#showcase) · [Visual Browsers](#visual-browsers--workspace) · [Quick start](#quick-start) · [Features](#features) · [Compatibility](#compatibility) · [Known issues](#known-issues) · [Support](#support) · [Credits](#credits)

## Showcase

<table>
  <tr>
    <td width="50%"><img src="docs/showcase-asset-browser.png" alt="Live Blender 5.3 screenshot of the CS2 Rigs Visual Asset & Loadout Browser showing real CS2 econ icons, rarity bars, live 3D Loadout Preview on pure black, always-visible 7-slot Loadout Dock, and CS2L1 share code controls"></td>
    <td width="50%"><img src="docs/showcase-radar-workshop.png" alt="Live Blender 5.3 CS2 Radar Minimap popout for de_dust2 with Shift+Drag box crop around Bombsite A alongside the Cycles Bombsite A render"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Visual Asset & Loadout Browser</b> · Real CS2 econ icons across 14,300+ assets, live 3D loadout preview, 7-slot CT/T dock & <code>CS2L1:</code> share codes</sub></td>
    <td align="center"><sub><b>Clickable Radar Minimap & Workshop Maps</b> · Click to teleport, Shift+Drag box crop, Upper/Lower levels & Workshop maps</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-inferno-anubis.png" alt="Side-by-side Cycles showcase of de_inferno with 83 multi-layer blends and calibrated exposure alongside de_anubis with VRF fancy canal water and glass"></td>
    <td width="50%"><img src="docs/live-maps-hybrid.png" alt="Dust II with toggleable Hybrid Lightmaps, live wetness puddles and dynamic CT agent sun shadow"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Multi-Layer Blends, Calibrated Exposure & VRF Water</b> · <code>de_inferno</code> terrain blends, glass & <code>de_anubis</code> fancy canal water</sub></td>
    <td align="center"><sub><b>Hybrid Lightmaps, Live Wetness & Per-Lamp Controls</b> · Real CS2 GI, live Sun shadows, puddles & Mute/Solo/Dim lamps</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-rain-droplets.png" alt="D Squadron CT agent holding USP-S Printstream in CS2 de_train rain with glistening 3D beaded water droplets across the suppressor, slide, visor and wet gloves"></td>
    <td width="50%"><img src="docs/showcase-snow-weather.png" alt="D Squadron Officer holding AK-47 Bloodsport in snowfall weather with live top-surface snow dusting on helmet, shoulders, vest and rifle"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>CS2 <code>de_train</code> Rain & Live Surface Droplets</b> · Glossy 3D beaded water droplets & wet sheen across agents and weapons</sub></td>
    <td align="center"><sub><b>Live Snow Dusting & Dynamic Snowfall</b> · Non-destructive top-surface snow buildup across armor, cloth & weapons</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-combat-vfx.png" alt="Phoenix agent wearing Sport Gloves Slingshot firing AK-47 Bloodsport with CS2 muzzle flash, synced fire light, midair 3D brass shell casing and tracer"></td>
    <td width="50%"><img src="docs/showcase-reactive-smoke-molotov.png" alt="CT agent on Dust II Bombsite A inside an agent-reactive billowing smoke grenade cutout next to a grounded Molotov"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Weapon Combat VFX (All 35 Firearms)</b> · Real CS2 <code>.vtex_c</code> muzzle flashes, fire light, 3D brass shells & tracers</sub></td>
    <td align="center"><sub><b>Agent-Reactive Smoke & Grounded Molotovs</b> · Live silhouette cutout tracking posed agents + ground-anchored flames</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-world-props-fog.png" alt="Crouched Frogman CT agent taking cover among 8 CS2 World Props with golden backlight cutting through Volumetric Fog"></td>
    <td width="50%"><img src="docs/showcase-studio-looks.png" alt="Four-way Studio and HDRI comparison showing Rim Reflective Floor, Esports Preset, Inspect Softbox and Blurred CS2 HDRI"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>13,000+ CS2 World Props & Volumetric Fog</b> · Binary <code>.blend</code> cached props, auto-instancing & atmospheric fog shafts</sub></td>
    <td align="center"><sub><b>Studio Lighting & 31 CS2 HDRIs</b> · 9 studio presets, reflective floor, shadow catcher, Kelvin tint & blurred backgrounds</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/showcase-gloves-fit.png" alt="Four-way glove fit comparison showing Little Kev Slingshot, Bloody Darryl Gold Bracelets, Crasswater Hand Wraps and D Squadron Sleeved Cuff"></td>
    <td width="50%"><img src="docs/fp-rig.png" alt="First-person control rig posed with AK-47 Inheritance, Sport Gloves Vice and SAS sleeves"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>All 80 Agents & 94 Glove Finishes</b> · Exact bare-wrist, watch/bracelet & sleeved-cuff fit with cloth sheen & anisotropy</sub></td>
    <td align="center"><sub><b>First-Person Control Rig & POV Camera</b> · 52 IK/FK & finger controls, agent sleeves, gloves & calibrated Source 2 FOV</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/pearlescent-printstream.png" alt="Desert Eagle Printstream with render-time pearlescence shader"></td>
    <td width="50%"><img src="docs/stickers-glitter-holo.png" alt="M4A4 with Glitter, Holo, Foil and Lenticular stickers layered on native UVs"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Render-Time Pearlescence</b> · Printstream & anodized Doppler / Gamma Doppler iridescence</sub></td>
    <td align="center"><sub><b>Glitter, Holo, Foil & Lenticular Stickers</b> · 11,938 stickers, Sticker Slabs & Pattern <code>0–100000</code> charms with physics</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/defuser-c4-cables.png" alt="CT agent holding the Defuse Multimeter with live gravity-hanging coiled cables plugged into the glowing 7355608 C4"></td>
    <td width="50%"><img src="docs/weapon-parts.png" alt="AK-47 with posed magazine and bolt alongside Butterfly Knife with part controls"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Handheld Defuser & Live C4 Cables</b> · In-hand multimeter with live Spline IK cables into the <code>7355608</code> C4</sub></td>
    <td align="center"><sub><b>Weapon Part Controls & Auto-Rig</b> · Posed magazines, bolts, slides, silencers, knife blades & world-locked eyes</sub></td>
  </tr>
</table>

## Visual Browsers & Workspace

The **N > CS2 Rigs** panel is organized into **4 focused workspace modes** — **Character**, **Animate**, **FX & Studio**, and **World** — plus **Show All** and **Tools** toggles, a smart context jump banner when you select an agent, weapon, map or lamp, and compact **Quick Browsers** launching 7 popout browsers right inside the 3D Viewport:

| Popout Browser | What it does |
| --- | --- |
| **Assets** | Visual showcase of all **80** agents, **65** weapons, **2,154** weapon finishes, **94** gloves, **11,938** stickers and **143** charms using real CS2 econ icons from `pak01_dir.vpk`, with an interactive **Live 3D Loadout Preview** (360° orbit & zoom on pure black), an always-visible 7-slot CT/T **Loadout Dock**, direct **Back / Hip / Belt** holster slot picking (with skins), 1-click **Hold** swapper and top-bar **Copy CS2L1 / Paste** share codes. |
| **Clips** | Visual animation clip browser covering **2,589** third-person & viewmodel clips by weapon family or **5 tactical Action Categories** (*Locomotion*, *Jump & In-Air*, *Combat & Firing*, *Flinch & Hit*, *Defuse & Plant*), with 1-click **Load**, **Append to NLA**, and **Layer Upper** bone-masked layering. |
| **Live FX** | Real looping 12-frame EEVEE animated previews for all 35 weapon combat VFX profiles, 5 utility grenades, and 6 dynamic weather presets. |
| **World Props** | Instant search across **13,000+** in-game CS2 props by theme or map — plus dedicated **Utility & Gear** (C4, grenades, handheld defuser) and **Chickens & Skins** (all **41** real CS2 Catalan, Polish, Silkie & Roasted skins) categories — with lazy 3D previews, binary `.blend` caching, automatic instancing and **Link Cache** mode. |
| **Looks & HDRIs** | Visual picker for 9 Cycles/EEVEE Studio lighting setups, saved custom studio looks, and 31 real CS2 HDRIs (plus your own `.exr`/`.hdr` folder). |
| **Maps** | Visual 3D Map Browser covering all official, vanity, and Steam Workshop maps with CS2's native **1080p** map screenshots, multi-angle cycling (`[`/`]`), and 1-click **Add Map** or **Env Only**. |
| **Map Radar** | Clickable CS2 overhead radar with callout pins, camera & agent markers, **Upper / Lower** multi-level switching (`de_nuke`, `de_vertigo`, `de_train`, `ar_baggage`), click-to-teleport and **Shift+Drag** box cropping. |

## Quick start

1. Download `CS2_Rigs_<version>_Windows_x64.zip` from [Releases](https://github.com/cravvnn/CS2-Rigs/releases). Don't unzip it.
2. Drag the zip into Blender, or use **Edit > Preferences > Get Extensions > Install from Disk**.
3. In the 3D View press **N** and open the **CS2 Rigs** tab. Press **Download Converter** (65 MB, once — future converter updates download automatically in the background). Blender's
   online access must be allowed under **Preferences > System**.
4. Press **Read Game Files**. The first time it reads the game's catalogue and finishes, which takes about half a minute.
   After that, opening a saved file fills the lists and matches them to the agent in it.
5. Switch between **Char**, **Anim**, **FX**, and **World** (or open **Browse Assets** right from the top strip) to build your loadout, pose or chain clips, drop in FX, and stage a CS2 map or studio.

Collapsed section headers show what is active (held weapon, finish, clip, map, weather), and the top of the tab says
what to do next. A failed step stays at the top with **Open Log Folder** until the next step works.

The game is found through Steam. If it is somewhere unusual, set **Game Folder** in the add-on preferences.

| First time | About |
| --- | --- |
| Download Converter | 65 MB, once |
| Read Game Files | about 30 s, then instant |
| Import an agent, hold a weapon or load a clip | a few seconds each, then from the cache |
| Apply a finish | about 10 s, then from the cache |
| Add a map (official or Workshop) | 3 to 5 minutes and about 1 GB, then seconds |

## Features

- **Visual Asset & Loadout Browser + `CS2L1:` Share Codes.** Browse every agent, weapon, skin, glove, sticker and charm visually with real CS2 econ icons (`100%` match coverage), swap between a 7-slot CT/T loadout board in one click (automatically holstering/swapping held weapons), paste or copy `CS2L1:` community loadout codes, or paste `steam://` inspect links and `!gen` / `G2:` / `!gens` codes directly in **Inspect Link / !gen**.
- **Agents, permanent glove fit & first-person arms.** All 80 third-person agents (with **Auto-Add Pose Controls**, Source 2 native LBS skinning, always-on twist bones, automatic forearm stray-weight sanitization, authentic `F_CLOTH_SHADING` cloth/skin shaders, and translucent tinted glass for visors, aviator sunglasses and spectacles), exact glove cuff/forearm fitting across all 8 glove families and 94 finishes (covering sleeved, thick muscular bare-wrist, slim wetsuit and watch/bracelet agents cleanly), plus first-person viewmodel arms with agent sleeves, widened creative POV camera controls (`30°–120°` FOV and `-20..20` inch offsets), and a 52-control pose rig.
- **Weapons, part controls, charms & utility props.** Every weapon and knife (held, standalone, or stacked on **Back / Hip / Belt** holsters) with non-destructive **Part Controls** for magazines, bolts, slides, triggers, silencers and knife blades; all 143 charms (surface-aligned `KeychainMarkup` mounts including pistol rear slides and curved-handguard-cleared pendulum physics with zero dynamic droop, live **Pattern `0–100000`** recoloring, keyframe baking, and **Sticker Slab** charms displaying real wrapped stickers inside), native dot-matrix StatTrak LEDs, engraved Name Tags, Dual Berettas left-hand tracking, **Agent Patches**, and standalone **Props** (C4 with live `7355608` LED readout, grenades, defuse kit, handheld defuser with live Spline IK cables & weapon-aware **Crouch / Stand Defuse Pose**, Zeus x27 and all 6 CS2 chicken breeds with **41** selectable VPK skins).
- **Render-time shader fidelity.** VRF-matched pearlescence for Printstream and anodized Doppler/Gamma Doppler finishes, 2-layer glitter micro-flake / holo / foil / lenticular sticker shaders across 11,938 kits, cloth sheen and anisotropic gloss for gloves, and complete **Loadout Presets** capturing the full agent + weapon + attachments + holsters + patches setup.
- **Animation clips, NLA chaining & Upper/Lower body layering.** Every third-person and viewmodel game clip (**2,589** total) with automatic weapon-part animation (bolts, charging handles, slides, magazines and knife blades synced across direct loads, NLA chains and Upper/Arms layers, including frame-synced fallback for static third-person draws like AK-47, M249 and Negev), a visual **Clip Browser** featuring **5 Tactical Action Categories**, **Append to NLA** clip chaining with smooth quaternion-aligned crossfades and synced weapon strips, **Upper/Lower-Body NLA Layering** (`Upper Body`, `Lower Body`, `Arms & Weapon`, `Head & Neck` bone masks with live **Influence** slider, hemisphere alignment, pelvis counter-rotation, and weapon-pivot tracking so agents can jump or run while reloading or shooting), and an **In-Place** horizontal root-motion lock that keeps held weapons locked to the hands.
- **Full-body pose controls & Always-Posable 3D Eyes.** 71 controls on third-person agents (root, pelvis, spine, neck, head, IK/FK arms and legs, 38 finger curls, weapon/hand follow switches) and 52 controls on first-person arms with **Rig Mode / Clip Mode** pose capture — plus **Always-Posable 3D Eyes** (`Look Left/Right`, `Look Up/Down`, `Eye Blink`, `Look at Camera`, `Reset Eyes`, and **Pose Eyes Over Clip** override) working across Rig Mode, Clip Mode, and unrigged agents with seamless shader-projected irises and driven eyelid morphs.
- **RPM-Synced Weapon Combat VFX, Utility FX & Dynamic Weather.** Game-accurate firing FX across all 35 CS2 firearms (parsed from `weapons.vdata_c`) with real CS2 `.vtex_c` muzzle flashes, tracers, AWP vapor wisps, shotgun spreads, continuous Zeus x27 arcs, progressive barrel smoke, synced fire light, and 8 real 3D PBR shell casings (**Freeze Frame** stills plus **RPM-Synced Firing**: `Single`, `3-Round Burst`, `Spray`, and `Full-Auto` at exact CS2 `CycleTime` RPM up to 30 pooled 3D casings with isolated procedural recoil kickback/climb); 5 **Utility Grenade FX** (Volumetric & Sprite-Cloud **Agent-Reactive Smoke Grenades** that dynamically carve a silhouette cutout around posed agents, **Grounded Molotovs** & blue-base CT Incendiaries anchored at `Z = 0`, HE Blast, and Flashbang); 6 Geometry-Nodes & Volumetric **Weather** presets (CS2 `de_train`-style `Rain` with ground splash rings, `Heavy Storm`, `Snowfall`, `Blizzard`, `Atmospheric Fog`, `Embers`) plus live non-destructive **Character & Weapon Surface Weather Shaders** (beaded water droplets & wet sheen + top-surface `N.z` snow dusting, exact pass-through at `0`); a unified **Live FX Browser** playing real 12-frame EEVEE animated strips; and binary `.blend` asset pooling + zero-rebuild live sliders (< 0.5 ms).
- **Full CS2 World Prop Browser (13,000+ in-game props).** Indexes all 13,000+ CS2 world props across `pak01_dir.vpk` and map-exclusive packages (`ar_pool_day.vpk`, etc.) by theme and map, filters in under 10 ms, renders lazy 3D EEVEE previews on a pure-black gridless stage with a warm background worker, pre-bakes props into floor-zeroed binary `.blend` caches (~8 ms reload), auto-instances repeated placements (~0.4 ms/prop with shared VRAM), and supports **Link Cache** mode.
- **Official & Workshop maps, radar minimap, VRF map shaders & studio.** Build any official CS2 map or subscribed **Steam Workshop** map (automatically scanning `workshop/content/730` including nested VPK skyboxes & custom VMATs) with calibrated CS2 tonemap exposure & EEVEE/Cycles indirect sky balance, `csgo_environment_blend` multi-layer terrain blending (`_TEXCOORD_4`), VRF `csgo_water_fancy` canal water, `csgo_glass` Fresnel & opaque parallax windows, passive snow glint sparkles, hard-edge/degenerate normal repair, **Toggleable Hybrid Map Lightmaps**, **Live Environment** controls (Time of Day, synced Sun/sky rotation, real CS2 Distance Fog, animated `prop_dynamic` fans/flags/cloth, live Wetness & Puddles, **Per-Lamp Mute / Solo / Dim** controls, and 3–4 s **Map Environment Only** mode), **Clickable Radar Minimap** with click-to-teleport & drag-box cropping, **Crop Around View**, **Live View** streaming, **HLAE & SourceMVM camera path import**, plus a full **Studio & HDRI** suite (9 presets, 4 Cycles/EEVEE backdrops, 5 camera framings with DoF, custom saved looks, 31 CS2 HDRIs + custom `.exr`/`.hdr` folder).

### Agents, clips and NLA chaining

Press **Read Game Files**, choose an agent in **Char** (or pick visually in **Browse Assets**) and press **Import Agent**. In **Anim**, search for a clip and press **Load Clip** (or open **Browse Clips** to preview clips visually by category).

**Hold Weapon** puts the chosen weapon on the agent's weapon bone and automatically loads its matching idle clip so it sits in the hands. A clip made for the held weapon also moves its parts: slides, bolts, magazines and knife blades. **Append to NLA** chains multiple clips end-to-end on Blender's NLA stack with configurable **Blend Frames** crossfades (syncing weapon-part clips too), **Layer Clip** (or **Layer Upper** inside the Clip Browser) layers any clip onto `Upper Body`, `Lower Body`, `Arms & Weapon`, or `Head & Neck` with a live **Influence** slider and synced weapon-part strips so an agent can run while reloading or shooting, and **In-Place** locks horizontal pelvis movement so run/walk loops stay centered on a turntable while keeping vertical bob and stride intact.

![SAS agent running with an AK-47](docs/agent-with-weapon.png)

### First-person arms and POV camera

In **Agent**, press **Import First-Person** to bring in the game's viewmodel arms with the chosen agent's sleeves and gloves plus a calibrated Source 2 POV camera. **Hold Weapon**, **Apply Finish**, **Apply Gloves**, **Stickers**, **Attachments** and **Animation** (all 678 `viewmodel/` clips) work the same way as on third-person agents. Use **POV Camera** to switch between `Classic (68°)`, `Desktop (60°)` and custom FOV/offset sliders, or press **Look Through POV Camera**.

![First-person arms with Sport Gloves | Vice and AK-47 | Inheritance](docs/fp-pov.png)

### Finishes, gloves, stickers, Inspect Links & `CS2L1:` loadouts

- **Finishes & Gloves:** 1,384 weapon/knife finishes (with searchable Doppler `(Ruby)`, `(Sapphire)`, `(Black Pearl)`, `(Emerald)` and `(Phase 1–4)` labels) and all 94 glove finishes are built from the game's own pattern, wear, grime and normal textures with matching pattern seeds (Case Hardened, Fade, etc.). Older finishes automatically switch the weapon to its legacy body.
- **Stickers:** Pick a slot (1–5), search across all 11,938 stickers (or browse visually in **Browse Assets**) and press **Apply Sticker**. Stickers are layered live in the shader on native weapon UVs so **Scrape**, **Offset X/Y**, **Scale** and **Rotation** update immediately and survive finish swaps, surface weather, and save/reopen.
- **Inspect Link / `!gen` & `CS2L1:` Share Codes:** Paste `steam://rungame/730/.../+csgo_econ_action_preview` inspect links, codes from `cs-gencodes.com`, `skinweb.io` (`G2:...`), `cs2inspects.com` (`!g` / `!gens` / `!i`), or `CS2L1:` full-agent share codes right inside **Weapon** and press **Apply Link / !gen** (or **Import Standalone** / **Holster !gen**). Use **Copy Share Code** / **Paste Share Code** in **Loadouts** or the **Visual Asset Browser** to share complete agent + weapons + finishes + stickers + charms + gloves + patches loadouts as a single short string.

<table>
  <tr>
    <td width="50%"><img src="docs/finish.png" alt="AK-47 with the Bloodsport finish"></td>
    <td width="50%"><img src="docs/finish-worn.png" alt="AK-47 Jungle Spray, battle-scarred"></td>
  </tr>
</table>

### Charms, StatTrak, Name Tags, holsters and Dual Berettas

Open **Attachments** on any held, first-person or standalone weapon:

- **Charms:** hang any of the 143 CS2 charms on the weapon's real keychain point (including pistol rear slides) with live **Pattern (`0–100000`)** recoloring, **Offset X/Y/Z**, **Scale**, and live gravity + pendulum **Physics** (**Bake Physics** / **Reset Hang**) — and when using a **Sticker Slab**, pick any CS2 sticker with the **Slab Sticker** selector (or import it automatically from inspect links/`!gen`) to render it inside the case.
- **StatTrak:** mount the game's real StatTrak module with its native glowing `0–999,999` dot-matrix LED display.
- **Name Tag:** mount the game's plaque with live engraved custom text (up to 20 characters).
- **Stackable Holstered Weapons (in Weapon):** hang or move customized weapons onto a third-person agent's real **Back**, **Hip** or **Belt** holster points, stack multiple weapons per slot, click any holstered weapon to move it or swap it into the hands in one click via the Loadout board, and save the full stack inside **Loadouts** presets or `CS2L1:` share codes.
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
- **Fingers & Always-Posable 3D Eyes:** 38 per-finger curl controls, an eye-aim target (`CTL_eye_target`) seated `0.50 m` in front of the head with anatomically clamped eyeball tracking, live **Look Left/Right**, **Look Up/Down**, **Eye Blink**, **Look at Camera**, **Reset Eyes**, and **Pose Eyes Over Clip** controls working across Rig Mode, Clip Mode, and unrigged agents with seamless shader-projected irises and driven eyelid morphs.
- **Rig Mode / Clip Mode:** loading a clip or appending to NLA enters **Clip Mode** so game clips play untouched on the raw skeleton; switching to **Rig Mode** captures the current clip or NLA frame onto the controls so you can pose on top of it.
- **Follow switches & twists:** **Weapon Follows Right Hand** and **Left Hand Follows Weapon**, plus always-on forearm/wrist twist distribution and Source 2 native LBS skinning.

**Select Controls** selects all `CTL_` bones in Pose Mode, and **Remove Pose Controls** restores the agent's original skeleton and eyeball weights cleanly.

<table>
  <tr>
    <td width="50%"><img src="docs/t-agent-rigged.png" alt="Phoenix T-side agent posed with the 71-control full-body rig"></td>
    <td width="50%"><img src="docs/rig-eyes.png" alt="FBI agent close-up showing clamped eye-target tracking"></td>
  </tr>
</table>

### Maps, radar, VRF shaders, live environments & studio

Switch to **World**, filter **All / Official / Workshop**, choose a map and press **Add Map** (3–5 minutes and ~1 GB the first time, seconds after), or press **Add Map Environment** to drop just the map's real HDR `.exr` skybox, calibrated sun, exposure, interior lights, distance fog, 4 indoor cubemap probes and teleport spots in ~3–4 seconds with zero geometry build.

- **VRF Map Shaders & 1:1 CS2 Lighting Parity:** Automatically extracts `csgo_environment_blend` multi-layer terrain blends (`_TEXCOORD_4`), `csgo_water_fancy` reflective water, `csgo_glass` Fresnel glass & opaque parallax windows, passive snow glint sparkles, per-material tints/UV2s, **Khronos PBR Neutral** color management with calibrated sunlit exposure and EEVEE/Cycles indirect sky balance (applied live even onto pre-built cached maps without rebuilding), plus hard-edge & degenerate-face normal repair and in-place library upgrades.
- **Toggleable Hybrid Lightmaps & Per-Lamp Controls:** Toggle **Baked Lightmaps** live on linked maps in Cycles and EEVEE (pairing CS2's `irradiance` + `directional_irradiance` + contact AO with Blender's live Sun), and select any map lamp in the viewport to **Mute**, **Solo**, or **Dim (`0–400%`)** individual fixtures live without editing the linked `.blend`.
- **Clickable Radar Minimap, Cropping & Teleport:** Open **Radar Minimap** to inspect real CS2 overhead maps (with **Upper / Lower** level toggling on multi-floor maps), click anywhere to teleport the camera or agent straight onto the walkable floor, or **Shift+Drag** a box to crop the map instantly — alongside **Crop Around View**, **Live View** real-time streaming, **Crop to Location**, and **HLAE / SourceMVM camera path import**.
- **Live Environment Controls:** Switch 1-click **Time of Day** presets (`Default`, `Golden Hour`, `Overcast`, `Night`), rotate **Sun Azimuth** in sync with the HDR sky, toggle real CS2 **Distance Fog**, dial live **Wetness & Puddles**, and control speed (`0.1x–4.0x`) on animated `prop_dynamic` fans, flags, cloth, vents and seagulls.
- **Studio & CS2 HDRIs:** open **Studio** (or **Browse Looks & HDRIs**) to light any scene with 31 real CS2 HDRIs (plus your own custom `.exr`/`.hdr` folder) with live **Strength**, **Rotation**, **Kelvin Temperature**, and **Camera Background** (`HDRI`, `Blurred`, `Solid`, `Transparent`), or build a 1-click **Studio** with 9 presets, 4 Cycles/EEVEE backdrops (`Seamless Bowl`, `Reflective Floor`, `Shadow Catcher`, `Solid`), 5 camera framings with DoF, turntable, and saved custom presets.

<table>
  <tr>
    <td width="50%"><img src="docs/live-maps-golden-fog.png" alt="Dust II in Golden Hour preset with real CS2 distance fog"></td>
    <td width="50%"><img src="docs/hdri-night.png" alt="Standalone AK-47 Bloodsport lit by the Rain Night CS2 HDRI"></td>
  </tr>
</table>

### Combat VFX, Utility FX, Weather & World Props

- **Combat VFX (`FX` tab):** select any held, first-person, or standalone firearm and apply muzzle flash, fire light, real 3D tumbling shell casings, tracers/pellet spread/AWP vapor/Zeus arc, and progressive barrel smoke in **Freeze Frame** (hero stills) or **RPM-Synced Burst** (`Single`, `3-Round Burst`, `Spray`, `Full-Auto` at each firearm's exact CS2 `CycleTime` RPM up to 30 pooled casings, with isolated procedural recoil kickback/climb and **Sync to Fire Clip**). Adjust **Intensity**, **Scale**, **Shot Phase**, and presets live without rebuilding scene geometry.
- **Utility Grenades, Weather & Surface Shaders (`FX` tab):** drop Volumetric or CS2 Sprite-Cloud **Agent-Reactive Smoke Grenades** (Neutral, CT Blue, T Amber — tracking posed pelvis bones in world space), **Grounded Molotovs**, **CT Incendiaries**, **HE Explosions**, and **Flashbangs**, or enable **Rain** (`de_train` streaks + splash rings), **Heavy Storm**, **Snowfall**, **Blizzard**, **Atmospheric Fog**, and **Floating Embers** with live **Affect Agents & Weapons** surface rain droplets and snow dusting shaders. Open **Browse Live FX** to preview every preset as real looping 12-frame EEVEE animations.
- **CS2 World Prop Browser (`World` tab):** open **Browse World Props** to search 13,000+ in-game CS2 props by theme or map with live 3D previews and **Import at Cursor** / **Snap Floor** / **Link Cache** toggles. Cached props load from binary `.blend` libraries in milliseconds and auto-instance repeated objects cleanly with zero orphan datablocks on removal.

### Cache, updates and logs

- **Cache:** converted files live in `%LOCALAPPDATA%\cs2-rigs\cache` (one folder per game version) and built maps live in `%LOCALAPPDATA%\cs2-rigs\maps` so game updates don't strand built maps.
- **Updates:** with Blender online access enabled, CS2 Rigs checks GitHub once on startup, offers one-click add-on updates in the panel, and downloads pinned `Source2Viewer-CLI` updates quietly in the background (with automatic offline fallback to a previously installed converter).
- **Logs:** every step writes to `cs2-rigs.log`; open it anytime via **Open Log Folder** in **Tools**.

## Compatibility

- Blender 5.3 or newer, Windows x64.
- Counter-Strike 2 installed through Steam (official maps + subscribed Steam Workshop maps).
- Source2Viewer-CLI 21.2 is pinned and verified by SHA-256 on download (or set a custom path in Preferences / `CS2RIG_S2V_CLI`).

**Sharing .blend files.** Applied finishes are packed into the `.blend`, and a map copied in (**Link to Map File** unticked) is stored in it. Sending such a file passes on Valve's assets with it; share renders, or files with linked maps and no finish.

## Known issues

This is an alpha. Current limitations:

- **Long paths:** Blender cannot open paths over 259 characters; set a short **Cache Folder** such as `C:\cs2-rigs` if your Windows username is long.

## Support

Contact **@Cravvnn on Discord**, or [report an issue](https://github.com/cravvnn/CS2-Rigs/issues/new/choose).
Include the CS2 Rigs version, what you chose and pressed, and `cs2-rigs.log` (**Open Log Folder**).

## Development

`cs2_rigs/core` has no Blender imports and is covered by 983 unit tests in `tests/` (plus 4 formal TLA+ state models in `specs/`):

    .venv\Scripts\python -m pytest -q tests

Headless Blender checks live in `tools/` (`panel_check.py`, `rig_check.py`, `fp_rig_check.py`, `eyes_check.py`, `shader_check.py`, `parts_props_check.py`, `glove_check.py`, `studio_v090_check.py`, `combat_vfx_check.py`, `world_fx_check.py`, `world_props_check.py`, `fx_preview_check.py`, `mapcrop_check.py`, `livemaps_check.py`, `lightmaps_check.py`, `mapbuild_live_check.py`, `mapshaders_check.py`, `weapon_check.py`, `reopen_check.py`, `map_check.py`, `smoke_blender.py`). Build the extension zip with:

    blender --command extension build --source-dir cs2_rigs --output-dir dist

## Credits

- Inspired by [deadlockrigs](https://github.com/Sirsyorrz/deadlockrigs).
- Full-body control rig built on Spooky's CS2 control rig.
- [Source 2 Viewer](https://github.com/ValveResourceFormat/ValveResourceFormat) (MIT), whose command-line converter reads the game files.
- [Valve](https://www.valvesoftware.com/), for Counter-Strike 2 and Source 2. Game assets are not included and remain Valve's.

## Licence

MIT. See [LICENSE](LICENSE).
