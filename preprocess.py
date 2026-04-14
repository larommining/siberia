"""
preprocess.py — Convert a pyclosure CSV to SIBERIA inputs (RST2 + BND + CFG).

Usage:
    python preprocess.py --input <csv> [options]

Key options (see --help for full list):
    --output-dir        Directory for output files (default: siberia_run/)
    --resolution        Grid spacing in metres: 2, 5, or 10 (default: 10, no interp)
    --noise-type        Noise model: none | gaussian | perlin (default: gaussian)
    --noise-sigma       Std-dev of Gaussian noise in metres (default: 0.01)
    --sim-years         Comma-separated output snapshot times, e.g. 100,500,1000
    --site-name         Label used in output file headers (default: site)
    --b1                Fluvial erodibility (default: 0.01  — MUST CALIBRATE)
    --m1                Discharge exponent   (default: 1.5)
    --n1                Slope exponent       (default: 1.0)
    --b3                Discharge-area coeff (default: 0.2  — MUST CALIBRATE)
    --m3                Discharge-area exp   (default: 0.8)
    --mode-erode        SIBERIA ModeErode (default: 20 = per-unit-width)
    --mode-runoff       SIBERIA ModeRunoff (default: 20)
    --mode-dir          SIBERIA ModeDir   (default: 4 = optimised D8)

*** WARNING ***
Erosion parameters b1, n1, b3, m3 dominate results and MUST be calibrated
against site-specific data or published values for the material type.
The defaults here are illustrative only and will give wrong results if not changed.
"""

import argparse
import os
import sys
import textwrap
import numpy as np
import pandas as pd
from scipy.interpolate import RegularGridInterpolator

# ── Optional Perlin noise support ────────────────────────────────────────────
try:
    from noise import pnoise2
    _PERLIN_AVAILABLE = True
except ImportError:
    _PERLIN_AVAILABLE = False


# ═══════════════════════════════════════════════════════════════════════════
#  1.  Grid helpers
# ═══════════════════════════════════════════════════════════════════════════

def load_grid(csv_path):
    """Load CSV and return (xs, ys, z_grid, z_opt_grid, cut_fill_grid, domain_mask)."""
    df = pd.read_csv(csv_path)
    required = {'x', 'y', 'z', 'z_opt'}
    missing = required - set(df.columns)
    if missing:
        sys.exit(f"ERROR: CSV is missing columns: {missing}")

    xs = np.array(sorted(df['x'].unique()))
    ys = np.array(sorted(df['y'].unique()))
    nx, ny = len(xs), len(ys)

    # Verify regularity
    dx = np.diff(xs)
    dy = np.diff(ys)
    if not (np.allclose(dx, dx[0], rtol=1e-4) and np.allclose(dy, dy[0], rtol=1e-4)):
        sys.exit("ERROR: Grid is not regular (non-uniform spacing detected).")
    cell_size = round(float(dx[0]), 6)
    print(f"  Grid: {nx} x {ny} cells, {cell_size} m spacing")

    df = df.sort_values(['y', 'x'])
    z_grid      = df['z'].values.reshape(ny, nx)
    z_opt_grid  = df['z_opt'].values.reshape(ny, nx)
    cut_fill    = df['cut_fill'].values.reshape(ny, nx) if 'cut_fill' in df.columns \
                  else np.zeros((ny, nx))

    # Landform mask: cells where the optimised surface has actual elevation.
    # Used only for noise injection — keeps flat 0 RL surroundings smooth.
    landform_mask = z_opt_grid > 0

    # Domain = full grid extent; only the literal grid edges are outside.
    # Flat 0 RL cells surrounding the landform stay inside so eroded material
    # can deposit there naturally rather than stacking against a hard wall.
    domain_mask = np.ones((ny, nx), dtype=bool)
    domain_mask[0, :]  = False   # SIBERIA requires bottom row all '.'
    domain_mask[-1, :] = False   # top row
    domain_mask[:, 0]  = False   # left col
    domain_mask[:, -1] = False   # right col
    n_inside  = domain_mask.sum()
    n_outside = domain_mask.size - n_inside
    print(f"  Domain cells: {n_inside} inside (full grid minus edges), {n_outside} outside")

    return xs, ys, z_grid, z_opt_grid, cut_fill, domain_mask, landform_mask, cell_size


