---
name: arepy-ui
description: Build, organize, and debug game interfaces with Arepy UI. Use when working with UIManager, Node trees, HUDs, menus, modals, focus, input, localization, animation, or layout performance in Arepy games.
---

# Build interfaces with Arepy UI

## Find the integration point

Check the installed version and import path of `arepy_ui`, the scaling mode, and which code installs the UI. If the project uses AUI markup and ACSS, preserve its templates and bindings. Install one manager per Arepy world and build nodes once the runtime is ready. Pass a factory to defer text and font creation.

```python
from arepy_ui import Button, Node, UIManager

def install_pause_menu(world, request_pause):
    def build():
        pause = Button(
            "Pause", on_click=request_pause, id="hud.pause",
            debug_role="button", debug_label="Toggle pause",
        )
        return Node(id="hud", children=[pause])

    return UIManager.install(world, root=build)
```

`install` registers the manager as a resource and adds the UPDATE and RENDER_UI systems. If the game uses `from_engine` or `from_world`, locate its manual update and render calls before migrating. Check that the installed version supports `debug_role` and `debug_label`. Keep the ID even on versions that lack those fields.

## Organize screens by responsibility

Follow the project's conventions. Introduce these boundaries when views, state, and animations start changing independently.

```text
ui/
  screen.py
  system.py
  theme.py
  i18n/
  widgets/item_icon.py
  inventory/
    hud.py
    state.py
    motion.py
  pause_menu/
    hud.py
    options.py
tests/ui/
  test_inventory_input.py
  test_pause_restore.py
```

- Use `screen.py` to compose layers and choose the active panel. Use `system.py` to adapt ECS data and dispatch commands. Views receive values and report user actions. Keep inventory, rewards, and other gameplay rules in the game domain so rebuilding a screen preserves the session.
- A small view can live in one file. Extract shared behavior into `widgets/` when multiple screens use it. Centralize shared colors, typography, dimensions, and motion settings.
- Use names like `InventoryHUD`, `InventoryState`, `build_item_row`, `request_close`, and `is_open` to distinguish a view, its data, a builder, an action, and a state flag. Keep session data outside the node tree when it must survive a language change.
- Assign stable IDs such as `inventory.item.<stable_id>.equip`. Include the panel's scope when multiple instances can coexist. Avoid coordinates, translated text, indices in reorderable lists, and private data. Diagnostics export labels verbatim.
- When replacing a tree, preserve the relevant tab, selection, and scroll position. Clear focus, cancel timers and effects owned by the old tree, reconnect the manager, and restore focus where appropriate. Test changing the language while the menu is open.

## Handle layout, input, and updates

1. Use relative sizes or flex to distribute space and pixels for elements that need precise grid alignment. Reserve absolute positioning for overlays. Test small windows, wide aspect ratios, long strings, and large font scales.
2. Keep the tree across frames and update individual properties such as `text_node.text` when data changes. Call `node.mark_dirty()` when a custom node's dimensions change. Avoid forcing a full layout for a color change.
3. Children draw in order and receive input in reverse order. Set `pickable = False` on decorative elements to let clicks pass through. Use `manager.show_modal`, `close_modal`, `request_focus`, and `clear_focus` as the screen opens, changes, and closes.
4. Handle input blocking separately from pausing the simulation. The manager updates `manager.is_input_captured` during UPDATE. An earlier INPUT system may see the previous frame's state. If a gameplay action depends on the current click, process it after the manager updates and check for open or transitioning menus.
5. For custom drawing, use `Canvas` with its computed rectangle. Prepare static icons once. Avoid creating a texture every frame and release owned resources when leaving the world. Measure rendering and layout separately.

When render textures are available, `Canvas(cache=True, ...)` runs its drawing callback in local coordinates and reuses the resulting texture. The background and children still render independently. Return an immutable key from `cache_key` or call `invalidate()` when drawing data changes. Call `release_cache()` when removing a cached node manually. Avoid caching inside a clipped pass or while drawing to another render texture.

## Diagnose interaction problems

Inspect `manager.debug_snapshot(max_nodes=256)`. On supported engines, the same report appears in `world.debug_snapshot()["providers"]["ui"]`. Check `truncated` before concluding that a control is missing. Look for `UI_DUPLICATE_ID` in `issues` and compare the reported paths, including modal paths.

The report gives layout coordinates before scrolling and scaling. `clickable` indicates that a callback exists. Check ancestor visibility, layer order, clipping, focus, and input capture when a button fails to respond. Use the debug overlay to inspect visual bounds.

When profiling is available, inspect `ui.layout`, the UI update system, and RENDER_UI. Check that an idle screen skips unnecessary layout work. Verify that opening and closing a modal leaves controls behind it untouched, selection survives a rebuild, and returning to a scene keeps callbacks from firing twice.
