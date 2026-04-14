"""
postprocess.py — Convert SIBERIA RST2 output files back to CSV and generate
                 comparison plots matching tests/test.py's layout.

Usage:
    python postprocess.py \\
        --input-csv   <original_pyclosure_csv>  \\
        --input-rst2  <initial_rst2>             \\
        --output-prefix <siberia_run/site_out>   \\
        [--times 100,500,1000]                   \\
        [--no-plot]

For each snapshot RST2 file found (e.g. site_out-0000100.rst2) the script:
  1. Reads the initial RST2 to get z_initial per cell.
  2. Reads each snapshot RST2 and extracts z_final.
  3. Computes erosion = z_initial - z_final  (positive = material removed).
  4. Writes a CSV: x, y, z_opt, z_final, erosion, channelisation, area.
  5. Saves a PNG with three panels:
       - Initial elevation (terrain colormap)
       - Cumulative elevation change ΔZ (RdBu diverging)
       - Channelisation index with domain boundary contour in red

If multiple snapshots exist a combined evolution figure is also saved.
"""

import argparse
import glob
import os
import re
import sys

import numpy as np
import pandas as pd


# ═══════════════════════════════════════════════════════════════════════════
#  RST2 reader  (mirrors tests/test.py's read_rst2)
# ═══════════════════════════════════════════════════════════════════════════

def read_rst2(path):
    """
    Parse a SIBERIA RST2 file.

    Returns dict with keys:
        nx, ny          : grid dimensions
        z               : 2-D elevation array, shape (ny, nx); iy=0 is y_min (bottom)
        channelisation  : 2-D array (column 3 = 'status_flag' / CIF)
        area            : 2-D array
        direct          : 2-D int array (drainage direction)
        grid_xy         : grid spacing in metres (from header real #34)
        version         : float version number
    """
    if not os.path.isfile(path):
        return None

    with open(path, 'r') as f:
        lines = f.readlines()

    # Line 0: " SIBERIA  8.30   ..."
    m = re.search(r'SIBERIA\s+([\d.]+)', lines[0])
    version = float(m.group(1)) if m else 7.08

    # Lines 1-4: 20 integers (free-format — read all together)
    int_text = " ".join(lines[1:5])
    ints = list(map(int, int_text.split()))
    if len(ints) < 4:
        sys.exit(f"ERROR: Cannot read grid dimensions from RST2 header: {path}")
    nx = ints[2]   # kx
    ny = ints[3]   # ky

    # Lines 5-14: 50 reals
    real_text = " ".join(lines[5:15])
    reals = list(map(float, real_text.split()))
    grid_xy = reals[33] if len(reals) >= 34 else None

    # Line 25: init count; data starts after outlet lines
    init_count = int(lines[25].strip())
    data_start = 26 + init_count

    # Data rows: 8 columns per cell (free-format; pad to 8 for older 7-col files)
    rows = []
    for line in lines[data_start:]:
        vals = line.split()
        if len(vals) >= 6:
            if len(vals) < 8:
                vals = vals + ['0'] * (8 - len(vals))
            rows.append(vals[:8])

    if len(rows) < nx * ny:
        print(f"  WARNING: Expected {nx*ny} data rows, got {len(rows)} in {os.path.basename(path)}")
        while len(rows) < nx * ny:
            rows.append(['0'] * 8)

    arr = np.array([[float(v) for v in r] for r in rows[:nx * ny]])
    # Columns: slope, RanField, channelisation(status_flag), Z, area, direct, cDepth, SoilDepth
    z    = arr[:, 3].reshape(ny, nx)
    chan = arr[:, 2].reshape(ny, nx)
    area = arr[:, 4].reshape(ny, nx)
    drct = arr[:, 5].reshape(ny, nx).astype(int)

    return dict(nx=nx, ny=ny, z=z, channelisation=chan, area=area, direct=drct,
                grid_xy=grid_xy, version=version)


# ═══════════════════════════════════════════════════════════════════════════
#  Visualisation  (mirrors tests/test.py layout)
# ═══════════════════════════════════════════════════════════════════════════

