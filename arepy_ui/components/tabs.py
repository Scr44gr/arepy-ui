from collections.abc import Callable, Sequence

from ..core.node import Node
from ..core.style import Spacing, Style, merge_non_default_style_fields
from ..core.types import Color, FlexDirection, Unit
from .button import Button


class Tabs(Node):
    """Keep page trees alive and expose one selection path for clicks and shortcuts.

    A button factory receives the index, title and activation callback. The
    optional style callback runs on construction and on selection changes.
    `on_change` runs only after a different page becomes active.
    """

    def __init__(
        self,
        tabs: Sequence[tuple[str, Node]],
        width: Unit | None = None,
        height: Unit | None = None,
        style: Style | None = None,
        *,
        initial_index: int = 0,
        on_change: Callable[[int], None] | None = None,
        button_factory: Callable[[int, str, Callable[[], None]], Button] | None = None,
        style_button: Callable[[Button, bool], None] | None = None,
        **kwargs,
    ):
        if initial_index != 0 and not 0 <= initial_index < len(tabs):
            raise ValueError("initial_index must identify a tab")
        default_style = Style(
            width=Unit.auto() if width is None else width,
            height=Unit.auto() if height is None else height,
            flex_direction=FlexDirection.COLUMN,
        )
        merge_non_default_style_fields(
            default_style,
            style,
            (
                "width",
                "height",
                "margin",
                "padding",
                "flex_direction",
                "justify_content",
                "align_items",
                "gap",
                "position",
                "top",
                "left",
                "right",
                "bottom",
                "visible",
                "opacity",
                "background_color",
                "border_color",
                "border_width",
                "border_radius",
                "cursor",
            ),
        )
        super().__init__(style=default_style, **kwargs)

        self.tabs_data = tabs
        self.active_index = initial_index
        self.on_change = on_change
        self._button_factory = button_factory
        self._style_button = style_button
        self._tab_buttons: list[Button] = []
        self._tab_contents: list[Node] = []

        self.tab_bar = Node(
            style=Style(
                width=Unit.percent(100),
                height=Unit.px(40),
                flex_direction=FlexDirection.ROW,
                gap=2.0,
            )
        )
        self.add_child(self.tab_bar)

        # Content Container
        self.content_wrapper = Node(
            style=Style(
                width=Unit.percent(100),
                height=Unit.auto(),
                padding=Spacing.all(10),
            )
        )
        self.content_container = Node(
            style=Style(
                width=Unit.percent(100),
                height=Unit.auto(),
                flex_direction=FlexDirection.COLUMN,
            )
        )
        self.content_wrapper.add_child(self.content_container)
        self.add_child(self.content_wrapper)

        self._build_ui()

    @property
    def buttons(self) -> tuple[Button, ...]:
        """Return tab headers in display order."""
        return tuple(self._tab_buttons)

    def _build_ui(self) -> None:
        if self._tab_buttons:
            return

        for index, (title, content) in enumerate(self.tabs_data):

            def activate(idx: int = index) -> None:
                self.set_tab(idx)

            if self._button_factory is not None:
                button = self._button_factory(index, title, activate)
            else:
                button = Button(
                    text=title,
                    on_click=activate,
                    width=Unit.auto(),
                    bg_color=Color(30, 30, 40, 255),
                    border_radius=0.0,
                )
                button.style.padding = Spacing.symmetric(8, 16)
            self.tab_bar.add_child(button)
            self._tab_buttons.append(button)

            self.content_container.add_child(content)
            self._tab_contents.append(content)
            self._set_tab_active_state(index, index == self.active_index)

    def _set_tab_active_state(self, index: int, is_active: bool) -> None:
        if not 0 <= index < len(self._tab_buttons):
            return

        button = self._tab_buttons[index]
        content = self._tab_contents[index]
        content.style.visible = is_active
        if self._style_button is not None:
            self._style_button(button, is_active)
        elif self._button_factory is None:
            button.base_color = (
                Color(50, 50, 60, 255) if is_active else Color(30, 30, 40, 255)
            )
            button.style.background_color = button.base_color
            button.style.border_radius = 4.0 if is_active else 0.0

    def step(self, delta: int = 1) -> None:
        """Advance or reverse selection, wrapping at either end."""
        if self.tabs_data:
            self.set_tab((self.active_index + delta) % len(self.tabs_data))

    def set_tab(self, index: int) -> None:
        if not 0 <= index < len(self.tabs_data):
            return
        if index == self.active_index:
            return

        previous_index = self.active_index
        self.active_index = index
        self._set_tab_active_state(previous_index, False)
        self._set_tab_active_state(index, True)

        if self._manager is not None:
            self._manager.mark_dirty()
        else:
            self.mark_dirty()
        if self.on_change is not None:
            self.on_change(index)
