# trace2eps

PNG/JPG  →  VTracer (SVG)  →  [cleaner opsional]  →  EPS

## Pasang (sekali saja)
```
pip install -r requirements.txt
```
Inkscape dipakai untuk membuat EPS bila ditemukan. Kalau tidak ada, dipakai CairoSVG
(di Windows CairoSVG butuh DLL Cairo, jadi sebaiknya pakai Inkscape).

## Pakai
1. Buat folder `input` di samping `trace2eps.py`, taruh PNG/JPG di dalamnya.
2. Jalankan:
   ```
   python trace2eps.py          # proses file baru saja
   python trace2eps.py -i       # menu: Enter = file baru, a = semua, 1,3,5-7 = pilih nomor
   ```
   atau klik dua kali `run.bat` (menu interaktif).
3. Hasil: `output\svg\*.svg` dan `output\eps\*.eps`.

File yang sudah selesai dicatat di `output\processed_history.json` dan dilewati saat dijalankan lagi.
Kalau parameter diubah, file diproses ulang otomatis. `--force` mengulang semuanya.

## Opsi yang paling berguna
| Opsi | Fungsi |
|---|---|
| `--input D:\ai\png --output D:\ai\vector` | folder lain |
| `--inkscape "C:\Program Files\Inkscape\bin\inkscape.com"` | jalur Inkscape bila tidak ketemu otomatis |
| `--engine inkscape` / `cairo` | paksa pengubah EPS (tanpa cadangan diam-diam) |
| `--workers 4` | jumlah proses paralel |
| `--scale auto` | perbesar x2 bila sisi terpanjang < 1200 px (angka lain: `1`, `2`, `1.5`) |
| `--colors 16` | kurangi jumlah warna sebelum trace (hasil lebih bersih, path lebih sedikit) |
| `--speckle 3` | buang bercak kecil (dalam piksel pada ukuran asli) |
| `--hierarchical cutout` / `stacked` | cutout = tanpa bentuk bertumpuk (disarankan) |
| `--bg "#ffffff"` | warna latar untuk meratakan PNG transparan |
| `--clean` | jalankan `cleaner.clean_svg()` sebelum EPS |

Semua opsi: `python trace2eps.py --help`

## Menambah cleaner
Isi fungsi `clean_svg(src, dst)` di `cleaner.py` (saat ini hanya menyalin file), lalu jalankan dengan `--clean`.
Cleaner bekerja pada SVG, dan EPS dibuat dari SVG yang sudah bersih.

## Setelah selesai, periksa
- Buka satu EPS di CorelDRAW/Illustrator.
- Skrip memberi peringatan bila SVG berisi `<image>` atau EPS berisi data bitmap.


## Kalau muncul "Proses worker mati mendadak"
Versi ini menjalankan tiap file di proses Python terpisah, jadi satu file yang crash
tidak menghentikan batch (file itu ditandai GAGAL beserta exit code-nya).
Penyebab umum di Python 3.14: paket `vtracer` versi lama (ada perbaikan segfault CPython 3.14
di rilis baru). Coba:

    pip install -U vtracer Pillow cairosvg
    python trace2eps.py --workers 1

Kalau masih gagal, kirim nama file + exit code yang tampil.

## Crash 0xc0000005 (access violation)
Jalankan `python diagnose.py contoh.jpg` dan kirim hasilnya. Kalau crash di langkah vtracer,
solusi paling pasti: pasang Python 3.12 (python.org) dan jalankan ulang dengan `py -3.12`
(`py -3.12 -m pip install -r requirements.txt`, lalu `py -3.12 trace2eps.py -i`).

## Penyebab pasti crash (terkonfirmasi dari crash_log.txt)
Access violation terjadi di dalam pemanggilan `vtracer.convert_image_to_svg_py` (library native) pada
Python 3.14 Windows. Solusi: pakai Python 3.12 atau 3.13 (https://www.python.org/downloads/windows/ ,
centang "py launcher"). `run.bat` otomatis memilih 3.12/3.13 bila terpasang. Python 3.14 boleh tetap ada.

## Cleaner (--clean, sudah dipakai run.bat)
Tahap 1: buang latar polos, gabung warna mirip (MERGE_DELTA), ratakan kurva lurus, satu layer per warna
(translate dari VTracer ditempel ke koordinat, viewBox/artboard tetap utuh).
Tahap 2: bentuk hampir elips/lingkaran -> 4 kurva elips sempurna (FIT_ELLIPSE).
Meluruskan garis hampir horizontal/vertikal tersedia (SNAP_AXIS=True) tapi dimatikan: bisa menimbulkan celah 1px antar bentuk.
Belum ada: simetri (Tahap 3) dan penutupan lubang kecil (berisiko di mode cutout).

## Garis putih tipis di tepi (seam)
Bentuk bertetangga hasil trace saling bersentuhan tanpa tumpang tindih, jadi saat dirender latar putih
merembes di sambungannya. Cleaner menambah "trapping": tiap layer diberi stroke sewarna setipis
~0,06% ukuran gambar (TRAP_REL di cleaner.py; 0 = mati). Piksel sambungan turun ~96% pada tes cupcake.

## Warna gelap & urutan layer (trapping)
- Abu gelap netral yang dekat dengan hitam terdalam di gambar dijadikan hitam itu (DARK_SNAP), supaya garis tepi tidak jadi abu-abu.
- Layer digambar terang -> gelap; layer yang sangat gelap tidak diberi stroke (NOSTROKE_L), jadi garis hitam tetap setebal aslinya
  dan warna terang melebar DI BAWAH garis hitam.
- THIN_REL (membuang bentuk sangat tipis) tersedia tetapi dimatikan: tidak membantu pada tes gembok.


