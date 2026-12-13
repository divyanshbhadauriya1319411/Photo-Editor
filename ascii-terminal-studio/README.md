# ASCII Terminal Studio

Professional animated ASCII photo and video playback, rendered as true-color
Unicode/ASCII directly inside your terminal. No browser, GUI toolkit, Pygame or
separate window: every frame is composed in memory and written to the terminal
with ANSI escape sequences.

The project ships with a portrait demo (`assets/demo_portrait.jpg`) tuned to
show off facial detail, cinematic reveal, particle formation, floating glyphs
and scanlines.

```text
  +--------------------------------------------------------------------+
  |     A S C I I   T E R M I N A L   S T U D I O                      |
  |     true-color photo + video playback, entirely in your terminal   |
  +--------------------------------------------------------------------+
```

---

## Highlights

- **Entirely in-terminal playback** with 24-bit ANSI color and a single frame
  write per update to minimize flicker.
- **Photos and videos**: JPG, JPEG, PNG, WEBP, BMP and MP4, AVI, MOV, MKV.
- **Aspect-ratio preservation** with automatic terminal fitting, centering,
  HUD space reservation, resize handling, and a tuned cell aspect ratio.
- **Eight combinable effects**: cinematic reveal, particle formation, glitch,
  floating glyphs, matrix rain, scan reveal, plus hybrid and none.
- **Twelve palettes**: true RGB, cinematic, warm skin, cyan, neon green, fire,
  purple-blue, grayscale, monochrome, amber CRT, rose gold and teal film, with
  arbitrary custom gradients via `--colors`.
- **Exports**: plain TXT, PNG still, animated GIF and ASCII MP4, including a
  background mode that keeps playing while the file renders.
- **Persistent presets, palettes and settings** in editable JSON files.
- **Clean lifecycle**: alternate screen, hidden cursor, guaranteed restoration
  on exit, Ctrl+C or errors; adaptive frame pacing on slower terminals.

---

## Install and run

Requires **Python 3.10+** (tested on Python 3.10 and 3.12) and a terminal with
ANSI true-color support. Windows Terminal, iTerm2, WezTerm, Kitty and modern
Linux terminals all work well.

```powershell
cd ascii-terminal-studio
python -m pip install -r requirements.txt
python main.py assets/demo_portrait.jpg
```

Run with **no arguments** for the interactive menu:

```powershell
python main.py
```

Non-interactive sessions (pipes, CI logs, redirected output) print a short
banner instead. Use `--menu` to force the menu, or `--force-play` to write ANSI
frames to a redirected stream.

### Dependencies

| Package | Purpose |
| --- | --- |
| Pillow | image decoding, EXIF rotation, resizing, PNG/GIF export |
| NumPy | grading, glyph mapping, effect simulation, fast rasterization |
| OpenCV | video decode and MP4 export |
| Colorama | optional Windows ANSI compatibility |

Rich and Pygame are deliberately **not** used.

---

## Controls during playback

| Key | Action |
| --- | --- |
| `SPACE` | Pause / resume |
| `R` | Restart the reveal and video |
| `S` | Save the current frame as a PNG |
| `+` / `=` | Increase character density |
| `-` / `_` | Decrease character density |
| `C` | Cycle palettes |
| `E` | Cycle effects |
| `H` | Toggle the HUD |
| `?` | Show the controls notice |
| `ESC` / `Q` | Exit and restore the terminal |

The HUD shows the active file, effect, palette, grid size, frame rate, video
progress and a background-export badge. It automatically collapses to one line
on short terminals and disappears on very small ones.

---

## CLI examples

```powershell
# Primary demo
python main.py assets/demo_portrait.jpg

# Named looks
python main.py assets/demo_portrait.jpg --preset cinematic_portrait
python main.py assets/demo_portrait.jpg --preset cyber_glitch
python main.py assets/demo_portrait.jpg --preset rose_gold

# Palettes, effects and a custom ramp
python main.py assets/demo_portrait.jpg --palette fire --effect scan,floating
python main.py assets/demo_portrait.jpg --palette rgb --ramp " .:-=+*#%@"
python main.py assets/demo_portrait.jpg --effect matrix_rain --palette green

# Custom colors and background
python main.py assets/demo_portrait.jpg --colors "#050510,#8e5cff,#ffe6ff" `
  --background "#020208"

