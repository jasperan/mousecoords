# mousecoords

Automate a desktop program by what is on the screen, from a terminal.

You describe buttons in a YAML file: a pixel color, an image or a piece of text. mousecoords looks for them and
clicks. Before it touches the mouse, it can show you exactly what it sees. It is meant for programs without an API:
games, old business software, installers, kiosks.

![A terminal running a profile next to the demo game it plays](docs/media/run.gif)

That is a real run against the built-in demo game, slowed down so the clicks can be followed. Try it yourself:

```bash
uvx --from "mousecoords[all] @ git+https://github.com/jasperan/mousecoords" mousecoords demo smoke
```

```text
It works. The game was played to its end in 2.5s.
  clicks sent       14
  clicks received   14 (Harvest 10, Boost 3, Reset 1)
  looks at screen   26
```

The game lights up its buttons only when they can be used, so the run succeeds only if the screen is really read. On
Linux without a desktop the command starts a virtual display by itself, if `xvfb` is installed.

## Install

Python 3.10 or newer, with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install "mousecoords[all] @ git+https://github.com/jasperan/mousecoords"
mousecoords doctor
```

`pipx install` takes the same argument. `doctor` checks the machine and says what is missing.

| Platform | Notes |
|---|---|
| Linux | X11 only. Wayland does not let one program read or control another. The demo and `--overlay` need `python3-tk` when you use the system's Python. |
| Windows | Works without extra setup. |
| macOS | Allow Screen Recording and Accessibility for your terminal in System Settings. |

`[all]` can be split up: `[vision]` finds images that are not identical to the pixel, `[ocr]` reads text and also needs
the [tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) program, `[record]` records macros and listens
to keys in any window, `[tui]` draws the dashboard.

## Automate your own program

**1. Create a profile.** This makes `profiles/my_app/` with a commented `profile.yaml` and a place for images.

```bash
mousecoords profile create my_app
```

**2. Point at things.** Both commands print an entry to paste under `targets:`.

```bash
mousecoords coords -p my_app --yaml       # SPACE reads the pixel under the mouse
mousecoords capture -p my_app -n save     # SPACE on two corners saves an image of a button
```

CTRL does the same as SPACE and types nothing into your program. Both commands take the pointer away for a moment,
so that you get the button as it looks when the mouse is not on it.

```yaml
targets:
  - name: Save
    selectors:                # tried in order, the first hit wins
      - {type: template, path: assets/templates/save.png}
      - {type: color, point: [612, 480], rgb: [37, 99, 235]}
    action: {type: click, cooldown: 1.0}
```

**3. Look.** See what the profile finds right now. Nothing is clicked, and every miss comes with its reason.

```bash
mousecoords profile inspect my_app --annotate seen.png
```

<img src="docs/media/inspect.png" width="420" alt="The demo game with a labeled box around every target; the unusable Reset button is marked wrong color">

```text
desktop_demo: 2 of 3 targets found on the screen now
  found    Harvest  color     rgb(220, 70, 70) at (170, 300)
  found    Boost    template  match 1.00 at (310, 276)
  missing  Reset    color     off by 157 (tolerance 8): rgb(51, 55, 63) at (420, 300), wanted rgb(70, 120, 220)
```

**4. Rehearse, then run.** A dry run uses the same detection as a real one. It clicks nothing, so it stays in one state;
start it in another with `--state`. The report has a picture of every action.

```bash
mousecoords run -p my_app --dry-run --duration 30 --report rehearsal.html
mousecoords run -p my_app --report run.html
```

<img src="docs/media/report.png" width="640" alt="An HTML report listing each click with a cropped screenshot, the time and the matched color">

Ctrl+C stops a run. So does pushing the mouse into a corner of the screen. A run exits with 0 when it did its job, 1 when
it failed or ran out of time before a final state, and 130 when you stopped it.

## What a profile can do

- **Find** targets by pixel color, by image or by text, with fallbacks. A disabled button does not count as the enabled
  one, "Uninstall" does not count as "Install", and equal matches are pointed out so you can choose one.
- **Act**: click, double, right or middle click, type text, press keys, scroll or move the pointer.
- **Follow states**: watch different targets at different times, limit how often each is used, give up or take another
  way after a timeout, and end when done.
- **Fit other screens**: coordinates and images scale to the screen, or follow a window wherever it is. A run does not
  click through another window that covers it.
- **Read** numbers and text from regions of the screen.

The [profile reference](docs/profiles.md) has every key. The profile of the demo game is a
[complete example](mousecoords/profiles/desktop_demo/profile.yaml), and `mousecoords demo pack --output my_demo` gives you
a copy to change.

## Test a profile without a desktop

`inspect` also reads saved screenshots, so a profile can be checked in CI or on a server:

```bash
mousecoords profile inspect my_app --save-reference          # once, with the program open
mousecoords profile inspect my_app --reference --require-all # anywhere; exit code 1 if a target is missing
```

## Macros

For a fixed sequence, record it. Drags, mouse buttons, held keys and timing are kept.

```bash
mousecoords record -o login.json     # ESC stops. Passwords you type are recorded too.
mousecoords play login.json --dry-run
mousecoords play login.json --speed 2 --repeat 3
```

A macro is JSON and can be edited, for example to [wait for a color](docs/macros.md) before going on.

## Other commands

| Command | |
|---|---|
| `coords` | read positions and colors under the mouse |
| `ocr --region X,Y,W,H` | read text from a part of the screen |
| `watch --region X,Y,W,H --once` | wait until something changes |
| `windows` | list window titles and positions |
| `run --debug` | save a zip with the report, profile, settings and screenshots of a run |

Most commands take `--json` and set an exit code, so scripts and agents can use them. Every command has `--help`.

From Python, for logic that does not fit in a profile:

```python
import mousecoords

profile = mousecoords.load("my_app")
seen = mousecoords.look(profile)  # or look(profile, "screenshot.png")
if seen["Save"].found:
    result = mousecoords.run(profile, duration=30)
    print(result.stop_reason, result.counts)
```

## Good to know

- Debug bundles, reports and reference screenshots show what was on your screen. Look before you share them.
- Many online games forbid automation. Check the rules of the program you automate.
- Finding text is slower and less certain than finding an image. Give text selectors a `rect` to search in.
- On Windows and macOS only the main monitor is seen.

## Development

```bash
git clone https://github.com/jasperan/mousecoords && cd mousecoords
uv sync
uv run pytest          # with xvfb installed this includes real windows, clicks and keys
uv run ruff check
```

[CHANGELOG.md](CHANGELOG.md) lists what changed in 3.0 and how to move from 2.x. The project began as the
[five-line coordinate grabber](legacy/coords.py) that gave it its name.

[Mozilla Public License 2.0](LICENSE)
