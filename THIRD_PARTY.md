# Third-party material

- **HUD glyph shapes** (`phosphor/fonts.py`) were transcribed from, and the reader
  test images in `tests/fixtures/` are copied from (the `pctonly_*` ones edited to
  remove the EXP number), *Maple Classic Exp Overlay*
  by beanguri — https://github.com/beanguri/Maple-Classic-Exp-Overlay — MIT License,
  see `third_party/Maple-Classic-Exp-Overlay-LICENSE.txt`. No code was copied.
- **Level badge** digit shapes and measurements (`phosphor/level.py`), and the test images
  `level_badge-1920x1080.png` and `exp_split_one-1920x1080.png` (cropped from its screenshot): same
  project and license as above.
- **EXP table** (`phosphor/exptable.py`) from MeowDB's MapleStory Classic EXP table:
  https://meowdb.com/msclassic/guides/exp-table-level-1-to-100
- **VT323** font by Peter Hull (SIL Open Font License 1.1) is downloaded by
  `run.bat` / `build.bat` into `phosphor/assets/` if available.
- Runtime libraries: numpy (BSD), mss (MIT), Pillow (MIT-CMU), Tk (BSD-style).
