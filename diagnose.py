"""Cari tahu library mana yang crash. Jalankan: python diagnose.py gambar.jpg"""
import faulthandler, sys, platform
faulthandler.enable()
print("Python", sys.version, platform.platform())
img = sys.argv[1] if len(sys.argv) > 1 else None
from importlib.metadata import version
for m in ("vtracer", "Pillow", "cairosvg"):
    try: print(m, version(m))
    except Exception as e: print(m, "TIDAK TERPASANG", e)
print("1) Pillow ...", flush=True)
from PIL import Image
im = Image.new("RGB", (400, 400), "white")
for x in range(100, 300):
    for y in range(100, 300): im.putpixel((x, y), (200, 30, 30))
im.save("_diag.png"); print("   ok")
print("2) vtracer (gambar sintetis kecil) ...", flush=True)
import vtracer
vtracer.convert_image_to_svg_py("_diag.png", "_diag.svg"); print("   ok")
if img:
    print("3) Pillow buka gambar kamu ...", flush=True)
    Image.open(img).convert("RGB").save("_diag2.png"); print("   ok")
    print("4) vtracer gambar kamu ...", flush=True)
    vtracer.convert_image_to_svg_py("_diag2.png", "_diag2.svg"); print("   ok")
print("5) cairosvg ...", flush=True)
import cairosvg
cairosvg.svg2eps(url="_diag.svg", write_to="_diag.eps"); print("   ok")
print("SEMUA OK")
