from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Protocol, TypeAlias, cast

from arepy import TextureFilter
from arepy.asset_store.asset_store import AssetStore
from arepy.ecs.systems import SystemPipeline
from arepy.engine.audio import AudioDevice
from arepy.engine.display import Display
from arepy.engine.input import Input, Key
from arepy.engine.renderer.renderer_2d import Renderer2D
from arepy.engine.time import Time

from .components.button import Button
from .components.canvas import Canvas
from .components.scroll import ScrollView
from .config import ResizeMode, ScaleTransform, UIConfig, calculate_scale_transform
from .core.animation import Animator
from .core.fonts import get_font_manager
from .core.node import Node
from .core.timers import Timer, Timers
from .core.types import Color, CursorType, Vector2
from .debug import UIDebugger
from .runtime import MouseButton, configure_runtime, get_runtime

if TYPE_CHECKING:
    from arepy import ArepyEngine

    from .components.drag import Draggable

# Global list for overlay renders (dropdowns, tooltips, etc)
_overlay_renders: List[Callable[[], None]] = []


class TimeLike(Protocol):
    delta_seconds: float


RootNodeInput: TypeAlias = Node | Callable[[], Node]


def register_overlay(render_fn: Callable[[], None]):
    """Register a function to be called during overlay render pass."""
    _overlay_renders.append(render_fn)


def clear_overlays():
    """Clear all registered overlays."""
    _overlay_renders.clear()


def _world_update_system(ui_manager: "UIManager", time: Time, input: Input) -> None:
    """Update system registered by UIManager.install()."""
    ui_manager.update_system(time, input)


def _world_render_system(ui_manager: "UIManager") -> None:
    """Render system registered by UIManager.install()."""
    ui_manager.render_system()