# Fixed grid, slower reveal, higher density
python main.py assets/demo_portrait.jpg --width 120 --density 1.15 `
  --reveal 6 --fps 30

# Video playback
python main.py assets/demo_reel.mp4 --speed 1.0 --no-loop

# Current frame, stills and animations
python main.py assets/demo_portrait.jpg --export png
python main.py assets/demo_portrait.jpg --export all --export-width 150
python main.py assets/demo_portrait.jpg --export gif --export-seconds 5
python main.py assets/demo_portrait.jpg --export all --play
```

Run `python main.py --help` for the full option list, and use
`--list-palettes`, `--list-presets`, `--list-effects` or `--list-ramps` to
inspect the built-in catalog.

### Main options

| Option | Description |
| --- | --- |
| `media` | Photo or video path (optional; menu when omitted) |
| `--width`, `--resolution` | Maximum playback columns, `0` = automatic |
| `--density` | Character density multiplier, `0.35`–`3.0` |
| `--speed` | Video playback speed, `0.1`–`6.0` |
| `--fps` | Target playback frame rate, `10`–`60` (default `30`) |
| `--particles` | Particle formation budget |
| `--ramp` | Named ramp or literal characters |
| `--palette` | Built-in or saved palette name |
| `--colors` | Custom gradient stops, e.g. `#050510,#8e5cff,#ffe6ff` |
| `--background`, `--bg` | Background hex color or named color |
| `--brightness`, `--contrast` | Source grading before conversion |
| `--effect` | Effect name or comma combination |
| `--glitch`, `--glitch-intensity` | Glitch strength, `0.0`–`1.0` |
| `--scan-speed` | Scan reveal speed in rows/second |
| `--reveal`, `--reveal-duration` | Reveal duration in seconds |
| `--cell-aspect` | Character width/height ratio (default `0.5`) |
| `--no-hud` | Hide the status/help HUD |
| `--no-loop` | Stop at the end of a video |
| `--force-play` | Render ANSI frames to a redirected stdout |
| `--max-seconds` | Stop playback after N seconds |
| `--preset` | Load a named or file-based preset |
| `--config` | Load settings from a JSON file |
| `--save-config` | Save current settings to `presets/user_config.json` |
| `--save-preset NAME` | Save current settings as a new preset |
| `--save-palette NAME` | Save active colors as a custom palette |
| `--export {txt,png,gif,mp4,all}` | Export files and exit |
| `--export-only` | Force export-only mode |
| `--play` | Play while exporting in the background |
| `--out` | Output folder or base filename |
| `--export-width` | Export grid width in columns (default `150`) |
| `--export-seconds` | Animated export duration in seconds (default `6`; video capped at source length) |
| `--gif-fps`, `--video-fps` | Animated export frame rates |
| `--list-*`, `--version` | Catalog and version information |
| `--debug` | Show a traceback instead of a friendly error |

Settings precedence is:

```text
defaults < --config file < --preset < explicit CLI flags
```

---

## Effects

Effects can be used alone or combined with commas, spaces, `+` or `/`:

```powershell
python main.py photo.jpg --effect cinematic,particles,glitch
python main.py photo.jpg --effect "scan + floating"
```

| Effect | What it does |
| --- | --- |
| `cinematic` | Radial, eased reveal with dimmed leading edge |
| `particles` | Glyphs stream in from outside the frame and lock into place |
| `glitch` | Deterministic torn bands, color separation and spark pixels |
| `floating` | Sparse accent glyphs drift upward through negative space |
| `matrix` | Digital rain falls through dark areas of the frame |
| `scan` | Bright scanline reveal followed by a slow patrol line |
| `hybrid` | Cinematic + particles + scan + floating + glitch |
| `none` | Static frame, no effects |

Friendly aliases such as `reveal`, `formation`, `rain`, `floaters`,
`matrix_rain`, `matrix-rain`, `scan_reveal` and `scanline` are accepted.

---

## Palettes and custom colors

Built in: `rgb`, `cinematic`, `warm`, `cyan`, `green`, `fire`, `purple-blue`,
`grayscale`, `monochrome`, `amber`.

