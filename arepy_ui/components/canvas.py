"""Canvas component for custom rendering."""

from typing import Callable, Optional

from arepy.engine.renderer import ArepyTexture, Rect
from arepy.engine.renderer.renderer_2d import Renderer2D

from ..core.node import Node
from ..core.style import Style
from ..core.types import Color, Unit
from ..runtime import get_runtime


class Canvas(Node):
    """
    Canvas component for custom drawing.

    Provides a callback where you can draw anything using the renderer.

    Usage:
        def draw_custom(renderer, rect, state):
            # rect contains x, y, width, height of the canvas
            # state is any data you passed to the canvas
            cx = rect.x + rect.width / 2
            cy = rect.y + rect.height / 2
            radius = min(rect.width, rect.height) / 2
            renderer.draw_circle((int(cx), int(cy)), radius, Color(255, 0, 0, 255))

        canvas = Canvas(
            on_render=draw_custom,
            width=Unit.px(100),
            height=Unit.px(100),
        )

        # With state (for animations, etc)
        canvas = Canvas(
            on_render=lambda r, rect, s: draw_spinner(r, rect, s["angle"]),
            state={"angle": 0},
        )
    """

    def __init__(
        self,
        on_render: Callable[[Renderer2D, Rect, dict], None],
        width: Unit = Unit.px(100),
        height: Unit = Unit.px(100),
        state: Optional[dict] = None,
        background_color: Optional[Color] = None,
        style: Optional[Style] = None,
        cache: bool = False,
        cache_key: Optional[Callable[[], object]] = None,
        **kwargs,
    ):
        default_style = Style(
            width=width,
            height=height,
            background_color=background_color,
        )

        super().__init__(style=style or default_style, **kwargs)

        self.on_render = on_render
        self.state = state or {}
        self.cache = cache
        self.cache_key = cache_key
        self._surface: Optional[ArepyTexture] = None
        self._owner: Optional[Renderer2D] = None
        self._size = None
        self._painted = None

    def invalidate(self) -> None:
        """Repaint the cached callback on the next visible frame."""
        self._painted = None

    def release_cache(self) -> None:
        """Release GPU storage while the owning render context is still alive."""
        if self._surface is not None and self._owner is not None:
            self._owner.unload_texture(self._surface)
        self._surface = self._owner = self._size = None
        self.invalidate()

    def _render_cached(self, renderer, rect):
        size = rect.width, rect.height
        if size != self._size or self._owner is not renderer:
            self.release_cache()
        if min(size) <= 0:
            return
        local = Rect(0, 0, *size)
        if self._surface is None:
            self._surface = renderer.create_render_texture(*size)
            self._owner = renderer
            self._size = size
        key = (self.on_render, self.cache_key() if self.cache_key else None)
        if self._painted != key:
            self.invalidate()
            renderer.bind_render_texture(self._surface)
            try:
                renderer.clear(Color(0, 0, 0, 0))
                self.on_render(renderer, local, self.state)
            finally:
                renderer.unbind_render_texture()
            self._painted = key
        renderer.draw_texture_ex(
            self._surface,
            Rect(0, 0, rect.width, -rect.height),
            rect,
            (0, 0),
            0,
            Color(255, 255, 255, 255),
        )

    def render(self):
        if not self.style.visible:
            return

        runtime = get_runtime()

        canvas_rect = Rect(
            self.computed_x,
            self.computed_y,
            int(self.computed_width),
            int(self.computed_height),
        )

        if self.style.background_color:
            runtime.renderer.draw_rectangle(canvas_rect, self.style.background_color)

        if self.cache and self.on_render is not None:
            self._render_cached(runtime.renderer, canvas_rect)
        else:
            if self._surface is not None:
                self.release_cache()
            if self.on_render is not None:
                self.on_render(runtime.renderer, canvas_rect, self.state)

        # Render children
        for child in self.children:
            child.render()
