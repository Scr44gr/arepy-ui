from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional

from arepy.engine.renderer import Rect
from arepy.math import check_collision_point_rec

from ..core.animation import Animation, Easing
from ..core.node import Node
from ..core.style import Style
from ..core.types import Color, CursorType, FlexDirection, Unit, Vector2
from ..manager import register_overlay
from ..runtime import MouseButton, get_runtime
from .scroll import ScrollView


@dataclass
class DragState:
    is_dragging: bool = False
    source: Optional["Draggable"] = None
    data: Any = None
    start_x: float = 0.0
    start_y: float = 0.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    current_target: Optional["DropZone"] = None


_drag_state = DragState()


def get_drag_state() -> DragState:
    return _drag_state


def is_dragging() -> bool:
    return _drag_state.is_dragging


class Draggable(Node):
    """
    Node that can be dragged.

    Args:
        content: Child node representing the visual content
        data: Arbitrary data passed to the DropZone
        style: Base style for the node
        on_drag_start: Callback when drag starts
        on_drag_end: Callback when drag ends (receives bool and target DropZone)
        drag_cursor: Cursor during drag
        return_on_fail: If True, animates back if not dropped on a DropZone
        drag_threshold: Pixels of movement before starting drag
        drag_opacity: Opacity during drag
        on_drag_cancel: Called instead of on_drag_end for an interrupted gesture
    """

    def __init__(
        self,
        content: Node,
        data: Any = None,
        style: Style | None = None,
        on_drag_start: Callable[[], None] | None = None,
        on_drag_end: Callable[[bool, Optional["DropZone"]], None] | None = None,
        drag_cursor: CursorType = CursorType.RESIZE_ALL,
        return_on_fail: bool = True,
        drag_threshold: float = 5.0,
        drag_opacity: float = 0.85,
        on_drag_cancel: Callable[[], None] | None = None,
        **kwargs,
    ):
        base_style = style or Style(
            width=Unit.auto(),
            height=Unit.auto(),
        )
        if base_style.cursor is None:
            base_style.cursor = CursorType.POINTING_HAND

        super().__init__(style=base_style, **kwargs)

        self.content = content
        self.add_child(content)

        self.data = data
        self.on_drag_start = on_drag_start
        self.on_drag_end = on_drag_end
        self.on_drag_cancel = on_drag_cancel
        self.drag_cursor = drag_cursor
        self.return_on_fail = return_on_fail
        self.drag_threshold = drag_threshold
        self.drag_opacity = drag_opacity

        # Internal state
        self._is_pressed = False
        self._is_being_dragged = False
        self._original_x = 0.0
        self._original_y = 0.0
        self._parent_at_start: tuple[float, float] | None = None
        self._original_opacity = 1.0
        self._return_animation: Animation | None = None
        self._press_start_x = 0.0
        self._press_start_y = 0.0
        self._press_offset: Vector2 | None = None
        self._scroll_offset = 0.0

    def handle_input(
        self, mouse_pos: Vector2, is_click: bool, wheel_scroll: float = 0.0
    ) -> bool:
        if not self.style.visible or not self.pickable:
            self.cancel_drag()
            return False
        if _drag_state.is_dragging and _drag_state.source is not self:
            return False
        if self._is_pressed or self._is_being_dragged:
            return self._track_press(mouse_pos)
        if is_click and self._contains(mouse_pos):
            runtime = get_runtime()
            if not runtime.display.is_window_focused():
                return False
            if self._return_animation is not None:
                self._return_animation.cancel()
                self._return_animation = None
                self.drag_position = self._home_position()
                if not self._contains(mouse_pos):
                    return True
            self._is_pressed = True
            self._press_start_x = mouse_pos.x
            self._press_start_y = mouse_pos.y
            self._press_offset = Vector2(
                mouse_pos.x - self.computed_x, mouse_pos.y - self.computed_y
            )
            if self._manager:
                self._manager._drag_source = self
            if runtime.input.is_mouse_button_released(MouseButton.LEFT):
                self._track_press(mouse_pos)
            return True
        return super().handle_input(mouse_pos, is_click, wheel_scroll)

    def _contains(self, point: Vector2) -> bool:
        return check_collision_point_rec(
            (point.x, point.y),
            Rect(
                self.computed_x,
                self.computed_y,
                int(self.computed_width),
                int(self.computed_height),
            ),
        )

    def _track_press(
        self, mouse_pos: Vector2, root: Node | None = None, wheel: float = 0.0
    ) -> bool:
        """Keep the original click offset even when motion and release share a frame."""
        try:
            if self._is_being_dragged and root is not None and wheel:
                _scroll_during_drag(root, mouse_pos, wheel, self)
            return self._advance_drag(mouse_pos, root)
        except Exception:
            self.cancel_drag()
            raise

    def _advance_drag(self, mouse_pos: Vector2, root: Node | None) -> bool:
        runtime = get_runtime()
        released = runtime.input.is_mouse_button_released(MouseButton.LEFT)
        if not released and not runtime.input.is_mouse_button_down(MouseButton.LEFT):
            self.cancel_drag()
            return True

        local = mouse_pos
        if root is not None:
            # Capture must work outside a scrolling viewport, even if a sibling
            # would normally consume input before this node.
            node = self
            self._scroll_offset = 0.0
            while node is not root and node.style.visible:
                parent = node.parent
                if parent is None or node not in parent.children:
                    self.cancel_drag()
                    return True
                self._scroll_offset += getattr(parent, "scroll_y", 0.0)
                node = parent
            if not node.style.visible or not self.pickable:
                self.cancel_drag()
                return True
            if self._scroll_offset:
                local = Vector2(mouse_pos.x, mouse_pos.y - self._scroll_offset)
        if not self._is_being_dragged:
            distance = max(
                abs(local.x - self._press_start_x), abs(local.y - self._press_start_y)
            )
            if distance <= self.drag_threshold:
                if released:
                    self._release_press()
                    if self.on_click and self._contains(local):
                        self.on_click()
                return True
            self._start_drag(Vector2(self._press_start_x, self._press_start_y))
            if not self._is_being_dragged:
                return True

        self.translate(
            local.x - _drag_state.offset_x - self.computed_x,
            local.y - _drag_state.offset_y - self.computed_y,
        )
        if root is not None:
            target, point = _drop_target(root, mouse_pos, self)
            current = _drag_state.current_target
            if current is not None and current is not target:
                current._leave()
            if target is not None and self._is_being_dragged:
                target._enter(point)
        if self._is_being_dragged:
            if released:
                self._end_drag(local)
            elif self._manager is None or not self._manager.has_modal:
                register_overlay(self._render_if_dragging)
        return True

    def _render_if_dragging(self) -> None:
        if not self._is_being_dragged:
            return
        if self._scroll_offset:
            self.translate(0, self._scroll_offset)
        try:
            self._render_as_overlay()
        finally:
            if self._scroll_offset:
                self.translate(0, -self._scroll_offset)

    def _release_press(self) -> None:
        self._is_pressed = False
        self._press_offset = None
        if self._manager and self._manager._drag_source is self:
            self._manager._drag_source = None

    def cancel_drag(self) -> None:
        """Abort a press or drag without dropping, including pending overlay draws."""
        if not self._is_being_dragged:
            if self._is_pressed:
                self._release_press()
            return
        target = _drag_state.current_target
        self.drag_position = self._home_position()
        self._reset_drag()
        if target is not None:
            target._leave()
        if self.on_drag_cancel:
            self.on_drag_cancel()
        elif self.on_drag_end:
            self.on_drag_end(False, None)

    def _start_drag(self, mouse_pos: Vector2):
        """Start the drag."""
        self._original_x = self.computed_x
        self._original_y = self.computed_y
        self._parent_at_start = (
            (self.parent.computed_x, self.parent.computed_y) if self.parent else None
        )
        self._original_opacity = self.style.opacity
        self._is_being_dragged = True

        # Global state
        _drag_state.is_dragging = True
        _drag_state.source = self
        _drag_state.data = self.data
        _drag_state.start_x = self.computed_x
        _drag_state.start_y = self.computed_y
        offset = self._press_offset or Vector2(
            mouse_pos.x - self.computed_x, mouse_pos.y - self.computed_y
        )
        _drag_state.offset_x = offset.x
        _drag_state.offset_y = offset.y

        # Change opacity
        self.style.opacity = self.drag_opacity

        # Change cursor
        runtime = get_runtime()
        runtime.display.set_mouse_cursor(self.drag_cursor)
        if self._manager:
            self._manager._current_cursor = self.drag_cursor
            self._manager._drag_source = self

        if self.on_drag_start:
            try:
                self.on_drag_start()
            except Exception:
                self._reset_drag()
                raise

    def _render_as_overlay(self):
        """Render as overlay (on top of everything)."""
        # Call Node's render directly (not Draggable's which has the check)
        Node.render(self)

    def _reset_drag(self) -> None:
        self._release_press()
        self.style.opacity = self._original_opacity
        self._is_being_dragged = False
        _drag_state.is_dragging = False
        _drag_state.source = None
        _drag_state.data = None
        _drag_state.current_target = None
        get_runtime().display.set_mouse_cursor(CursorType.DEFAULT)
        if self._manager:
            self._manager._current_cursor = CursorType.DEFAULT

    def _end_drag(self, mouse_pos: Vector2):
        """End the drag and release capture even if a client drop callback fails."""
        target = _drag_state.current_target
        self._release_press()
        try:
            dropped = target._receive_drop(self, self.data) if target else False
            completed = self._is_being_dragged
        finally:
            if self._is_being_dragged:
                self._reset_drag()
        if not completed:
            return
        if not dropped and self.return_on_fail:
            self._animate_return()
        if self.on_drag_end:
            self.on_drag_end(dropped, target)

    def _home_position(self) -> Vector2:
        x, y = self._original_x, self._original_y
        if self.parent and self._parent_at_start is not None:
            x += self.parent.computed_x - self._parent_at_start[0]
            y += self.parent.computed_y - self._parent_at_start[1]
        return Vector2(x, y)

    @property
    def drag_position(self) -> Vector2:
        """Animated origin in layout coordinates, with descendants attached."""
        return Vector2(self.computed_x, self.computed_y)

    @drag_position.setter
    def drag_position(self, point: Vector2) -> None:
        self.translate(point.x - self.computed_x, point.y - self.computed_y)

    def _animate_return(self):
        origin = self._home_position()
        if not self._manager:
            self.drag_position = origin
            return
        self._return_animation = (
            self._manager.animator.create()
            .to(self, "drag_position", origin, 0.2, Easing.EASE_OUT_CUBIC)
            .call(self._returned)
            .start()
        )

    def _returned(self):
        self._return_animation = None
        self.mark_dirty()

    def render(self):
        """Override render to avoid double rendering during drag."""
        if self._is_being_dragged:
            # During drag, don't render here (rendered in overlay)
            return
        super().render()