## Alas (underlay) anti-celah putih
Layer paling bawah `alas` berwarna tergelap = gabungan kontur luar semua bentuk, ditambah garis tepi tipis pada layer gelap. Diuji pada 11 SVG: piksel bolong 11-4870 -> 0. Atur di cleaner.py: `UNDERLAY`, `DARK_TRAP_REL`.

## Artboard 15 MP + JPG preview (anti "quality issue")
Adobe Stock mensyaratkan artboard vektor minimal 15 MP (maks 65 MP); preview EPS otomatis berkualitas rendah bila artboard kecil. trace2eps kini:
- memperbesar artboard otomatis ke >= 16 MP (lossless: hanya width/height, viewBox tetap) -> `--artboard-mp 16` (0 = mati)
- membuat JPG preview dari VEKTOR (bukan dari bitmap asli), latar putih, q95 -> folder `output/jpg` (`--no-preview` untuk mematikan, `--preview-quality`)
Upload EPS (atau SVG) + jangan di-ZIP. Pakai file JPG hanya sebagai cek visual; Adobe membuat preview sendiri dari EPS.

## Metadata otomatis (Gemini) -> CSV Adobe Stock
`run.bat` pertama kali meminta API key Gemini gratis (https://aistudio.google.com/apikey) dan menyimpannya di `gemini_key.txt` (jangan dibagikan). Setelah EPS jadi, trace2eps membuat `output/metadata.csv` berformat Adobe Stock: `Filename,Title,Keywords,Category,Releases`, nama file = nama EPS.
- Judul/keyword dari gambar (Gemini vision), filter merek & istilah AI, keyword 1-3 kata, maks 49, 10 pertama paling relevan, kategori 1-21 sesuai daftar Adobe.
- Anti-mirip: tiap item dihindarkan dari judul item sebelumnya; yang tetap mirip dibuat ulang sekali.
- Cache di `output/metadata.json` (jalankan ulang tidak memakai kuota lagi; hapus file untuk membuat ulang).
- Opsi: `--meta-hint "e-commerce, online shopping"`, `--meta-only` (hanya metadata untuk EPS yang sudah ada), `--no-meta`, `--gemini-model`.
Upload: EPS di portal Adobe Stock, lalu impor `metadata.csv` lewat dialog upload-CSV. Tetap centang "Created using generative AI".

## Smoothing border (anti-kasar)

Hasil VTracer sering punya tepi bergerigi karena trace dilakukan per-piksel (ratusan segmen
pendek 1-2 px yang membentuk tangga). `smooth.py` merapikan ini setelah cleaning:
resample rapat -> deteksi sudut tajam (dipertahankan) -> Taubin smoothing -> fit ulang
kurva Bezier (Schneider). Sudut asli tetap tajam, bentuk bergeser maks ~1.2 px.

- Matikan: `SMOOTH = False` di `cleaner.py`
- Atur: `TAUBIN_ITERS`, `MAX_SHIFT`, `FIT_TOL`, `CORNER_DEG` di `smooth.py`
- Catatan: pada sudut yang sangat tajam bisa muncul celah sabit mikro (puluhan piksel
  dari jutaan); tidak terlihat pada ukuran normal.

## Model Gemini
`run.bat` menanyakan nama model setiap dijalankan (Enter = pakai yang terakhir, default `gemini-2.5-flash`).
Pilihan disimpan di `gemini_model.txt`. Lewat CLI: `--gemini-model NAMA`.

## Satu objek = satu path
Sebelumnya semua bentuk berwarna sama digabung jadi SATU compound path, sehingga di Illustrator node/seleksi
terlihat menyatu walau objeknya berjauhan. Sekarang `SPLIT_OBJECTS = True` (di `cleaner.py`): tiap objek jadi
path sendiri, lubang (mis. bagian dalam huruf O) tetap ikut objek induknya. Set `False` untuk kembali ke gaya lama.

## EPS bersih: tanpa stroke ganda (GROW)
Sebelumnya "trapping" memakai stroke di tiap path, sehingga EPS (Cairo/Inkscape) menghasilkan
DUA objek per bentuk (fill + outline stroke) → di Illustrator terlihat seperti banyak layer
dan node pinggiran ganda. Sekarang `GROW=True` di cleaner.py: pelebaran tipis dilakukan
langsung pada geometri (node tetap), jadi tiap objek hanya 1 path fill, tanpa stroke.
Set `GROW=False` untuk perilaku lama.

## Tanpa lapisan "alas" + warna mirip tidak digabung
- `UNDERLAY=False`: lapisan alas (salinan kontur semua objek) dimatikan, karena itu yang membuat tiap objek muncul dobel di EPS. Celah putih tetap ditutup oleh pelebaran tipis (GROW).
- `MERGE_DELTA=2.5` (sebelumnya 6): warna yang mirip tapi beda tidak lagi disatukan. Naikkan lagi jika ingin jumlah warna lebih sedikit.

## BoundingBox EPS = seluruh artboard
EPS dari Cairo secara default punya BoundingBox seketat isi gambar, sehingga artboard di Illustrator
kecil (mis. 4 MP, di bawah syarat 15 MP Adobe Stock). `_fix_cairo_bbox` memaksa BoundingBox ke
`0 0 W H` (artboard penuh). Dengan Inkscape hal ini tidak terjadi.

## File lokal (tidak ikut repo)

`gemini_key.txt`, `gemini_model.txt`, folder `input/`, `output/`, dan file `_diag*`
hanya untuk mesin lokal dan sudah masuk `.gitignore`. Isi API key lewat
`GEMINI_API_KEY`, argumen `--gemini-key`, atau file `gemini_key.txt` yang dibuat sendiri.

## Lisensi

Dirilis di bawah [MIT License](LICENSE).