def _apply_slide_style(ax, grid_xy=None):
    """Common axis styling for slide-ready outputs."""
    import matplotlib.ticker as mticker
    ax.tick_params(labelsize=11)
    if grid_xy is not None:
        # Convert grid-index ticks to metres using a FixedLocator to avoid warnings
        xticks = [t for t in ax.get_xticks()
                  if ax.get_xlim()[0] <= t <= ax.get_xlim()[1]]
        ax.xaxis.set_major_locator(mticker.FixedLocator(xticks))
        ax.set_xticklabels([f'{int(t * grid_xy):,}' for t in xticks], fontsize=10)

        yticks = [t for t in ax.get_yticks()
                  if ax.get_ylim()[0] <= t <= ax.get_ylim()[1]]
        ax.yaxis.set_major_locator(mticker.FixedLocator(yticks))
        ax.set_yticklabels([f'{int(t * grid_xy):,}' for t in yticks], fontsize=10)

    ax.set_xlabel('Distance (m)', fontsize=12)
    ax.set_ylabel('Distance (m)', fontsize=12)


def plot_comparison(z_initial, z_final, area, time_yr, out_png, site_name='',
                    grid_xy=None):
    """
    Three-panel slide-ready comparison figure:

      Panel 1 – Initial Elevation (domain only, terrain colormap)
      Panel 2 – Cumulative Erosion / Deposition  (RdBu_r: blue=erosion, red=deposit)
      Panel 3 – Drainage network (Blues, white outside domain)
    """
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors

    # Landform footprint mask
    landform_mask = z_initial > 1e-6
    dz = z_final - z_initial   # negative = erosion, positive = deposition

    # Panel 1: Mask only the initial elevation to show the design footprint clearly.
    z_initial_masked = np.where(landform_mask, z_initial, np.nan)
    
    # Panels 2 & 3: Do NOT mask dz or area, as deposition and drainage can 
    # extend beyond the initial landform footprint. We rely on the 
    # facecolor/colormap to provide a smooth transition.

    with np.errstate(divide='ignore', invalid='ignore'):
        log_area = np.where(area > 0, np.log10(area), np.nan)

    # Stats from landform cells only for scaling
    dz_land      = dz[landform_mask]
    erosion_max  = float(np.max(-dz_land.clip(max=0))) if dz_land.size > 0 else 0
    deposit_max  = float(np.max(dz_land.clip(min=0))) if dz_land.size > 0 else 0

    fig, axes = plt.subplots(1, 3, figsize=(20, 7))
    title = f"{site_name}  —  T = {time_yr:,} years" if site_name else f"T = {time_yr:,} years"
    fig.suptitle(title, fontsize=16, fontweight='bold', y=1.01)

    def draw_boundary(ax):
        ax.contour(landform_mask.astype(float), levels=[0.5],
                   colors='#222222', linewidths=1.2, alpha=0.5)

    # ── Panel 1: Initial elevation ───────────────────────────────────────
    ax = axes[0]
    im1 = ax.imshow(z_initial_masked, origin='lower', cmap='terrain', aspect='equal',
                    vmin=np.nanmin(z_initial_masked), vmax=np.nanmax(z_initial_masked),
                    interpolation='bilinear')
    draw_boundary(ax)
    cb1 = fig.colorbar(im1, ax=ax, fraction=0.046, pad=0.04)
    cb1.set_label('Elevation (m RL)', fontsize=12)
    cb1.ax.tick_params(labelsize=11)
    ax.set_title('Initial Surface\n(T = 0)', fontsize=13, fontweight='bold')
    ax.set_facecolor('#e8e8e8')
    _apply_slide_style(ax, grid_xy)

    # ── Panel 2: Cumulative ΔZ  (blue = erosion, red = deposit) ─────────
    ax = axes[1]
    vmax = max(erosion_max, deposit_max, 1e-10)
    im2 = ax.imshow(dz, origin='lower', cmap='RdBu_r', aspect='equal',
                    vmin=-vmax, vmax=vmax, interpolation='bilinear')
    draw_boundary(ax)
    cb2 = fig.colorbar(im2, ax=ax, fraction=0.046, pad=0.04)
    cb2.set_label('Elevation Change (m)', fontsize=12)
    cb2.ax.tick_params(labelsize=11)
    ax.set_title(f'Cumulative Erosion & Deposition\n(T = {time_yr:,} years)',
                 fontsize=13, fontweight='bold')
    # Use white background so dz=0 (white) blends seamlessly at the edges
    ax.set_facecolor('white')
    _apply_slide_style(ax, grid_xy)
    ax.text(0.03, 0.03,
            f"Max erosion:    {erosion_max:.2f} m\nMax deposition: {deposit_max:.2f} m",
            transform=ax.transAxes, fontsize=11, verticalalignment='bottom',
            bbox=dict(boxstyle='round,pad=0.4', facecolor='white', alpha=0.85,
                      edgecolor='#cccccc'))

    # ── Panel 3: Drainage network ─────────────────────────────────────────
    ax = axes[2]
    blues = plt.cm.Blues
    blues_white = mcolors.LinearSegmentedColormap.from_list(
        'blues_white', ['white'] + [blues(i) for i in np.linspace(0.2, 1.0, 128)]
    )
    im3 = ax.imshow(log_area, origin='lower', cmap=blues_white, aspect='equal',
                    interpolation='bilinear')
    draw_boundary(ax)
    cb3 = fig.colorbar(im3, ax=ax, fraction=0.046, pad=0.04)
    cb3.set_label('log₁₀  Drainage Area (m²)', fontsize=12)
    cb3.ax.tick_params(labelsize=11)
    ax.set_title(f'Drainage Network\n(T = {time_yr:,} years)',
                 fontsize=13, fontweight='bold')
    ax.set_facecolor('#e8e8e8')
    _apply_slide_style(ax, grid_xy)

    plt.tight_layout()
    plt.savefig(out_png, dpi=200, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    print(f"    plot -> {out_png}")


def plot_evolution(z_initial, snapshots_data, out_png, site_name='', grid_xy=None):
    """
    Multi-panel evolution figure — slide-ready.

    Layout  (n = number of snapshots, columns = n+1):
        Row 0 : Initial Elevation | ΔZ T1 | ΔZ T2 | ΔZ T3  ...
        Row 1 : (empty/blank)    | Drainage T1 | Drainage T2 | Drainage T3 ...

    snapshots_data : list of (time_yr, z_final, area) tuples
    """
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors

    n = len(snapshots_data)
    if n == 0:
        return

    landform_mask = z_initial > 1e-6
    z_masked = np.where(landform_mask, z_initial, np.nan)

    # Global symmetric ΔZ scale across all snapshots
    # Don't mask the snap[1]-z_initial calculation so we catch deposition at toes
    all_dz = [snap[1] - z_initial for snap in snapshots_data]
    
    # Calculate global_vmax based on values within the landform for representative scaling
    global_vmax = 1e-10
    for dz in all_dz:
        dz_land = dz[landform_mask]
        if dz_land.size > 0:
            local_max = max(abs(float(np.nanmin(dz_land))), abs(float(np.nanmax(dz_land))))
            global_vmax = max(global_vmax, local_max)

    blues = plt.cm.Blues
    blues_white = mcolors.LinearSegmentedColormap.from_list(
        'blues_white', ['white'] + [blues(i) for i in np.linspace(0.2, 1.0, 128)]
    )

    ncols = n + 1
    fig, axes = plt.subplots(2, ncols, figsize=(6 * ncols, 11),
                             squeeze=False, constrained_layout=True)
    title = f"{site_name}  —  Erosion Evolution" if site_name else "Erosion Evolution"
    fig.suptitle(title, fontsize=17, fontweight='bold')

    # ── Row 0 col 0: Initial elevation ───────────────────────────────────
    ax = axes[0, 0]
    im0 = ax.imshow(z_masked, origin='lower', cmap='terrain', aspect='equal',
                    vmin=np.nanmin(z_masked), vmax=np.nanmax(z_masked),
                    interpolation='bilinear')
    cb0 = fig.colorbar(im0, ax=ax, fraction=0.046, pad=0.04)
    cb0.set_label('Elevation (m RL)', fontsize=11)
    cb0.ax.tick_params(labelsize=10)
    ax.set_title('Initial Surface\n(T = 0)', fontsize=12, fontweight='bold')
    ax.set_facecolor('#e8e8e8')
    _apply_slide_style(ax, grid_xy)

    # ── Row 1 col 0: blank (keeps layout symmetric) ───────────────────────
    axes[1, 0].set_visible(False)

    for col, (time_yr, z_final, area) in enumerate(snapshots_data):
        dz = z_final - z_initial
        with np.errstate(divide='ignore', invalid='ignore'):
            log_area = np.where(area > 0, np.log10(area), np.nan)

        # Stats from landform cells only
        dz_land = dz[landform_mask]
        erosion_max = abs(float(np.nanmin(dz_land))) if dz_land.size > 0 else 0
        deposit_max = abs(float(np.nanmax(dz_land))) if dz_land.size > 0 else 0

        # ── Row 0: ΔZ ────────────────────────────────────────────────────
        ax = axes[0, col + 1]
        im1 = ax.imshow(dz, origin='lower', cmap='RdBu_r', aspect='equal',
                        vmin=-global_vmax, vmax=global_vmax,
                        interpolation='bilinear')
        cb1 = fig.colorbar(im1, ax=ax, fraction=0.046, pad=0.04)
        cb1.set_label('Elevation Change (m)', fontsize=11)
        cb1.ax.tick_params(labelsize=10)
        ax.set_title(f'T = {time_yr:,} years\nErosion & Deposition',
                     fontsize=12, fontweight='bold')
        ax.set_facecolor('white')  # Blend with dz=0
        _apply_slide_style(ax, grid_xy)
        ax.text(0.03, 0.03,
                f"Erosion:    {erosion_max:.2f} m\nDeposit: {deposit_max:.2f} m",
                transform=ax.transAxes, fontsize=10, verticalalignment='bottom',
                bbox=dict(boxstyle='round,pad=0.3', facecolor='white', alpha=0.85,
                          edgecolor='#cccccc'))

        # ── Row 1: Drainage area ──────────────────────────────────────────
        ax2 = axes[1, col + 1]
        im2 = ax2.imshow(log_area, origin='lower', cmap=blues_white, aspect='equal',
                         interpolation='bilinear')
        ax2.contour(landform_mask.astype(float), levels=[0.5],
                    colors='#333333', linewidths=1.0, alpha=0.3)
        cb2 = fig.colorbar(im2, ax=ax2, fraction=0.046, pad=0.04)
        cb2.set_label('log₁₀  Drainage Area (m²)', fontsize=11)
        cb2.ax.tick_params(labelsize=10)
        ax2.set_title(f'T = {time_yr:,} years\nDrainage Network',
                      fontsize=12, fontweight='bold')
        ax2.set_facecolor('#e8e8e8')
        _apply_slide_style(ax2, grid_xy)

    plt.savefig(out_png, dpi=200, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    print(f"    evolution plot -> {out_png}")


# ═══════════════════════════════════════════════════════════════════════════
#  Snapshot file discovery
# ═══════════════════════════════════════════════════════════════════════════

def find_snapshot_files(output_prefix, times=None):
    """
    Return sorted list of (time_years, path) for snapshot RST2 files.
    SIBERIA names them  <prefix>-NNNNNNN.rst2  (7-digit zero-padded year).
    """
    found = sorted(glob.glob(output_prefix + "-*.rst2"))
    results = []
    for p in found:
        m = re.search(r'-(\d+)\.rst2$', p, re.IGNORECASE)
        if m:
            t = int(m.group(1))
            if times is None or t in times:
                results.append((t, p))
    return results


# ═══════════════════════════════════════════════════════════════════════════
#  Per-snapshot CSV writer
# ═══════════════════════════════════════════════════════════════════════════

def process_snapshot(initial, snapshot, orig_df, time_yr, out_csv):
    """
    Compare initial and snapshot RST2 arrays; write result CSV and return
    (erosion_max, deposit_max).
    """
    nx, ny = initial['nx'], initial['ny']
    if snapshot['nx'] != nx or snapshot['ny'] != ny:
        sys.exit(f"ERROR: Grid size mismatch at t={time_yr}: "
                 f"initial {nx}x{ny} vs snapshot {snapshot['nx']}x{snapshot['ny']}")

    z_init  = initial['z']
    z_final = snapshot['z']
    chan    = snapshot['channelisation']
    area    = snapshot['area']
    erosion = z_init - z_final   # positive = material removed

    # Reconstruct x,y coordinates spanning original CSV extent
    orig_xs = np.array(sorted(orig_df['x'].unique()))
    orig_ys = np.array(sorted(orig_df['y'].unique()))
    rst2_xs = np.linspace(orig_xs[0], orig_xs[-1], nx)
    rst2_ys = np.linspace(orig_ys[0], orig_ys[-1], ny)
    yy, xx  = np.meshgrid(rst2_ys, rst2_xs, indexing='ij')

    pd.DataFrame({
        'x':                       xx.ravel(),
        'y':                       yy.ravel(),
        'z_opt':                   z_init.ravel(),
        f'z_t{time_yr}':           z_final.ravel(),
        f'erosion_t{time_yr}':     erosion.ravel(),
        f'chan_t{time_yr}':        chan.ravel(),
        f'area_t{time_yr}':       area.ravel(),
    }).to_csv(out_csv, index=False, float_format='%.6f')

    e_max = float(erosion.max())
    d_max = float((-erosion).clip(0).max())
    print(f"  t={time_yr:7d} yr  |  max erosion={e_max:.4f} m  "
          f"max deposit={d_max:.4f} m  -> {os.path.basename(out_csv)}")
    return e_max, d_max


# ═══════════════════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════════════════

def parse_args():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument('--input-csv',     required=True,
                   help='Original pyclosure CSV (for coordinates)')
    p.add_argument('--input-rst2',    required=True,
                   help='Initial RST2 file written by preprocess.py')
    p.add_argument('--output-prefix', required=True,
                   help='Prefix for SIBERIA output RST2 files (without -NNNNNNN.rst2), '
                        'e.g. siberia_run/test_site_out')
    p.add_argument('--times',   default=None,
                   help='Comma-separated snapshot years to process (default: all found)')
    p.add_argument('--out-dir', default=None,
                   help='Directory for CSVs and PNGs (default: directory of output-prefix)')
    p.add_argument('--no-plot', action='store_true',
                   help='Skip generating PNG plots')
    p.add_argument('--site-name', default='',
                   help='Site label shown in plot titles')
    return p.parse_args()


def main():
    args = parse_args()

    print("\n=== SIBERIA Post-processor ===\n")

    times_filter = {int(t) for t in args.times.split(',')} if args.times else None

    print(f"Loading original CSV : {args.input_csv}")
    orig_df = pd.read_csv(args.input_csv)

    print(f"Reading initial RST2 : {args.input_rst2}")
    initial = read_rst2(args.input_rst2)
    if initial is None:
        sys.exit(f"ERROR: Cannot read initial RST2: {args.input_rst2}")
    print(f"  Grid: {initial['nx']} x {initial['ny']},  GridXY = {initial['grid_xy']} m")

    snapshots = find_snapshot_files(args.output_prefix, times=times_filter)
    if not snapshots:
        sys.exit(f"No snapshot RST2 files found: {args.output_prefix}-*.rst2\n"
                 "Check that SIBERIA ran successfully.")

    out_dir = args.out_dir or os.path.dirname(args.output_prefix) or '.'
    os.makedirs(out_dir, exist_ok=True)
    site = args.site_name or os.path.basename(args.output_prefix).replace('_out', '')

    print(f"\nProcessing {len(snapshots)} snapshot(s) ...\n")

    evolution_data = []   # (time_yr, z_final, channelisation) for evolution plot

    for time_yr, snap_path in snapshots:
        snap = read_rst2(snap_path)
        if snap is None:
            print(f"  SKIP: cannot read {snap_path}")
            continue

        # CSV
        out_csv = os.path.join(out_dir, f"result_t{time_yr:07d}.csv")
        process_snapshot(initial, snap, orig_df, time_yr, out_csv)

        # Per-snapshot comparison plot
        if not args.no_plot:
            out_png = os.path.join(out_dir, f"siberia_comparison_t{time_yr:07d}.png")
            plot_comparison(
                z_initial=initial['z'],
                z_final=snap['z'],
                area=snap['area'],
                time_yr=time_yr,
                out_png=out_png,
                site_name=site,
                grid_xy=initial['grid_xy'],
            )

        evolution_data.append((time_yr, snap['z'], snap['area']))

    # Combined CSV
    if len(snapshots) > 1:
        snap_dfs = []
        for time_yr, snap_path in snapshots:
            csv = os.path.join(out_dir, f"result_t{time_yr:07d}.csv")
            if os.path.isfile(csv):
                snap_dfs.append(pd.read_csv(csv))
        if snap_dfs:
            base = snap_dfs[0][['x', 'y', 'z_opt']].copy()
            for df in snap_dfs:
                for col in df.columns:
                    if col not in ('x', 'y', 'z_opt'):
                        base[col] = df[col].values
            combined = os.path.join(out_dir, 'result_combined.csv')
            base.to_csv(combined, index=False, float_format='%.6f')
            print(f"\n  Combined CSV -> {combined}")

    # Evolution overview figure (all snapshots side-by-side)
    if not args.no_plot and len(evolution_data) > 1:
        evo_png = os.path.join(out_dir, 'siberia_evolution.png')
        plot_evolution(initial['z'], evolution_data, evo_png, site_name=site,
                       grid_xy=initial['grid_xy'])

    if 'cut_fill' in orig_df.columns:
        print("\n  Tip: to compare erosion against cut_fill,\n"
              f"       merge result_combined.csv with {args.input_csv} on x,y")

    print("\nDone.\n")


if __name__ == '__main__':
    main()