def interpolate_grid(xs, ys, z_opt_grid, domain_mask, landform_mask, target_dx):
    """Bilinear interpolation to finer grid; masks use nearest-neighbour."""
    src_dx = float(xs[1] - xs[0])
    if abs(target_dx - src_dx) < 1e-3:
        return xs, ys, z_opt_grid, domain_mask, landform_mask  # nothing to do

    print(f"  Interpolating from {src_dx:.1f} m to {target_dx:.1f} m ...")
    x_fine = np.arange(xs[0], xs[-1] + 1e-9, target_dx)
    y_fine = np.arange(ys[0], ys[-1] + 1e-9, target_dx)

    # Bilinear for elevation
    interp_z = RegularGridInterpolator(
        (ys, xs), z_opt_grid, method='linear', bounds_error=False, fill_value=0.0
    )
    yy, xx = np.meshgrid(y_fine, x_fine, indexing='ij')
    z_fine = interp_z((yy, xx))

    def interp_mask_nn(mask):
        interp = RegularGridInterpolator(
            (ys, xs), mask.astype(float), method='nearest',
            bounds_error=False, fill_value=0.0
        )
        return interp((yy, xx)) > 0.5

    mask_fine     = interp_mask_nn(domain_mask)
    landform_fine = interp_mask_nn(landform_mask)

    ny_f, nx_f = z_fine.shape
    print(f"  Fine grid: {nx_f} x {ny_f} = {nx_f * ny_f:,} cells")
    return x_fine, y_fine, z_fine, mask_fine, landform_fine




def add_noise(z_grid, domain_mask, noise_type, sigma):
    """Add noise only inside the domain mask."""
    if noise_type == 'none' or sigma == 0:
        return z_grid.copy()

    result = z_grid.copy()
    if noise_type == 'gaussian':
        noise = np.random.normal(0, sigma, z_grid.shape)
        result[domain_mask] += noise[domain_mask]

    elif noise_type == 'perlin':
        if not _PERLIN_AVAILABLE:
            print("  WARNING: 'noise' package not installed; falling back to Gaussian noise.")
            print("           Install with:  pip install noise")
            noise = np.random.normal(0, sigma, z_grid.shape)
            result[domain_mask] += noise[domain_mask]
        else:
            ny, nx = z_grid.shape
            scale = 5.0   # spatial correlation length in cells
            amplitude = sigma * 2
            for iy in range(ny):
                for ix in range(nx):
                    if domain_mask[iy, ix]:
                        result[iy, ix] += amplitude * pnoise2(
                            ix / scale, iy / scale, octaves=4
                        )
    else:
        sys.exit(f"ERROR: Unknown noise type '{noise_type}'. Use: none | gaussian | perlin")

    return result


def find_outlets(domain_mask, elevation, xs, ys):
    """
    Find outlet cells: lowest-elevation cells on the domain boundary
    (adjacent to an outside cell).  Returns list of (ix, iy) 1-based indices.
    """
    ny, nx = domain_mask.shape
    boundary = []
    for iy in range(ny):
        for ix in range(nx):
            if not domain_mask[iy, ix]:
                continue
            # Check if any 4-connected neighbour is outside
            for diy, dix in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                niy, nix = iy + diy, ix + dix
                if 0 <= niy < ny and 0 <= nix < nx:
                    if not domain_mask[niy, nix]:
                        boundary.append((ix, iy, elevation[iy, ix]))
                        break

    if not boundary:
        sys.exit("ERROR: No boundary cells found — domain may fill the entire grid.")

    # Sort by elevation; take the single lowest point as outlet
    boundary.sort(key=lambda t: t[2])
    ix0, iy0, _ = boundary[0]
    outlets_1based = [(ix0 + 1, iy0 + 1)]  # SIBERIA uses 1-based indexing
    print(f"  Auto-selected outlet: ix={ix0+1}, iy={iy0+1}, "
          f"x={xs[ix0]:.2f}, y={ys[iy0]:.2f}, z={elevation[iy0,ix0]:.3f} m")
    return outlets_1based


# ═══════════════════════════════════════════════════════════════════════════
#  2.  SIBERIA file writers
# ═══════════════════════════════════════════════════════════════════════════

