# trace2eps

PNG/JPG  →  VTracer (SVG)  →  [optional cleaner]  →  EPS

## Install (once)
```
pip install -r requirements.txt
```
Inkscape is used to produce EPS when it is found. If it is not available, CairoSVG is used
(on Windows CairoSVG needs the Cairo DLL, so Inkscape is recommended).

## Usage
1. Create an `input` folder next to `trace2eps.py` and put PNG/JPG files in it.
2. Run:
   ```
   python trace2eps.py          # process new files only
   python trace2eps.py -i       # menu: Enter = new files, a = all, 1,3,5-7 = select by number
   ```
   or double-click `run.bat` (interactive menu).
3. Output: `output\svg\*.svg` and `output\eps\*.eps`.

Finished files are recorded in `output\processed_history.json` and skipped on the next run.
If parameters change, files are reprocessed automatically. `--force` reprocesses everything.

## Most useful options
| Option | Purpose |
|---|---|
| `--input D:\ai\png --output D:\ai\vector` | use different folders |
| `--inkscape "C:\Program Files\Inkscape\bin\inkscape.com"` | Inkscape path when it is not found automatically |
| `--engine inkscape` / `cairo` | force the EPS converter (no silent fallback) |
| `--workers 4` | number of parallel processes |
| `--scale auto` | scale x2 when the longest side is < 1200 px (other values: `1`, `2`, `1.5`) |
| `--colors 16` | reduce the number of colors before tracing (cleaner result, fewer paths) |
| `--speckle 3` | drop small specks (in pixels at original size) |
| `--hierarchical cutout` / `stacked` | cutout = no stacked shapes (recommended) |
| `--bg "#ffffff"` | background color for flattening transparent PNGs |
| `--clean` | run `cleaner.clean_svg()` before EPS |

All options: `python trace2eps.py --help`

## Adding a cleaner
Implement `clean_svg(src, dst)` in `cleaner.py` (currently it only copies the file), then run with `--clean`.
The cleaner works on SVG, and EPS is produced from the cleaned SVG.

## After it finishes, check
- Open one EPS in CorelDRAW/Illustrator.
- The script warns if an SVG contains `<image>` or an EPS contains bitmap data.


## If you see "worker process died unexpectedly"
This version runs each file in a separate Python process, so one crashing file
does not stop the batch (that file is marked FAILED together with its exit code).
A common cause on Python 3.14: an old `vtracer` release (newer releases fix a CPython 3.14
segfault). Try:

    pip install -U vtracer Pillow cairosvg
    python trace2eps.py --workers 1

If it still fails, send the file name and the exit code shown.

## Crash 0xc0000005 (access violation)
Run `python diagnose.py sample.jpg` and send the output. If it crashes in the vtracer step,
the surest fix is to install Python 3.12 (python.org) and rerun with `py -3.12`
(`py -3.12 -m pip install -r requirements.txt`, then `py -3.12 trace2eps.py -i`).

## Confirmed root cause of the crash (from crash_log.txt)
The access violation happens inside the `vtracer.convert_image_to_svg_py` call (native library) on
Python 3.14 Windows. Fix: use Python 3.12 or 3.13 (https://www.python.org/downloads/windows/ ,
tick "py launcher"). `run.bat` automatically picks 3.12/3.13 when installed. Python 3.14 can stay installed.

## Cleaner (--clean, already used by run.bat)
Stage 1: remove flat backgrounds, merge similar colors (MERGE_DELTA), flatten straight curves, one layer per color
(VTracer translate values are baked into coordinates; viewBox/artboard stays intact).
Stage 2: near-elliptical/circular shapes -> 4 perfect elliptical curves (FIT_ELLIPSE).
Straightening near-horizontal/vertical lines is available (SNAP_AXIS=True) but disabled: it can create 1px gaps between shapes.
Not yet implemented: symmetry (Stage 3) and small-hole closing (risky in cutout mode).

## Thin white seams at edges
Adjacent traced shapes touch without overlapping, so the white background bleeds through at their joins
when rendered. The cleaner adds "trapping": each layer gets a stroke in its own color as thin as
~0.06% of the image size (TRAP_REL in cleaner.py; 0 = off). Seam pixels dropped ~96% in the cupcake test.

## Dark colors and layer order (trapping)
- Neutral dark grays close to the darkest black in the image are snapped to that black (DARK_SNAP), so outlines do not turn gray.
- Layers are drawn light -> dark; very dark layers get no stroke (NOSTROKE_L), so black lines keep their original thickness
  and light colors expand UNDER the black lines.
- THIN_REL (removes very thin shapes) is available but disabled: it did not help in the padlock test.


