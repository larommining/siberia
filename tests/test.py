import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import os

def read_rst2(filename):
    """Parses a SIBERIA .rst2 file and returns (nx, ny, df)."""
    if not os.path.exists(filename):
        return None, None, None
        
    with open(filename, 'r') as f:
        lines = f.readlines()
        # Line 2 (index 1) contains dimensions: RunTime StatsTime nx ny ...
        header_ints = lines[1].split()
        nx, ny = int(header_ints[2]), int(header_ints[3])
        
        # In .rst2, the grid data starts after:
        # 1 line for version (index 0)
        # 4 lines for 20 integers (index 1-4)
        # 10 lines for 50 reals (index 5-14)
        # 10 lines for filenames (index 15-24)
        # 1 line for 'init' count (index 25)
        # 'init' lines for outlet coordinates (index 26...)
        init_count = int(lines[25].strip())
        data_start_line = 26 + init_count

    # Columns in RST2: slope, RanField, status_flag, Z, area, direct, cDepth, SoilDepth
    columns = ['slope', 'RanField', 'status_flag', 'Z', 'area', 'direct', 'cDepth', 'SoilDepth']
    df = pd.read_csv(filename, sep=r'\s+', skiprows=data_start_line, names=columns)
    
    return nx, ny, df

# 1. Define filenames
script_dir = os.path.dirname(__file__)
input_file = os.path.abspath(os.path.join(script_dir, '../data/test.rst2'))
output_file = os.path.join(script_dir, 'my_oputput-0001000.rst2')

# 2. Read Data
nx_in, ny_in, df_in = read_rst2(input_file)
nx_out, ny_out, df_out = read_rst2(output_file)

if df_in is None:
    print(f"Error: Input file {input_file} not found.")
    exit(1)

# 3. Calculate Elevation Data
z_initial = df_in['Z'].values.reshape((ny_in, nx_in))
# Create a mask of the catchment domain (where elevation > 0)
domain_mask = (z_initial > 0).astype(float)

plt.figure(figsize=(18, 6))

# Subplot 1: Initial Elevation
plt.subplot(1, 3, 1)
plt.imshow(z_initial, origin='lower', cmap='terrain', aspect='equal', vmin=9.5, vmax=11.5)
plt.colorbar(label='Elevation (Z)')
plt.title('Initial Elevation (T=0)')

if df_out is not None:
    z_final = df_out['Z'].values.reshape((ny_out, nx_out))
    # Elevation Change: Negative = Erosion, Positive = Deposition
    dz = z_final - z_initial
    
    # Subplot 2: Cumulative Elevation Change
    plt.subplot(1, 3, 2)
    vmax = max(abs(dz.min()), abs(dz.max()))
    if vmax == 0: vmax = 1e-10
    
    plt.imshow(dz, origin='lower', cmap='RdBu', aspect='equal', vmin=-vmax, vmax=vmax)
    plt.colorbar(label='Cumulative ΔZ')
    plt.title('Cumulative Erosion (-) & Deposition (+)')
    
    # Subplot 3: Simulation Status Map with Domain Outline
    plt.subplot(1, 3, 3)
    status_flag = df_out['status_flag'].values.reshape((ny_out, nx_out))
    
    # Plot the flags (Catchment Outlet)
    im3 = plt.imshow(status_flag, origin='lower', cmap='binary', aspect='equal', vmin=0, vmax=1)
    
    # Trace the catchment boundary in red
    plt.contour(domain_mask, levels=[0.5], colors='red', linewidths=1.5)
    
    # Use explicit colorbar handling to avoid IndexError with single-value data
    cbar = plt.colorbar(im3, ticks=[0, 1], label='Flag Value')
    cbar.ax.set_yticklabels(['Normal', 'Outlet'])
    plt.title('Outlet Position & Catchment Boundary')
    
    print(f"Max Erosion: {abs(dz.min()):.4f} units")
    print(f"Max Deposition: {dz.max():.4f} units")
else:
    print("Output file not found for comparison.")

plt.tight_layout()
plt.savefig(os.path.join(script_dir, 'siberia_comparison.png'))
print(f"Comparison with outline saved to {os.path.join(script_dir, 'siberia_comparison.png')}")