def write_rst2(path, elevation, domain_mask, outlets, nx, ny, grid_xy,
               b1, m1, n1, b3, m3, mode_erode, mode_runoff, mode_dir,
               run_time=1000):
    """
    Write a SIBERIA V8 RST2 ASCII restart/input file.

    Column order per data row (8 values):
        slope  RanField  channelisation  Z  area  drainage_dir  channel_depth  soil_depth
    Outside cells: 0 0 0 0 0 5 0 0   (direction=5 = self-drain = excluded)
    Inside cells:  0 0 0 <Z+noise> 0 0 0 0   (SIBERIA recomputes slope/area/dir)
    """
    #  20 integers
    ints = [
        run_time,    # 1: RunTime
        run_time,    # 2: StatsTime
        nx,          # 3: kx
        ny,          # 4: ky
        0,           # 5: modeIC
        0,           # 6: TimeUp
        4,           # 7: ModeSolver (4=corrected explicit)
        mode_dir,    # 8: ModeDir
        0,           # 9: ModeUplift
        0,           # 10: ModeRandom
        mode_erode,  # 11: ModeErode
        mode_runoff, # 12: ModeRunoff
        0,           # 13: ModeChannel
        0,           # 14: ModeDP
        0,           # 15: ModeMC
        0,           # 16: DirReg
        0,           # 17: ModeSoil
        0, 0, 0,     # 18-20: dummies
    ]

    #  50 reals — positions match WrtOutRST2 in inout.f90
    #  [0] dZ  [1] dZn  [2] dZHold  [3] QsHold  [4] FactMx
    #  [5] FRanMn  [6] c1  [7] YFix  [8] FRanCV  [9] b3SDs
    #  [10] b3SDl  [11] TAmp  [12] TPeriod  [13] TPhase  [14] FRanZ
    #  [15] a1  [16] m3  [17] b3  [18] b1  [19] m1
    #  [20] n1  [21] Bulk  [22] InitTimeStep  [23] b5  [24] n5
    #  [25] SInit  [26] m5  [27] YHold  [28] Notch  [29] Cover
    #  [30] s0max  [31] DTime  [32] OTime  [33] GridXY  [34] East
    #  [35] North  [36] b6  [37] m6  [38] b12  [39] m12
    #  [40-49] dummies
    reals = [0.0] * 50
    reals[1]  = 1.0   # dZn
    reals[4]  = 1.0   # FactMx
    reals[7]  = 1.0   # YFix
    reals[14] = 0.0   # FRanZ — noise added externally; keep zero
    reals[15] = 1.0   # a1
    reals[16] = m3
    reals[17] = b3
    reals[18] = b1
    reals[19] = m1
    reals[20] = n1
    reals[21] = 1.0   # Bulk
    reals[22] = 0.5   # InitTimeStep
    reals[23] = 2.5   # b5
    reals[24] = 0.3   # n5
    reals[25] = 10.0  # SInit
    reals[26] = 0.4   # m5
    reals[27] = 0.1   # YHold
    reals[28] = 2.0   # Notch
    reals[29] = 1.0   # Cover
    reals[30] = 0.0   # s0max (0 = slope threshold OFF)
    reals[31] = 1.0   # DTime
    reals[32] = 1.0   # OTime
    reals[33] = float(grid_xy)  # GridXY — actual grid spacing in metres

    with open(path, 'w') as f:
        # Version line
        f.write(f" SIBERIA         8.30              \n")

        # 20 integers: 6 per line (4 lines)
        for start in range(0, 20, 6):
            chunk = ints[start:start + 6]
            f.write("".join(f"{v:10d}" for v in chunk) + "\n")

        # 50 reals: 5 per line (10 lines)
        for start in range(0, 50, 5):
            chunk = reals[start:start + 5]
            f.write("".join(f"{v:16.8e}" for v in chunk) + "\n")

        # 10 blank filename lines (80 spaces each)
        for _ in range(10):
            f.write(" " * 80 + "\n")

        # Number of fixed-elevation outlets
        f.write(f"{len(outlets):12d}\n")
        for (ox, oy) in outlets:
            f.write(f"{ox:12d}{oy:12d}\n")

        # Grid data — row j=1 is y_min (bottom), j=ny is y_max (top)
        # i=1 is x_min (left), i=nx is x_max (right)
        for iy in range(ny):       # j in SIBERIA notation
            for ix in range(nx):   # i in SIBERIA notation
                if domain_mask[iy, ix]:
                    z = elevation[iy, ix]
                    # slope=0 RanField=0 y=0 Z area=0 direct=0 cDepth=0 SoilDepth=0
                    f.write(f" {0:.4e} {0:.4f} {0:.4f} {z:.10e} {0:.10e} {0:2d}"
                            f" {0:.4e} {0:.4f}\n")
                else:
                    f.write(" 0 0 0 0 0 5 0 0\n")

    print(f"  Written: {path}")