## Anti-white-gap underlay
The bottom-most underlay layer in the darkest color is the union of all shapes' outer contours, plus a thin outline on dark layers. Tested on 11 SVGs: hole pixels 11-4870 -> 0. Configure in cleaner.py: `UNDERLAY`, `DARK_TRAP_REL`.

## 15 MP artboard + JPG preview (anti "quality issue")
Adobe Stock requires a vector artboard of at least 15 MP (max 65 MP); an EPS preview is automatically low quality when the artboard is small. trace2eps now:
- automatically enlarges the artboard to >= 16 MP (lossless: width/height only, viewBox unchanged) -> `--artboard-mp 16` (0 = off)
- creates a JPG preview from the VECTOR (not the original bitmap), white background, q95 -> `output/jpg` folder (`--no-preview` to disable, `--preview-quality`)
Upload the EPS (or SVG) + do not ZIP it. Use the JPG only as a visual check; Adobe generates its own preview from the EPS.

## Automatic metadata (Gemini) -> Adobe Stock CSV
On first run `run.bat` asks for a free Gemini API key (https://aistudio.google.com/apikey) and stores it in `gemini_key.txt` (do not share it). Once EPS files exist, trace2eps creates `output/metadata.csv` in Adobe Stock format: `Filename,Title,Keywords,Category,Releases`, with the file name set to the EPS name.
- Titles/keywords come from the image (Gemini vision), with brands and AI terms filtered out, 1-3 word keywords, max 49, the first 10 most relevant, category 1-21 per Adobe's list.
- Near-duplicate protection: each item is kept away from the previous item's title; items that remain similar are regenerated once.
- Cached in `output/metadata.json` (rerunning does not use quota again; delete the file to regenerate).
- Options: `--meta-hint "e-commerce, online shopping"`, `--meta-only` (metadata only for existing EPS files), `--no-meta`, `--gemini-model`.
Upload: EPS on the Adobe Stock portal, then import `metadata.csv` through the upload-CSV dialog. Still tick "Created using generative AI".

## Border smoothing (anti-jagged)

VTracer output often has jagged edges because tracing is per-pixel (hundreds of short
1-2 px segments forming a staircase). `smooth.py` cleans this up after cleaning:
dense resample -> sharp corner detection (kept) -> Taubin smoothing -> refit
Bezier curves (Schneider). Original corners stay sharp, shapes shift at most ~1.2 px.

- Disable: `SMOOTH = False` in `cleaner.py`
- Tune: `TAUBIN_ITERS`, `MAX_SHIFT`, `FIT_TOL`, `CORNER_DEG` in `smooth.py`
- Note: very sharp corners can develop microscopic crescent gaps (tens of pixels
  out of millions); not visible at normal size.

## Gemini model
`run.bat` asks for the model name on every run (Enter = use the last one, default `gemini-2.5-flash`).
The choice is stored in `gemini_model.txt`. Via CLI: `--gemini-model NAME`.

## One object = one path
Previously all shapes of the same color were merged into ONE compound path, so in Illustrator nodes/selections
looked joined even when the objects were far apart. Now `SPLIT_OBJECTS = True` (in `cleaner.py`): each object becomes
its own path, and holes (e.g. the inside of the letter O) stay with their parent object. Set `False` to return to the old style.

## Clean EPS: no double strokes (GROW)
Previously "trapping" used a stroke on every path, so EPS (Cairo/Inkscape) produced
TWO objects per shape (fill + outline stroke) → in Illustrator that looked like many layers
and duplicated edge nodes. Now `GROW=True` in cleaner.py: the thin expansion is applied
directly to the geometry (nodes unchanged), so each object is a single fill path with no stroke.
Set `GROW=False` for the old behavior.

## No "underlay" layer + similar colors not merged
- `UNDERLAY=False`: the underlay layer (a copy of all objects' contours) is off, because it made every object appear twice in EPS. White gaps are still closed by the thin expansion (GROW).
- `MERGE_DELTA=2.5` (previously 6): similar but distinct colors are no longer merged. Raise it again if you want fewer colors.

## EPS BoundingBox = full artboard
By default, Cairo EPS has a BoundingBox as tight as the image content, so the artboard in Illustrator
is small (e.g. 4 MP, below Adobe Stock's 15 MP requirement). `_fix_cairo_bbox` forces the BoundingBox to
`0 0 W H` (full artboard). This does not happen with Inkscape.

## Local files (not in the repo)

`gemini_key.txt`, `gemini_model.txt`, the `input/` and `output/` folders, and `_diag*` files
are local-machine only and already covered by `.gitignore`. Provide the API key through
`GEMINI_API_KEY`, the `--gemini-key` argument, or a `gemini_key.txt` file you create yourself.

## License

Released under the [MIT License](LICENSE).
