# SIBERIA Erosion Simulation Workflow — Handover Brief

## Goal

Take an optimised landform surface produced by `pyclosure` and run **SIBERIA** (landscape evolution model, V8.30) on it to predict where rills and gullies will form over time. Export the results back to a surface file that can be compared against the input.

## Inputs

- **Source CSV**: `C:\PERSONAL\CODING\Github\pyclosure\test\result_grade_exclusion_export.csv`
- **Columns**: `x, y, z, z_opt, cut_fill`
  - `z` = pre-optimisation (in-situ) surface
  - `z_opt` = optimised surface (this is the input to SIBERIA)
  - `cut_fill` = material movement required (not used by SIBERIA; keep for later overlay analysis)
- **Grid**: regular 10 × 10 m, rectangular bounding box
- **Domain**: rows where both `z == 0` and `z_opt == 0` represent cells *outside* the landform — these must become the excluded boundary

## Output

A surface file (XYZ or CSV) showing the evolved elevations after N years of simulated erosion, plus intermediate snapshots so rill/gully formation can be visualised over time.

---

## Critical Design Decisions

### 1. Grid resolution — INTERPOLATE before running

10 m cells cannot resolve rills (0.1–0.5 m wide) and barely resolve small gullies. SIBERIA's minimum channel width is one grid cell.

**Recommendation**: bilinearly (or bicubic — NOT spline, overshoots on steep edges) interpolate `z_opt` to **2 m grid** before writing the SIBERIA input. This is 25× more cells than 10 m but still tractable.

If only broad erosion patterns are needed, 5 m is a reasonable compromise. 10 m will miss rills entirely.

### 2. Random noise — MANDATORY

A bilinearly interpolated surface is perfectly smooth. SIBERIA's channel initiation function requires local variability to trigger channel formation — a smooth surface will produce zero rills/gullies regardless of runoff.

SIBERIA's built-in `FRanZ` parameter only applies when no input RST2 is given (manual line 1292-93). Since we supply the interpolated surface via RST2, **add noise manually in the pre-processor.**

**Options:**
- **Gaussian white noise** — simple, matches SIBERIA's own FRanZ behaviour. Use `σ ≈ 0.01 m` (1 cm) as the starting value.
- **Perlin / simplex noise** — spatially correlated, more realistic micro-topography, produces more natural-looking gully networks. Recommended if output will be presented visually. Use `scale ~ 5–10 m`, amplitude ~ 0.01–0.02 m.

Too small → no channel initiation. Too large → noise dominates the optimised shape. Run both a low-noise and a moderate-noise case to check sensitivity.

### 3. Outlet node(s)

SIBERIA requires at least one fixed-elevation node where water leaves the catchment (manual lines 729-735, 1565-66). Find the lowest point on the edge of the `z_opt != 0` domain and mark it. If the landform has multiple natural drainage exits, mark all of them.

---

## Pre-processing Steps (Python)

Likely libraries: `pandas`, `numpy`, `scipy.interpolate`, `noise` (for Perlin) or `numpy.random` (for Gaussian).

### Step 1: Load CSV and reshape to 2D grid
```python
df = pd.read_csv(csv_path)
# Pivot x,y,z_opt into a 2D array indexed by (iy, ix)
```
Determine `(nx, ny)` from unique x and y values. Verify the grid is truly regular.

### Step 2: Build domain mask
Cells where `z == 0 AND z_opt == 0` → outside the landform. This becomes the `.BND` file.

### Step 3: Interpolate to finer grid
Use `scipy.interpolate.RegularGridInterpolator` on `z_opt`. Interpolate the domain mask too (nearest neighbour) — don't let interpolation leak the landform into the excluded zone.

### Step 4: Add noise
```python
elevation = z_opt_fine + noise_field  # noise only inside domain mask
```

### Step 5: Locate outlet(s)
Find the minimum-elevation cell(s) on the domain boundary. Mark in the BND file with `^`.

---

## SIBERIA Input Files

### A) The `.RST2` restart/input file

Text format (manual Section 3.3.2, example at lines 1596-1637). Key structure:

```
SIBERIA 8.30                        <- header
<time> <seed> <kx> <ky> 0 0         <- line 2: grid dims
5 1 0 1 0 0                         <- mode flags (line 3)
0 0 0 0 0 0                         <- line 4
0 0                                 <- line 5
<parameter lines 6-14>              <- numerical parameters
<file-reference lines 15-24>
<init>                              <- # fixed elevation nodes (outlets)
<ix iy>  ... per fixed node
<grid data: 8 columns, nx*ny rows>
```

The **8 data columns** are (line 1569-70):
`slope, random_field, channelisation, elevation, area, drainage_direction, channel_depth, soil_depth`

**Fill strategy:**
- `elevation` = `z_opt_fine + noise`
- All other columns = `0`
- SIBERIA will recompute slope, area, drainage directions from elevation
- For cells outside the domain: all zeros except drainage direction = `5` (self-drain marker, line 1585-87)

