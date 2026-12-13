# Tabs

Keep each page in the tree and switch visibility without rebuilding its state.
The same selection path handles mouse clicks and keyboard or gamepad shortcuts.

```python
from arepy_ui import Node, Tabs

pages = Tabs(
    [("Display", Node()), ("Audio", Node()), ("Controls", Node())],
    initial_index=1,
    on_change=lambda index: print("Showing page", index),
)
pages.step()     # Controls
pages.step(-1)   # Audio
pages.set_tab(0)
```

`on_change` receives the new index after a page change. Initial selection,
repeated selection and invalid calls to `set_tab` leave the callback silent.
Use `buttons` to inspect the headers. For custom headers, supply
`button_factory(index, title, activate)` and wire the button's click to
`activate`. Use `style_button(button, selected)` to draw selection with your
own colors or artwork. The style callback runs once per header on construction
and for the two affected headers on a change.

::: arepy_ui.components.tabs.Tabs