Bundled custom palettes: `rose-gold`, `teal-film`.

```powershell
python main.py photo.jpg --palette purple-blue
python main.py photo.jpg --colors "#12040a,#d9837a,#fff0df"
python main.py photo.jpg --colors "#000000"     # solid monochrome
```

Save the active colors for later:

```powershell
python main.py photo.jpg --colors "#12040a,#d9837a,#fff0df" `
  --save-palette "blush"
python main.py photo.jpg --palette blush
```

Custom palettes are stored in `presets/custom_palettes.json`:

```json
{
  "blush": {
    "stops": ["#12040a", "#d9837a", "#fff0df"],
    "accent": "#ffb997",
    "source_mix": 0.1,
    "saturation": 1.1,
    "cinematic": true
  }
}
```

Each entry may use `stops` **or** `solid`, and optionally `accent`,
`source_mix`, `saturation`, `cinematic` and `source`.

---

## Presets and configuration

Bundled presets:

| Preset | Look |
| --- | --- |
| `cinematic_portrait` | The tuned default: hybrid, cinematic palette, 4.8s reveal |
| `matrix_rain` | Green digital rain over a slow reveal |
| `cyber_glitch` | Cyan, heavy glitch and scan, particle formation |
| `fire_scan` | Fire palette, scanline reveal, floating embers |
| `neon_pulse` | Purple-blue hybrid with stronger particle budget |
| `ice_editorial` | Teal-film cinematic with subtle floating glyphs |
| `rose_gold` | Rose-gold portrait look with particles |

Save your own:

```powershell
python main.py photo.jpg --preset cyber_glitch --density 1.1 `
  --save-preset "my_cyber"
python main.py photo.jpg --preset my_cyber

# Persist the current defaults for the interactive menu
python main.py photo.jpg --preset rose_gold --save-config
```

Preset and config files are plain JSON in `presets/`. Bundled presets and the
two config files are protected from accidental overwrite. `--config` accepts a
full or partial `AppConfig` object, for example:

```json
{
  "palette": "fire",
  "effect": "scan,floating",
  "density": 1.1,
  "reveal": 3.5,
  "background": "#070300"
}
```

---

## Exports

| Format | Details |
| --- | --- |
| `txt` | Plain ASCII grid, trailing spaces trimmed |
| `png` | Settled frame rasterized with a cached monospace glyph atlas |
| `gif` | Animated reveal and ambient effects, up to 900px wide, 64 colors |
| `mp4` | ASCII animation encoded with OpenCV's `mp4v` codec, up to 1080px wide |
| `all` | TXT, PNG, GIF and MP4 in one run |

```powershell
# Stills at the default 150-column grid
python main.py assets/demo_portrait.jpg --export png --out output/portrait.png

# Directory naming: files become <name>_ascii_<timestamp>.*
python main.py assets/demo_portrait.jpg --export all --out output/

# Playback continues while the file renders in the background
python main.py assets/demo_portrait.jpg --export gif --play
```

- Outputs default to `output/<media>_ascii_<timestamp>.<ext>`.
- A PNG exported with `--export png` is a settled still. For a video it samples
  the middle of the clip, falling back to the brightest probe if that frame is
  black. GIF/MP4 render the reveal and ambient animation for exactly
  `--export-seconds`.
- `--export-seconds` is exact. Set it at least as long as `--reveal` (4.8s by
  default) to show the complete reveal; shorter values produce a partial reveal.
- With `--play`, the export runs in a daemon thread while terminal playback
  continues; completion is reported in the HUD, and the program waits for the
  file to finish after you exit. If playback is not possible (non-TTY), it
  cleanly falls back to export-only and says so.
- Animated exports render at capped pixel widths (900px GIF, 1080px MP4) before
  encoding, so wide grids do not trigger a full-resolution encode for every
  frame. GIF and MP4 rendering is still CPU-bound by design; use
  `--export-width 100` and a shorter `--export-seconds` for quick drafts.
- GIF frames use per-frame adaptive quantization (Pillow's fast octree reducer,
  64 colors, no dithering) instead of a fixed palette sampled from one frame.

---

## How it works