def write_bnd(path, domain_mask, outlets, nx, ny, site_name):
    """
    Write a SIBERIA BND boundary file.

    Rows in the file go from iy=0 (y_min, first line) to iy=ny-1 (y_max, last line).
    Columns go from ix=0 (x_min, left) to ix=nx-1 (x_max, right).

    Symbols:
        '.' = outside domain
        '*' = inside domain
        '^' = fixed-elevation outlet node
    """
    # Build set of 0-based outlet positions for fast lookup
    outlet_set = {(ox - 1, oy - 1) for (ox, oy) in outlets}  # back to 0-based

    # Validate SIBERIA requirement: first row and first column must be all '.'
    if domain_mask[0, :].any():
        print("  WARNING: bottom row (iy=0) contains domain cells — adding outside padding.")
    if domain_mask[:, 0].any():
        print("  WARNING: left column (ix=0) contains domain cells — adding outside padding.")

    with open(path, 'w') as f:
        f.write(f" Boundary File for {site_name}\n")
        f.write(f"{nx:12d}{ny:12d}\n")
        for iy in range(ny):
            row = []
            for ix in range(nx):
                if (ix, iy) in outlet_set:
                    row.append('^')
                elif domain_mask[iy, ix]:
                    row.append('*')
                else:
                    row.append('.')
            f.write("".join(row) + "\n")

    print(f"  Written: {path}")


def write_cfg(path, rst2_path, bnd_path, output_prefix, sim_years):
    """
    Write a SIBERIA CFG control file (piped to stdin when running siberia).

    Format (answers to SIBERIA's interactive prompts in order):
        Line 1   : RST2 input filename
        Line 2   : BND filename
        Line 3   : number of output snapshots
        Lines 4+ : snapshot times (one per line)
        Next     : output filename prefix
        Next     : absolute start time (0)
        Next     : blank → SetParameters reads blank → is=0 → returns immediately
        Next     : 1    → "0=New Parameters, 1=Start" prompt → izk=1 → Start

    The SetParameters routine reads one line from stdin before SIBERIA's
    "0=New Parameters, 1=Start" prompt, so two lines are required after the
    start time (matching the pattern in tests/example.cfg).
    """
    times = sim_years if sim_years else [1000]
    with open(path, 'w') as f:
        f.write(rst2_path + "\n")
        f.write(bnd_path + "\n")
        f.write(f"{len(times)}\n")
        for t in times:
            f.write(f"{t}\n")
        f.write(output_prefix + "\n")
        f.write("0\n")    # absolute start time
        f.write("\n")     # blank → SetParameters: is=0 → returns
        f.write("1\n")    # → "0=New Parameters, 1=Start": izk=1 → Start

    print(f"  Written: {path}")
    print(f"  Snapshot times: {times} years")


# ═══════════════════════════════════════════════════════════════════════════
#  3.  Main
# ═══════════════════════════════════════════════════════════════════════════

def parse_args():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument('--input',       required=True,  help='Input CSV path')
    p.add_argument('--output-dir',  default='siberia_run', help='Output directory')
    p.add_argument('--resolution',  type=float, default=None,
                   help='Target grid spacing in m (default: use CSV native spacing). '
                        'Recommended: 2 for rill resolution, 5 for compromise, 10 for broad patterns.')
    p.add_argument('--noise-type',  default='gaussian',
                   choices=['none', 'gaussian', 'perlin'],
                   help='Noise type added to smooth interpolated surface (default: gaussian)')
    p.add_argument('--noise-sigma', type=float, default=0.01,
                   help='Gaussian noise std-dev in metres (default: 0.01). '
                        'Too small → no channel initiation; too large → noise dominates.')
    p.add_argument('--sim-years',   default='100,500,1000',
                   help='Comma-separated output snapshot years (default: 100,500,1000)')
    p.add_argument('--site-name',   default='site', help='Site label for file headers')
    p.add_argument('--seed',        type=int, default=42, help='Random seed (default: 42)')
    # Erosion parameters
    p.add_argument('--b1',  type=float, default=0.01,
                   help='[CALIBRATE] Fluvial erodibility (default: 0.01)')
    p.add_argument('--m1',  type=float, default=1.5,
                   help='Discharge exponent (default: 1.5, typical mine site)')
    p.add_argument('--n1',  type=float, default=1.0,
                   help='Slope exponent (default: 1.0; range 0.7–2.1)')
    p.add_argument('--b3',  type=float, default=0.2,
                   help='[CALIBRATE] Discharge-area coefficient (default: 0.2)')
    p.add_argument('--m3',  type=float, default=0.8,
                   help='Discharge-area exponent (default: 0.8; range 0.7–0.9)')
    p.add_argument('--mode-erode',  type=int, default=20,
                   help='SIBERIA ModeErode (default: 20 = per-unit-width physical coords)')
    p.add_argument('--mode-runoff', type=int, default=20,
                   help='SIBERIA ModeRunoff (default: 20)')
    p.add_argument('--mode-dir',    type=int, default=4,
                   help='SIBERIA ModeDir (default: 4 = optimised D8)')
    return p.parse_args()


