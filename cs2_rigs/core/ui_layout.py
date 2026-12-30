"""Pure-Python workspace layout and context-routing rules for the CS2 Rigs N-panel.

Zero Blender / mathutils / numpy imports so every tab rule and jump target is
unit-testable in plain pytest.
"""

from __future__ import annotations

TAB_CHARACTER = "CHARACTER"
TAB_ANIMATE = "ANIMATE"
TAB_FX = "FX"
TAB_WORLD = "WORLD"

TAB_ORDER: tuple[str, ...] = (
    TAB_CHARACTER,
    TAB_ANIMATE,
    TAB_FX,
    TAB_WORLD,
)

# Blender EnumProperty 5-tuples: (identifier, short_label, description, icon, number).
# Short labels keep the 4-pill workspace bar crisp even at narrow 250 px N-panel widths.
TAB_ITEMS: tuple[tuple[str, str, str, str, int], ...] = (
    (
        TAB_CHARACTER,
        "Character",
        "Agents, weapons, finishes, stickers, attachments, gloves and loadouts",
        "USER",
        0,
    ),
    (
        TAB_ANIMATE,
        "Animate",
        "Animation clips, NLA chaining, full-body & first-person pose controls and POV camera",
        "ACTION",
        1,
    ),
    (
        TAB_FX,
        "FX",
        "Weapon combat VFX, utility grenades, weather, Studio kit and CS2 HDRIs",
        "SHADERFX",
        2,
    ),
    (
        TAB_WORLD,
        "World",
        "CS2 maps, live environments, lightmaps, per-lamp controls, cropping, props and World Props",
        "WORLD",
        3,
    ),
)

TAB_TITLES: dict[str, str] = {
    TAB_CHARACTER: "Character",
    TAB_ANIMATE: "Animate",
    TAB_FX: "FX & Studio",
    TAB_WORLD: "World",
}

TAB_SECTIONS: dict[str, tuple[str, ...]] = {
    TAB_CHARACTER: ("agent", "weapon", "loadouts", "stickers", "attachments", "gloves"),
    TAB_ANIMATE: ("animation", "pov", "pose", "weapon_parts"),
    TAB_FX: ("combat_vfx", "world_fx", "studio"),
    TAB_WORLD: ("map", "props"),
}

# Classic stacked order used when "Show All" is enabled.
CLASSIC_SECTIONS: tuple[str, ...] = (
    "agent",
    "weapon",
    "loadouts",
    "stickers",
    "attachments",
    "combat_vfx",
    "gloves",
    "animation",
    "pov",
    "pose",
    "props",
    "world_fx",
    "map",
    "studio",
    "tools",
)

_CHARACTER_KINDS = frozenset({"agent", "fp_arms", "weapon", "holstered"})
_FX_KINDS = frozenset({"utility_fx", "weather"})
_WORLD_KINDS = frozenset({"world_prop", "prop", "map_lamp"})


def visible_sections(
    tab: str,
    *,
    show_all: bool = False,
    show_tools: bool = False,
) -> tuple[str, ...]:
    """Return the ordered section keys that should be drawn for the current UI state."""
    if show_all:
        return CLASSIC_SECTIONS
    sections = TAB_SECTIONS.get(tab, TAB_SECTIONS[TAB_CHARACTER])
    if show_tools:
        return (*sections, "tools")
    return sections


def context_jump_target(
    active_tab: str,
    *,
    show_all: bool,
    selection_kind: str,
    selection_label: str = "",
) -> tuple[str, str, str] | None:
    """Suggest a one-click workspace switch when the active selection belongs elsewhere.

    Returns ``(target_tab, button_label, tab_title)`` or ``None`` when no jump
    banner should be shown.
    """
    _ = selection_label
    if show_all or not selection_kind or selection_kind == "none":
        return None
    if selection_kind in _FX_KINDS:
        if active_tab == TAB_FX:
            return None
        return (TAB_FX, "Open FX", TAB_TITLES[TAB_FX])
    if selection_kind in _WORLD_KINDS:
        if active_tab == TAB_WORLD:
            return None
        return (TAB_WORLD, "Open World", TAB_TITLES[TAB_WORLD])
    if selection_kind in _CHARACTER_KINDS:
        if active_tab == TAB_WORLD:
            return (TAB_CHARACTER, "Open Character", TAB_TITLES[TAB_CHARACTER])
        return None
    return None