class DropZone(Node):
    """
    Zone that can receive dragged elements.

    Args:
        style: Base style
        on_drop: Callback when an element is dropped (receives draggable and data)
        on_drag_enter: Callback when a draggable enters the zone
        on_drag_leave: Callback when a draggable leaves the zone
        accept: Function that validates if the data is accepted (optional)
        highlight_color: Background color when a drag is over
        auto_adopt: If True, automatically adopts the Draggable on drop
        sortable: If True, allows reordering items within the zone
        drop_indicator_color: Color of the indicator showing where item will be inserted
        data: Arbitrary data associated with the DropZone
    """

    def __init__(
        self,
        style: Style | None = None,
        on_drop: Callable[["Draggable", Any], bool | None] | None = None,
        on_drag_enter: Callable[[], None] | None = None,
        on_drag_leave: Callable[[], None] | None = None,
        accept: Callable[[Any], bool] | None = None,
        highlight_color: Color | None = None,
        auto_adopt: bool = True,
        sortable: bool = False,
        drop_indicator_color: Color | None = None,
        data: Any = None,
        **kwargs,
    ):
        super().__init__(style=style or Style(), **kwargs)

        self.on_drop = on_drop
        self.on_drag_enter = on_drag_enter
        self.on_drag_leave = on_drag_leave
        self.accept = accept
        self.highlight_color = highlight_color
        self.auto_adopt = auto_adopt
        self.sortable = sortable
        self.drop_indicator_color = drop_indicator_color or Color(100, 150, 255, 200)
        self.data = data

        self._is_drag_over = False
        self._original_bg_color: Color | None = None
        self._drop_index: int | None = None
        self._indicator_rect: tuple[float, float, float, float] | None = None

    def adopt(self, draggable: Draggable, index: int | None = None):
        """
        Adopt a Draggable, moving it to this DropZone.

        Args:
            draggable: The draggable node to adopt
            index: Position to insert at (None = at the end)
        """
        # Remove from previous parent
        if draggable.parent and draggable in draggable.parent.children:
            draggable.parent.children.remove(draggable)
            if draggable.parent is not self:
                draggable.parent.mark_dirty()

        # Add as child of this DropZone
        draggable.parent = self
        if index is not None and 0 <= index < len(self.children):
            self.children.insert(index, draggable)
        else:
            self.children.append(draggable)

        # Propagate the manager
        self._propagate_manager(draggable)

        # Force layout recalculation
        self.mark_dirty()

    def _slots(self):
        # Indices refer to the tree after extraction, including non-draggable
        # siblings so decorative headers retain their original location.
        index = 0
        for child in self.children:
            if child is _drag_state.source:
                continue
            if isinstance(child, Draggable) and child.style.visible:
                yield index, child
            index += 1

    def _calculate_drop_index(self, mouse_pos: Vector2) -> int:
        vertical = self.style.flex_direction == FlexDirection.COLUMN
        point = mouse_pos.y if vertical else mouse_pos.x
        after = 0
        for index, child in self._slots():
            center = (
                child.computed_y + child.computed_height / 2
                if vertical
                else child.computed_x + child.computed_width / 2
            )
            if point < center:
                return index
            after = index + 1
        return after

    def _calculate_indicator_rect(
        self, index: int
    ) -> tuple[float, float, float, float]:
        vertical = self.style.flex_direction == FlexDirection.COLUMN
        thickness = 3
        gap = self.style.gap / 2
        pad = self.style.padding
        x = self.computed_x + pad.left.value
        y = self.computed_y + pad.top.value
        for i, child in self._slots():
            before = i >= index
            if vertical:
                y = child.computed_y + (
                    -gap - thickness if before else child.computed_height + gap
                )
            else:
                x = child.computed_x + (
                    -gap - thickness if before else child.computed_width + gap
                )
            if before:
                break
        if vertical:
            return (
                x,
                y,
                self.computed_width - pad.left.value - pad.right.value,
                thickness,
            )
        return x, y, thickness, self.computed_height - pad.top.value - pad.bottom.value

    def _accepts(self, point: Vector2) -> bool:
        if not self.pickable:
            return False
        rect = Rect(
            self.computed_x,
            self.computed_y,
            int(self.computed_width),
            int(self.computed_height),
        )
        return check_collision_point_rec((point.x, point.y), rect) and (
            self.accept is None or self.accept(_drag_state.data)
        )

    def _enter(self, point: Vector2) -> None:
        if not self._is_drag_over:
            self._is_drag_over = True
            _drag_state.current_target = self
            if self.highlight_color:
                self._original_bg_color = self.style.background_color
                self.style.background_color = self.highlight_color
            if self.on_drag_enter:
                self.on_drag_enter()
        if self.sortable and self._is_drag_over:
            self._drop_index = self._calculate_drop_index(point)
            self._indicator_rect = self._calculate_indicator_rect(self._drop_index)

    def _leave(self, *, notify: bool = True) -> None:
        if _drag_state.current_target is self:
            _drag_state.current_target = None
        if self._original_bg_color is not None or (
            self.highlight_color and self._is_drag_over
        ):
            self.style.background_color = self._original_bg_color
        self._original_bg_color = None
        self._drop_index = None
        self._indicator_rect = None
        was_over = self._is_drag_over
        self._is_drag_over = False
        if notify and was_over and self.on_drag_leave:
            self.on_drag_leave()

    def handle_input(
        self, mouse_pos: Vector2, is_click: bool, wheel_scroll: float = 0.0
    ) -> bool:
        if not self.style.visible:
            return False
        for child in reversed(self.children):
            if child.handle_input(mouse_pos, is_click, wheel_scroll):
                return True
        if _drag_state.is_dragging and self._accepts(mouse_pos):
            self._enter(mouse_pos)
        elif self._is_drag_over:
            self._leave()
        return False

    def render(self):
        """Render the zone and the drop indicator if applicable."""
        super().render()

        # Draw drop indicator if one is active
        if self._is_drag_over and self.sortable and self._indicator_rect:
            runtime = get_runtime()
            if runtime:
                x, y, w, h = self._indicator_rect
                indicator_rect = Rect(int(x), int(y), int(w), int(h))
                runtime.renderer.draw_rectangle(
                    indicator_rect,
                    self.drop_indicator_color,
                )

    def _receive_drop(self, draggable: Draggable, data: Any) -> bool:
        """Receive a drop. Returns True if accepted."""
        # Save index before clearing state
        drop_index = self._drop_index if self.sortable else None

        self._leave(notify=False)

        # Verify acceptance
        if self.accept and not self.accept(data):
            return False

        # Existing callbacks can inspect their new parent. Roll back the exact
        # position on a veto or exception, including an in-place reorder.
        parent = draggable.parent
        original = (
            parent.children.index(draggable)
            if self.auto_adopt and parent and draggable in parent.children
            else None
        )
        if self.auto_adopt:
            self.adopt(draggable, index=drop_index)
        accepted = False
        try:
            if self.on_drop:
                accepted = self.on_drop(draggable, data) is not False
            else:
                accepted = self.auto_adopt
            return accepted
        finally:
            if self.auto_adopt and not accepted and draggable.parent is self:
                self.children.remove(draggable)
                draggable.parent = parent
                if parent is not None and original is not None:
                    parent.children.insert(original, draggable)
                    parent._propagate_manager(draggable)
                    parent.mark_dirty()
                self.mark_dirty()