def main():
    args = parse_args()
    np.random.seed(args.seed)

    print("\n=== SIBERIA Pre-processor ===\n")
    print(f"Input CSV : {args.input}")
    print(f"Output dir: {args.output_dir}\n")

    # ── Calibration warning ──────────────────────────────────────────────
    print("*** CALIBRATION WARNING ***")
    print("  Erosion parameters b1, n1, b3, m3 are set to defaults and")
    print("  MUST be calibrated before results are scientifically valid.")
    print(f"  Current values: b1={args.b1}, m1={args.m1}, n1={args.n1}, "
          f"b3={args.b3}, m3={args.m3}")
    print("  Refer to Willgoose & Riley 1998, or run CREAMS/WEPP calibration.\n")

    os.makedirs(args.output_dir, exist_ok=True)

    # ── Step 1: Load ─────────────────────────────────────────────────────
    print("Step 1: Loading CSV ...")
    xs, ys, z_grid, z_opt_grid, cut_fill, domain_mask, landform_mask, native_dx = load_grid(args.input)

    # ── Step 2: Interpolate ───────────────────────────────────────────────
    target_dx = args.resolution if args.resolution is not None else native_dx
    if abs(target_dx - native_dx) > 1e-3:
        print(f"\nStep 2: Interpolating to {target_dx} m ...")
        xs, ys, z_opt_fine, domain_mask, landform_mask = interpolate_grid(
            xs, ys, z_opt_grid, domain_mask, landform_mask, target_dx
        )
    else:
        print(f"\nStep 2: No interpolation (using native {native_dx} m grid).")
        z_opt_fine = z_opt_grid.copy()

    ny_out, nx_out = z_opt_fine.shape

    # ── Step 3: Add noise (landform cells only — keeps flat surroundings smooth) ──
    print(f"\nStep 3: Adding {args.noise_type} noise (sigma={args.noise_sigma} m) ...")
    elevation = add_noise(z_opt_fine, landform_mask, args.noise_type, args.noise_sigma)

    # ── Step 4: Find outlet ───────────────────────────────────────────────
    print("\nStep 4: Locating outlet(s) ...")
    outlets = find_outlets(domain_mask, elevation, xs, ys)

    # ── Step 5: Write files ───────────────────────────────────────────────
    sim_years = [int(t) for t in args.sim_years.split(',')]
    max_year  = max(sim_years)

    site   = args.site_name
    prefix = os.path.join(args.output_dir, site)
    rst2   = prefix + ".rst2"
    bnd    = prefix + ".bnd"
    cfg    = prefix + ".cfg"
    out_prefix = os.path.abspath(os.path.join(args.output_dir, site + "_out"))

    print(f"\nStep 5: Writing SIBERIA files to '{args.output_dir}/' ...")
    write_rst2(
        rst2, elevation, domain_mask, outlets,
        nx_out, ny_out, target_dx,
        args.b1, args.m1, args.n1, args.b3, args.m3,
        args.mode_erode, args.mode_runoff, args.mode_dir,
        run_time=max_year
    )
    write_bnd(bnd, domain_mask, outlets, nx_out, ny_out, site)
    write_cfg(
        cfg,
        rst2_path=os.path.abspath(rst2),
        bnd_path=os.path.abspath(bnd),
        output_prefix=out_prefix,
        sim_years=sim_years
    )

    # ── Summary ───────────────────────────────────────────────────────────
    print("\n=== Summary ===")
    print(f"  Grid        : {nx_out} x {ny_out} cells at {target_dx} m spacing")
    print(f"  Domain cells: {domain_mask.sum():,} of {domain_mask.size:,}")
    print(f"  Outlets     : {outlets}")
    print(f"  Snapshots   : {sim_years} years")
    print(f"\nRun SIBERIA with:")
    print(f"    siberia < {cfg}")
    print(f"\nThen post-process with:")
    print(f"    python postprocess.py --input-csv {args.input} "
          f"--input-rst2 {rst2} "
          f"--output-prefix {out_prefix}\n")


if __name__ == '__main__':
    main()
