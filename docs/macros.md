# Macro files

`mousecoords record` writes JSON:

```json
{
  "version": "2.0",
  "events": [
    {"type": "mouse_click", "timestamp": 0.0, "x": 400, "y": 300, "button": "left", "pressed": true},
    {"type": "mouse_click", "timestamp": 0.1, "x": 400, "y": 300, "button": "left", "pressed": false},
    {"type": "condition", "timestamp": 0.2, "x": 640, "y": 360, "check_color": [255, 255, 255], "timeout": 20},
    {"type": "key_press", "timestamp": 0.5, "key": "enter"}
  ]
}
```

`timestamp` is in seconds from the start.

| Type | Keys |
|---|---|
| `mouse_click` | `x`, `y`, `button` (`left`, `right`, `middle`), `pressed` |
| `mouse_move` | `x`, `y`; recorded with `--moves` |
| `mouse_scroll` | `x`, `y`, `dx`, `dy` |
| `key_press`, `key_release` | `key`: a character or a name such as `enter`, `ctrl`, `page_up` |
| `wait` | nothing; the next event's `timestamp` makes the pause |
| `condition` | `x`, `y`, `check_color`, `color_tolerance` (3), `timeout` in seconds (10) |

- A press without a later release is played as a click or a tap, so hand-written macros can leave releases out.
- A `condition` pauses until the pixel has the color. The rest of the macro shifts by that time. When it takes longer
  than `timeout`, playback stops with an error.
- When playback stops for any reason, held keys and buttons are released.
- `mousecoords play FILE --dry-run` lists the events without playing them.
