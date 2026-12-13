"""Configuration, palettes, ramps, and preset persistence.

ASCII Terminal Studio keeps every visual option in a single dataclass so the
CLI, the interactive menu, saved presets and the player all use exactly the
same values.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Iterable


APP_ROOT = Path(__file__).resolve().parent
PRESETS_DIR = APP_ROOT / "presets"
OUTPUT_DIR = APP_ROOT / "output"
ASSETS_DIR = APP_ROOT / "assets"
USER_CONFIG_PATH = PRESETS_DIR / "user_config.json"
CUSTOM_PALETTES_PATH = PRESETS_DIR / "custom_palettes.json"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class StudioError(Exception):
    """Base class for errors that should be shown without a traceback."""


class ConfigError(StudioError):
    """Raised for invalid configuration values."""


class MediaError(StudioError):
    """Raised when media cannot be loaded or decoded."""


class ExportError(StudioError):
    """Raised when an export fails."""


# ---------------------------------------------------------------------------
# Media and ramps
# ---------------------------------------------------------------------------


SUPPORTED_IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
}
SUPPORTED_VIDEO_EXTENSIONS = {
    ".mp4",
    ".avi",
    ".mov",
    ".mkv",
}

DEFAULT_RAMP = " .'`^,:;-~=+*ox#MW8%B@"

RAMPS: dict[str, str] = {
    "classic": DEFAULT_RAMP,
    "light": " .:-=+*#%@",
    "fine": " .,:;irsXA253hMHGS#9B&@",
    "binary": " 01",
    "dots": " .:*#",
}

DEFAULT_BACKGROUND = "#04070f"


# ---------------------------------------------------------------------------
# Palettes
# ---------------------------------------------------------------------------


NAMED_COLORS: dict[str, str] = {
    "black": "#000000",
    "pure_black": "#000000",
    "navy": "#050814",
    "midnight": "#070b1a",
    "slate": "#0e1320",
    "warm_white": "#f5ece0",
    "warm": "#f2d6b8",
    "skin": "#eec2a2",
    "white": "#f2f5fa",
    "cyan": "#00f0ff",
    "green": "#28ff6e",
    "neon_green": "#39ff14",
    "amber": "#ffb020",
    "magenta": "#ff40b4",
    "rose": "#f4b6c2",
}


def _hex(value: str) -> str:
    return value.lower()


PALETTES: dict[str, dict[str, Any]] = {
    "rgb": {
        "label": "True RGB",
        "source": True,
        "saturation": 1.20,
        "accent": "#ffffff",
    },
    "cinematic": {
        "label": "Cinematic",
        "source": True,
        "cinematic": True,
        "saturation": 1.12,
        "accent": "#ffc38f",
    },
    "warm": {
        "label": "Warm Skin",
        "stops": ["#120804", "#5c2417", "#c06a3c", "#f2b37a", "#ffe6c9"],
        "source_mix": 0.18,
        "accent": "#ffc27a",
    },
    "cyan": {
        "label": "Cyan", 
        "stops": ["#01050a", "#06324a", "#0d8ca6", "#59e7ff", "#e6fdff"],
        "accent": "#7df9ff",
    },
    "green": {
        "label": "Neon Green",
        "stops": ["#000600", "#003b16", "#00a83c", "#39ff78", "#e0ffe8"],
        "accent": "#5dff9b",
    },
    "fire": {
        "label": "Fire",
        "stops": ["#050100", "#3d0500", "#b51d00", "#ff7a00", "#ffd24a", "#fff6d8"],
        "accent": "#ff9a3c",
    },
    "purple-blue": {
        "label": "Purple Blue",
        "stops": ["#030014", "#141a5e", "#4838c7", "#8e5cff", "#e3b8ff", "#fff3ff"],
        "accent": "#b38cff",
    },
    "grayscale": {
        "label": "Grayscale",
        "stops": ["#000000", "#2b2b2b", "#777777", "#c7c7c7", "#ffffff"],
        "accent": "#d8dee9",
    },
    "monochrome": {
        "label": "Monochrome",
        "solid": "#efe9db",
        "accent": "#efe9db",
    },
    "amber": {
        "label": "Amber CRT",
        "stops": ["#080400", "#3d2400", "#a86400", "#ffb020", "#fff1c4"],
        "accent": "#ffb020",
    },
}

PALETTE_ALIASES: dict[str, str] = {
    "truecolor": "rgb",
    "true-rgb": "rgb",
    "true_color": "rgb",
    "color": "rgb",
    "cine": "cinematic",
    "film": "cinematic",
    "skin": "warm",
    "warm-skin": "warm",
    "neon": "green",
    "neon-green": "green",
    "matrix": "green",
    "hacker": "green",
    "purple": "purple-blue",
    "purple_blue": "purple-blue",
    "violet": "purple-blue",
    "grey": "grayscale",
    "gray": "grayscale",
    "mono": "monochrome",
    "amber-crt": "amber",
    "crt": "amber",
}

_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,48}$")


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------


EFFECT_COMPONENTS = (
    "cinematic",
    "particles",
    "glitch",
    "floating",
    "matrix",
    "scan",
)

HYBRID_COMPONENTS = (
    "cinematic",
    "particles",
    "scan",
    "floating",
    "glitch",
)

EFFECTS = (
    "hybrid",
    "cinematic",
    "particles",
    "matrix",
    "glitch",
    "floating",
    "scan",
    "none",
)

EFFECT_ALIASES: dict[str, str] = {
    "reveal": "cinematic",
    "cinematic-reveal": "cinematic",
    "film": "cinematic",
    "formation": "particles",
    "particle": "particles",
    "particle-formation": "particles",
    "rain": "matrix",
    "matrix-rain": "matrix",
    "matrixrain": "matrix",
    "code-rain": "matrix",
    "scan-reveal": "scan",
    "float": "floating",
    "floaters": "floating",
    "scanline": "scan",
    "scanner": "scan",
    "static": "none",
    "off": "none",
    "default": "hybrid",
}


def normalize_effects(value: str | None) -> list[str]:
    """Return the expanded list of effect component names."""
    raw = (value or "hybrid").strip().lower()
    if not raw or raw in {"none", "static", "off"}:
        return []
    if raw in {"hybrid", "default"}:
        return list(HYBRID_COMPONENTS)

    parts = [p for p in re.split(r"[\s,+/]+", raw) if p]
    result: list[str] = []
    for part in parts:
        # Accept underscores as separators in friendly names such as
        # "matrix_rain" or "scan_reveal".
        part = EFFECT_ALIASES.get(part, EFFECT_ALIASES.get(part.replace("_", "-"), part))
        if part == "hybrid":
            for component in HYBRID_COMPONENTS:
                if component not in result:
                    result.append(component)
            continue
        if part not in EFFECT_COMPONENTS:
            raise ConfigError(
                f"unknown effect '{part}'. Choose from: "
                f"{', '.join(EFFECTS)}, or combine components with commas "
                f"({', '.join(EFFECT_COMPONENTS)})."
            )
        if part not in result:
            result.append(part)
    return result


def canonical_effect(value: str | None) -> str:
    """Validate an effect and return a compact display value."""
    raw = (value or "hybrid").strip().lower()
    if raw in EFFECT_ALIASES:
        raw = EFFECT_ALIASES[raw]
    if raw in {"hybrid", "none"}:
        return raw
    components = normalize_effects(raw)
    if not components:
        return "none"
    return ",".join(components)


# ---------------------------------------------------------------------------
# Color helpers
# ---------------------------------------------------------------------------


def parse_hex_color(value: Any, field_name: str = "color") -> tuple[int, int, int]:
    """Parse '#rgb', '#rrggbb' or a named color into an RGB tuple."""
    if isinstance(value, (tuple, list)) and len(value) == 3:
        try:
            rgb = tuple(int(component) for component in value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"invalid {field_name}: {value!r}") from exc
        if all(0 <= component <= 255 for component in rgb):
            return rgb  # type: ignore[return-value]
        raise ConfigError(f"{field_name} components must be between 0 and 255")
    if not isinstance(value, str):
        raise ConfigError(f"invalid {field_name}: {value!r}")
    text = value.strip().lower()
    if text in NAMED_COLORS:
        text = NAMED_COLORS[text]
    match = _COLOR_RE.match(text)
    if not match:
        raise ConfigError(
            f"invalid {field_name} '{value}'. Use a hex color such as #ffb86b."
        )
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def normalize_hex_color(value: Any, field_name: str = "color") -> str:
    rgb = parse_hex_color(value, field_name)
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def parse_color_stops(value: Any, field_name: str = "colors") -> list[str]:
    """Parse one color or a comma/space separated list of color stops."""
    if isinstance(value, (list, tuple)):
        raw_stops = list(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ConfigError(f"{field_name} cannot be empty")
        raw_stops = [part for part in re.split(r"[,\s]+", cleaned) if part]
    else:
        raise ConfigError(f"invalid {field_name}: {value!r}")
    if not raw_stops:
        raise ConfigError(f"{field_name} needs at least one color")
    return [normalize_hex_color(stop, field_name) for stop in raw_stops]


def resolve_ramp(value: str | None) -> str:
    if value is None:
        return DEFAULT_RAMP
    text = value.strip("\r\n")
    if text in RAMPS:
        return RAMPS[text]
    if not text:
        raise ConfigError("ramp cannot be empty")
    if "\n" in text or "\r" in text:
        raise ConfigError("ramp must be a single line of characters")
    if len(text) < 2:
        raise ConfigError("ramp needs at least two characters")
    if len(text) > 100:
        raise ConfigError("ramp is too long (maximum 100 characters)")
    return text


# ---------------------------------------------------------------------------
# Custom palette loading and saving
# ---------------------------------------------------------------------------


def _normalize_palette_entry(name: str, raw: Any) -> dict[str, Any]:
    if isinstance(raw, (list, tuple, str)):
        stops = parse_color_stops(raw, f"palette '{name}'")
        return {
            "label": name.replace("-", " ").replace("_", " ").title(),
            "stops": stops,
            "accent": stops[-1],
        }
    if not isinstance(raw, dict):
        raise ConfigError(f"palette '{name}' must be a list of colors or an object")

    stops_value = raw.get("stops", raw.get("colors"))
    solid_value = raw.get("solid")
    if stops_value is not None:
        stops = parse_color_stops(stops_value, f"palette '{name}'")
    elif solid_value is not None:
        stops = []
    else:
        raise ConfigError(
            f"palette '{name}' needs 'stops' (a list of colors) or 'solid'"
        )

    accent_raw = raw.get("accent", stops[-1] if stops else solid_value)
    accent = normalize_hex_color(accent_raw, f"palette '{name}' accent")
    spec: dict[str, Any] = {
        "label": str(raw.get("label") or name.replace("-", " ").replace("_", " ").title()),
        "accent": accent,
    }
    if stops:
        spec["stops"] = stops
    else:
        spec["solid"] = normalize_hex_color(solid_value, f"palette '{name}' solid")
    if "source_mix" in raw:
        try:
            spec["source_mix"] = max(0.0, min(1.0, float(raw["source_mix"])))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"palette '{name}' source_mix must be a number") from exc
    if "saturation" in raw:
        try:
            spec["saturation"] = max(0.2, min(3.0, float(raw["saturation"])))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"palette '{name}' saturation must be a number") from exc
    if "cinematic" in raw:
        spec["cinematic"] = bool(raw["cinematic"])
    if "source" in raw:
        spec["source"] = bool(raw["source"])
    return spec


def load_custom_palettes(path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = path or CUSTOM_PALETTES_PATH
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"could not read custom palettes from {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a JSON object of palettes")
    palettes: dict[str, dict[str, Any]] = {}
    for name, raw in data.items():
        if name in PALETTES:
            continue
        palettes[name] = _normalize_palette_entry(name, raw)
    return palettes


def all_palettes() -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {
        name: copy.deepcopy(spec) for name, spec in PALETTES.items()
    }
    try:
        custom = load_custom_palettes()
    except ConfigError:
        # A damaged custom palette file must not make the whole app unusable.
        custom = {}
    merged.update(custom)
    return merged


def palette_names(include_custom: bool = True) -> list[str]:
    names = list(PALETTES)
    if include_custom:
        try:
            names.extend(load_custom_palettes().keys())
        except ConfigError:
            pass
    return names


def _match_palette_name(text: str, available: list[str]) -> str | None:
    """Find a palette name, ignoring case and underscore/hyphen spelling."""
    folded = text.casefold()
    for candidate in available:
        if candidate.casefold() == folded:
            return candidate
    alt = text.replace("_", "-").replace(" ", "-")
    alt = PALETTE_ALIASES.get(alt, alt)
    for candidate in available:
        if candidate.casefold() == alt.casefold():
            return candidate
    return None


def resolve_palette_name(name: str | None) -> str:
    text = (name or "cinematic").strip().lower()
    text = PALETTE_ALIASES.get(text, text)
    available = palette_names()
    if text == "custom":
        return text
    matched = _match_palette_name(text, available)
    if matched is None:
        raise ConfigError(
            f"unknown palette '{name}'. Available palettes: "
            f"{', '.join(available)}, custom"
        )
    return matched


def palette_spec(name: str | None, colors: Any = None) -> dict[str, Any]:
    """Resolve a palette name to a rendering specification.

    A non-empty ``colors`` value always produces an ad-hoc gradient palette.
    Custom palette names come from presets/custom_palettes.json.
    """
    if colors:
        stops = parse_color_stops(colors, "colors")
        if len(stops) == 1:
            return {
                "label": "Custom",
                "solid": stops[0],
                "accent": stops[0],
            }
        return {
            "label": "Custom",
            "stops": stops,
            "accent": stops[-1],
        }

    resolved = resolve_palette_name(name)
    if resolved == "custom":
        raise ConfigError(
            "palette 'custom' needs --colors, for example "
            "--colors '#050510,#8e5cff,#ffe6ff'"
        )
    available = all_palettes()
    if resolved not in available:
        raise ConfigError(f"unknown palette '{name}'")
    spec = copy.deepcopy(available[resolved])
    spec.setdefault("label", resolved)
    if "stops" in spec:
        spec["stops"] = parse_color_stops(spec["stops"], f"palette '{resolved}'")
        spec["accent"] = normalize_hex_color(
            spec.get("accent", spec["stops"][-1]),
            f"palette '{resolved}' accent",
        )
    elif "solid" in spec:
        spec["solid"] = normalize_hex_color(
            spec["solid"], f"palette '{resolved}' solid"
        )
        spec["accent"] = normalize_hex_color(
            spec.get("accent", spec["solid"]), f"palette '{resolved}' accent"
        )
    else:
        spec["accent"] = normalize_hex_color(
            spec.get("accent", "#ffffff"), f"palette '{resolved}' accent"
        )
    return spec


def save_custom_palette(name: str, spec: dict[str, Any]) -> Path:
    name = name.strip()
    if not _NAME_RE.match(name):
        raise ConfigError(
            "palette name must be 1-49 letters, numbers, spaces, dashes or underscores"
        )
    if name.casefold() in {palette.casefold() for palette in (*PALETTES, "custom")}:
        raise ConfigError(f"'{name}' is a built-in palette; choose another name")

    raw: dict[str, Any] = {}
    path = CUSTOM_PALETTES_PATH
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"could not read {path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{path} must contain a JSON object")
    # Update in place when the same palette is saved with different casing.
    existing = next(
        (key for key in raw if key.casefold() == name.casefold()), None
    )
    if existing is not None:
        name = existing
    entry: dict[str, Any] = {}
    if spec.get("stops"):
        entry["stops"] = list(spec["stops"])
        entry["accent"] = spec.get("accent", spec["stops"][-1])
    elif spec.get("solid"):
        entry["solid"] = spec["solid"]
        entry["accent"] = spec.get("accent", spec["solid"])
    else:
        raise ConfigError("palette needs stops or a solid color")
    raw[name] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("w", encoding="utf-8") as handle:
            json.dump(raw, handle, indent=2)
            handle.write("\n")
    except OSError as exc:
        raise ConfigError(f"could not write {path}: {exc}") from exc
    return path


# ---------------------------------------------------------------------------
# App configuration
# ---------------------------------------------------------------------------


@dataclass
class AppConfig:
    # Playback grid
    width: int = 0
    density: float = 1.0
    speed: float = 1.0
    fps: int = 30
    particles: int = 1600
    ramp: str = DEFAULT_RAMP
    palette: str = "cinematic"
    colors: str = ""
    background: str = DEFAULT_BACKGROUND

    # Grading
    brightness: float = 1.04
    contrast: float = 1.06

    # Effects
    effect: str = "hybrid"
    glitch: float = 0.25
    scan_speed: float = 26.0
    reveal: float = 4.8
    cell_aspect: float = 0.5

    # Interface
    hud: bool = True
    loop: bool = True

    # Exports
    export_width: int = 150
    export_seconds: float = 6.0
    gif_fps: int = 10
    video_fps: int = 24

    def clone(self) -> "AppConfig":
        return copy.deepcopy(self)

    def update_from_dict(self, values: dict[str, Any] | None) -> "AppConfig":
        if not values:
            return self
        field_types = {item.name: item.type for item in fields(type(self))}
        for key, value in values.items():
            if key not in field_types or value is None:
                continue
            current = getattr(self, key)
            try:
                if isinstance(current, bool):
                    if isinstance(value, str):
                        value = value.strip().lower() in {"1", "true", "yes", "on"}
                    else:
                        value = bool(value)
                elif isinstance(current, int):
                    value = int(value)
                elif isinstance(current, float):
                    value = float(value)
                elif isinstance(current, str):
                    value = str(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"invalid value for {key}: {value!r}") from exc
            setattr(self, key, value)
        return self

    @classmethod
    def from_dict(cls, values: dict[str, Any] | None) -> "AppConfig":
        return cls().update_from_dict(values).validate()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def validate(self) -> "AppConfig":
        self.palette = resolve_palette_name(self.palette)
        if self.colors.strip():
            if self.palette != "custom":
                self.palette = "custom"
            palette_spec(self.palette, self.colors)
        else:
            palette_spec(self.palette)

        self.ramp = resolve_ramp(self.ramp)
        self.background = normalize_hex_color(self.background, "background")
        self.effect = canonical_effect(self.effect)

        ranges = {
            "width": (0, 400, "columns; use 0 for automatic"),
            "density": (0.35, 3.0, "density multiplier"),
            "speed": (0.1, 6.0, "playback speed"),
            "fps": (10, 60, "frames per second"),
            "particles": (0, 50000, "particle count"),
            "brightness": (0.2, 2.5, "brightness"),
            "contrast": (0.2, 3.0, "contrast"),
            "glitch": (0.0, 1.0, "glitch intensity"),
            "scan_speed": (2.0, 160.0, "scan speed"),
            "reveal": (0.3, 30.0, "reveal duration"),
            "cell_aspect": (0.3, 1.2, "cell aspect"),
            "export_width": (40, 320, "export width"),
            "export_seconds": (1.0, 60.0, "export duration"),
            "gif_fps": (5, 24, "GIF frame rate"),
            "video_fps": (10, 60, "video frame rate"),
        }
        for name, (low, high, label) in ranges.items():
            value = getattr(self, name)
            if not (low <= value <= high):
                raise ConfigError(
                    f"{name} ({label}) must be between {low:g} and {high:g}; "
                    f"got {value:g}"
                )
        if self.width and self.width < 20:
            raise ConfigError("width must be at least 20 columns (or 0 for auto)")
        return self


# ---------------------------------------------------------------------------
# Presets and config files
# ---------------------------------------------------------------------------


def slugify(name: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "_", name.strip()).strip("_").lower()
    if not text:
        raise ConfigError("name must contain at least one letter or number")
    return text[:60]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"file not found: {path}") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"could not read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a JSON object")
    return data


def resolve_file(name_or_path: str, kind: str = "file") -> Path:
    raw = Path(name_or_path).expanduser()
    if raw.exists():
        return raw.resolve()
    candidate = PRESETS_DIR / name_or_path
    if candidate.exists():
        return candidate.resolve()
    if kind == "preset":
        candidate = PRESETS_DIR / f"{name_or_path}.json"
        if candidate.exists():
            return candidate.resolve()
        # "Test One" is written as test_one.json; allow loading by the
        # friendly name as well as the exact filename.
        try:
            slug = slugify(name_or_path)
        except ConfigError:
            slug = ""
        if slug:
            candidate = PRESETS_DIR / f"{slug}.json"
            if candidate.exists():
                return candidate.resolve()
    raise ConfigError(f"{kind} not found: {name_or_path}")


def list_presets() -> list[str]:
    if not PRESETS_DIR.exists():
        return []
    names = []
    for path in sorted(PRESETS_DIR.glob("*.json")):
        if path.name in {"user_config.json", "custom_palettes.json"}:
            continue
        names.append(path.stem)
    return names


def load_preset(name_or_path: str) -> dict[str, Any]:
    path = resolve_file(name_or_path, "preset")
    if path.suffix.lower() != ".json":
        raise ConfigError(f"preset must be a .json file: {path}")
    return _read_json(path)


def load_config_file(name_or_path: str) -> dict[str, Any]:
    path = resolve_file(name_or_path, "config")
    return _read_json(path)


def save_json(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
    except OSError as exc:
        raise ConfigError(f"could not write {path}: {exc}") from exc
    return path


def save_user_config(config: AppConfig, path: Path | None = None) -> Path:
    target = path or USER_CONFIG_PATH
    return save_json(target, config.to_dict())


def save_preset(name: str, config: AppConfig) -> Path:
    clean = slugify(name)
    protected = {
        "cinematic_portrait",
        "matrix_rain",
        "cyber_glitch",
        "fire_scan",
        "neon_pulse",
        "ice_editorial",
        "rose_gold",
        "user_config",
        "custom_palettes",
    }
    if clean in protected:
        raise ConfigError(
            f"'{clean}' is a bundled preset. Choose a different preset name."
        )
    return save_json(PRESETS_DIR / f"{clean}.json", config.to_dict())


# ---------------------------------------------------------------------------
# Friendly descriptions
# ---------------------------------------------------------------------------


def effect_description(value: str) -> str:
    components = normalize_effects(value)
    if not components:
        return "static image"
    labels = {
        "cinematic": "cinematic reveal",
        "particles": "particle formation",
        "glitch": "glitch",
        "floating": "floating glyphs",
        "matrix": "matrix rain",
        "scan": "scan reveal",
    }
    return " + ".join(labels[item] for item in components)


def preset_summary(name: str) -> str:
    try:
        data = load_preset(name)
        config = AppConfig.from_dict(data)
        return f"{config.effect} / {config.palette} / {config.reveal:.1f}s reveal"
    except StudioError:
        return "invalid preset"


def iter_ramp_names() -> Iterable[str]:
    return RAMPS.keys()
