# Profile reference

A profile is a YAML file, on its own or as `profile.yaml` in a directory (a *pack*) next to the images it uses. Commands
accept a file, a pack directory or a name. Names are looked up in `$MOUSECOORDS_PROFILES`, or `profiles/` in the
working directory when it is not set, and then among the built-in profiles.

`mousecoords profile validate NAME` checks a profile. `run` refuses to start with a broken one.

```yaml
schema_version: 2
name: invoices
app:
  window: {title: "Invoice Manager", title_match: contains}
  base_resolution: [1200, 800]
runtime:
  poll_interval: 0.5
  color_tolerance: 8
  scale_mode: window

targets:
  - name: Next
    selectors:
      - {type: template, path: assets/templates/next.png, confidence: 0.85, rect: [900, 700, 300, 100]}
      - {type: text, text: "Next page", rect: [900, 700, 300, 100]}
    action: {type: click, cooldown: 1.0}
  - name: Last page
    selectors:
      - {type: color, point: [1010, 745], rgb: [150, 150, 150]}
    action: {type: none}
  - name: Dialog
    selectors:
      - {type: text, text: "Session expired"}
    action: {type: press, keys: enter}
    priority: true

states:
  - name: paging
    watch: [Dialog, Last page, Next]
    transitions: {Last page: done}
  - name: done
    watch: []

regions:
  - {name: total, rect: [40, 740, 200, 30], ocr: {mode: number}}
```

## Top level

| Key | |
|---|---|
| `schema_version` | `2` for this format |
| `name` | required |
| `game`, `kind` | a title for the dashboard, and a free label |
| `assets.reference` | screenshot for `inspect --reference`; default `assets/reference/screen.png` in the pack |

## `runtime` and `app`

| Key | Default | |
|---|---|---|
| `runtime.poll_interval` | `0.5` | seconds between looks at the screen |
| `runtime.color_tolerance` | `3` | largest allowed difference in any of red, green and blue |
| `runtime.park_pointer` | `false` | move the pointer to the edge of the screen after each action, so that a button is not left highlighted |
| `runtime.scale_mode` | `screen` with a `base_resolution`, else `none` | what coordinates are relative to |
| `app.base_resolution` | | size of the screen or window the coordinates were taken on |
| `app.window.title` | | needed for `scale_mode: window`; see `mousecoords windows` |
| `app.window.title_match` | `exact` | `exact`, `contains` (ignores case) or `regex` |

`scale_mode` decides what a point like `[612, 480]` means:

- `none`: a pixel on the screen.
- `screen`: scaled from `base_resolution` to the current screen. Images scale too.
- `window`: counted from the top left corner of the window, and scaled when the window is not `base_resolution` large.
  Leave `base_resolution` out for programs that do not scale their contents. mousecoords does not bring the window to
  the front. A run waits for a window that is not open yet, and does not click where another window covers it.

`mousecoords coords -p PROFILE` prints coordinates in the profile's own system.

## `targets`

| Key | Default | |
|---|---|---|
| `name` | | required, unique |
| `selectors` | | tried in order; the first one that finds something is used |
| `action.type` | `click` | `click`, `double_click`, `right_click`, `middle_click`, `type`, `press`, `scroll`, `move` or `none` |
| `action.text` | | for `type`, which clicks the target and then types. `${NAME}` is filled in from the environment, for passwords. |
| `action.keys` | | for `press`: `space`, `ctrl+s`. Write the plus key as `plus`. |
| `action.amount` | | for `scroll`: steps, positive is up |
| `action.cooldown` | `1.0` | seconds before the target is looked for again |
| `priority` | `false` | after acting on it, start again from the first target |

`press` sends keys to whichever window has the focus. `none` only notices the target, which is useful for transitions.

### Selectors

**`color`** compares one pixel. It is the fastest and works for flat buttons that change color.
`point` and `rgb` are required, `tolerance` overrides `color_tolerance`.

**`template`** looks for an image. `path` is relative to the profile. The score goes from 0 to 1 and falls with
differences in shape, and with the largest difference in color or contrast in any part of the image. Without OpenCV
(`[vision]`) only a pixel-perfect copy is found.

**`text`** looks for words with OCR, ignoring case and letters that OCR confuses, like O and 0. A label that is exactly
the text scores 1, the text inside a longer line 0.96, and anything else less than 0.95. It needs `[ocr]`.

`template` and `text` also take:

| Key | Default | |
|---|---|---|
| `confidence` | `0.8`, text `0.95` | lowest score that counts |
| `index` | | which match to use when there are several: 1 is the first from the top left |
| `rect` | everywhere | `[x, y, width, height]` to search in. Smaller is faster and avoids lookalikes. |
| `offset` | `[0, 0]` | click this far from the middle of the match |

When several places match equally well and there is no `index`, the first one is used and `inspect` and `run` say so.

## `states`

Without states, all targets are watched all the time. With them, the run starts in the first state.

| Key | |
|---|---|
| `watch` | targets to look for, in this order |
| `transitions` | `{Target: state}`: after acting on the target, go to the state |
| `limits` | `{Target: n}`: use the target at most n times until the state changes |
| `timeout` | seconds after which the run fails if it is still in this state |
| `on_timeout` | go to this state instead of failing |

A state that watches nothing ends the run successfully. When a profile has one, running out of `--duration` before
reaching it is a failure.

## `regions`

Rectangles read by `run --ocr` and `inspect --ocr`. `ocr.mode` is `text` or `number`; a number is the first one in the
text, so `Gold: 1,250` gives 1250. A run reads its regions every two seconds and once more at the end.

## The original format

Profiles from before `schema_version` still work: `buttons` with `x`, `y`, `color` or `template`, plus `resolution`,
`monitor_buttons`, `max_actions` and `ocr_regions`. To convert one:

```bash
mousecoords studio new --from-profile old.yaml --output profiles/new
```
