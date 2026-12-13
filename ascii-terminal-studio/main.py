"""ASCII Terminal Studio - animated true-color ASCII for your terminal.

Run with no arguments for the interactive menu, or point it at a photo/video.
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time
from pathlib import Path

from config import (
    APP_ROOT,
    ASSETS_DIR,
    EFFECTS,
    OUTPUT_DIR,
    USER_CONFIG_PATH,
    AppConfig,
    ExportError,
    MediaError,
    StudioError,
    effect_description,
    list_presets,
    load_config_file,
    load_preset,
    palette_names,
    palette_spec,
    save_custom_palette,
    save_preset,
    save_user_config,
)
from processors.image_processor import detect_media_kind
from renderer import exporters
from renderer.player import CONTROLS, Player
from renderer.terminal_renderer import enable_ansi

VERSION = "1.0.0"
DEFAULT_MEDIA = ASSETS_DIR / "demo_portrait.jpg"
BANNER = """\
  +--------------------------------------------------------------------+
  |                                                                    |
  |     A S C I I   T E R M I N A L   S T U D I O                      |
  |                                                                    |
  |     true-color photo + video playback, entirely in your terminal   |
  |                                                                    |
  +--------------------------------------------------------------------+
"""


# ---------------------------------------------------------------------------
# CLI parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Render photos and videos as animated, true-color ASCII directly in "
            "the terminal. Run without a media path for the interactive menu."
        ),
        epilog="""\
examples:
  python main.py assets/demo_portrait.jpg
  python main.py assets/demo_portrait.jpg --preset cinematic_portrait
  python main.py clip.mp4 --palette green --effect matrix_rain --fps 30
  python main.py photo.png --width 120 --density 1.2 --background '#04070f'
  python main.py photo.png --export all --export-width 150
  python main.py photo.png --export gif --play
  python main.py --list-palettes
  python main.py --list-presets

controls:
  SPACE pause   R restart   S save PNG   +/- density
  C palette     E effect    H HUD/help   ESC quit
