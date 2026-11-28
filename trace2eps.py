#!/usr/bin/env python3
"""
trace2eps: PNG/JPG  ->  VTracer (SVG)  ->  [cleaner opsional]  ->  EPS

Alur per gambar:
  1. siapkan gambar (ratakan transparansi ke latar, perbesar bila kecil, kurangi warna bila diminta)
  2. trace dengan VTracer (mode cutout: tanpa bentuk bertumpuk, jadi tidak ada celah antar bentuk)
  3. (opsional, --clean) jalankan cleaner.clean_svg()
  4. ubah SVG ke EPS dengan Inkscape; kalau Inkscape tidak ada / gagal, pakai CairoSVG
  5. periksa hasilnya (tidak ada bitmap tertanam, BoundingBox ada)

Contoh:
  python trace2eps.py                      # proses file baru di ./input  ->  ./output/svg dan ./output/eps
  python trace2eps.py -i                   # menu interaktif (pilih file)
  python trace2eps.py --input D:\\ai\\png --output D:\\ai\\vector --workers 4
  python trace2eps.py --engine cairo       # jangan pakai Inkscape
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
HISTORY_NAME = "processed_history.json"
VERSION = "1.0"


# --------------------------------------------------------------------------- helpers
def find_inkscape(user_path: str | None = None) -> str | None:
    """Cari Inkscape: --inkscape, variabel INKSCAPE, PATH, lalu lokasi umum."""
    cands: list[str] = []
    for p in (user_path, os.environ.get("INKSCAPE")):
        if p:
            cands.append(p)
    for name in ("inkscape.com", "inkscape"):
        w = shutil.which(name)
        if w:
            cands.append(w)
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        sub = Path(base) / "Programs" if env == "LOCALAPPDATA" else Path(base)
        for exe in ("inkscape.com", "inkscape.exe"):
            cands.append(str(sub / "Inkscape" / "bin" / exe))
    cands += ["/usr/bin/inkscape", "/usr/local/bin/inkscape", "/Applications/Inkscape.app/Contents/MacOS/inkscape"]
    for c in cands:
        if c and Path(c).is_file():
            return c
    return None


def parse_selection(text: str, n: int) -> list[int]:
    """'1,3,5-7' -> [0,2,4,5,6] (indeks 0-based, dalam rentang 1..n)."""
    out: list[int] = []
    for part in re.split(r"[,\s]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            out += [i - 1 for i in range(a, b + 1) if 1 <= i <= n]
        elif part.isdigit() and 1 <= int(part) <= n:
            out.append(int(part) - 1)
    return sorted(set(out))


def parse_color(s: str) -> tuple[int, int, int]:
    s = s.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        raise argparse.ArgumentTypeError(f"warna tidak valid: {s!r} (contoh: #ffffff)")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def vtracer_version() -> str:
    try:
        from importlib.metadata import version

        return version("vtracer")
    except Exception:
        return "?"


def params_hash(o: dict) -> str:
    keys = {k: o[k] for k in sorted(o) if k not in ("input", "output", "workers", "force", "interactive", "inkscape", "inkscape_path", "meta", "gemini_model", "gemini_key", "meta_hint", "meta_only")}
    keys["vtracer"] = vtracer_version()
    keys["tool"] = VERSION
    return hashlib.sha1(json.dumps(keys, sort_keys=True, default=str).encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- pipeline steps
def prepare_image(src: Path, dst: Path, scale: str, bg: tuple[int, int, int], colors: int) -> dict:
    from PIL import Image

    im = Image.open(src)
    im.load()
    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    if has_alpha:
        im = im.convert("RGBA")
        canvas = Image.new("RGB", im.size, bg)
        canvas.paste(im, mask=im.split()[-1])
        im = canvas
    else:
        im = im.convert("RGB")
    w, h = im.size
    if scale == "auto":
        factor = 2.0 if max(w, h) < 1200 else 1.0
    else:
        factor = float(scale)
    if factor != 1.0:
        im = im.resize((max(1, round(w * factor)), max(1, round(h * factor))), Image.LANCZOS)
    if colors and colors >= 2:
        im = im.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGB")
    im.save(dst, "PNG")
    return {"src_size": (w, h), "work_size": im.size, "scale": factor, "alpha": has_alpha}


def run_vtracer(png: Path, svg: Path, o: dict, factor: float = 1.0) -> None:
    import vtracer

    kw = dict(
        colormode="color",
        hierarchical=o["hierarchical"],
        mode="spline",
        filter_speckle=max(1, round(o["speckle"] * factor)),  # --speckle dihitung pada ukuran gambar ASLI
        color_precision=o["color_precision"],
        layer_difference=o["layer_diff"],
        corner_threshold=o["corner"],
        length_threshold=o["length"],
        max_iterations=10,
        splice_threshold=o["splice"],
        path_precision=o["precision"],
    )
    try:
        vtracer.convert_image_to_svg_py(str(png), str(svg), **kw)
    except TypeError:
        # versi vtracer lain mungkin tidak mengenal semua argumen: pakai yang paling dasar
        vtracer.convert_image_to_svg_py(str(png), str(svg), colormode="color", hierarchical=o["hierarchical"])
    if not svg.is_file() or svg.stat().st_size < 50:
        raise RuntimeError("VTracer tidak menghasilkan SVG")


class _InkLock:
    """Kunci antar-proses: Inkscape bentrok (DBus) kalau banyak instance jalan bersamaan."""
    def __enter__(self):
        self.f = open(os.path.join(tempfile.gettempdir(), "trace2eps_inkscape.lock"), "a+b")
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.3)
        else:
            import fcntl
            fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.f.close()


def svg_to_eps_inkscape(exe: str, svg: Path, eps: Path, timeout: int = 300, tries: int = 3) -> None:
    cmd = [exe, str(svg), "--export-type=eps", f"--export-filename={eps}"]
    last = ""
    for attempt in range(tries):
        if eps.exists():
            eps.unlink()
        with _InkLock():
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode == 0 and eps.is_file() and eps.stat().st_size >= 100:
            return
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        last = f"Inkscape gagal (kode {r.returncode}): {' | '.join(tail)[:300]}"
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last + f" (sudah dicoba {tries}x)")


def set_artboard(svg: Path, target_mp: float) -> tuple[int, int]:
    """Perbesar artboard (lossless, hanya ganti width/height, viewBox tetap) sampai >= target_mp megapiksel.
    Satuan 'pt' dipakai supaya EPS dari Inkscape berukuran pt = piksel di Illustrator/Adobe Stock."""
    txt = svg.read_text(encoding="utf-8")
    m = re.search(r"<svg\b[^>]*>", txt)
    tag = m.group(0)
    num = lambda a: (lambda mm: float(mm.group(1)) if mm else None)(re.search(r'\b%s="([\d.]+)' % a, tag))
    w, h = num("width"), num("height")
    vb = re.search(r'viewBox="([^"]+)"', tag)
    if vb:
        _, _, vw, vh = [float(x) for x in vb.group(1).replace(",", " ").split()]
    else:
        vw, vh = w, h
        tag_vb = f' viewBox="0 0 {vw:g} {vh:g}"'
    if not (vw and vh):
        raise RuntimeError("ukuran SVG tidak terbaca")
    f = max(1.0, (target_mp * 1e6 / (vw * vh)) ** 0.5)
    W, H = int(-(-vw * f // 1)), int(-(-vh * f // 1))  # dibulatkan ke atas
    new = re.sub(r'\bwidth="[^"]*"', f'width="{W}pt"', tag, 1)
    new = re.sub(r'\bheight="[^"]*"', f'height="{H}pt"', new, 1)
    if not vb:
        new = new[:-1] + tag_vb + ">"
    svg.write_text(txt.replace(tag, new, 1), encoding="utf-8")
    return W, H


def make_preview_jpg(exe, svg: Path, jpg: Path, size: tuple[int, int], quality: int = 95) -> str:
    """JPG preview dari vektor (bukan dari bitmap asli), latar putih, sRGB. Pakai Inkscape; cadangan CairoSVG."""
    from PIL import Image

    png = jpg.with_suffix(".tmp.png")
    jpg.parent.mkdir(parents=True, exist_ok=True)
    px = size[0] * 96 // 72  # lebar svg dalam pt -> px; paksa ekspor tepat size[0] px
    ok = False
    if exe:
        cmd = [exe, str(svg), "--export-type=png", f"--export-filename={png}", f"--export-width={size[0]}",
               f"--export-height={size[1]}", "--export-background=white", "--export-background-opacity=1"]
        for attempt in range(3):
            with _InkLock():
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if r.returncode == 0 and png.is_file():
                ok = True
                break
            time.sleep(1.5 * (attempt + 1))
    if not ok:
        import cairosvg

        cairosvg.svg2png(url=str(svg), write_to=str(png), output_width=size[0], output_height=size[1], background_color="white")
    with Image.open(png) as im:
        im = im.convert("RGB")
        im.save(jpg, "JPEG", quality=quality, optimize=True, subsampling=0)
    png.unlink(missing_ok=True)
    return f"{size[0]}x{size[1]}"


def svg_to_eps_cairo(svg: Path, eps: Path) -> None:
    try:
        import cairosvg
    except Exception as e:  # di Windows butuh DLL Cairo; pesan dibuat jelas
        raise RuntimeError(
            f"CairoSVG tidak bisa dipakai ({e}). Pasang Inkscape atau beri jalur dengan --inkscape."
        ) from e
    cairosvg.svg2eps(url=str(svg), write_to=str(eps))
    _fix_cairo_bbox(svg, eps)


def _fix_cairo_bbox(svg: Path, eps: Path) -> None:
    """Cairo membuat BoundingBox seketat isi gambar (latar putih dibuang) -> artboard kecil (<15 MP,
    ditolak Adobe Stock). Paksa BoundingBox = seluruh artboard (0 0 W H) dalam pt."""
    head = svg.read_text(encoding="utf-8", errors="ignore")[:600]
    m = re.search(r'width="([\d.]+)(pt|px)?"\s+height="([\d.]+)(pt|px)?"', head)
    if not m:
        return
    k = 1.0 if m.group(2) == "pt" else 0.75
    w, h = round(float(m.group(1)) * k), round(float(m.group(3)) * k)
    data = eps.read_bytes()
    data = re.sub(rb"%%BoundingBox:[^\r\n]*", b"%%%%BoundingBox: 0 0 %d %d" % (w, h), data, count=1)
    data = re.sub(rb"%%PageBoundingBox:[^\r\n]*", b"%%%%PageBoundingBox: 0 0 %d %d" % (w, h), data, count=1)
    data = re.sub(rb"q [\d.]+ [\d.]+ [\d.]+ [\d.]+ rectclip", b"q 0 0 %d %d rectclip" % (w, h), data, count=1)
    eps.write_bytes(data)


def check_svg(svg: Path) -> dict:
    txt = svg.read_text(encoding="utf-8", errors="ignore")
    return {"paths": len(re.findall(r"<path\b", txt)), "has_image": "<image" in txt}


def check_eps(eps: Path) -> dict:
    data = eps.read_bytes()
    head = data[:4096]
    ok_head = head.startswith(b"%!PS-Adobe") and b"%%BoundingBox" in head
    raster = any(t in data for t in (b"ASCII85Decode", b"DCTDecode", b"%%BeginBinary", b"colorimage"))
    return {"valid": ok_head, "raster": raster, "kb": len(data) // 1024}


# --------------------------------------------------------------------------- one file
def process_one(job: dict) -> dict:
    src = Path(job["src"])
    o = job["opts"]
    out_svg = Path(job["svg"])
    out_eps = Path(job["eps"])
    t0 = time.time()
    res = {"name": src.name, "status": "ok", "notes": [], "engine": None}
    try:
        out_svg.parent.mkdir(parents=True, exist_ok=True)
        out_eps.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="trace2eps_") as td:
            td = Path(td)
            work_png = td / "work.png"
            raw_svg = td / "raw.svg"
            info = prepare_image(src, work_png, o["scale"], tuple(o["bg"]), o["colors"])
            res["notes"].append(f"{info['src_size'][0]}x{info['src_size'][1]} -> {info['work_size'][0]}x{info['work_size'][1]}")

            run_vtracer(work_png, raw_svg, o, info["scale"])

            if o["clean"]:
                from cleaner import clean_svg

                stats = clean_svg(raw_svg, out_svg, log=lambda *a: None) or {}
                if stats:
                    res["notes"].append("cleaner: " + ", ".join(f"{k}={v}" for k, v in stats.items()))
            else:
                shutil.copyfile(raw_svg, out_svg)

        if o.get("artboard_mp"):
            W, H = set_artboard(out_svg, o["artboard_mp"])
            res["notes"].append(f"artboard {W}x{H} ({W * H / 1e6:.1f} MP)")
            res["_size"] = (W, H)

        sv = check_svg(out_svg)
        res["paths"] = sv["paths"]
        if sv["has_image"]:
            res["notes"].append("PERINGATAN: SVG berisi <image> (bitmap tertanam)")

        engine = o["engine"]
        exe = o.get("inkscape_path")
        if engine in ("auto", "inkscape") and exe:
            try:
                svg_to_eps_inkscape(exe, out_svg, out_eps)
                res["engine"] = "inkscape"
            except Exception as e:
                if engine == "inkscape":
                    raise
                res["notes"].append(f"Inkscape gagal, pakai CairoSVG ({e})")
        elif engine == "inkscape":
            raise RuntimeError("Inkscape tidak ditemukan. Beri jalur dengan --inkscape atau variabel INKSCAPE.")
        if res["engine"] is None:
            svg_to_eps_cairo(out_svg, out_eps)
            res["engine"] = "cairo"

        if o.get("preview") and res.get("_size"):
            try:
                jpg = out_eps.parent.parent / "jpg" / (out_eps.stem + ".jpg")
                make_preview_jpg(o.get("inkscape_path"), out_svg, jpg, res["_size"], o["preview_quality"])
                res["notes"].append("preview JPG dibuat")
            except Exception as e:
                res["notes"].append(f"PERINGATAN: preview JPG gagal ({e})")
        res.pop("_size", None)

        ev = check_eps(out_eps)
        res["eps_kb"] = ev["kb"]
        if not ev["valid"]:
            raise RuntimeError("EPS tidak valid (header/BoundingBox tidak ditemukan)")
        if ev["raster"]:
            res["notes"].append("PERINGATAN: EPS tampaknya berisi data bitmap")
    except Exception as e:  # satu file gagal tidak boleh menghentikan batch
        res["status"] = "error"
        res["notes"].append(str(e))
    res["sec"] = round(time.time() - t0, 1)
    return res


# --------------------------------------------------------------------------- batch
def list_inputs(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXT)


def file_key(p: Path) -> str:
    st = p.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def load_history(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def is_done(hist: dict, p: Path, phash: str, eps: Path) -> bool:
    h = hist.get(p.name)
    return bool(h and h.get("hash") == phash and h.get("key") == file_key(p) and eps.is_file())


def choose_interactive(files: list[Path], hist: dict, phash: str, eps_dir: Path) -> list[Path]:
    print("\nFile di folder input:")
    new = []
    for i, p in enumerate(files, 1):
        done = is_done(hist, p, phash, eps_dir / (p.stem + ".eps"))
        print(f"  {i:>3}. {p.name}   [{'sudah' if done else 'BARU'}]")
        if not done:
            new.append(p)
    print(
        "\nApa yang diproses?\n"
        f"  [Enter]  hanya file baru ({len(new)})\n"
        f"  a        semua file lagi ({len(files)})\n"
        "  1,3,5-7  pilih nomor tertentu\n"
        "  q        keluar"
    )
    ans = input("> ").strip().lower()
    if ans == "q":
        return []
    if ans == "":
        return new
    if ans == "a":
        return list(files)
    idx = parse_selection(ans, len(files))
    return [files[i] for i in idx]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="PNG -> VTracer SVG -> EPS (batch)", formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--input", default="input", help="folder gambar (atau satu file)")
    ap.add_argument("--output", default="output", help="folder hasil (dibuat subfolder svg/ dan eps/)")
    ap.add_argument("-i", "--interactive", action="store_true", help="menu pilih file")
    ap.add_argument("--force", action="store_true", help="proses ulang semua, abaikan history")
    ap.add_argument("--workers", type=int, default=0, help="jumlah proses paralel (0 = otomatis)")
    ap.add_argument("--engine", choices=("auto", "inkscape", "cairo"), default="auto", help="pengubah SVG ke EPS")
    ap.add_argument("--inkscape", default=None, help="jalur inkscape(.exe/.com); otomatis dicari bila kosong")
    ap.add_argument("--clean", action="store_true", help="jalankan cleaner.clean_svg() sebelum membuat EPS")
    ap.add_argument("--artboard-mp", type=float, default=16.0, help="perbesar artboard vektor ke >= N megapiksel (Adobe Stock minimal 15); 0 = mati")
    ap.add_argument("--preview", dest="preview", action="store_true", default=True, help="buat JPG preview dari vektor ke output/jpg (default aktif)")
    ap.add_argument("--no-preview", dest="preview", action="store_false")
    ap.add_argument("--preview-quality", type=int, default=95, help="kualitas JPG preview 1-100")
    m = ap.add_argument_group("metadata Adobe Stock (Gemini)")
    m.add_argument("--meta", dest="meta", action="store_true", default=True, help="buat metadata.csv otomatis dengan Gemini (default aktif bila ada API key)")
    m.add_argument("--no-meta", dest="meta", action="store_false")
    m.add_argument("--meta-only", action="store_true", help="lewati trace; hanya buat/lengkapi metadata untuk EPS yang sudah ada")
    m.add_argument("--gemini-key", default=None, help="API key Gemini (atau env GEMINI_API_KEY, atau file gemini_key.txt)")
    m.add_argument("--gemini-model", default="gemini-2.5-flash")
    m.add_argument("--meta-hint", default="", help="konteks niche untuk SEO, mis. 'e-commerce, online shopping, flat sticker'")
    g = ap.add_argument_group("persiapan gambar")
    g.add_argument("--scale", default="auto", help="perbesar sebelum trace: auto (x2 bila sisi terpanjang < 1200 px), atau angka seperti 1 / 2 / 1.5")
    g.add_argument("--bg", type=parse_color, default=(255, 255, 255), help="warna latar untuk meratakan transparansi")
    g.add_argument("--colors", type=int, default=0, help="kurangi jumlah warna dulu (0 = mati, contoh 16)")
    t = ap.add_argument_group("VTracer")
    t.add_argument("--hierarchical", choices=("cutout", "stacked"), default="cutout")
    t.add_argument("--speckle", type=int, default=3, help="buang bercak lebih kecil dari N piksel (ukuran gambar asli)")
    t.add_argument("--color-precision", type=int, default=5, help="1-8, makin kecil makin sedikit warna")
    t.add_argument("--layer-diff", type=int, default=24, help="selisih warna antar layer")
    t.add_argument("--corner", type=int, default=60, help="ambang sudut (derajat)")
    t.add_argument("--length", type=float, default=4.0, help="panjang segmen minimal")
    t.add_argument("--splice", type=int, default=45, help="ambang penyambungan kurva")
    t.add_argument("--precision", type=int, default=2, help="digit desimal pada path")
    return ap


def _do_meta(args, files: list[Path], out_dir: Path) -> None:
    if not args.meta:
        return
    import meta as M

    key = M.find_key(args.gemini_key, Path(__file__).resolve().parent)
    if not key:
        print("\nMetadata dilewati: API key Gemini belum ada (isi gemini_key.txt atau set GEMINI_API_KEY).")
        return
    eps_dir = out_dir / "eps"
    items = [(p.stem, p) for p in files if (eps_dir / (p.stem + ".eps")).is_file()]
    if not items:
        return
    print("\nMembuat metadata dengan Gemini...")
    try:
        csvp = M.run_meta(items, out_dir, key, args.gemini_model, args.meta_hint)
        print(f"CSV Adobe Stock: {csvp}")
    except Exception as e:
        print(f"Metadata gagal: {e}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    opts = vars(args).copy()
    for k in ("gemini_key",):  # jangan ikut ke file job/worker
        opts.pop(k, None)
    opts["bg"] = list(args.bg)

    in_path = Path(args.input)
    if in_path.is_file():
        files = [in_path]
        in_dir = in_path.parent
    elif in_path.is_dir():
        files = list_inputs(in_path)
        in_dir = in_path
    else:
        print(f"Folder/file input tidak ditemukan: {in_path}\nBuat folder '{in_path}' lalu taruh PNG di dalamnya.")
        return 2
    if not files:
        print(f"Tidak ada gambar ({', '.join(sorted(IMG_EXT))}) di {in_dir}")
        return 0

    out_dir = Path(args.output)
    svg_dir, eps_dir = out_dir / "svg", out_dir / "eps"
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.meta_only:
        _do_meta(args, files, out_dir)
        return 0
    ink = None if args.engine == "cairo" else find_inkscape(args.inkscape)
    opts["inkscape_path"] = ink
    if args.engine == "inkscape" and not ink:
        print("Inkscape tidak ditemukan. Beri jalur dengan --inkscape \"C:\\Program Files\\Inkscape\\bin\\inkscape.com\"")
        return 2
    print(f"Pengubah EPS : {'Inkscape (' + ink + ')' if ink else 'CairoSVG'}")

    phash = params_hash(opts)
    hist_path = out_dir / HISTORY_NAME
    hist = load_history(hist_path)

    if args.interactive:
        todo = choose_interactive(files, hist, phash, eps_dir)
    elif args.force:
        todo = list(files)
    else:
        todo = [p for p in files if not is_done(hist, p, phash, eps_dir / (p.stem + ".eps"))]
    skipped = len(files) - len(todo)
    if not todo:
        print(f"Tidak ada yang perlu diproses ({skipped} sudah selesai). Pakai --force untuk mengulang.")
        _do_meta(args, files, out_dir)
        return 0

    workers = args.workers or max(1, min(4, (os.cpu_count() or 2) // 2))
    workers = min(workers, len(todo))
    print(f"Memproses {len(todo)} file ({skipped} dilewati), {workers} proses paralel\n")

    jobs = [
        {"src": str(p), "svg": str(svg_dir / (p.stem + ".svg")), "eps": str(eps_dir / (p.stem + ".eps")), "opts": opts}
        for p in todo
    ]
    results: list[dict] = []
    t0 = time.time()
    try:
        with cf.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(run_isolated, j) for j in jobs]
            for f in cf.as_completed(futs):
                r = f.result()
                results.append(r)
                _report(r, len(results), len(jobs))
    except KeyboardInterrupt:
        print("\nDihentikan. Hasil yang sudah selesai tetap disimpan.")

    by_name = {p.name: p for p in todo}
    for r in results:
        if r["status"] == "ok":
            p = by_name[r["name"]]
            hist[p.name] = {"hash": phash, "key": file_key(p), "engine": r["engine"], "paths": r.get("paths")}
    hist_path.write_text(json.dumps(hist, indent=1, ensure_ascii=False), encoding="utf-8")

    ok = [r for r in results if r["status"] == "ok"]
    bad = [r for r in results if r["status"] != "ok"]
    print(f"\nSelesai: {len(ok)} berhasil, {len(bad)} gagal, {skipped} dilewati, {time.time() - t0:.1f} detik")
    print(f"SVG: {svg_dir}\nEPS: {eps_dir}" + (f"\nJPG: {out_dir / 'jpg'}" if opts.get("preview") and opts.get("artboard_mp") else ""))
    for r in bad:
        print(f"  GAGAL {r['name']}: {'; '.join(r['notes'])}")
    _do_meta(args, files, out_dir)
    return 1 if bad else 0


def run_isolated(job: dict) -> dict:
    """Jalankan satu file di proses Python terpisah. Kalau proses mati mendadak
    (crash native), file ini ditandai GAGAL dan batch tetap lanjut."""
    name = Path(job["src"]).name
    t0 = time.time()
    with tempfile.TemporaryDirectory() as td:
        jf, rf = Path(td) / "job.json", Path(td) / "res.json"
        jf.write_text(json.dumps(job), encoding="utf-8")
        cmd = [sys.executable, os.path.abspath(__file__), "--_worker", str(jf), str(rf)]
        logs = []
        for mode in ("normal", "nobigstack"):
            if rf.exists():
                rf.unlink()
            env = dict(os.environ)
            if mode == "nobigstack":
                env["T2E_NOBIGSTACK"] = "1"
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=env)
            except subprocess.TimeoutExpired:
                return {"name": name, "status": "error", "engine": "-", "sec": round(time.time() - t0, 1),
                        "notes": ["Timeout >30 menit"]}
            if rf.exists():
                try:
                    return json.loads(rf.read_text(encoding="utf-8"))
                except Exception:
                    pass
            logs.append(f"--- mode {mode}, exit {p.returncode & 0xFFFFFFFF:#x}\n{p.stderr or ''}")
        try:
            with open("crash_log.txt", "a", encoding="utf-8") as lf:
                lf.write(f"===== {name}\n" + "\n".join(logs) + "\n")
        except OSError:
            pass
        code_s = f"{p.returncode & 0xFFFFFFFF:#x}"
        return {"name": name, "status": "error", "engine": "-", "sec": round(time.time() - t0, 1),
                "notes": [f"Worker mati mendadak (exit {code_s}) di 2 mode. Detail lengkap ada di crash_log.txt"]}


def worker_main(jobfile: str, resfile: str) -> int:
    """Mode worker: baca job, jalankan di thread bertumpukan besar (hindari stack overflow native)."""
    import threading, faulthandler
    faulthandler.enable()
    job = json.loads(Path(jobfile).read_text(encoding="utf-8"))
    box: dict = {}

    def target():
        box["r"] = process_one(job)

    sizes = (0,) if os.environ.get("T2E_NOBIGSTACK") else (256, 64, 16, 0)
    for mb in sizes:
        try:
            if mb:
                threading.stack_size(mb * 1024 * 1024)
            t = threading.Thread(target=target)
            t.start()
            break
        except (ValueError, RuntimeError, MemoryError):
            continue
    t.join()
    Path(resfile).write_text(json.dumps(box.get("r", {"name": Path(job["src"]).name, "status": "error",
                             "engine": "-", "sec": 0, "notes": ["worker tanpa hasil (error di dalam worker)"]})), encoding="utf-8")
    return 0


def _report(r: dict, i: int, n: int) -> None:
    if r["status"] == "ok":
        extra = f"{r.get('paths', '?')} path, EPS {r.get('eps_kb', '?')} KB, {r['engine']}"
        warn = [x for x in r["notes"] if x.startswith("PERINGATAN") or x.startswith("Inkscape gagal")]
        print(f"[{i}/{n}] OK     {r['name']}  ({extra}, {r['sec']} dtk)" + ("".join(f"\n        ! {w}" for w in warn)))
    else:
        print(f"[{i}/{n}] GAGAL  {r['name']}  ({'; '.join(r['notes'])[:200]})")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--_worker":
        sys.exit(worker_main(sys.argv[2], sys.argv[3]))
    sys.exit(main())