```text
media file
   ↓  Pillow (images) / OpenCV (videos)
graded source pixels (brightness, contrast, unsharp)
   ↓  aspect-fit grid + Lanczos downscale
one RGB sample per character cell
   ↓  Rec. 709 luminance + density curve + dither
glyph indices and palette colors
   ↓  EffectsManager (pure functions of time)
animated glyph/color grids
   ↓                                ↘
ANSI frame writer              glyph atlas rasterizer
(terminal, ~30 fps)            (TXT/PNG/GIF/MP4)
```

- Luminance uses Rec. 709 weights with a gentle midtone lift.
- Dithering is intentionally subtle (±0.14 index units) so faces stay clean.
- Source-color palettes apply a restrained teal/warm cinematic split-tone.
- Video playback seeks with OpenCV and falls back to sequential decoding.
- Video frames are graded through a cached 256-entry LUT, keeping decode and
  color grading fast enough for 25–30 fps playback.
- Playback auto-reduces its target FPS if frame composition exceeds the frame
  budget, then cautiously recovers when headroom returns.
- Frames are written in one `stdout.write` call inside a synchronized-update
  block where supported.
- The alternate screen, cursor state and colors are restored in `finally`
  blocks and via an `atexit` safety net.

### Project layout

```text
ascii-terminal-studio/
├── main.py                  CLI, interactive menu, export orchestration
├── config.py                AppConfig, palettes, ramps, presets, validation
├── requirements.txt
├── README.md
├── effects/
│   └── manager.py           reveal, particles, glitch, floaters, rain, scan
├── processors/
│   ├── image_processor.py   loading, grading, terminal/export fitting
│   ├── color_processor.py   source/gradient/solid palette colorization
│   ├── ascii_converter.py   luminance → glyphs + per-cell colors
│   └── video_processor.py   OpenCV decode, sampling, rewind
├── renderer/
│   ├── terminal_renderer.py ANSI composition, alternate screen, cleanup
│   ├── player.py            playback loop, keys, HUD, adaptive FPS
│   └── exporters.py         TXT/PNG/GIF/MP4 and glyph rasterizer
├── presets/                 bundled presets, custom palettes, user config
├── output/                  generated frames and exports
└── assets/
    ├── demo_portrait.jpg    portrait demo image
    └── demo_reel.mp4        short motion demo (optional)
```

---

## Troubleshooting

**Colors look wrong or escape codes appear as text**
Use a true-color terminal (Windows Terminal, iTerm2, WezTerm, Kitty). On older
Windows consoles, install `colorama` and run from Windows Terminal.

**`stdout is not an interactive terminal`**
Playback requires a TTY. Run from a real terminal, use `--force-play` to emit
frames to a pipe, or use `--export TYPE` to write files.

**Terminal is too small**
Resize to at least 40×10. The app reserves HUD lines and will keep the image
centered; it re-fits automatically when the window changes.

**Video will not open**
OpenCV lacks some proprietary codecs. Convert to H.264 MP4 or use another
supported container; images always work without OpenCV.

**GIF/MP4 export feels slow**
It is rendering every frame and effect at export resolution. Lower
`--export-width`, `--export-seconds`, `--gif-fps` or `--video-fps`.

**MP4 files are large**
The portable `mp4v` codec used by OpenCV stores more data than H.264. Lower
`--video-fps` or `--export-width` for a smaller file; the quality remains good
because each frame is mostly flat background and glyphs.

**A saved preset palette is missing**
Presets reference palette names. If you save a preset with a custom palette,
keep `presets/custom_palettes.json` or export the colors into the preset with
`--colors`.

**Restore a scrambled terminal**
The app restores the alternate screen on normal exit, Ctrl+C and most errors.
If a terminal is ever left in a strange state, run `reset` (POSIX) or open a
new tab.

---

## Quick performance guide

| Situation | Suggestion |
| --- | --- |
| Slow terminal / laptop | `--fps 24`, smaller window, `--effect none` |
| Maximum facial detail | Larger terminal or export at `--export-width 150` |
| Video with heavy motion | `--no-loop --speed 0.8`, keep the grid moderate |
| Quick shareable GIF | `--export gif --export-width 100 --export-seconds 6 --gif-fps 6` |
| Archival still | `--export png --export-width 180 --effect none` |

Enjoy the studio. Point it at a portrait, step back, and watch the characters
assemble.