Sample FORTRAN reader in Appendix B of `siberia_manual.md` (line 3879+) documents the exact column order.

### B) The `.BND` boundary file (required — irregular domain)

Text format (manual Section 3.3.5, line 1689+):

```
Boundary File for <site name>
<nx> <ny>
.........................            <- row y=1 MUST be all '.' (outside)
.***********..............            <- '*' = inside domain
.*****^*****..............            <- '^' = fixed elevation (outlet)
.***********..............
...
```

**Rules:**
- First column (x=1) and first row (y=1) MUST be all `.`
- `.` = outside domain, `*` = inside, `^` = fixed-elevation outlet
- Dimensions in line 2 must match grid

### C) The control/parameter file

Key parameters to set (see `siberia_manual.md` Section 3.2):

| # | Name | Value | Why |
|---|------|-------|-----|
| 54 | `GridXY` | `2` (or whatever you interpolated to) | grid spacing in m |
| 11 | `ModeErode` | `20` (or `23`) | per-unit-width erosion; portable across grid sizes |
| 12 | `ModeRunoff` | `20` | per-unit-width runoff; portable across grid sizes |
| 14 | `ModeDir` | `4` | optimised D8 drainage direction algorithm (manual line 2715) |
| 39 | `b1` | from calibration | fluvial erodibility — see below |
| 40 | `m1` | 1.5 (typical mine site) | discharge exponent |
| 41 | `n1` | 0.7–2.1 | slope exponent (see manual line 3663-68) |
| 38 | `b3` | from calibration | discharge/area coefficient |
| 37 | `m3` | ~0.7–0.9 | Q vs A exponent |

**Output config** (in the control file, referenced near manual line 2121-55):
- `XYZ_FILE` — enables xyz-format output alongside RST2 files. Round-trips back to a CSV-like format.
- `OUTPUT_BIN` with `elevation`, `channelisation`, `area` — binary dumps for visualisation
- Output interval — set so you get snapshots at e.g. 10, 100, 500, 1000, 5000 years to see rill/gully development

### D) Erosion parameters — YOU MUST CHOOSE A CALIBRATION SOURCE

`b1`, `m1`, `n1`, `b3`, `m3` dominate the result. Three paths (manual Section 6):

1. **Published mine-site values** — Willgoose & Riley 1998a,b; Hancock thesis 1997. Typical armoured surface: `m1 ≈ 1.5, n1 ≈ 0.7`.
2. **Rainfall simulator data** for the specific material (manual §6.1).
3. **Calibrate against CREAMS / WEPP** run for a range of slopes and areas (manual §6.2).

**Flag this to the user** — don't silently pick values. The simulation is useless if erodibility is wrong by an order of magnitude.

---

## Running SIBERIA

The SIBERIA binary is built from the source in this repo (`C:\PERSONAL\CODING\Github\siberia`). Check:
- `CMakeLists.txt` / build instructions
- There's a recent commit "Add python integration" — check whether Python bindings already exist before writing your own file I/O from scratch

Typical invocation (needs verification against the repo's run script / docs):
```
siberia < control_file.txt
```
or the program prompts interactively (see manual §3.1, lines 665+).

---

## Post-processing

1. Read the final `.RST2` (or `.XYZ` if `XYZ_FILE` was enabled) into Python.
2. Re-project onto the original 10 m grid (reverse of interpolation) if comparison with the input CSV is needed.
3. Compute `erosion = z_opt - z_final` (positive = eroded, negative = deposited).
4. Export as CSV with columns `x, y, z_opt, z_final, erosion` for the user.
5. Optionally overlay against `cut_fill` from the original pyclosure CSV — does optimised fill erode faster than optimised cut?

---

## Deliverables for this task

1. A Python pre-processor: CSV → `.RST2` + `.BND` + control file, with CLI flags for grid resolution, noise type, noise magnitude.
2. A run wrapper (Python or shell) that invokes SIBERIA with the generated inputs.
3. A post-processor: SIBERIA output → CSV in the same coordinate system as the input.
4. A README describing: how to run it, what parameters need calibration, known limitations (especially grid resolution vs rill resolution).

---

## Ambiguities / Decisions to Confirm With User

- **Target grid resolution** (2 m? 5 m?) — trades realism vs. compute time.
- **Noise type and amplitude** — Gaussian or Perlin, σ value.
- **Simulation duration** — years of erosion to simulate (typically 100–1000 years for mine rehab).
- **Erosion parameter source** — which calibration to use for `b1, m1, n1`.
- **Outlet location** — whether to auto-detect the lowest boundary cell or have the user specify.

## Reference

- Full manual: `C:\PERSONAL\CODING\Github\siberia\.claude\worktrees\cranky-satoshi\siberia_manual.md` (~70k tokens — do not load whole file; grep for specific sections)
- Key sections: §3.2 parameters, §3.3 file formats, §4.5 drainage directions, §6 calibration, Appendix B RST2 reader, Appendix C BND reader
