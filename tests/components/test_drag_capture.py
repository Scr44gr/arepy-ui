"""Exercise capture through the real manager, layout and overlay pass."""

from unittest.mock import Mock

import pytest

from arepy_ui import (
    Color,
    Draggable,
    DropZone,
    Node,
    PositionType,
    ScrollView,
    Style,
    UIManager,
    Unit,
    get_drag_state,
)
from arepy_ui.manager import _overlay_renders, clear_overlays
from arepy_ui.runtime import get_runtime


def fixed(x=0, y=0, w=40, h=40):
    return Style(
        position=PositionType.ABSOLUTE,
        left=Unit.px(x),
        top=Unit.px(y),
        width=Unit.px(w),
        height=Unit.px(h),
    )


@pytest.fixture
def scene(mock_runtime, monkeypatch):
    runtime = get_runtime()
    for attr in ("input", "display", "renderer"):
        monkeypatch.setattr(runtime, "_" + attr, getattr(mock_runtime, attr))
    mock_runtime.input.is_key_pressed.return_value = False
    mock_runtime.display.is_window_focused.return_value = True
    drag = Draggable(
        Node(style=fixed(2, 4, 20, 20)),
        "apple",
        style=fixed(20, 35),
        on_drag_end=Mock(),
        return_on_fail=False,
    )
    drag.on_click = Mock()
    drag.style.opacity = 0.96
    zone = DropZone(
        style=fixed(92, 15, 88, 70),
        auto_adopt=False,
        on_drop=Mock(),
        on_drag_leave=Mock(),
        highlight_color=Color(80, 90, 50, 255),
        sortable=True,
    )
    manager = UIManager()
    manager.set_root(Node(style=fixed(0, 0, 600, 400), children=[zone, drag]))

    def frame(x, y, action):
        device = mock_runtime.input
        device.get_mouse_position.return_value = (x, y)
        device.is_mouse_button_pressed.return_value = action == "press"
        device.is_mouse_button_down.return_value = action in ("press", "hold")
        device.is_mouse_button_released.return_value = action == "release"
        manager.update(1 / 60)

    yield manager, frame, drag, zone
    manager.cancel_drag()
    clear_overlays()


@pytest.mark.parametrize("single_frame", [False, True])
def test_threshold_and_drop_use_the_press_anchor_and_latest_target(scene, single_frame):
    manager, frame, drag, zone = scene
    frame(27, 44, "press")
    if not single_frame:
        frame(95, 55, "hold")
        assert (drag.computed_x, drag.computed_y) == (88, 46)
        assert len(_overlay_renders) == 1
        assert get_drag_state().current_target is zone
    frame(115, 44, "release")
    assert (drag.computed_x, drag.computed_y) == (108, 35)
    assert (drag.content.computed_x, drag.content.computed_y) == (110, 39)
    assert not get_drag_state().is_dragging and not _overlay_renders
    assert zone.style.background_color is None and zone._indicator_rect is None
    zone.on_drop.assert_called_once_with(drag, "apple")
    drag.on_drag_end.assert_called_once_with(True, zone)
    drag.on_click.assert_not_called()
    assert manager.is_input_captured


def test_relayout_between_press_and_threshold_preserves_grab_offset(scene):
    manager, frame, drag, _ = scene
    frame(27, 44, "press")
    drag.translate(44, 0)
    frame(27, 110, "hold")
    assert (drag.computed_x, drag.computed_y) == (20, 101)
    manager.cancel_drag()
    assert (drag.computed_x, drag.computed_y) == (64, 35)


def test_last_sample_outside_target_does_not_drop(scene):
    _, frame, drag, zone = scene
    frame(27, 44, "press")
    frame(115, 44, "hold")
    frame(200, 44, "release")
    zone.on_drop.assert_not_called()
    zone.on_drag_leave.assert_called_once_with()
    drag.on_drag_end.assert_called_once_with(False, None)


