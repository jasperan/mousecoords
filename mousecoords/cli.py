"""The command line. Heavy and desktop-only modules load inside the commands that use them."""

from __future__ import annotations

import argparse
import os
import re
import signal
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from threading import Event

from . import __version__
from .config import REFERENCE, TEMPLATES, Selector, selector_to_data, to_yaml
from .errors import CaptureError, ExpectedError, ProfileError
from .files import prepare
from .library import find_profile, list_profiles, user_profiles_dir
from .terminal import clean, paint, print_error, print_issues, print_json

# ----------------------------------------------------------------------
# Shared helpers
# ----------------------------------------------------------------------


@contextmanager
def _stop_on_signals() -> Iterator[Event]:
    """An event set by Ctrl+C or SIGTERM. A second Ctrl+C interrupts at once."""
    stop = Event()

    def handler(_signum, _frame) -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()

    previous = {number: signal.signal(number, handler) for number in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield stop
    finally:
        for number, old in previous.items():
            signal.signal(number, old)


def _screen(image: str | None = None):
    from .screen import ImageScreen, LiveScreen

    return ImageScreen(image) if image else LiveScreen()


def _checked_profile(target: str | None):
    """Load a profile and refuse to go on when it is broken."""
    from .validation import require_valid

    if target is None:
        raise ExpectedError("Say which profile to use.", "List them with: mousecoords profile list")
    return require_valid(find_profile(target))


def _placement(profile, frame):
    from .locator import place

    return place(profile, frame.size)


def _rect_type(text: str) -> tuple[int, int, int, int]:
    match = re.fullmatch(r"\s*(-?\d+),(-?\d+),(\d+),(\d+)\s*", text)
    if not match or not int(match[3]) or not int(match[4]):
        raise argparse.ArgumentTypeError(f"'{text}' is not X,Y,WIDTH,HEIGHT")
    return tuple(int(value) for value in match.groups())


def _point_type(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(-?\d+),(-?\d+)\s*", text)
    if not match:
        raise argparse.ArgumentTypeError(f"'{text}' is not X,Y")
    return int(match[1]), int(match[2])


def _positive(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = 0.0
    if not 0 < value < float("inf"):
        raise argparse.ArgumentTypeError(f"'{text}' is not a number greater than zero")
    return value


def _fraction(text: str) -> float:
    value = _positive(text)
    if value > 1:
        raise argparse.ArgumentTypeError(f"'{text}' is not between 0 and 1")
    return value


def _pick_rect(device) -> tuple[int, int, int, int]:
    """Ask for two corners with the mouse."""
    from .inputs import PICK_KEYS, key_reader

    corners = []
    with key_reader() as keys:
        for corner in ("one corner", "the opposite corner"):
            print(f"Point at {corner} and press SPACE or CTRL (Q quits).", file=sys.stderr)
            while (pressed := keys.get()) not in PICK_KEYS:
                if pressed in ("q", "esc"):
                    raise KeyboardInterrupt
            corners.append(device.position())
            print(f"  {corners[-1]}", file=sys.stderr)
    (x1, y1), (x2, y2) = corners
    if x1 == x2 or y1 == y2:
        raise ExpectedError("The two corners do not span an area.")
    return min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)


def _area(args):
    """The frame and rectangle a command works on, from options or the mouse."""
    screen = _screen(args.image)
    if args.region is None:
        if args.image:
            raise ExpectedError("--image needs --region X,Y,WIDTH,HEIGHT.")
        from .inputs import LiveInput, pointer_away

        device = LiveInput()
        args.region = _pick_rect(device)
        with pointer_away(device, screen.grab().size):
            frame = screen.grab()
    else:
        frame = screen.grab()
    if frame.clip(args.region) != args.region:
        raise ExpectedError(f"The region {args.region} is not inside the {frame.size[0]}x{frame.size[1]} screen.")
    return frame, args.region


# ----------------------------------------------------------------------
# Running profiles
# ----------------------------------------------------------------------


def cmd_run(args) -> int:
    from .inputs import LiveInput
    from .runtime import run_session
    from .terminal import PlainOutput, print_summary

    profile = _checked_profile(args.profile)
    if args.state is not None and args.state not in [state.name for state in profile.states]:
        names = ", ".join(state.name for state in profile.states) or "it has none"
        raise ExpectedError(f"Profile '{profile.name}' has no state '{args.state}' ({names}).")
    if args.report:
        prepare(args.report)  # find out about a bad path before clicking anything
    if args.debug or args.bundle_dir:
        Path(args.bundle_dir or "bundles").mkdir(parents=True, exist_ok=True)
    device = None if args.dry_run else LiveInput(failsafe=not args.no_failsafe)
    screen = _screen()
    observers, report = [], None
    if not args.json:
        observers.append(_run_output(args))
    if args.overlay:
        from .overlay import Overlay

        observers.append(Overlay())
    if args.report or args.debug or args.bundle_dir:
        from .report import Report

        report = Report()
        observers.append(report)

    with _stop_on_signals() as stop:
        result = run_session(
            profile,
            screen,
            device,
            command=args.command,
            dry_run=args.dry_run,
            once=args.once,
            duration=args.duration,
            ocr=args.ocr,
            state=args.state,
            stop=stop,
            observers=observers,
        )

    payload = result.to_dict()
    if args.report:
        payload["report_path"] = str(report.save(args.report))
    if args.debug or args.bundle_dir:
        from .bundles import create_bundle

        payload["bundle_path"] = str(create_bundle(args.bundle_dir or "bundles", profile, result, screen, report))
    if args.json:
        print_json(payload)
    else:
        print_summary(result, brief=not isinstance(observers[0], PlainOutput))
        for key, label in (("report_path", "Report"), ("bundle_path", "Debug bundle")):
            if key in payload:
                print(f"  {label}: {payload[key]}")
    if result.stop_reason == "interrupted":
        return 130
    return 0 if result.ok else 1


def _run_output(args):
    from .terminal import PlainOutput

    if not args.simple and sys.stdout.isatty():
        try:
            from .tui import Dashboard
        except ImportError:  # Rich is optional
            pass
        else:
            return Dashboard(failsafe=not args.no_failsafe)
    return PlainOutput(failsafe=not args.no_failsafe)


# ----------------------------------------------------------------------
# Profiles
# ----------------------------------------------------------------------


def cmd_profile_list(args) -> int:
    entries = list_profiles()
    if args.json:
        print_json([{"name": e.name, "path": str(e.path), "builtin": e.builtin} for e in entries])
        return 0
    width = max(len(entry.name) for entry in entries)
    for entry in entries:
        origin = "built in" if entry.builtin else str(entry.path)
        print(f"  {clean(entry.name).ljust(width)}  {paint(origin, 'dim')}")
    if all(entry.builtin for entry in entries):
        print(f"\nCreate your own with: mousecoords profile create NAME (in {user_profiles_dir()}/)")
    return 0


def _screen_size() -> tuple[int, int] | None:
    try:
        return _screen().grab().size
    except CaptureError:
        return None


def _create_pack(directory: Path, name: str | None, source: str | None, force: bool) -> int:
    from .studio import create_pack

    size = None if source else _screen_size()
    try:
        profile = create_pack(directory, name=name, source=source, screen_size=size, force=force)
    except FileExistsError as exc:
        raise ExpectedError(str(exc)) from exc
    print(f"Created {profile.path}")
    print("  assets/templates/   images of buttons to look for")
    print("  assets/reference/   a screenshot to test the profile against")
    print(f"\nEdit it, then see what it finds: mousecoords profile inspect {directory}")
    return 0


def cmd_profile_create(args) -> int:
    name = args.target or args.name
    if not name:
        raise ExpectedError("Give the new profile a name: mousecoords profile create NAME")
    if Path(name).name != name or name in (".", ".."):
        raise ExpectedError(
            f"'{name}' is not a plain name. Use `mousecoords studio new --output DIR` for another place."
        )
    return _create_pack(user_profiles_dir() / name, name, args.from_profile, args.force)


def cmd_studio_new(args) -> int:
    return _create_pack(Path(args.output), args.name, args.from_profile, args.force)


def cmd_profile_show(args) -> int:
    print(find_profile(_target(args)).path.read_text(encoding="utf-8").rstrip())
    return 0


def _target(args) -> str:
    target = args.target or args.name or args.path
    if target is None:
        raise ExpectedError("Say which profile to use.", "List them with: mousecoords profile list")
    return target


def cmd_profile_validate(args) -> int:
    from .validation import Issue, ValidationResult, validate_profile

    target = _target(args)
    try:
        result = validate_profile(find_profile(target))
    except ProfileError as exc:
        result = ValidationResult(target, target, [Issue("error", "profile_load_failed", str(exc))])
    if args.json:
        print_json(result.to_dict())
    else:
        verdict = paint("valid", "green", "bold") if result.ok else paint("not valid", "red", "bold")
        print(f"{clean(result.profile_name)} is {verdict}  {paint(result.source, 'dim')}")
        print_issues(result)
    return 0 if result.ok else 1


def cmd_profile_inspect(args) -> int:
    from .locator import Locator
    from .runtime import read_regions
    from .terminal import print_detections

    profile = _checked_profile(_target(args))
    image = args.image
    if args.reference:
        if profile.reference_path is None:
            raise ExpectedError(
                f"Profile '{profile.name}' has no reference screenshot.",
                "Save what is on the screen now with: --save-reference",
            )
        image = str(profile.reference_path)
    frame = _screen(image).grab()
    if args.save_reference:
        image = str(_save_reference(profile, frame))
    placement = _placement(profile, frame)
    detections = Locator(profile, args.confidence).locate_all(frame, placement)
    readings = read_regions(profile.regions, frame, placement) if args.ocr else {}
    found = sum(detection.found for detection in detections)

    if args.annotate:
        from .annotate import annotate

        regions = {region.name: placement.rect(region.rect) for region in profile.regions} if args.ocr else {}
        path = Path(args.annotate)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            annotate(frame, detections, regions).save(path)
        except ValueError as exc:
            raise ExpectedError(f"Cannot write '{path}': use a .png or .jpg file name.") from exc

    if args.json:
        print_json(_inspection(profile, image, detections, readings, args))
    else:
        where = f"in {image}" if image else "on the screen now"
        print(f"{clean(profile.name)}: {found} of {len(detections)} targets found {where}")
        print_detections(detections)
        for name, value in readings.items():
            print(
                f"  {paint('text   ', 'cyan')}  {clean(name)}  {clean(repr(value['text']))}  number {value['number']}"
            )
        if args.annotate:
            print(f"\nAnnotated screenshot: {args.annotate}")
    return 1 if args.require_all and found < len(detections) else 0


def _save_reference(profile, frame) -> Path:
    path = profile.path.parent / (profile.reference or REFERENCE)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.image.save(path)
    return path


def _inspection(profile, image, detections, readings, args) -> dict:
    buttons = []
    for detection in detections:
        best = detection.best
        entry = {
            "name": detection.target.name,
            "detected": detection.found,
            "detector": best.selector.type,
            "score": best.score,
            "detail": best.detail,
            "matches": best.alike if detection.found else 0,
            "click_point": {"x": best.point[0], "y": best.point[1]} if best.point else None,
        }
        if best.bounds:
            entry["match_bounds"] = dict(zip(("x", "y", "width", "height"), best.bounds))
        if best.selector.type == "color":
            tolerance = best.selector.tolerance
            entry["expected_color"] = list(best.selector.rgb)
            entry["actual_color"] = list(best.actual) if best.actual else None
            entry["tolerance"] = profile.color_tolerance if tolerance is None else tolerance
        elif best.selector.type == "template":
            entry["template"] = best.selector.path
            entry["resolved_template"] = str(profile.resolve_asset(best.selector.path))
        entry["attempts"] = [
            {"detector": a.selector.type, "detected": a.found, "score": a.score, "detail": a.detail}
            for a in detection.attempts
        ]
        buttons.append(entry)
    found = sum(detection.found for detection in detections)
    payload = {
        "profile_name": profile.name,
        "source": profile.source,
        "image": image,
        "ok": found == len(detections),
        "button_count": len(detections),
        "detected_count": found,
        "buttons": buttons,
        "ocr": readings,
    }
    if args.annotate:
        payload["annotated_path"] = args.annotate
    return payload


# ----------------------------------------------------------------------
# Reading the screen
# ----------------------------------------------------------------------


def cmd_coords(args) -> int:
    from .inputs import PICK_KEYS, LiveInput, key_reader, pointer_away

    profile = _checked_profile(args.profile) if args.profile else None
    device, screen = LiveInput(), _screen()

    def show() -> None:
        point = device.position()
        frame = screen.grab()
        hovered = frame.pixel(point)
        with pointer_away(device, frame.size):
            frame = screen.grab()
        rgb = frame.pixel(point)
        if rgb is None:
            raise ExpectedError(f"The mouse is at {point}, outside the captured screen.")
        if rgb != hovered:
            note = f"Under the pointer it is rgb{hovered}. This is the color without it."
            print(paint(note, "dim", stream=sys.stderr), file=sys.stderr)
        x, y = point
        if profile:
            point = _placement(profile, frame).to_profile(point)
        if args.json:
            import json

            print(json.dumps({"x": point[0], "y": point[1], "rgb": list(rgb)}), flush=True)
        elif args.yaml:
            _print_target(f"target_{x}_{y}", Selector(type="color", point=point, rgb=rgb))
        else:
            from .terminal import swatch

            code = "#{:02x}{:02x}{:02x}".format(*rgb)
            print(f"({point[0]:>5}, {point[1]:>5})  rgb{rgb!s:<16} {code}  {swatch(rgb)}", flush=True)

    if args.once:
        show()
        return 0
    print("SPACE or CTRL reads the pixel under the mouse. Q or ESC quits.", file=sys.stderr)
    with key_reader() as keys:
        while (pressed := keys.get()) not in ("q", "esc"):
            if pressed in PICK_KEYS:
                show()
    return 0


def _print_target(name: str, selector: Selector) -> None:
    """A target ready to paste under ``targets:``."""
    snippet = to_yaml([{"name": name, "selectors": [selector_to_data(selector)]}])
    print("".join(f"  {line}\n" for line in snippet.splitlines()), end="", flush=True)


def cmd_capture(args) -> int:
    frame, rect = _area(args)
    name = args.name or f"button_{rect[0]}_{rect[1]}"
    if Path(name).name != name:
        raise ExpectedError(f"'{name}' is not a plain name. Choose the directory with --output.")
    if args.profile:
        directory, reference = find_profile(args.profile).path.parent / TEMPLATES, f"{TEMPLATES}/{name}.png"
    else:
        directory = Path(args.output or "templates")
        reference = (directory / f"{name}.png").as_posix()
    path = directory / f"{name}.png"
    if path.exists() and not args.force:
        raise ExpectedError(f"'{path}' already exists. Use --force to replace it.")
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.crop(rect).save(path)
    print(f"Saved {path} ({rect[2]}x{rect[3]})\n", file=sys.stderr)
    _print_target(name, Selector(type="template", path=reference))
    return 0


def cmd_ocr(args) -> int:
    from .vision import parse_number, read_text

    frame, rect = _area(args)
    text = read_text(frame.crop(rect))
    number = parse_number(text)
    if args.json:
        print_json({"region": list(rect), "text": text, "number": number})
    else:
        print(clean(text) if text else paint("no text found", "dim", stream=sys.stderr))
        if number is not None:
            print(paint(f"number: {number:.15g}", "dim"))
    return 0


def cmd_watch(args) -> int:
    from .watcher import watch

    if args.region:
        rect = args.region
    elif args.pick:
        from .inputs import PICK_KEYS, LiveInput, key_reader

        device = LiveInput()
        print("Point at the pixel to watch and press SPACE or CTRL.", file=sys.stderr)
        with key_reader() as keys:
            while keys.get() not in PICK_KEYS:
                pass
        rect = (*device.position(), 1, 1)
    elif args.x is not None and args.y is not None:
        rect = (args.x, args.y, 1, 1)
    else:
        raise ExpectedError("Say what to watch: -x X -y Y, --region X,Y,WIDTH,HEIGHT, or --pick to use the mouse.")

    count = 0
    if not args.json:
        what = f"({rect[0]}, {rect[1]})" if rect[2:] == (1, 1) else f"{rect[2]}x{rect[3]} at ({rect[0]}, {rect[1]})"
        print(f"Watching {what}. Ctrl+C stops.", file=sys.stderr)
    with _stop_on_signals() as stop:
        for change in watch(
            _screen(), rect, threshold=args.threshold, interval=args.interval, duration=args.duration, stop=stop
        ):
            count += 1
            if args.json:
                import json
                from dataclasses import asdict

                print(json.dumps(asdict(change)), flush=True)
            else:
                stamp = time.strftime("%H:%M:%S", time.localtime(change.timestamp))
                print(f"{stamp}  rgb{change.before} -> rgb{change.after}  changed by {change.delta}", flush=True)
            if args.once:
                return 0
    if args.once:
        return 1
    if not args.json:
        print(f"{count} changes.", file=sys.stderr)
    return 0


def cmd_windows(args) -> int:
    from .windows import list_windows

    windows = list_windows()
    if args.json:
        names = ("x", "y", "width", "height")
        print_json([{"title": window.title, **dict(zip(names, window.rect))} for window in windows])
        return 0
    for window in windows:
        x, y, width, height = window.rect
        print(f"{f'{width}x{height}':>10}  at {f'({x}, {y})':<14} {clean(window.title)}")
    if not windows:
        print("No titled windows.", file=sys.stderr)
    return 0


# ----------------------------------------------------------------------
# Macros
# ----------------------------------------------------------------------


def cmd_record(args) -> int:
    from .inputs import load_pyautogui
    from .recorder import Recorder

    path = Path(args.output) if args.output else Path("recordings") / time.strftime("macro-%Y%m%d-%H%M%S.json")
    if path.exists() and not args.force:
        raise ExpectedError(f"'{path}' already exists. Use --force to replace it.")
    load_pyautogui()  # a clear error when there is no desktop
    try:
        import pynput  # noqa: F401
    except ImportError as exc:
        raise ExpectedError("Recording needs pynput.", "Install mousecoords[record].") from exc
    announce = partial(
        print, "Recording mouse and keyboard, passwords included. ESC stops.", file=sys.stderr, flush=True
    )
    macro = Recorder(record_moves=args.moves).record(announce)
    if not macro.events:
        print("Nothing was recorded.", file=sys.stderr)
        return 1
    macro.save(path)
    print(f"Saved {len(macro.events)} events over {macro.duration:.1f}s to {path}")
    return 0


def cmd_play(args) -> int:
    from .recorder import Macro, Player

    macro = Macro.load(args.input)
    if args.dry_run:
        for event in macro.events:
            print(f"{event.timestamp / args.speed:8.3f}s  {clean(event.describe())}")
        return 0

    from .inputs import LiveInput

    device = LiveInput(failsafe=not args.no_failsafe)
    with _stop_on_signals() as stop:
        length = f"{len(macro.events)} events, {macro.duration / args.speed:.1f}s"
        print(f"Playing {clean(args.input)} ({length}) in {args.delay:g}s. Ctrl+C stops.", file=sys.stderr)
        if stop.wait(args.delay):
            return 130
        player = Player(device, _screen(), stop)
        try:
            passes = player.play(macro, args.speed, repeat=0 if args.loop else args.repeat)
        except device.failsafe_error:
            raise ExpectedError("Stopped by the failsafe: the mouse was in a corner of the screen.") from None
        for reason in player.skipped_keys.values():
            print(f"{paint('warning:', 'yellow', stream=sys.stderr)} skipped, {clean(reason)}", file=sys.stderr)
        print(f"Played {passes} time{'s' if passes != 1 else ''}.", file=sys.stderr)
        return 130 if stop.is_set() and not args.loop else 0


# ----------------------------------------------------------------------
# Everything else
# ----------------------------------------------------------------------


def cmd_doctor(args) -> int:
    from .doctor import collect_diagnostics, diagnostics_to_dict

    checks = collect_diagnostics()
    summary = diagnostics_to_dict(checks)
    if args.json:
        print_json(summary)
        return 0 if summary["ok"] else 1
    for check in checks:
        if check.passed:
            mark = paint("ok      ", "green")
        else:
            mark = paint("missing ", "red") if check.required else paint("optional", "yellow")
        print(f"  {mark}  {check.name:<10} {clean(check.detail)}")
    if summary["ok"]:
        print(f"\n{paint('Ready.', 'green', 'bold')} Try it: mousecoords demo smoke")
        return 0
    print(f"\n{paint('Not ready.', 'red', 'bold')} Fix the lines marked missing.")
    return 1


def cmd_bundle_inspect(args) -> int:
    from .bundles import inspect_bundle

    info = inspect_bundle(args.bundle)
    if args.json:
        print_json(info)
        return 0
    for key, value in info["manifest"].items():
        print(f"  {clean(key):<16} {clean(value)}")
    print("\nFiles")
    for name in info["files"]:
        print(f"  {clean(name)}")
    return 0


def cmd_demo_launch(args) -> int:
    from .demo import launch

    launch(state_file=args.state_file, ready_file=args.ready_file, duration=args.duration, position=args.at)
    return 0


def cmd_demo_pack(args) -> int:
    from .studio import create_pack

    try:
        profile = create_pack(args.output, name=args.name, source="desktop_demo", force=args.force)
    except FileExistsError as exc:
        raise ExpectedError(str(exc)) from exc
    print(f"Created {profile.path}")
    print("  Open the game:  mousecoords demo launch")
    print(f"  Play it:        mousecoords run -p {args.output}")
    return 0


def cmd_demo_smoke(args) -> int:
    from .demo import needs_virtual_display, smoke, under_virtual_display

    if needs_virtual_display():
        return under_virtual_display(args.arguments)
    payload = smoke(profile=args.profile, bundle_dir=args.bundle_dir, debug=args.debug, report=args.report)
    if args.json:
        print_json(payload)
        return 0 if payload["success"] else 1
    if not payload["success"]:
        raise ExpectedError(payload["error"])
    run, game = payload["automation"], payload["demo_state"]
    clicks = ", ".join(f"{name} {count}" for name, count in game["counters"].items())
    print(f"{paint('It works.', 'green', 'bold')} The game was played to its end in {run['elapsed_seconds']:.1f}s.")
    print(f"  clicks sent       {run['stats']['Total Clicks']}")
    print(f"  clicks received   {game['total_clicks']} ({clicks})")
    print(f"  looks at screen   {run['cycle_count']}")
    for key, label in (("report_path", "report"), ("bundle_path", "debug bundle")):
        if key in run:
            print(f"  {label:<17} {run[key]}")
    return 0


# ----------------------------------------------------------------------
# Arguments
# ----------------------------------------------------------------------

_OVERVIEW = """\
Automate a desktop program by what is on the screen.

  try it        mousecoords demo smoke
  set up        mousecoords profile create NAME
  look          mousecoords profile inspect NAME --annotate seen.png
  rehearse      mousecoords run -p NAME --dry-run --duration 10 --report run.html
  run           mousecoords run -p NAME
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mousecoords", description=_OVERVIEW, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", action="version", version=f"mousecoords {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", title="commands")

    def add(where, name: str, handler, help_text: str, **options) -> argparse.ArgumentParser:
        sub = where.add_parser(name, help=help_text, description=help_text, **options)
        sub.set_defaults(handler=handler)
        return sub

    def group(name: str, help_text: str):
        sub = commands.add_parser(name, help=help_text, description=help_text)
        sub.set_defaults(handler=lambda _args: sub.print_help() or 2)
        return sub.add_subparsers(dest="action", metavar="ACTION", title="actions")

    def json_flag(sub, help_text: str = "print JSON") -> None:
        sub.add_argument("--json", action="store_true", help=help_text)

    def area_flags(sub) -> None:
        sub.add_argument("--region", type=_rect_type, metavar="X,Y,W,H", help="area, instead of asking for two corners")
        sub.add_argument("--image", metavar="FILE", help="read a saved screenshot instead of the screen")

    # Running
    for name, help_text in (("run", "run a profile"), ("automate", "the same as run")):
        sub = add(commands, name, cmd_run, help_text)
        sub.add_argument("-p", "--profile", help="name, YAML file or pack directory")
        sub.add_argument("--dry-run", action="store_true", help="look, but do not touch the mouse or keyboard")
        sub.add_argument("--once", action="store_true", help="look once and stop")
        sub.add_argument("--duration", type=_positive, metavar="SECONDS", help="stop after this long")
        sub.add_argument("--state", metavar="NAME", help="start in this state of the profile")
        sub.add_argument("--report", metavar="FILE", help="write an HTML report with a picture of every action")
        sub.add_argument("--ocr", action="store_true", help="read the profile's text regions")
        sub.add_argument("--overlay", action="store_true", help="frame the targets on the desktop")
        sub.add_argument("--simple", action="store_true", help="plain lines instead of the dashboard")
        json_flag(sub, "print a JSON summary at the end and nothing else")
        sub.add_argument("--debug", action="store_true", help="save a debug bundle (contains screenshots)")
        sub.add_argument("--bundle-dir", metavar="DIR", help="where to save the debug bundle (default: bundles)")
        sub.add_argument("--no-failsafe", action="store_true", help="keep going when the mouse is in a corner")

    # Profiles
    profile = group("profile", "create, check and inspect profiles")
    json_flag(add(profile, "list", cmd_profile_list, "list the profiles you can use by name"))
    sub = add(profile, "create", cmd_profile_create, "create a profile pack in profiles/")
    sub.add_argument("target", nargs="?", metavar="NAME")
    sub.add_argument("-n", "--name", help=argparse.SUPPRESS)
    sub.add_argument("--from-profile", metavar="PROFILE", help="copy this profile and its images")
    sub.add_argument("--force", action="store_true", help="write into an existing directory")

    def target_arguments(sub) -> None:
        sub.add_argument("target", nargs="?", metavar="PROFILE", help="name, YAML file or pack directory")
        sub.add_argument("-n", "--name", help=argparse.SUPPRESS)
        sub.add_argument("--path", help=argparse.SUPPRESS)

    target_arguments(add(profile, "show", cmd_profile_show, "print a profile"))
    sub = add(profile, "validate", cmd_profile_validate, "check a profile for mistakes")
    target_arguments(sub)
    json_flag(sub)
    sub = add(profile, "inspect", cmd_profile_inspect, "show what a profile finds on the screen, without clicking")
    target_arguments(sub)
    source = sub.add_mutually_exclusive_group()
    source.add_argument("--image", metavar="FILE", help="look at a saved screenshot; needs no desktop")
    source.add_argument("--reference", action="store_true", help="look at the profile's own reference screenshot")
    source.add_argument("--save-reference", action="store_true", help="keep this look as the reference screenshot")
    sub.add_argument("--annotate", metavar="FILE", help="save the screenshot with every target marked")
    sub.add_argument("--ocr", action="store_true", help="read the text regions too")
    sub.add_argument("--confidence", type=_fraction, metavar="0-1", help="use this instead of the profile's values")
    sub.add_argument("--require-all", action="store_true", help="exit with 1 unless every target is found")
    json_flag(sub)

    studio = group("studio", "create a profile pack anywhere")
    sub = add(studio, "new", cmd_studio_new, "create a profile pack")
    sub.add_argument("--output", required=True, metavar="DIR", help="directory for the pack")
    sub.add_argument("--name", help="profile name (default: the directory name)")
    sub.add_argument("--from-profile", metavar="PROFILE", help="copy this profile and its images")
    sub.add_argument("--force", action="store_true", help="write into an existing directory")

    # Reading the screen
    sub = add(commands, "coords", cmd_coords, "read positions and colors under the mouse")
    sub.add_argument("--once", action="store_true", help="read the current position and exit")
    sub.add_argument("-p", "--profile", help="give coordinates the way this profile counts them (window, scale)")
    style = sub.add_mutually_exclusive_group()
    style.add_argument("--yaml", action="store_true", help="print targets to paste into a profile")
    json_flag(style, "print one JSON object per line")
    sub = add(commands, "capture", cmd_capture, "save an image of a button to look for")
    sub.add_argument("-n", "--name", help="file name without .png")
    where = sub.add_mutually_exclusive_group()
    where.add_argument("-p", "--profile", help="save into this profile's assets/templates")
    where.add_argument("-o", "--output", metavar="DIR", help="directory (default: templates)")
    sub.add_argument("--force", action="store_true", help="replace an existing file")
    area_flags(sub)
    sub = add(commands, "ocr", cmd_ocr, "read text from a part of the screen")
    area_flags(sub)
    json_flag(sub)
    sub = add(commands, "watch", cmd_watch, "report when a pixel or area changes")
    sub.add_argument("-x", type=int, help="pixel to watch")
    sub.add_argument("-y", type=int, help="pixel to watch")
    sub.add_argument("--region", type=_rect_type, metavar="X,Y,W,H", help="area to watch")
    sub.add_argument("--pick", action="store_true", help="choose the pixel with the mouse")
    sub.add_argument("-t", "--threshold", type=_positive, default=10.0, help="color distance to report (default: 10)")
    sub.add_argument("-i", "--interval", type=_positive, default=0.5, metavar="SECONDS", help="default: 0.5")
    sub.add_argument("-d", "--duration", type=_seconds, default=0, metavar="SECONDS", help="default: 0, no limit")
    sub.add_argument("--once", action="store_true", help="exit with 0 at the first change, 1 if there was none")
    json_flag(sub, "print one JSON object per change")
    json_flag(add(commands, "windows", cmd_windows, "list window titles and positions"))

    # Macros
    sub = add(commands, "record", cmd_record, "record mouse and keyboard to a macro")
    sub.add_argument("-o", "--output", metavar="FILE", help="default: recordings/macro-<time>.json")
    sub.add_argument("--moves", action="store_true", help="record mouse movement too")
    sub.add_argument("--force", action="store_true", help="replace an existing file")
    sub = add(commands, "play", cmd_play, "play a macro")
    sub.add_argument("input", metavar="FILE")
    sub.add_argument("-s", "--speed", type=_positive, default=1.0, help="2 is twice as fast (default: 1)")
    times = sub.add_mutually_exclusive_group()
    times.add_argument("-r", "--repeat", type=_count, default=1, metavar="N", help="play N times")
    times.add_argument("-l", "--loop", action="store_true", help="repeat until stopped")
    sub.add_argument("--delay", type=_seconds, default=3.0, metavar="SECONDS", help="wait before starting (default: 3)")
    sub.add_argument("--dry-run", action="store_true", help="print the events and do nothing")
    sub.add_argument("--no-failsafe", action="store_true", help="keep going when the mouse is in a corner")

    # Setup
    demo = group("demo", "a small built-in game to try mousecoords on")
    sub = add(demo, "smoke", cmd_demo_smoke, "open the game, win it, and check that every click arrived")
    sub.add_argument("-p", "--profile", help="play with this profile instead of desktop_demo")
    sub.add_argument("--report", metavar="FILE", help="write an HTML report of the run")
    sub.add_argument("--debug", action="store_true", help="save a debug bundle")
    sub.add_argument("--bundle-dir", metavar="DIR", help="where to save the debug bundle")
    json_flag(sub)
    sub = add(demo, "launch", cmd_demo_launch, "open the game")
    sub.add_argument("--at", type=_point_type, default=(120, 120), metavar="X,Y", help="window position")
    sub.add_argument("--duration", type=_positive, metavar="SECONDS", help="close after this long")
    sub.add_argument("--state-file", metavar="FILE", help="keep the score in this JSON file")
    sub.add_argument("--ready-file", metavar="FILE", help="create this file once the window is up")
    sub = add(demo, "pack", cmd_demo_pack, "copy the game's profile to edit it")
    sub.add_argument("--output", required=True, metavar="DIR")
    sub.add_argument("--name", default="demo_lab", help="profile name (default: demo_lab)")
    sub.add_argument("--force", action="store_true", help="write into an existing directory")
    json_flag(add(commands, "doctor", cmd_doctor, "check what this machine is missing"))
    bundle = group("bundle", "look inside a debug bundle")
    sub = add(bundle, "inspect", cmd_bundle_inspect, "print the manifest and file list")
    sub.add_argument("bundle", metavar="FILE")
    json_flag(sub)
    return parser


def _count(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number above zero")
    return int(text)


def _seconds(text: str) -> float:
    return 0.0 if text.strip() in ("0", "0.0") else _positive(text)


def main(argv: list[str] | None = None) -> int:
    """Run a command and return its exit code."""
    arguments = sys.argv[1:] if argv is None else list(argv)
    parser = build_parser()
    args = parser.parse_args(arguments)
    args.arguments = arguments
    if args.command is None:
        parser.print_help()
        return 0
    try:
        return args.handler(args) or 0
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        # The reader went away (`| head`). Do not fail again while flushing at exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (ExpectedError, OSError) as exc:
        if getattr(args, "json", False):
            print_json({"ok": False, "error": str(exc)})
        print_error(str(exc), getattr(exc, "hint", None))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
