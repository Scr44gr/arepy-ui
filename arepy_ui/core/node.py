import math
from typing import Callable, List, Optional

from arepy.engine.renderer import Rect

from ..runtime import get_runtime
from .style import Style
from .types import (
    AlignItems,
    Color,
    FlexDirection,
    JustifyContent,
    PositionType,
    Rectangle,
    Unit,
    UnitType,
    Vector2,
)


class Node:
    tooltip: Optional[str] = None

    def __init__(
        self,
        style: Optional[Style] = None,
        children: Optional[List["Node"]] = None,
        id: Optional[str] = None,
        *,
        debug_role: Optional[str] = None,
        debug_label: Optional[str] = None,
    ):
        initial_style = style or Style()

        self.id = id
        self.debug_role = debug_role
        self.debug_label = debug_label
        self._style = initial_style
        self.children: List["Node"] = children or []
        self.parent: Optional["Node"] = None
        self._manager = None  # Reference to UIManager

        for child in self.children:
            child.parent = self

        # Computed layout
        self.computed_x: float = 0.0
        self.computed_y: float = 0.0
        self.computed_width: float = 0.0
        self.computed_height: float = 0.0

        # Event handlers
        self.on_click: Optional[Callable[[], None]] = None
        self.on_hover_enter: Optional[Callable[[], None]] = None
        self.on_hover_exit: Optional[Callable[[], None]] = None

        # State
        self.is_hovered: bool = False
        self.pickable: bool = (
            True  # If False, input passes through (unless children consume it)
        )
        self._translation_safe = False
        self._layout_viewport_size: Optional[tuple[float, float]] = None
        self._last_layout_request: Optional[tuple[float, float, float, float]] = None
        self._style._bind_owner(self)

    @property
    def style(self) -> Style:
        return self._style

    @style.setter
    def style(self, value: Style):
        self._style = value
        self._style._bind_owner(self)
        if hasattr(self, "computed_width"):
            self.mark_dirty()

    def mark_dirty(self):
        """Mark the UI as dirty to trigger re-layout."""
        if self._manager:
            if hasattr(self._manager, "mark_dirty_node"):
                self._manager.mark_dirty_node(self._get_relayout_root())
            else:
                self._manager.mark_dirty()
        elif self.parent:
            self.parent.mark_dirty()

    def is_ancestor_of(self, node: Optional["Node"]) -> bool:
        current = node
        while current is not None:
            if current is self:
                return True
            current = current.parent
        return False

    def _get_relayout_root(self) -> "Node":
        candidate = self.parent or self
        while candidate.parent is not None and (
            candidate.style.width.type == UnitType.AUTO
            or candidate.style.height.type == UnitType.AUTO
        ):
            candidate = candidate.parent
        return candidate

    def add_child(self, child: "Node"):
        child.parent = self
        # Propagate manager to new child and its descendants
        if self._manager:
            self._propagate_manager(child)
        self.children.append(child)
        self.mark_dirty()

    def _propagate_manager(self, node: "Node"):
        """Recursively set manager reference on node and descendants."""
        node._manager = self._manager
        for child in node.children:
            self._propagate_manager(child)

    def find_by_id(self, element_id: str) -> Optional["Node"]:
        """
        Find a descendant node by its ID.

        Args:
            element_id: The ID to search for

        Returns:
            The node with the matching ID, or None if not found
        """
        if self.id == element_id:
            return self

        for child in self.children:
            result = child.find_by_id(element_id)
            if result is not None:
                return result

        return None

    def calculate_layout(
        self,
        parent_x: float,
        parent_y: float,
        parent_width: float,
        parent_height: float,
    ):
        """
        Simplified layout calculation.
        """
        self._set_layout_request(parent_x, parent_y, parent_width, parent_height)

        # Fixed-size, visible subtrees can move without resolving flex units
        # again. Keep the full pass for auto sizes, hidden and custom layouts.
        self._translation_safe = False
        # Optimization: If not visible, skip layout
        if not self.style.visible:
            self.computed_width = 0
            self.computed_height = 0
            return

        if self.parent is None:
            self._layout_viewport_size = None

        # 1. Calculate own dimensions
        self.computed_width = self._resolve_unit(self.style.width, parent_width)
        self.computed_height = self._resolve_unit(self.style.height, parent_height)

        # Auto Sizing Logic (Basic)
        # If width/height is AUTO, we need to measure children first.
        # But children need parent size to resolve percentages.
        # This is the classic layout circular dependency.
        # For now, if AUTO, we assume 0 initially, then expand after children measurement.

        is_width_auto = self.style.width.type == UnitType.AUTO
        is_height_auto = self.style.height.type == UnitType.AUTO

        if is_width_auto:
            self.computed_width = 0  # Will expand
        if is_height_auto:
            self.computed_height = 0  # Will expand

        # Handle margins
        margin_left = self._resolve_unit(self.style.margin.left, parent_width)
        margin_top = self._resolve_unit(self.style.margin.top, parent_height)

        # Position
        if self.style.position == PositionType.ABSOLUTE:
            # Absolute positioning relative to parent
            # Handle left/right positioning
            if self.style.left is not None:
                left = self._resolve_unit(self.style.left, parent_width)
                self.computed_x = parent_x + left + margin_left
            elif self.style.right is not None:
                right = self._resolve_unit(self.style.right, parent_width)
                self.computed_x = (
                    parent_x + parent_width - self.computed_width - right - margin_left
                )
            else:
                self.computed_x = parent_x + margin_left

            # Handle top/bottom positioning
            if self.style.top is not None:
                top = self._resolve_unit(self.style.top, parent_height)
                self.computed_y = parent_y + top + margin_top
            elif self.style.bottom is not None:
                bottom = self._resolve_unit(self.style.bottom, parent_height)
                self.computed_y = (
                    parent_y
                    + parent_height
                    - self.computed_height
                    - bottom
                    - margin_top
                )
            else:
                self.computed_y = parent_y + margin_top
        else:
            # Relative positioning (handled by parent's flex layout usually, but here we set base)
            self.computed_x = parent_x + margin_left
            self.computed_y = parent_y + margin_top

        self._translation_safe = (
            not is_width_auto
            and not is_height_auto
            and type(self).calculate_layout is Node.calculate_layout
        )
        # 2. Layout children (Flexbox-ish)
        if not self.children:
            # If leaf node and auto, maybe use content size (like Text)?
            # Text node should override calculate_layout or set size before.
            return

        # Available space for children
        # If auto, we pass parent_width/height as available space for percentages?
        # Or 0? Usually parent_width.
        avail_width = parent_width if is_width_auto else self.computed_width
        avail_height = parent_height if is_height_auto else self.computed_height

        padding_left = self._resolve_unit(self.style.padding.left, avail_width)
        padding_right = self._resolve_unit(self.style.padding.right, avail_width)
        padding_top = self._resolve_unit(self.style.padding.top, avail_height)
        padding_bottom = self._resolve_unit(self.style.padding.bottom, avail_height)

        content_width = avail_width - padding_left - padding_right
        content_height = avail_height - padding_top - padding_bottom

        start_x = self.computed_x + padding_left
        start_y = self.computed_y + padding_top

        current_x = start_x
        current_y = start_y

        # First pass: Measure children and determine total size
        # Skip absolute positioned children - they don't participate in flex layout
        total_flex_size = 0.0
        max_cross_size = 0.0  # For auto sizing
        flex_children = []  # Only non-absolute children

        for child in self.children:
            child._layout_viewport_size = self._layout_viewport_size
            # Recursive layout with available space
            child.calculate_layout(current_x, current_y, content_width, content_height)

            if not child._translation_safe:
                self._translation_safe = False

            # Skip absolute positioned children for flex calculations
            if child.style.position == PositionType.ABSOLUTE:
                continue

            flex_children.append(child)

            if self.style.flex_direction == FlexDirection.COLUMN:
                total_flex_size += child.computed_height + self.style.gap
                max_cross_size = max(max_cross_size, child.computed_width)
            else:
                total_flex_size += child.computed_width + self.style.gap
                max_cross_size = max(max_cross_size, child.computed_height)

        if flex_children:
            total_flex_size -= self.style.gap  # Remove last gap

        # Update Auto Size
        if is_width_auto:
            if self.style.flex_direction == FlexDirection.ROW:
                self.computed_width = total_flex_size + padding_left + padding_right
            else:
                self.computed_width = max_cross_size + padding_left + padding_right

        if is_height_auto:
            if self.style.flex_direction == FlexDirection.COLUMN:
                self.computed_height = total_flex_size + padding_top + padding_bottom
            else:
                self.computed_height = max_cross_size + padding_top + padding_bottom

        # Re-calculate content size if we changed size
        if is_width_auto or is_height_auto:
            content_width = self.computed_width - padding_left - padding_right
            content_height = self.computed_height - padding_top - padding_bottom

        self._position_flex_children(
            flex_children,
            start_x,
            start_y,
            content_width,
            content_height,
            total_flex_size,
            measured=True,
        )

    def _position_flex_children(
        self,
        children: list["Node"],
        start_x: float,
        start_y: float,
        width: float,
        height: float,
        total: float,
        *,
        measured: bool,
    ) -> None:
        style = self.style
        column = style.flex_direction == FlexDirection.COLUMN
        remaining = (height if column else width) - total
        offset = 0.0
        if style.justify_content == JustifyContent.CENTER:
            offset = remaining / 2
        elif style.justify_content == JustifyContent.END:
            offset = remaining

        for child in children:
            margin = child.style.margin
            cross = 0.0
            if style.align_items == AlignItems.CENTER:
                cross = (
                    (width - child.computed_width)
                    if column
                    else (height - child.computed_height)
                ) / 2
            if column:
                x, y = start_x + cross, start_y + offset
                offset += child.computed_height + style.gap
            else:
                x, y = start_x + offset, start_y + cross
                offset += child.computed_width + style.gap

            old_x, old_y = child.computed_x, child.computed_y
            child.computed_x = x + self._resolve_unit(margin.left, width)
            child.computed_y = y + self._resolve_unit(margin.top, height)
            child._set_layout_request(x, y, width, height)
            if not child.children:
                continue
            if measured and child._translation_safe:
                dx, dy = child.computed_x - old_x, child.computed_y - old_y
                if dx or dy:
                    for descendant in child.children:
                        descendant.translate(dx, dy)
            else:
                child._layout_viewport_size = self._layout_viewport_size
                self._propagate_position_to_children(child)

    def _set_layout_request(
        self,
        parent_x: float,
        parent_y: float,
        parent_width: float,
        parent_height: float,
    ) -> None:
        self._last_layout_request = (parent_x, parent_y, parent_width, parent_height)

    def _propagate_position_to_children(self, node: "Node"):
        """
        Propagate position changes to children.
        This recalculates child positions based on parent's new position.
        """
        if not node.style.visible or not node.children:
            return

        # For nodes with children, we need to recalculate their layout
        # since the parent position changed
        # Get the content area
        padding_left = self._resolve_unit(node.style.padding.left, node.computed_width)
        padding_right = self._resolve_unit(
            node.style.padding.right, node.computed_width
        )
        padding_top = self._resolve_unit(node.style.padding.top, node.computed_height)
        padding_bottom = self._resolve_unit(
            node.style.padding.bottom, node.computed_height
        )

        content_width = node.computed_width - padding_left - padding_right
        content_height = node.computed_height - padding_top - padding_bottom

        start_x = node.computed_x + padding_left
        start_y = node.computed_y + padding_top

        # Calculate total size of flex children for justify/align
        total_flex_size = 0.0
        flex_children = []

        for child in node.children:
            if not child.style.visible:
                continue
            if child.style.position == PositionType.ABSOLUTE:
                # Handle absolute children
                margin_left = self._resolve_unit(child.style.margin.left, content_width)
                margin_top = self._resolve_unit(child.style.margin.top, content_height)
                child._set_layout_request(
                    start_x, start_y, content_width, content_height
                )

                if child.style.left is not None:
                    left = self._resolve_unit(child.style.left, content_width)
                    child.computed_x = start_x + left + margin_left
                elif child.style.right is not None:
                    right = self._resolve_unit(child.style.right, content_width)
                    child.computed_x = (
                        start_x
                        + content_width
                        - child.computed_width
                        - right
                        - margin_left
                    )
                else:
                    child.computed_x = start_x + margin_left

                if child.style.top is not None:
                    top = self._resolve_unit(child.style.top, content_height)
                    child.computed_y = start_y + top + margin_top
                elif child.style.bottom is not None:
                    bottom = self._resolve_unit(child.style.bottom, content_height)
                    child.computed_y = (
                        start_y
                        + content_height
                        - child.computed_height
                        - bottom
                        - margin_top
                    )
                else:
                    child.computed_y = start_y + margin_top

                if child.children:
                    child._layout_viewport_size = node._layout_viewport_size
                    self._propagate_position_to_children(child)
                continue

            flex_children.append(child)
            if node.style.flex_direction == FlexDirection.COLUMN:
                total_flex_size += child.computed_height + node.style.gap
            else:
                total_flex_size += child.computed_width + node.style.gap

        if flex_children:
            total_flex_size -= node.style.gap

        node._position_flex_children(
            flex_children,
            start_x,
            start_y,
            content_width,
            content_height,
            total_flex_size,
            measured=False,
        )

    def _get_layout_viewport_size(self, refresh: bool = False) -> tuple[float, float]:
        if refresh or self._layout_viewport_size is None:
            width, height = get_runtime().display.get_window_size()
            self._layout_viewport_size = (float(width), float(height))
        return self._layout_viewport_size

    def _resolve_unit(self, unit: Unit, parent_value: float) -> float:
        if unit.type == UnitType.PIXEL:
            return unit.value
        elif unit.type == UnitType.PERCENT:
            return parent_value * (unit.value / 100.0)
        elif unit.type == UnitType.VIEWPORT_WIDTH:
            width, _ = self._get_layout_viewport_size()
            return width * (unit.value / 100.0)
        elif unit.type == UnitType.VIEWPORT_HEIGHT:
            _, height = self._get_layout_viewport_size()
            return height * (unit.value / 100.0)
        elif unit.type == UnitType.AUTO:
            # For auto, we usually default to 0 or content size.
            # For this simple engine, let's default to parent size if it's width/height,
            # or 0 if it's margin/padding.
            # Ideally 'auto' triggers a measure pass.
            return parent_value  # Simplified: Auto fills parent
        return 0.0

    def translate(self, dx: float, dy: float):
        """
        Efficiently move this node and all its children by (dx, dy).
        Avoids full layout recalculation.
        """
        self.computed_x += dx
        self.computed_y += dy

        if self._last_layout_request is not None:
            parent_x, parent_y, parent_width, parent_height = self._last_layout_request
            self._last_layout_request = (
                parent_x + dx,
                parent_y + dy,
                parent_width,
                parent_height,
            )

        for child in self.children:
            child.translate(dx, dy)

    def render(self):
        if not self.style.visible or self.style.opacity <= 0:
            return

        # Culling Optimization:
        # If we are completely off-screen, don't render.
        runtime = get_runtime()
        screen_w, screen_h = runtime.display.get_window_size()

        if (
            self.computed_x > screen_w
            or self.computed_x + self.computed_width < 0
            or self.computed_y > screen_h
            or self.computed_y + self.computed_height < 0
        ):
            # Off screen
            return

        # Draw Background
        if self.style.background_color:
            color = self.style.background_color
            # Apply opacity
            if self.style.opacity < 1.0:
                color = Color(
                    color.r, color.g, color.b, int(color.a * self.style.opacity)
                )

            rect = Rect(
                self.computed_x,
                self.computed_y,
                int(self.computed_width),
                int(self.computed_height),
            )

            if self.style.border_radius > 0:
                min_dim = min(self.computed_width, self.computed_height)
                roundness = self.style.border_radius / min_dim if min_dim > 0 else 0
                runtime.renderer.draw_rectangle_rounded(
                    rect,
                    roundness,
                    10,
                    color,
                )
            else:
                runtime.renderer.draw_rectangle(rect, color)

        # Draw Border
        if self.style.border_width > 0 and self.style.border_color:
            # Raylib doesn't have draw_rectangle_rounded_lines with thickness easily
            # so prefer a solid rounded band when a background fill exists.
            rect = Rect(
                self.computed_x,
                self.computed_y,
                int(self.computed_width),
                int(self.computed_height),
            )
            if self.style.border_radius > 0:
                border_thickness = max(1.0, float(self.style.border_width))
                min_dim = min(self.computed_width, self.computed_height)
                roundness = self.style.border_radius / min_dim if min_dim > 0 else 0

                if self.style.background_color is not None:
                    runtime.renderer.draw_rectangle_rounded(
                        rect,
                        roundness,
                        10,
                        self.style.border_color,
                    )

                    inset = border_thickness
                    inset_width = self.computed_width - inset * 2
                    inset_height = self.computed_height - inset * 2
                    if inset_width > 0 and inset_height > 0:
                        inner_rect = Rect(
                            self.computed_x + inset,
                            self.computed_y + inset,
                            int(inset_width),
                            int(inset_height),
                        )
                        inner_color = self.style.background_color
                        if self.style.opacity < 1.0:
                            inner_color = Color(
                                inner_color.r,
                                inner_color.g,
                                inner_color.b,
                                int(inner_color.a * self.style.opacity),
                            )
                        inner_radius = max(0.0, self.style.border_radius - inset)
                        inner_min_dim = min(inset_width, inset_height)
                        inner_roundness = (
                            inner_radius / inner_min_dim if inner_min_dim > 0 else 0
                        )
                        runtime.renderer.draw_rectangle_rounded(
                            inner_rect,
                            inner_roundness,
                            10,
                            inner_color,
                        )
                else:
                    border_thickness_steps = max(1, int(math.ceil(border_thickness)))
                    for inset in range(border_thickness_steps):
                        inset_width = self.computed_width - inset * 2
                        inset_height = self.computed_height - inset * 2
                        if inset_width <= 0 or inset_height <= 0:
                            break

                        inset_rect = Rect(
                            int(self.computed_x + inset),
                            int(self.computed_y + inset),
                            int(inset_width),
                            int(inset_height),
                        )
                        inset_min_dim = min(inset_width, inset_height)
                        inset_roundness = (
                            self.style.border_radius / inset_min_dim
                            if inset_min_dim > 0
                            else 0
                        )
                        runtime.renderer.draw_rectangle_rounded_lines(
                            inset_rect,
                            inset_roundness,
                            10,
                            self.style.border_color,
                        )
            else:
                runtime.renderer.draw_rectangle_lines_ex(
                    rect,
                    self.style.border_width,
                    self.style.border_color,
                )

        # Render Children
        for child in self.children:
            child.render()

    def handle_input(
        self, mouse_pos: Vector2, is_click: bool, wheel_scroll: float = 0.0
    ) -> bool:
        """
        Handle input events. Returns True if input was consumed (click handled).
        Hover state is tracked but doesn't consume input.
        """
        if not self.style.visible:
            return False

        # Check children first (reverse order for z-index)
        for child in reversed(self.children):
            if child.handle_input(mouse_pos, is_click, wheel_scroll):
                return True

        if not self.pickable:
            return False

        # Match Rect's integer extents and inclusive edges without allocating
        # a Rect and a point tuple for every visited node on every frame.
        is_over = (
            self.computed_x <= mouse_pos.x <= self.computed_x + int(self.computed_width)
            and self.computed_y <= mouse_pos.y <= self.computed_y + int(self.computed_height)
        )

        # Update hover state
        if is_over:
            if not self.is_hovered:
                self.is_hovered = True
                if self.on_hover_enter:
                    self.on_hover_enter()

            # Only consume input if there's a click AND we have a click handler
            if is_click and self.on_click:
                self.on_click()
                return True
        else:
            if self.is_hovered:
                self.is_hovered = False
                if self.on_hover_exit:
                    self.on_hover_exit()

        # Don't consume input just for hover - let it propagate
        return False