@pytest.mark.parametrize(
    "interruption",
    ["cancel", "hide", "unmount", "root", "focus", "modal", "missing", "teardown"],
)
def test_abort_restores_child_target_and_overlay_once(scene, interruption, mock_runtime):
    manager, frame, drag, zone = scene
    frame(27, 44, "press")
    frame(115, 44, "hold")
    render = _overlay_renders[0]
    drag._render_as_overlay = Mock()
    if interruption == "cancel":
        manager.cancel_drag()
    elif interruption == "hide":
        manager.root.style.visible = False
        frame(115, 44, "release")
    elif interruption == "unmount":
        manager.root.children.remove(drag)
        frame(115, 44, "release")
    elif interruption == "root":
        manager.set_root(Node())
    elif interruption == "focus":
        mock_runtime.display.is_window_focused.return_value = False
        frame(115, 44, "release")
    elif interruption == "modal":
        manager.show_modal(Node())
    elif interruption == "missing":
        frame(115, 44, "idle")
    else:
        manager.release_caches()
    manager.cancel_drag()
    render()
    drag._render_as_overlay.assert_not_called()
    assert not drag._is_pressed and not drag._is_being_dragged
    assert drag.style.opacity == 0.96 and manager._drag_source is None
    assert (drag.computed_x, drag.computed_y) == (20, 35)
    assert (drag.content.computed_x, drag.content.computed_y) == (22, 39)
    assert zone.style.background_color is None and zone._indicator_rect is None
    assert get_drag_state().source is get_drag_state().current_target is None
    zone.on_drag_leave.assert_called_once_with()
    zone.on_drop.assert_not_called()
    drag.on_drag_end.assert_called_once_with(False, None)


def test_click_is_issued_only_on_short_release_and_never_on_cancellation(scene):
    manager, frame, drag, _ = scene
    frame(27, 44, "press")
    frame(30, 44, "hold")
    drag.on_click.assert_not_called()
    frame(30, 44, "release")
    drag.on_click.assert_called_once_with()
    frame(27, 44, "press")
    manager.cancel_drag()
    frame(27, 44, "release")
    drag.on_click.assert_called_once_with()
    drag.on_drag_end.assert_not_called()


def test_scroll_capture_paints_under_pointer_when_leaving_viewport(scene):
    manager, frame, drag, _ = scene
    drag.style.top = Unit.px(75)
    view = ScrollView(
        Unit.px(100),
        Unit.px(80),
        content=Node(style=fixed(0, 0, 100, 300), children=[drag]),
    )
    manager.set_root(view)
    view.scroll_y = -40
    frame(27, 44, "press")
    frame(115, 110, "hold")
    rendered = []
    drag._render_as_overlay = lambda: rendered.append(
        (drag.computed_x, drag.computed_y)
    )
    _overlay_renders[0]()
    assert rendered == [(108, 101)]
    assert drag.computed_y == 141
    manager.cancel_drag()
    assert drag.computed_y == 75


def test_error_in_drop_handler_cannot_capture_the_next_screen(scene):
    manager, frame, drag, zone = scene
    zone.auto_adopt = True
    zone.on_drop.side_effect = ValueError("aborted by application")
    frame(27, 44, "press")
    with pytest.raises(ValueError, match="aborted"):
        frame(115, 44, "release")
    assert get_drag_state().source is manager._drag_source is None
    assert drag.style.opacity == 0.96
    assert drag.parent is manager.root and drag not in zone.children


@pytest.mark.parametrize("event", ["accept", "on_drag_enter", "on_drag_leave"])
def test_failed_drop_preview_releases_pointer(scene, event):
    manager, frame, drag, zone = scene
    setattr(zone, event, Mock(side_effect=RuntimeError("preview")))
    frame(27, 44, "press")
    with pytest.raises(RuntimeError, match="preview"):
        frame(115, 44, "hold")
        frame(200, 44, "hold")
    assert get_drag_state().source is manager._drag_source is None
    assert not zone._is_drag_over and zone.style.background_color is None
    assert drag.style.opacity == 0.96 and drag.computed_x == 20


def test_veto_restores_parent_and_sibling_order(scene):
    manager, frame, drag, zone = scene
    zone.auto_adopt = True
    zone.on_drop.return_value = False
    original = list(manager.root.children)
    frame(27, 44, "press")
    frame(115, 44, "release")
    assert manager.root.children == original and drag.parent is manager.root
    assert drag not in zone.children
    drag.on_drag_end.assert_called_once_with(False, zone)


@pytest.mark.parametrize("vertical", [False, True])
@pytest.mark.parametrize(("offset", "order"), [(40, "ABC"), (80, "BAC"), (119, "BCA")])
def test_sorting_accounts_for_extraction_and_visual_order(
    scene, vertical, offset, order
):
    from arepy_ui import FlexDirection

    manager, frame, _, _ = scene
    zone = DropZone(style=fixed(0, 0, 120, 120), sortable=True)
    zone.style.flex_direction = FlexDirection.COLUMN if vertical else FlexDirection.ROW
    items = {
        name: Draggable(Node(), name, style=Style(width=Unit.px(40), height=Unit.px(40)))
        for name in "ABC"
    }
    for item in items.values():
        zone.add_child(item)
    manager.set_root(zone)
    frame(10, 10, "press")
    point = (10, offset) if vertical else (offset, 10)
    frame(*point, "hold")
    assert zone._indicator_rect is not None
    assert zone._indicator_rect[int(vertical)] == (offset - 3 if offset != 119 else 120)
    frame(*point, "release")
    assert zone.children == [items[name] for name in order]