def _drop_target(
    node: Node, point: Vector2, source: Draggable
) -> tuple[DropZone | None, Vector2]:
    """Resolve the topmost accepting zone at this sample, including the release."""
    if node is source or not node.style.visible:
        return None, point
    local = point
    if isinstance(node, ScrollView):
        if not (
            node.computed_x <= point.x <= node.computed_x + node.computed_width
            and node.computed_y <= point.y <= node.computed_y + node.computed_height
        ) or node.over_scrollbar(point.x):
            return None, point
        local = Vector2(point.x, point.y - node.scroll_y)
    for child in reversed(node.children):
        zone, hit = _drop_target(child, local, source)
        if zone is not None:
            return zone, hit
    if isinstance(node, DropZone) and node._accepts(point):
        return node, point
    return None, point


def _scroll_during_drag(
    node: Node, point: Vector2, wheel: float, source: Draggable
) -> bool:
    if node is source or not node.style.visible:
        return False
    local = point
    if isinstance(node, ScrollView):
        if not (
            node.computed_x <= point.x <= node.computed_x + node.computed_width
            and node.computed_y <= point.y <= node.computed_y + node.computed_height
        ):
            return False
        local = Vector2(point.x, point.y - node.scroll_y)
    for child in reversed(node.children):
        if _scroll_during_drag(child, local, wheel, source):
            return True
    return isinstance(node, ScrollView) and node.scroll_by(wheel)