class UIManager:
    """Main UI manager that handles layout, input, and rendering."""

    def __init__(self, config: Optional[UIConfig] = None):
        self.root: Optional[Node] = None
        self._profiler = None
        self.animator = Animator()
        self.timers = Timers()
        self.config = config or UIConfig()

        runtime = get_runtime()
        width, height = runtime.display.get_window_size()

        # Store initial size as reference if not specified
        if self.config.reference_width is None:
            self.config.reference_width = width
        if self.config.reference_height is None:
            self.config.reference_height = height

        self.screen_width = width
        self.screen_height = height
        self.is_dirty = True
        self._dirty_layout_root: Optional[Node] = None
        self.is_input_captured = False

        # Scale transform for non-responsive modes
        self.scale_transform = ScaleTransform()

        # Debounce timer
        self._resize_timer: Optional[Timer] = None

        # Cursor management
        self._current_cursor = CursorType.DEFAULT
        self._hovered_node: Optional[Node] = None
        self._drag_source: Optional["Draggable"] = None

        # Tooltip system
        self._tooltip_text: Optional[str] = None
        self._tooltip_delay = 0.5  # seconds before showing
        self._tooltip_timer_handle: Optional[Timer] = None
        self._tooltip_visible = False
        self._tooltip_pos = Vector2(0, 0)

        # Modal/Overlay system
        self._modals: List[Node] = []
        self._modal_backdrop_color = Color(0, 0, 0, 150)

        # Focus management for inputs
        self._focused_node: Optional[Node] = None

        # Stencil initialization flag
        self._stencil_initialized = False

        # Font scaling (multiplier applied to font sizes)
        # This value is used by `set_font_scale` to scale nodes that expose a `font_size`.
        self._font_scale: float = 1.0

        # Integrated debugger
        self.debugger = UIDebugger()
        self.debugger.enabled = self.config.debug_enabled
        self._sync_debugger_hotkey_labels()

    @classmethod
    def from_engine(
        cls, engine: "ArepyEngine", config: Optional[UIConfig] = None
    ) -> "UIManager":
        """
        Create a UIManager from an ArepyEngine instance.

        This is the recommended way to initialize arepy-ui as it automatically
        configures the runtime with all necessary engine components.

        Args:
            engine: The ArepyEngine instance
            config: Optional UI configuration

        Returns:
            A configured UIManager instance

        Example:
            ui_manager = UIManager.from_engine(game)
            ui_manager.set_root(create_ui())

        For world-based setups, prefer UIManager.install(world, ...) so the
        manager is configured, registered as a world resource, and hooked into
        the update/render pipelines in one call.
        """
        # Configure the runtime with engine components
        configure_runtime(
            renderer=engine.renderer_2d,
            input=engine.input,
            display=engine.display,
            asset_store=engine.get_asset_store(),
            audio_device=engine.audio_device,
        )

        return cls(config=config)

    @classmethod
    def from_world(
        cls, world: Any, config: Optional[UIConfig] = None
    ) -> "UIManager":
        """Create a UIManager from an arepy World and configure runtime services."""
        try:
            renderer = world.get_resource(Renderer2D)
            input_device = world.get_resource(Input)
            display = world.get_resource(Display)
        except KeyError as exc:
            raise RuntimeError(
                "UIManager.from_world() requires a World created by ArepyEngine with Renderer2D, Input, and Display resources."
            ) from exc

        try:
            asset_store = world.get_resource(AssetStore)
        except KeyError:
            asset_store = None

        try:
            audio_device = world.get_resource(AudioDevice)
        except KeyError:
            audio_device = None

        configure_runtime(
            renderer=renderer,
            input=input_device,
            display=display,
            asset_store=asset_store,
            audio_device=audio_device,
        )
        return cls(config=config)

    @classmethod
    def install(
        cls,
        world: Any,
        root: Optional[RootNodeInput] = None,
        config: Optional[UIConfig] = None,
    ) -> "UIManager":
        """Create, register, and hook a UIManager into a world's UI pipelines."""
        manager = cls.from_world(world, config=config)
        world.add_resource(manager)

        if root is not None:
            resolved_root = root if isinstance(root, Node) else root()
            manager.set_root(resolved_root)

        world.add_system(SystemPipeline.UPDATE, _world_update_system)
        world.add_system(SystemPipeline.RENDER_UI, _world_render_system)
        if hasattr(world, "on_shutdown"):
            world.on_shutdown(manager.release_caches)
        register = getattr(world, "register_debug_provider", None)
        if register is not None:
            register("ui", manager.debug_snapshot)
            manager._profiler = getattr(world.get_registry(), "profiler", None)
        return manager

    def _ensure_stencil(self):
        """Initialize stencil buffer if not already done."""
        if self._stencil_initialized:
            return
        runtime = get_runtime()
        if not runtime.renderer.is_stencil_available():
            runtime.renderer.init_stencil()
        self._stencil_initialized = True

    def set_font_texture_filter(self, texture_filter: TextureFilter) -> None:
        """
        Set the texture filter used for font textures at runtime.

        This uses the UIConfig API to update the configured value and then
        delegates to the FontManager to apply the change to already-loaded fonts.
        Accepts a non-optional TextureFilter (UIConfig expects a concrete value).
        """
        # Update UIConfig using its setter which notifies listeners
        try:
            self.config.set_font_texture_filter(texture_filter)
        except Exception:
            # If config update fails for any reason, still attempt to apply it
            pass

        # Apply to font manager directly as well to ensure immediate effect
        try:
            get_font_manager().set_texture_filter(texture_filter)
        except Exception:
            # Swallow exceptions to avoid disrupting runtime
            pass

    def set_font_scale(self, scale: float) -> None:
        """
        Set the global font scale multiplier and apply it to all nodes that expose a `font_size`.

        Behavior:
        - `scale` must be > 0. Values < 0 are ignored.
        - The first time a node with `font_size` is scaled, its original size is stored
          in `_aui_base_font_size` so subsequent scale changes are applied relative
          to the original size (avoids compounding).
        - This attempts to call `_update_size()` on nodes that expose it (e.g., `Text`)
          and marks nodes dirty to trigger layout recalculation.
        """
        if scale <= 0:
            return

        self._font_scale = scale
        if self.root:
            try:
                self._apply_font_scale_to_node(self.root)
                self.mark_dirty()
            except Exception:
                # Avoid raising from a single node failure
                pass

    def _apply_font_scale_to_node(self, node: Node) -> None:
        """Recursively apply the current font scale to nodes with a `font_size` attribute."""
        # If a node has a font_size attribute, scale it relative to its stored base size.
        dynamic_node = cast(Any, node)
        try:
            font_size = dynamic_node.font_size
        except AttributeError:
            font_size = None

        if font_size is not None:
            # Store base size if not present
            try:
                base_val = dynamic_node._aui_base_font_size
            except AttributeError:
                try:
                    base_val = float(font_size)
                except Exception:
                    # Fallback to raw value if conversion fails
                    base_val = font_size
                try:
                    dynamic_node._aui_base_font_size = base_val
                except Exception:
                    pass

            # Apply scale
            try:
                dynamic_node.font_size = base_val * self._font_scale
            except Exception:
                # Ignore errors setting font size for safety
                pass

            # Invalidate cached metrics if present
            try:
                dynamic_node._cached_metrics = None
            except Exception:
                pass

            # Allow node to update internal sizing if it has that hook
            try:
                update_size = dynamic_node._update_size
            except AttributeError:
                update_size = None
            if callable(update_size):
                try:
                    update_size()
                except Exception:
                    pass

            try:
                node.mark_dirty()
            except Exception:
                pass

        # Recurse into children
        for child in node.children:
            try:
                self._apply_font_scale_to_node(child)
            except Exception:
                # Continue despite failures on particular children
                pass

    def get_debugger(self) -> UIDebugger:
        """Return the integrated UI debugger instance."""
        return self.debugger

    def enable_debug_overlay(self, enabled: bool = True) -> None:
        self.debugger.enabled = enabled
        self.config.debug_enabled = enabled

    def toggle_debug_overlay(self) -> None:
        self.debugger.toggle()
        self.config.debug_enabled = self.debugger.enabled

    def set_debug_toggle_key(self, key: Optional[Key]) -> None:
        self.config.debug_toggle_key = key
        self._sync_debugger_hotkey_labels()

    def set_debug_hotkeys(
        self,
        toggle: Optional[Key] = None,
        bounds: Optional[Key] = None,
        padding: Optional[Key] = None,
        tree: Optional[Key] = None,
    ) -> None:
        self.config.debug_toggle_key = toggle
        self.config.debug_bounds_key = bounds
        self.config.debug_padding_key = padding
        self.config.debug_tree_key = tree
        self._sync_debugger_hotkey_labels()

    def _format_debug_key_label(self, key: Optional[Key]) -> str:
        if key is None:
            return "OFF"
        try:
            return key.name
        except AttributeError:
            return "OFF"

    def _sync_debugger_hotkey_labels(self) -> None:
        self.debugger.set_hotkey_labels(
            toggle=self._format_debug_key_label(self.config.debug_toggle_key),
            bounds=self._format_debug_key_label(self.config.debug_bounds_key),
            padding=self._format_debug_key_label(self.config.debug_padding_key),
            tree=self._format_debug_key_label(self.config.debug_tree_key),
        )

    def _handle_debug_shortcuts(self, runtime) -> None:
        toggle_key = self.config.debug_toggle_key
        if toggle_key is not None and runtime.input.is_key_pressed(toggle_key):
            self.toggle_debug_overlay()

        if not self.debugger.enabled:
            return

        bounds_key = self.config.debug_bounds_key
        if bounds_key is not None and runtime.input.is_key_pressed(bounds_key):
            self.debugger.toggle_bounds()

        padding_key = self.config.debug_padding_key
        if padding_key is not None and runtime.input.is_key_pressed(padding_key):
            self.debugger.toggle_padding()

        tree_key = self.config.debug_tree_key
        if tree_key is not None and runtime.input.is_key_pressed(tree_key):
            self.debugger.toggle_tree()

    @staticmethod
    def _release_tree(node: Node) -> None:
        stack = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, (Button, Canvas)):
                current.release_cache()
            stack.extend(current.children)

    def release_caches(self) -> None:
        """Free cached surfaces before leaving the graphics context."""
        self.cancel_drag()
        if self.root is not None:
            self._release_tree(self.root)
        for modal in self._modals:
            self._release_tree(modal)

    def cancel_drag(self) -> None:
        """Release a pending press or active drag owned by this manager."""
        if self._drag_source is not None:
            self._drag_source.cancel_drag()

    def set_root(self, node: Node):
        if self.root is not None and self.root is not node:
            self.cancel_drag()
            self._release_tree(self.root)
        self.root = node
        self.is_dirty = True
        self._dirty_layout_root = node
        if self.root:
            self._propagate_manager(self.root)
            # Calculate layout immediately to avoid 1-frame glitch
            self._recalculate_layout()

    def update_system(self, time: TimeLike, input: Input) -> None:
        """World system adapter that updates the UI manager from injected resources."""
        self.update(time.delta_seconds, wheel_scroll=input.get_mouse_wheel_delta())

    def render_system(self) -> None:
        """World system adapter that renders the current UI tree."""
        self.render()

    def _propagate_manager(self, node: Node):
        """Recursively set manager reference on all nodes."""
        node._manager = self
        for child in node.children:
            self._propagate_manager(child)

    def request_focus(self, node: Node) -> bool:
        """Request focus for a node. Returns True if focus was granted."""
        if self._focused_node is node:
            return True

        # Blur the previously focused node
        if self._focused_node is not None:
            if hasattr(self._focused_node, "_on_blur"):
                self._focused_node._on_blur()  # type: ignore

        # Focus the new node
        self._focused_node = node
        return True

    def release_focus(self, node: Node):
        """Release focus from a node."""
        if self._focused_node is node:
            self._focused_node = None

    def get_focused_node(self) -> Optional[Node]:
        """Get the currently focused node."""
        return self._focused_node

    def clear_focus(self):
        """Clear focus from any focused node."""
        if self._focused_node is not None:
            if hasattr(self._focused_node, "_on_blur"):
                self._focused_node._on_blur()  # type: ignore
            self._focused_node = None

    def mark_dirty(self):
        self.is_dirty = True
        self._dirty_layout_root = self.root

    def _find_common_ancestor(self, first: Node, second: Node) -> Optional[Node]:
        ancestors = set()
        current: Optional[Node] = first
        while current is not None:
            ancestors.add(current)
            current = current.parent

        current = second
        while current is not None:
            if current in ancestors:
                return current
            current = current.parent
        return None

    def mark_dirty_node(self, node: Optional[Node]):
        self.is_dirty = True

        if self.root is None:
            self._dirty_layout_root = None
            return

        if node is None:
            self._dirty_layout_root = self.root
            return

        if self._dirty_layout_root is None:
            self._dirty_layout_root = node
            return

        current_root = self._dirty_layout_root
        if current_root is self.root or node is self.root:
            self._dirty_layout_root = self.root
        elif current_root.is_ancestor_of(node):
            return
        elif node.is_ancestor_of(current_root):
            self._dirty_layout_root = node
        else:
            self._dirty_layout_root = (
                self._find_common_ancestor(current_root, node) or self.root
            )

    def update(self, dt: float, wheel_scroll: float = 0.0):
        # Clear overlays from previous frame
        clear_overlays()

        # Update animations
        self.animator.update(dt)

        # Handle Input
        runtime = get_runtime()
        if not runtime.display.is_window_focused():
            # Keep layout and timers alive, but never dispatch a background
            # click, a modal dismissal or a shortcut from another window.
            self.is_input_captured = self._drag_source is not None
            self.cancel_drag()
            self._hovered_node = None
            self._update_tooltip(self._tooltip_pos)
            self._sync_window_size(runtime)
            self.timers.update(dt)
            self._flush_layout()
            return
        self._handle_debug_shortcuts(runtime)
        # A captured pointer can move and release on a resize event. Resolve
        # the new grid and scale before hit testing that sample.
        tracking = self._drag_source is not None
        if tracking:
            self._sync_window_size(runtime, immediate=True)
            self._flush_layout()

        # Get mouse position, converting from screen to UI coords if needed
        raw_mx, raw_my = runtime.input.get_mouse_position()

        # Transform mouse position for scaled modes
        if self.config.resize_mode != ResizeMode.RESPONSIVE:
            mx, my = self.scale_transform.inverse_point(raw_mx, raw_my)
        else:
            mx, my = raw_mx, raw_my

        mouse_pos = Vector2(mx, my)
        is_click = runtime.input.is_mouse_button_pressed(MouseButton.LEFT)

        self.is_input_captured = False

        # Handle modal input first (modals block input to main UI)
        if self._drag_source is not None:
            active = self._modals[-1] if self._modals else self.root
            if active is None:
                self.cancel_drag()
            else:
                self._drag_source._track_press(mouse_pos, active, wheel_scroll)
            self.is_input_captured = True
            if self._drag_source is None:
                self._hovered_node = self._find_node_with_cursor(active, mx, my)
                self._apply_cursor()
        elif self._modals:
            topmost_modal = self._modals[-1]

            # Check if click is inside the modal bounds
            is_inside_modal = (
                topmost_modal.computed_x
                <= mx
                <= topmost_modal.computed_x + topmost_modal.computed_width
                and topmost_modal.computed_y
                <= my
                <= topmost_modal.computed_y + topmost_modal.computed_height
            )

            consumed = topmost_modal.handle_input(mouse_pos, is_click, wheel_scroll)
            self.is_input_captured = consumed or is_inside_modal

            # Check if clicked outside modal (on backdrop) to close it
            if is_click and not is_inside_modal:
                dynamic_modal = cast(Any, topmost_modal)
                try:
                    close_on_backdrop = dynamic_modal._close_on_backdrop
                except AttributeError:
                    close_on_backdrop = True
                if close_on_backdrop:
                    self.close_modal(topmost_modal)

            # Update cursor for modal content
            self._hovered_node = self._find_node_with_cursor(topmost_modal, mx, my)
            self._apply_cursor()
        elif self.root and self.root.style.visible:
            # Track if a focusable element captured the click
            focused_before = self._focused_node

            consumed = self.root.handle_input(mouse_pos, is_click, wheel_scroll)
            if consumed:
                self.is_input_captured = True

            # If user clicked but focus didn't change to a new focusable element,
            # clear focus (like clicking on empty space in a browser)
            if (
                is_click
                and self._focused_node is focused_before
                and focused_before is not None
            ):
                # Check if the click was outside the focused element
                if focused_before is not None:
                    outside_focused = not (
                        focused_before.computed_x
                        <= mx
                        <= focused_before.computed_x + focused_before.computed_width
                        and focused_before.computed_y
                        <= my
                        <= focused_before.computed_y + focused_before.computed_height
                    )
                    if outside_focused:
                        self.clear_focus()

            # Update cursor based on hovered node
            self._update_cursor(mouse_pos)

        # Update tooltip
        self._update_tooltip(mouse_pos)

        if not tracking:
            self._sync_window_size(runtime)
        self.timers.update(dt)
        self._flush_layout()

    def _sync_window_size(self, runtime, *, immediate: bool = False) -> None:
        current_w, current_h = runtime.display.get_window_size()

        # Only trigger resize when size actually changes
        # Note: is_window_resized() may return True every frame in some cases,
        # so we rely on actual size comparison
        size_changed = current_w != self.screen_width or current_h != self.screen_height

        if size_changed:
            self.screen_width = current_w
            self.screen_height = current_h

            # Call resize callback if set
            if self.config.on_resize:
                self.config.on_resize(current_w, current_h)

            # Handle debounce
            if not immediate and self.config.layout_debounce_ms > 0:
                self._schedule_resize_debounce()
            else:
                self._cancel_resize_timer()
                self._handle_resize()

    def _flush_layout(self) -> None:
        if self.is_dirty and self.root is not None and not self._has_pending_resize():
            self._recalculate_layout()

    def _has_pending_resize(self) -> bool:
        return self._resize_timer is not None and self._resize_timer.active

    def _cancel_resize_timer(self) -> None:
        if self._resize_timer is None:
            return
        self._resize_timer.cancel()
        self._resize_timer = None

    def _schedule_resize_debounce(self) -> None:
        self._cancel_resize_timer()
        delay = self.config.layout_debounce_ms / 1000.0
        self._resize_timer = self.timers.after(delay, self._flush_debounced_resize)

    def _flush_debounced_resize(self) -> None:
        self._resize_timer = None
        self._handle_resize()

    def _handle_resize(self):
        """Handle window resize based on config mode."""
        for modal in self._modals:
            self._layout_modal(modal)
        if self.config.resize_mode == ResizeMode.RESPONSIVE:
            # Responsive: just recalculate layout with new size
            self.is_dirty = True
            self._dirty_layout_root = self.root
        else:
            # Scale modes: calculate transform
            self.scale_transform = calculate_scale_transform(
                self.config,
                self.config.reference_width or self.screen_width,
                self.config.reference_height or self.screen_height,
                self.screen_width,
                self.screen_height,
            )
            # For FIXED mode, we don't need to recalculate layout
            if self.config.resize_mode != ResizeMode.FIXED:
                self.is_dirty = True
                self._dirty_layout_root = self.root

    def _recalculate_layout(self):
        """Recalculate UI layout."""
        if self._profiler is not None and self._profiler.enabled:
            with self._profiler.scope("ui.layout"):
                self._layout_tree()
        else:
            self._layout_tree()

    def _layout_tree(self):
        if not self.root:
            return

        # Call before callback
        if self.config.on_before_layout:
            self.config.on_before_layout()

        # Determine layout size based on mode
        if self.config.resize_mode == ResizeMode.RESPONSIVE:
            layout_w = float(self.screen_width)
            layout_h = float(self.screen_height)
        else:
            # Use reference resolution for scaled modes
            layout_w = float(self.config.reference_width or self.screen_width)
            layout_h = float(self.config.reference_height or self.screen_height)

        layout_root = self._dirty_layout_root or self.root
        if layout_root is self.root:
            self.root.calculate_layout(0, 0, layout_w, layout_h)
        else:
            layout_request = layout_root._last_layout_request
            if layout_request is None:
                self.root.calculate_layout(0, 0, layout_w, layout_h)
            else:
                layout_root.calculate_layout(*layout_request)

        self.is_dirty = False
        self._dirty_layout_root = None

        # Call after callback
        if self.config.on_after_layout:
            self.config.on_after_layout()

    def render(self):
        """Render the UI tree."""
        if not self.root:
            return

        # Later game systems can reveal a hidden subtree after update().
        # Resolve its bounds before the first paint without replaying input.
        self._flush_layout()

        # Ensure stencil is initialized for components that need it (e.g., Image with border_radius)
        self._ensure_stencil()

        # Render the UI tree
        # Note: SCALE_FIT/SCALE_FILL modes transform mouse coordinates but not render.
        # For proper scaled rendering, use RESPONSIVE mode which recalculates layout.
        self.root.render()

        # Render overlays on top of everything
        for overlay_fn in _overlay_renders:
            overlay_fn()

        # Render modals
        self._render_modals()
        if self._modals and self._drag_source is not None:
            self._drag_source._render_if_dragging()

        # Render tooltip (always on top)
        self._render_tooltip()

        # Render debugger overlay last
        self.debugger.render(self.root)

    def debug_snapshot(self, *, max_nodes: int = 256) -> dict[str, object]:
        """Return JSON-ready layout and input state, excluding user text and callbacks."""
        if max_nodes < 0:
            raise ValueError("max_nodes must be non-negative")

        def children(nodes: list[Node], parent: str):
            for i, child in enumerate(nodes):
                yield child, f"{parent}/{i}"

        # Iterate siblings lazily so even a very wide tree respects the limit.
        nodes = []
        id_paths: dict[str, list[str]] = {}
        stack: list[Iterator[tuple[Node, str]]] = [children(self._modals, "modal")]
        if self.root is not None:
            stack.append(iter([(self.root, "root")]))
        while stack:
            item = next(stack[-1], None)
            if item is None:
                stack.pop()
                continue
            if len(nodes) == max_nodes:
                break
            node, path = item
            if node.id:
                id_paths.setdefault(node.id, []).append(path)
            nodes.append(
                {
                    "path": path,
                    "id": node.id,
                    "type": type(node).__name__,
                    "role": node.debug_role,
                    "label": node.debug_label,
                    "pickable": node.pickable,
                    "clickable": node.on_click is not None,
                    "rect": [
                        node.computed_x,
                        node.computed_y,
                        node.computed_width,
                        node.computed_height,
                    ],
                    "visible": node.style.visible,
                    "focused": node is self._focused_node,
                    "hovered": node.is_hovered,
                    "dirty_root": node is self._dirty_layout_root,
                    "scroll_y": node.scroll_y if isinstance(node, ScrollView) else None,
                }
            )
            if node.children:
                stack.append(children(node.children, path))

        return {
            "schema": "arepy.ui.v1",
            "screen": [self.screen_width, self.screen_height],
            "dirty": self.is_dirty,
            "resize_pending": self._has_pending_resize(),
            "input_captured": self.is_input_captured,
            "modals": len(self._modals),
            "animations": len(self.animator),
            "timers": len(self.timers),
            "nodes": nodes,
            "issues": [
                {"code": "UI_DUPLICATE_ID", "id": key, "paths": paths}
                for key, paths in id_paths.items() if len(paths) > 1
            ],
            "truncated": bool(stack),
        }

    def get_reference_size(self) -> tuple[int, int]:
        """Get the reference resolution used for layout."""
        return (
            self.config.reference_width or self.screen_width,
            self.config.reference_height or self.screen_height,
        )

    def get_current_size(self) -> tuple[int, int]:
        """Get the current window size."""
        return (self.screen_width, self.screen_height)

    def get_scale_transform(self) -> ScaleTransform:
        """Get the current scale transform (for non-responsive modes)."""
        return self.scale_transform

    def _update_cursor(self, mouse_pos: Vector2):
        """Update cursor based on hovered node."""
        # Find the topmost node under mouse that has a cursor set
        self._hovered_node = self._find_node_with_cursor(
            self.root, mouse_pos.x, mouse_pos.y
        )
        self._apply_cursor()

    def _apply_cursor(self):
        """Apply the cursor based on the currently hovered node."""
        cursor_to_set = CursorType.DEFAULT

        if self._hovered_node and self._hovered_node.style.cursor is not None:
            cursor_to_set = self._hovered_node.style.cursor

        # Only change cursor if different
        if cursor_to_set != self._current_cursor:
            self._current_cursor = cursor_to_set
            runtime = get_runtime()
            runtime.display.set_mouse_cursor(cursor_to_set)

    def _find_node_with_cursor(
        self, node: Optional[Node], mx: float, my: float
    ) -> Optional[Node]:
        """Find the topmost node under mouse position that has a cursor defined."""
        if not node or not node.style.visible:
            return None

        # Check if mouse is over this node
        in_bounds = (
            node.computed_x <= mx < node.computed_x + node.computed_width
            and node.computed_y <= my < node.computed_y + node.computed_height
        )

        if not in_bounds:
            return None

        # Adjust mouse coords for ScrollView children
        child_mx, child_my = mx, my

        if isinstance(node, ScrollView):
            child_my = my - node.scroll_y

        # Check children first (they're on top)
        for child in reversed(node.children):
            result = self._find_node_with_cursor(child, child_mx, child_my)
            if result and result.style.cursor is not None:
                return result

        # A button supplies a hand cursor by default, even with picking off.
        # Preserve explicitly styled cursor-only nodes and independent children.
        if node.pickable or (node.style.cursor is not None and not isinstance(node, Button)):
            return node

        return None

    # ==================== MODAL SYSTEM ====================

    def show_modal(
        self, modal: Node, backdrop: bool = True, close_on_backdrop: bool = True
    ):
        """
        Show a modal/overlay on top of everything.

        Args:
            modal: The node to show as modal
            backdrop: Whether to show a dark backdrop behind
            close_on_backdrop: Whether clicking the backdrop closes the modal
        """
        self.cancel_drag()
        modal._is_modal = True  # type: ignore
        modal._has_backdrop = backdrop  # type: ignore
        modal._close_on_backdrop = close_on_backdrop  # type: ignore
        self._propagate_manager(modal)
        self._modals.append(modal)
        self._layout_modal(modal)

    def _layout_modal(self, modal: Node) -> None:
        # First pass: calculate modal's intrinsic size
        modal.calculate_layout(
            0, 0, float(self.screen_width), float(self.screen_height)
        )

        # Second pass: center the modal
        modal_width = modal.computed_width
        modal_height = modal.computed_height
        center_x = (self.screen_width - modal_width) / 2
        center_y = (self.screen_height - modal_height) / 2

        # Recalculate with centered position
        modal.calculate_layout(center_x, center_y, modal_width, modal_height)

    def close_modal(self, modal: Optional[Node] = None):
        """
        Close a modal. If no modal specified, closes the topmost.

        Args:
            modal: Specific modal to close, or None for topmost
        """
        if modal and modal in self._modals:
            if modal is self._modals[-1]:
                self.cancel_drag()
            self._modals.remove(modal)
            self._release_tree(modal)
        elif modal is None and self._modals:
            self.cancel_drag()
            self._release_tree(self._modals.pop())

    def close_all_modals(self):
        """Close all open modals."""
        if self._modals:
            self.cancel_drag()
        for modal in self._modals:
            self._release_tree(modal)
        self._modals.clear()

    @property
    def has_modal(self) -> bool:
        """Check if any modal is open."""
        return len(self._modals) > 0

    # ==================== TOOLTIP SYSTEM ====================

    def set_tooltip_delay(self, delay: float):
        """Set the delay before tooltips appear (in seconds)."""
        if delay < 0.0:
            raise ValueError("Tooltip delay must be >= 0.")
        self._tooltip_delay = delay

    def _cancel_tooltip_timer(self) -> None:
        if self._tooltip_timer_handle is None:
            return
        self._tooltip_timer_handle.cancel()
        self._tooltip_timer_handle = None

    def _show_tooltip(self, tooltip: str) -> None:
        self._tooltip_timer_handle = None
        if self._tooltip_text == tooltip:
            self._tooltip_visible = True

    def _update_tooltip(self, mouse_pos: Vector2):
        """Update tooltip state based on hovered node."""
        tooltip = None
        if self._hovered_node:
            hovered_node = cast(Any, self._hovered_node)
            try:
                tooltip = hovered_node.tooltip
            except AttributeError:
                tooltip = None

        if tooltip:
            self._tooltip_pos = mouse_pos
            if tooltip != self._tooltip_text:
                self._tooltip_text = tooltip
                self._tooltip_visible = False
                self._cancel_tooltip_timer()
                if self._tooltip_delay == 0.0:
                    self._show_tooltip(tooltip)
                else:
                    self._tooltip_timer_handle = self.timers.after(
                        self._tooltip_delay,
                        lambda tooltip_text=tooltip: self._show_tooltip(tooltip_text),
                    )
        else:
            self._cancel_tooltip_timer()
            self._tooltip_text = None
            self._tooltip_visible = False

    def _render_tooltip(self):
        """Render the current tooltip if visible."""
        if not self._tooltip_visible or not self._tooltip_text:
            return

        runtime = get_runtime()
        from arepy.engine.renderer import Rect

        # Measure text
        font_size = 12
        padding = 8
        text_width = runtime.renderer.measure_text(self._tooltip_text, font_size)

        # Position tooltip near mouse, but keep on screen
        x = self._tooltip_pos.x + 15
        y = self._tooltip_pos.y + 15
        width = text_width + padding * 2
        height = font_size + padding * 2

        # Keep on screen
        if x + width > self.screen_width:
            x = self.screen_width - width - 5
        if y + height > self.screen_height:
            y = self._tooltip_pos.y - height - 5

        # Draw background
        bg_rect = Rect(x, y, int(width), int(height))
        runtime.renderer.draw_rectangle_rounded(bg_rect, 0.3, 8, Color(30, 30, 30, 240))

        # Draw text
        runtime.renderer.draw_text(
            self._tooltip_text,
            (int(x + padding), int(y + padding)),
            font_size,
            Color(255, 255, 255, 255),
        )

    def _render_modals(self):
        """Render all open modals."""
        from arepy.engine.renderer import Rect

        runtime = get_runtime()

        for modal in self._modals:
            # Draw backdrop
            dynamic_modal = cast(Any, modal)
            try:
                has_backdrop = dynamic_modal._has_backdrop
            except AttributeError:
                has_backdrop = True
            if has_backdrop:
                backdrop_rect = Rect(0, 0, self.screen_width, self.screen_height)
                runtime.renderer.draw_rectangle(
                    backdrop_rect,
                    self._modal_backdrop_color,
                )

            # Render modal
            modal.render()