""",
    )

    parser.add_argument("media", nargs="?", help="photo or video file to play")
    parser.add_argument("--menu", action="store_true", help="open the interactive menu")

    look = parser.add_argument_group("look and playback")
    look.add_argument("--width", "--resolution", dest="width", type=int, help="maximum columns (0 = auto)")
    look.add_argument("--density", type=float, help="character density multiplier (0.35-3.0)")
    look.add_argument("--speed", type=float, help="video playback speed (default 1.0)")
    look.add_argument("--fps", type=int, help="target frames per second (default 30)")
    look.add_argument("--particles", type=int, help="particle formation count")
    look.add_argument("--ramp", help="named ramp or literal character ramp")
    look.add_argument("--palette", help="rgb, cinematic, warm, cyan, green, fire, purple-blue, grayscale, monochrome, amber, custom")
    look.add_argument("--colors", help="custom gradient stops, e.g. '#050510,#8e5cff,#ffe6ff'")
    look.add_argument("--background", "--bg", dest="background", help="background hex color")
    look.add_argument("--brightness", type=float, help="image brightness (default 1.04)")
    look.add_argument("--contrast", type=float, help="image contrast (default 1.06)")
    look.add_argument("--effect", help="hybrid, cinematic, particles, glitch, floating, matrix, scan, none, or a comma combination")
    look.add_argument("--glitch", "--glitch-intensity", dest="glitch", type=float, help="glitch intensity 0.0-1.0")
    look.add_argument("--scan-speed", type=float, help="scan reveal speed in rows/second")
    look.add_argument("--reveal", "--reveal-duration", dest="reveal", type=float, help="reveal duration in seconds")
    look.add_argument("--cell-aspect", type=float, help="character width/height ratio (default 0.5)")
    look.add_argument("--no-hud", dest="hud", action="store_false", default=None, help="hide the status/help HUD")
    look.add_argument("--no-loop", dest="loop", action="store_false", default=None, help="stop at the end of a video")
    look.add_argument("--force-play", action="store_true", help="allow playback when stdout is redirected")
    look.add_argument("--max-seconds", type=float, default=0.0, help="stop playback after N seconds (0 = no limit)")

    presets = parser.add_argument_group("config and presets")
    presets.add_argument("--preset", help="load a visual preset by name or path")
    presets.add_argument("--config", help="load settings from a JSON file")
    presets.add_argument("--save-config", action="store_true", help="save current settings as presets/user_config.json")
    presets.add_argument("--save-preset", metavar="NAME", help="save current settings as a preset")
    presets.add_argument("--save-palette", metavar="NAME", help="save the active colors as a custom palette")

    exports = parser.add_argument_group("exports")
    exports.add_argument("--export", choices=("png", "gif", "mp4", "txt", "all"), help="export files and exit (unless --play)")
    exports.add_argument("--export-only", action="store_true", help="force export-only mode")
    exports.add_argument("--play", action="store_true", help="with --export, play while exporting in the background")
    exports.add_argument("--out", help="output folder or base filename")
    exports.add_argument("--export-width", type=int, help="export grid width in columns (default 150)")
    exports.add_argument("--export-seconds", type=float, help="animated export duration")
    exports.add_argument("--gif-fps", type=int, help="GIF frame rate")
    exports.add_argument("--video-fps", type=int, help="MP4 frame rate")

    info = parser.add_argument_group("information")
    info.add_argument("--list-palettes", action="store_true", help="list palettes and exit")
    info.add_argument("--list-presets", action="store_true", help="list presets and exit")
    info.add_argument("--list-effects", action="store_true", help="list effects and exit")
    info.add_argument("--list-ramps", action="store_true", help="list named ramps and exit")
    info.add_argument("--version", action="version", version=f"ASCII Terminal Studio {VERSION}")
    info.add_argument("--debug", action="store_true", help="show tracebacks for errors")
    return parser


# ---------------------------------------------------------------------------
# Config assembly
# ---------------------------------------------------------------------------


def build_config(args: argparse.Namespace) -> AppConfig:
    config = AppConfig()
    if args.config:
        config.update_from_dict(load_config_file(args.config))
    if args.preset:
        config.update_from_dict(load_preset(args.preset))
    overrides = {
        "width": args.width,
        "density": args.density,
        "speed": args.speed,
        "fps": args.fps,
        "particles": args.particles,
        "ramp": args.ramp,
        "palette": args.palette,
        "colors": args.colors,
        "background": args.background,
        "brightness": args.brightness,
        "contrast": args.contrast,
        "effect": args.effect,
        "glitch": args.glitch,
        "scan_speed": args.scan_speed,
        "reveal": args.reveal,
        "cell_aspect": args.cell_aspect,
        "hud": args.hud,
        "loop": args.loop,
        "export_width": args.export_width,
        "export_seconds": args.export_seconds,
        "gif_fps": args.gif_fps,
        "video_fps": args.video_fps,
    }
    config.update_from_dict(overrides)
    if args.colors:
        config.palette = "custom"
    config.validate()
    return config


def _save_actions(args: argparse.Namespace, config: AppConfig) -> bool:
    saved = False
    if args.save_palette:
        spec = (
            palette_spec("custom", config.colors)
            if config.colors
            else palette_spec(config.palette)
        )
        path = save_custom_palette(args.save_palette, spec)
        config.palette = args.save_palette.strip()
        config.colors = ""
        config.validate()
        print(f"Saved palette: {path}")
        saved = True
    if args.save_preset:
        path = save_preset(args.save_preset, config)
        print(f"Saved preset:  {path}")
        saved = True
    if args.save_config:
        path = save_user_config(config)
        print(f"Saved settings: {path}")
        saved = True
    return saved


def resolve_media(raw: str | None) -> Path:
    if not raw:
        raise MediaError("a media path is required")
    path = Path(raw).expanduser()
    if not path.exists():
        candidate = APP_ROOT / raw
        if candidate.exists():
            path = candidate
    if not path.exists():
        raise MediaError(f"media not found: {raw}")
    if not path.is_file():
        raise MediaError(f"not a file: {path}")
    return path.resolve()


# ---------------------------------------------------------------------------
# Information commands
# ---------------------------------------------------------------------------


def list_palettes() -> None:
    from config import all_palettes

    builtins = all_palettes()
    print("Available palettes:\n")
    for name, spec in builtins.items():
        label = spec.get("label", name)
        kind = "gradient" if spec.get("stops") else (
            "solid" if spec.get("solid") else "true color"
        )
        print(f"  {name:<15} {label:<16} {kind}")
    print("\n  custom          via --colors '#112233,#ffaa00,#ffffff'")
    print("  Use --save-palette NAME to keep custom colors.")


def list_effects() -> None:
    print("Available effects:\n")
    for name in EFFECTS:
        print(f"  {name:<12} {effect_description(name)}")
    print("\n  Combine with commas: --effect 'cinematic,particles,glitch'")
    print("  Components: cinematic, particles, glitch, floating, matrix, scan")


def list_ramps() -> None:
    from config import RAMPS

    print("Named ramps:\n")
    for name, ramp in RAMPS.items():
        print(f"  {name:<10} {ramp!r}")
    print("\n  Any literal ramp is accepted too, e.g. --ramp ' .:-=+*#%@'")


def print_presets() -> None:
    names = list_presets()
    if not names:
        print("No presets found.")
        return
    from config import preset_summary

    print("Available presets:\n")
    for name in names:
        print(f"  {name:<22} {preset_summary(name)}")
    print(f"\n  Preset files live in: {APP_ROOT / 'presets'}")


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


class ProgressPrinter:
    def __init__(self, enabled: bool):
        self.enabled = enabled and sys.stderr.isatty()
        self.last = -1
        self.wrote = False
        self.started = time.monotonic()

    def __call__(self, fraction: float, message: str) -> None:
        if not self.enabled:
            return
        percent = max(0, min(100, int(round(fraction * 100))))
        if percent == self.last and percent not in (0, 100):
            return
        self.last = percent
        self.wrote = True
        elapsed = time.monotonic() - self.started
        sys.stderr.write(f"\r  {percent:3d}%  {message:<52}  {elapsed:5.1f}s")
        sys.stderr.flush()

    def close(self) -> None:
        if self.wrote:
            sys.stderr.write("\n")
            sys.stderr.flush()
            self.wrote = False


def perform_export(
    media: Path,
    config: AppConfig,
    kind: str,
    base_path: Path,
    progress=None,
) -> list[Path]:
    kind = kind.lower()
    if kind == "all":
        return exporters.export_all(media, config, base_path, progress)
    function = {
        "png": exporters.export_png,
        "gif": exporters.export_gif,
        "mp4": exporters.export_mp4,
        "txt": exporters.export_txt,
    }.get(kind)
    if function is None:
        raise ExportError(f"unknown export type '{kind}'")
    target = base_path.with_suffix(f".{kind}")
    return [function(media, config, target, progress)]


def export_and_report(
    media: Path,
    config: AppConfig,
    kind: str,
    out: str | None,
    verbose: bool = True,
) -> int:
    base = exporters.resolve_output_base(media, out)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    printer = ProgressPrinter(verbose)
    if verbose and not printer.enabled:
        print(f"Exporting {kind.upper()} ...", flush=True)
    started = time.monotonic()
    try:
        paths = perform_export(media, config, kind, base, printer)
    finally:
        printer.close()
    elapsed = time.monotonic() - started
    for path in paths:
        print(f"Exported: {path}")
    print(f"Done in {elapsed:.1f}s")
    return 0


class BackgroundExport:
    def __init__(
        self,
        media: Path,
        config: AppConfig,
        kind: str,
        base: Path,
        notices: queue.Queue,
    ):
        self.media = media
        self.config = config.clone()
        self.kind = kind
        self.base = base
        self.notices = notices
        self.paths: list[Path] = []
        self.error: BaseException | None = None
        self.thread = threading.Thread(
            target=self._run, name="ascii-export", daemon=True
        )

    def start(self) -> None:
        self.thread.start()

    def active(self) -> bool:
        return self.thread.is_alive()

    def _run(self) -> None:
        try:
            self.paths = perform_export(
                self.media, self.config, self.kind, self.base, None
            )
            self.notices.put(("done", list(self.paths)))
        except BaseException as exc:  # noqa: BLE001 - reported after playback
            self.error = exc
            self.notices.put(("error", str(exc)))


# ---------------------------------------------------------------------------
# Playback
# ---------------------------------------------------------------------------


def play_media(
    config: AppConfig,
    media: Path,
    force_play: bool,
    max_seconds: float,
    notice_queue: queue.Queue | None = None,
    background_active=None,
) -> Player:
    player = Player(
        config,
        media,
        allow_non_tty=force_play,
        max_seconds=max_seconds,
        notice_queue=notice_queue,
        background_active=background_active,
    )
    player.run()
    return player


def play_with_background_export(
    config: AppConfig,
    media: Path,
    kind: str,
    out: str | None,
    force_play: bool,
    max_seconds: float,
) -> int:
    base = exporters.resolve_output_base(media, out)
    notices: queue.Queue = queue.Queue()
    job = BackgroundExport(media, config, kind, base, notices)
    job.start()
    print(f"Background export started: {kind} -> {base}.*")
    player: Player | None = None
    try:
        player = play_media(
            config,
            media,
            force_play=force_play,
            max_seconds=max_seconds,
            notice_queue=notices,
            background_active=job.active,
        )
    finally:
        if job.thread.is_alive():
            print("\nWaiting for the background export to finish...")
        job.thread.join()
    if player is not None:
        for saved in player.saved_paths:
            print(f"Saved frame: {saved}")
        for message in player.export_messages:
            print(message)
    if job.error is not None:
        raise job.error
    for path in job.paths:
        print(f"Exported: {path}")
    return 0


# ---------------------------------------------------------------------------
# Interactive menu
# ---------------------------------------------------------------------------


def _clear_menu() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\x1b[2J\x1b[H")
        sys.stdout.flush()


def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value or default


def _wait() -> None:
    try:
        input("\nPress Enter to continue...")
    except EOFError:
        pass


def _replace_config(target: AppConfig, source: AppConfig) -> None:
    target.update_from_dict(source.to_dict())


def _menu_config() -> AppConfig:
    config = AppConfig()
    if USER_CONFIG_PATH.exists():
        try:
            config.update_from_dict(load_config_file(str(USER_CONFIG_PATH))).validate()
        except StudioError as exc:
            print(f"Could not load saved settings: {exc}")
    return config


def _menu_status(config: AppConfig, media: Path | None) -> None:
    source = str(media) if media else "no media selected"
    print(f"  media: {source}")
    print(f"  look:  {config.effect} | {config.palette} | {config.background}")
    print(f"  grid:  {'auto' if not config.width else config.width} width | "
          f"{config.fps} fps | {config.density:.2f} density")
    print(f"  files: {APP_ROOT / 'output'}")
    print()


def _menu_choose_media(media: Path | None) -> Path | None:
    default = str(media) if media else str(DEFAULT_MEDIA if DEFAULT_MEDIA.exists() else "")
    raw = _ask("Photo or video path", default)
    if not raw:
        return media
    try:
        path = resolve_media(raw)
        kind = detect_media_kind(path)
    except StudioError as exc:
        print(f"\n  error: {exc}")
        _wait()
        return media
    print(f"\n  Selected {kind}: {path}")
    return path


def _menu_play(config: AppConfig, media: Path | None) -> None:
    if media is None:
        print("\n  Choose a photo or video first.")
        _wait()
        return
    if not sys.stdout.isatty():
        print("\n  Playback needs an interactive terminal.")
        _wait()
        return
    try:
        player = play_media(config, media, force_play=False, max_seconds=0.0)
    except (StudioError, KeyboardInterrupt) as exc:
        if isinstance(exc, KeyboardInterrupt):
            print()
        else:
            print(f"\n  error: {exc}")
        _wait()
        return
    for saved in player.saved_paths:
        print(f"Saved frame: {saved}")
    for message in player.export_messages:
        print(message)
    _wait()


def _menu_presets(config: AppConfig) -> None:
    while True:
        _clear_menu()
        print(BANNER)
        names = list_presets()
        print("Presets\n")
        if not names:
            print("  No presets found.")
        for index, name in enumerate(names, start=1):
            from config import preset_summary

            print(f"  {index:>2}. {name:<24} {preset_summary(name)}")
        print(f"   s. Save current settings as a new preset")
        print("   0. Back\n")
        choice = _ask("Preset", "0")
        if choice in ("0", ""):
            return
        if choice.lower() == "s":
            name = _ask("New preset name")
            if not name:
                continue
            try:
                path = save_preset(name, config)
                print(f"\n  Saved preset: {path}")
            except StudioError as exc:
                print(f"\n  error: {exc}")
            _wait()
            continue
        try:
            selected = names[int(choice) - 1]
        except (ValueError, IndexError):
            print("\n  Invalid selection.")
            _wait()
            continue
        try:
            candidate = config.clone()
            candidate.update_from_dict(load_preset(selected)).validate()
            _replace_config(config, candidate)
            print(f"\n  Applied preset '{selected}'.")
        except (StudioError, ValueError) as exc:
            print(f"\n  error: {exc}")
        _wait()


def _menu_palettes(config: AppConfig) -> None:
    while True:
        _clear_menu()
        print(BANNER)
        names = palette_names()
        print("Palettes\n")
        for index, name in enumerate(names, start=1):
            try:
                spec = palette_spec(name)
                label = spec.get("label", name)
            except StudioError:
                label = "invalid"
            marker = "*" if name == config.palette else " "
            print(f"  {marker} {index:>2}. {name:<18} {label}")
        print("     c. Create a custom gradient palette")
        print("     0. Back\n")
        choice = _ask("Palette", "0")
        if choice in ("0", ""):
            return
        if choice.lower() == "c":
            name = _ask("New palette name")
            stops = _ask("Color stops, dark to light (comma separated)")
            if not name or not stops:
                continue
            try:
                spec = palette_spec("custom", stops)
                path = save_custom_palette(name, spec)
                config.palette = name.strip()
                config.colors = ""
                config.validate()
                print(f"\n  Saved and applied palette: {path}")
            except StudioError as exc:
                print(f"\n  error: {exc}")
            _wait()
            continue
        try:
            selected = names[int(choice) - 1]
            config.palette = selected
            config.colors = ""
            config.validate()
            print(f"\n  Palette: {selected}")
        except (ValueError, IndexError):
            print("\n  Invalid selection.")
        except StudioError as exc:
            print(f"\n  error: {exc}")
        _wait()


def _menu_effects(config: AppConfig) -> None:
    while True:
        _clear_menu()
        print(BANNER)
        print("Effects\n")
        for index, name in enumerate(EFFECTS, start=1):
            marker = "*" if name == config.effect else " "
            print(f"  {marker} {index:>2}. {name:<12} {effect_description(name)}")
        print("     0. Back")
        print("     You can also type a combination, e.g. cinematic,particles,glitch\n")
        choice = _ask("Effect", "0")
        if choice in ("0", ""):
            return
        if choice.isdigit():
            try:
                choice = EFFECTS[int(choice) - 1]
            except IndexError:
                print("\n  Invalid selection.")
                _wait()
                continue
        try:
            candidate = config.clone()
            candidate.effect = choice
            candidate.validate()
            _replace_config(config, candidate)
            print(f"\n  Effect: {choice} ({effect_description(choice)})")
        except StudioError as exc:
            print(f"\n  error: {exc}")
        _wait()


def _menu_settings(config: AppConfig) -> None:
    fields = (
        "width", "density", "speed", "fps", "particles", "ramp", "palette",
        "colors", "background", "brightness", "contrast", "effect", "glitch",
        "scan_speed", "reveal", "cell_aspect", "hud", "loop", "export_width",
        "export_seconds", "gif_fps", "video_fps",
    )
    while True:
        _clear_menu()
        print(BANNER)
        print("Settings\n")
        print(
            f"  width={config.width}  density={config.density}  fps={config.fps}\n"
            f"  effect={config.effect}\n"
            f"  palette={config.palette}  background={config.background}\n"
            f"  brightness={config.brightness}  contrast={config.contrast}  "
            f"reveal={config.reveal}  glitch={config.glitch}\n"
            f"  export_width={config.export_width}  "
            f"export_seconds={config.export_seconds}"
        )
        print("\n  Type 'name value' to change a setting, or press Enter to go back.")
        print("  Example: width 110     |  palette fire     |  effect scan,glitch")
        print("  Fields: " + ", ".join(fields) + "\n")
        raw = _ask("Setting")
        if not raw:
            return
        parts = raw.split(None, 1)
        if len(parts) != 2 or parts[0] not in fields:
            print("\n  Use: name value")
            _wait()
            continue
        name, value = parts
        try:
            candidate = config.clone()
            candidate.update_from_dict({name: value}).validate()
            _replace_config(config, candidate)
            print(f"\n  {name} = {getattr(config, name)}")
        except StudioError as exc:
            print(f"\n  error: {exc}")
        _wait()


def _menu_exports(config: AppConfig, media: Path | None) -> None:
    _clear_menu()
    print(BANNER)
    if media is None:
        media = _menu_choose_media(media)
        if media is None:
            return
    print(f"Export media: {media}\n")
    print("  1. PNG still")
    print("  2. Animated GIF")
    print("  3. ASCII MP4")
    print("  4. Plain TXT")
    print("  5. Everything")
    print("  0. Back\n")
    choice = _ask("Format", "1")
    kind = {"1": "png", "2": "gif", "3": "mp4", "4": "txt", "5": "all"}.get(choice)
    if not kind:
        return
    width_raw = _ask("Export width (columns)", str(config.export_width))
    try:
        candidate = config.clone()
        candidate.export_width = int(width_raw)
        candidate.validate()
        _replace_config(config, candidate)
    except (ValueError, StudioError) as exc:
        print(f"\n  error: {exc}")
        _wait()
        return
    base = exporters.resolve_output_base(media, None)
    printer = ProgressPrinter(True)
    try:
        paths = perform_export(media, config, kind, base, printer)
    except (StudioError, OSError) as exc:
        printer.close()
        print(f"\n  error: {exc}")
        _wait()
        return
    finally:
        printer.close()
    print()
    for path in paths:
        print(f"  Saved: {path}")
    _wait()


def _menu_help() -> None:
    _clear_menu()
    print(BANNER)
    print("Controls\n")
    print("  SPACE   pause / resume")
    print("  R       restart the reveal and video")
    print("  S       save the current frame as PNG")
    print("  + / -   increase / decrease character density")
    print("  C       cycle palettes")
    print("  E       cycle effects")
    print("  H       toggle the HUD")
    print("  ESC     exit and restore the terminal\n")
    print("Exports\n")
    print("  PNG still, animated GIF, ASCII MP4 and TXT are available from the")
    print("  menu or CLI. Exports default to 150 columns. GIF/MP4 render the")
    print("  full reveal and effects.\n")
    print("Typical commands\n")
    print("  python main.py assets/demo_portrait.jpg")
    print("  python main.py photo.jpg --preset cinematic_portrait")
    print("  python main.py clip.mp4 --effect matrix_rain --palette green")
    print("  python main.py photo.jpg --export all --export-width 150")
    _wait()


def interactive_menu() -> int:
    config = _menu_config()
    media: Path | None = DEFAULT_MEDIA if DEFAULT_MEDIA.exists() else None
    try:
        while True:
            _clear_menu()
            print(BANNER)
            _menu_status(config, media)
            print("  1. Play")
            print("  2. Choose photo or video")
            print("  3. Presets")
            print("  4. Palettes")
            print("  5. Effects")
            print("  6. Export")
            print("  7. Settings")
            print("  8. Help and controls")
            print("  9. Save current settings")
            print("  0. Exit\n")
            choice = _ask("Select", "1" if media else "2")
            if choice in ("0", "q", "quit", "exit"):
                return 0
            if choice == "1":
                _menu_play(config, media)
            elif choice == "2":
                media = _menu_choose_media(media)
            elif choice == "3":
                _menu_presets(config)
            elif choice == "4":
                _menu_palettes(config)
            elif choice == "5":
                _menu_effects(config)
            elif choice == "6":
                _menu_exports(config, media)
            elif choice == "7":
                _menu_settings(config)
            elif choice == "8":
                _menu_help()
            elif choice == "9":
                try:
                    path = save_user_config(config)
                    print(f"\n  Saved settings: {path}")
                except StudioError as exc:
                    print(f"\n  error: {exc}")
                _wait()
            else:
                print("\n  Invalid selection.")
                _wait()
    except (EOFError, KeyboardInterrupt):
        print()
        return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _tiny_banner() -> None:
    print(BANNER)
    print("Non-interactive session detected.")
    print("Examples:")
    print("  python main.py assets/demo_portrait.jpg")
    print("  python main.py photo.jpg --preset cinematic_portrait")
    print("  python main.py photo.jpg --export all")
    print("  python main.py --menu")
    print("\nUse --force-play to write ANSI playback to a redirected stream.")
    print(f"Docs: {APP_ROOT / 'README.md'}")


def main(argv: list[str] | None = None) -> int:
    enable_ansi()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_args)

    try:
        if args.list_palettes:
            list_palettes()
            return 0
        if args.list_presets:
            print_presets()
            return 0
        if args.list_effects:
            list_effects()
            return 0
        if args.list_ramps:
            list_ramps()
            return 0
        if args.menu:
            return interactive_menu()
        if not raw_args:
            if sys.stdout.isatty() and sys.stdin.isatty():
                return interactive_menu()
            _tiny_banner()
            return 0

        config = build_config(args)
        if args.export_only and not args.export:
            raise StudioError("--export-only requires --export TYPE")
        if args.export and args.play and args.export_only:
            raise StudioError("--play and --export-only cannot be combined")

        saved_anything = _save_actions(args, config)
        if not args.media:
            if saved_anything and not args.export:
                return 0
            raise StudioError(
                "a media path is required, for example: "
                "python main.py assets/demo_portrait.jpg"
            )

        media = resolve_media(args.media)
        detect_media_kind(media)

        if args.export:
            play_along = bool(args.play and sys.stdout.isatty())
            if args.play and not play_along:
                print(
                    "Playback needs an interactive terminal; exporting only.",
                    file=sys.stderr,
                )
            if play_along:
                max_seconds = args.max_seconds
                return play_with_background_export(
                    config,
                    media,
                    args.export,
                    args.out,
                    args.force_play,
                    max_seconds,
                )
            return export_and_report(media, config, args.export, args.out, True)

        if not sys.stdout.isatty() and not args.force_play:
            raise StudioError(
                "stdout is not an interactive terminal. Use --force-play to "
                "render ANSI output, or --export TYPE to save files."
            )
        max_seconds = args.max_seconds
        if not sys.stdout.isatty() and args.force_play and max_seconds <= 0:
            max_seconds = 2.0
        player = play_media(
            config,
            media,
            force_play=args.force_play,
            max_seconds=max_seconds,
        )
        for saved in player.saved_paths:
            print(f"Saved frame: {saved}")
        for message in player.export_messages:
            print(message)
        return 0

    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except BrokenPipeError:
        return 0
    except (StudioError, OSError, ValueError) as exc:
        if getattr(args, "debug", False):
            raise
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - defensive last resort
        if getattr(args, "debug", False):
            raise
        print(f"unexpected error: {exc}", file=sys.stderr)
        print("Run again with --debug for a traceback.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
