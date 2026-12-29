# Changelog

## 3.0.0

Runs, dry runs and `profile inspect` now share one detection engine, and that engine can show its work.

### Added

- `run --report FILE`: an HTML page with a picture of every action. `profile inspect --annotate FILE`: a marked screenshot.
- `profile inspect --image` and `--reference` check a profile against a saved screenshot, without a desktop.
- Every miss is explained: the color that was there, or the best score and where it was.
- `text` selectors, selector fallbacks, search areas, click offsets and per-selector confidence.
- Actions other than a left click: double, right and middle click, `type`, `press`, `scroll`, `move` and `none`.
- State timeouts, `run --state`, `index` for one of several equal matches, and `park_pointer` for buttons that light up
  under the mouse.
- `mousecoords.load`, `look` and `run` for Python programs.
- `scale_mode: window` makes coordinates follow a window. `mousecoords windows` lists titles.
- A state that watches nothing ends the run, so automations can finish.
- `coords --yaml`, `coords -p` and `capture -p` print entries ready to paste into a profile.
- `capture` and `ocr` take `--region` and `--image`; `watch` takes `--region` and `--once`; `play` takes `--dry-run`,
  `--repeat` and `--delay`.

### Fixed

- `--overlay` covered the target on Linux and swallowed the clicks. It now draws only frames around targets.
- Profiles with a `resolution` are scaled to the screen, as documented. Before, coordinates were used as they were.
- Playback turned right clicks into left clicks, drags into clicks and Ctrl+C into two separate keys.
- Playback and `press` never leave a key or button held, even after an emergency stop.
- An image of a single color matched anywhere, and a grayed-out button matched the enabled one.
- The mouse corner stops a run even when it finds nothing to click.
- The mouse works on Linux systems without `python3-tk`.
- Images are found next to their profile from any working directory.
- Numbers next to words containing an "e" could not be read.
- `--ocr` with `--once` returned nothing.
- `profile create` and `record` no longer overwrite existing files.
- Profiles are checked before a run, with the offending key in the message.
- `doctor` no longer reports a failure for not being root on Linux.

### Changed

- `run`, `automate` and `doctor` exit with 1 when they fail, and a run stopped with Ctrl+C exits with 130.
- `run` and `automate` need `-p`. Before, they started clicking for Antimatter Dimensions.
- One capture of the screen serves all targets of a look, instead of one per target.
- `profile create` needs a name and makes a pack from a starter file. Use `--from-profile antimatter_dimensions` for the
  previous contents.
- Own profiles live in `profiles/` in the working directory or in `$MOUSECOORDS_PROFILES`.
- The `demo` target is a small game, and `demo smoke` checks that it was won.
- Debug bundles have a new layout version (2). Bundles, reports and macros are readable only by their owner.
- `install.sh` installs the command with uv or pipx instead of cloning the repository.
- Python 3.10 or newer. The `keyboard` package is no longer used; without `pynput`, keys are read from the terminal.

### Removed

- The Python modules `automator`, `inspector` and `backends`. Use the commands or `load`, `look` and `run`.
- The `calculator` profile, which referred to images that were never included.

### Moving from 2.x

Profiles load as they are. Two things to check:

- If a profile sets `resolution` and you had already adjusted its coordinates to your screen, set `resolution` to your
  screen size or remove it.
- Scripts that ignored errors because `run` always exited with 0 will now see 1.