def test_short_click_is_delivered_once_when_both_edges_arrive_together(
    scene, mock_runtime
):
    manager, _, drag, _ = scene
    mock_runtime.input.get_mouse_position.return_value = (27, 44)
    mock_runtime.input.is_mouse_button_pressed.return_value = True
    mock_runtime.input.is_mouse_button_released.return_value = True
    manager.update(0.016)
    drag.on_click.assert_called_once_with()
    assert manager._drag_source is None and not drag._is_pressed


def test_unfocused_press_cannot_be_confirmed_on_refocus(scene, mock_runtime):
    manager, frame, drag, _ = scene
    mock_runtime.display.is_window_focused.return_value = False
    frame(27, 44, "press")
    mock_runtime.display.is_window_focused.return_value = True
    frame(27, 44, "release")
    drag.on_click.assert_not_called()
    assert manager._drag_source is None


def test_unfocused_window_suppresses_clicks_and_modal_backdrop_but_ticks_timers(
    scene, mock_runtime
):
    manager, frame, _, _ = scene
    button = Node(style=fixed(200, 30))
    button.on_click = Mock()
    manager.root.add_child(button)
    frame(0, 0, "release")
    fired = Mock()
    manager.timers.after(0.01, fired)
    mock_runtime.display.is_window_focused.return_value = False
    frame(212, 43, "press")
    button.on_click.assert_not_called()
    fired.assert_called_once_with()
    manager.show_modal(Node(style=fixed()))
    frame(0, 0, "press")
    assert manager.has_modal
    mock_runtime.display.is_window_focused.return_value = True
    frame(0, 0, "press")
    assert not manager.has_modal
    frame(212, 43, "press")
    button.on_click.assert_called_once_with()


def test_modal_reanchors_on_resize_during_capture(scene, mock_runtime):
    manager, frame, drag, _ = scene
    manager.root.children.remove(drag)
    modal = Node(style=fixed(0, 0, 280, 200), children=[drag])
    manager.show_modal(modal)
    frame(drag.computed_x + 5, drag.computed_y + 5, "press")
    frame(drag.computed_x + 20, drag.computed_y + 5, "hold")
    mock_runtime.display.get_window_size.return_value = (960, 720)
    frame(390, 300, "hold")
    assert (modal.computed_x, modal.computed_y) == (340, 260)
    assert (drag.computed_x, drag.computed_y) == (385, 295)
    manager.cancel_drag()
    assert (drag.computed_x, drag.computed_y) == (360, 295)


def test_modal_source_is_drawn_once_above_the_modal(scene):
    manager, frame, drag, _ = scene
    manager.root.children.remove(drag)
    modal = Node(style=fixed(0, 0, 250, 140), children=[drag])
    manager.show_modal(modal)
    order = []
    drag._render_as_overlay = lambda: order.append("drag")
    modal.render = lambda: order.append("modal")
    frame(drag.computed_x + 5, drag.computed_y + 5, "press")
    frame(drag.computed_x + 20, drag.computed_y + 5, "hold")
    manager.render()
    assert order == ["modal", "drag"]


def test_stale_close_does_not_close_the_current_modal_or_cancel_its_drag(scene):
    manager, frame, drag, _ = scene
    old = Node(style=fixed())
    manager.root.children.remove(drag)
    current = Node(style=fixed(0, 0, 250, 140), children=[drag])
    manager.show_modal(old)
    manager.show_modal(current)
    frame(drag.computed_x + 5, drag.computed_y + 5, "press")
    frame(drag.computed_x + 20, drag.computed_y + 5, "hold")
    manager.close_modal(old)
    manager.close_modal(old)
    assert get_drag_state().source is drag and manager.has_modal
    manager.close_modal()
    assert get_drag_state().source is None and not manager.has_modal


def test_scrollable_drop_target_scrolls_under_capture_and_ignores_track(scene):
    manager, frame, drag, zone = scene
    zone.style = fixed(0, 0, 200, 300)
    view = ScrollView(Unit.px(200), Unit.px(100), content=zone)
    root = Node(style=fixed(0, 0, 600, 400), children=[view, drag])
    manager.set_root(root)
    view.scroll_y = -40
    frame(27, 44, "press")
    frame(115, 95, "hold")
    assert get_drag_state().current_target is zone
    manager.update(0.016, wheel_scroll=-1)
    assert view.scroll_y == -80
    frame(194, 95, "release")
    zone.on_drop.assert_not_called()
    zone.on_drag_leave.assert_called_once_with()
