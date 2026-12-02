"""Re-simulate the best network of a v2 optimization run and plot:

  Figure 1  best_fit_overview.png
            external drives | spike raster | dipole vs experimental ERP | full CSD
  Figure 2  params_pre_vs_post.png
            the optimized parameters before and after the optimization:
            drive timing (mu, sigma), drive weights (AMPA / NMDA per cell type)
            and the L2 basket -> L5 pyramidal (distal, GABAA) weight

The network is rebuilt exactly as in the optimization notebook: the drive functions
(add_opt_drives / set_params_opt_drives) are read from the notebook itself, and the
network has the same cells, spacing (30 um), probe, dt and seeds. Trial 0 is therefore
the same trial the optimizer scored (checked against best_fit_traces.npz at the end).

"Pre" values:
  - CMA-ES start: the `initial_params` the optimizer started from (settings.json).
    The drive values there are random draws within the search ranges; only the
    GABAA weight starts at a fixed value (10^-3, the Jones 2009 default).
  - Jones 2009: the default HNN ERP drives (add_erp_drives_to_jones_model), which
    have the same names (evprox1, evdist1, evprox2). Jones has no NMDA on the
    proximal drives: those are shown as "0" at the left edge.

Run from the repo folder (on the Mac):
    pixi run python analysis/plot_best_fit.py                       # default run below
    pixi run python analysis/plot_best_fit.py results/<run folder>  # any v2 run
The figures are saved in the run's results folder. Takes about a minute.
"""
import json
import os
import sys

import matplotlib
if __name__ == "__main__" and not os.environ.get("DISPLAY") and sys.platform != "darwin":
    matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from hnn_core import jones_2009_model, pick_connection, simulate_dipole
from hnn_core.extracellular import _get_laminar_z_coords, calculate_csd2d
from hnn_core.network_models import add_erp_drives_to_jones_model

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
DEFAULT_RUN = "results/erp_mua_csd_v2_2-gt030031027_20261130_1733_job9814453"
RESULTS_DIR = os.path.join(REPO, sys.argv[1] if len(sys.argv) > 1 else DEFAULT_RUN)
RESULTS_DIR = os.path.normpath(RESULTS_DIR)
run_name = os.path.basename(RESULTS_DIR)

DRIVE_ORDER = ["evprox1", "evdist1", "evprox2"]          # order in time
DRIVE_COLORS = {"evprox1": "tab:red", "evdist1": "tab:green", "evprox2": "darkorange"}
CELL_TYPES = ["L2_basket", "L2_pyramidal", "L5_basket", "L5_pyramidal"]

with open(os.path.join(RESULTS_DIR, "settings.json")) as f:
    settings = json.load(f)
with open(os.path.join(RESULTS_DIR, "best_params.json")) as f:
    best_params = json.load(f)
targets = np.load(os.path.join(RESULTS_DIR, "targets.npz"))

tstop, dt = settings["tstop"], settings["dt"]
window_length = settings["window_length"]
inplane = settings["inplane_distance_um"]
depths = np.array(settings["electrode_depths_um"])

# ----------------------------------------------------------------------------
# Drive functions, taken from the notebook that made this run
# ----------------------------------------------------------------------------
notebook_name = run_name.split("_" + settings["session"])[0] + ".ipynb"   # e.g. erp_mua_csd_v2.ipynb
with open(os.path.join(REPO, "notebooks", notebook_name)) as f:
    nb = json.load(f)
drive_code = next("".join(c["source"]) for c in nb["cells"]
                  if c["cell_type"] == "code" and "def set_params_opt_drives" in "".join(c["source"]))
exec(drive_code)   # defines drive_times, add_opt_drives, set_params_opt_drives, ...
print(f"Run: {run_name}\nDrive functions from notebooks/{notebook_name}")

# ----------------------------------------------------------------------------
# Re-simulate the best network (same construction as net_base in the notebook)
# ----------------------------------------------------------------------------
net = jones_2009_model()
net.set_cell_positions(inplane_distance=inplane)
net.add_electrode_array("shank1", [(135, 135, int(z)) for z in depths])
add_opt_drives(net, tstop=tstop)
set_params_opt_drives(net, best_params)

print("Simulating the best network (1 trial)...")
dpl = simulate_dipole(net, tstop=tstop, dt=dt, n_trials=1, verbose=False)[0]
times = dpl.times
dpl_smooth = dpl.copy().smooth(window_length)

# experimental ERP on the simulated time points
exp_erp = np.interp(times, targets["times"], targets["erp"]) if "times" in targets.files \
    else targets["erp"]
r_erp = np.corrcoef(dpl_smooth.data["agg"], exp_erp)[0, 1]

# full CSD (same function and sign convention as the optimization)
arr = net.rec_arrays["shank1"]
csd_times = np.array(arr.times)
_, delta = _get_laminar_z_coords(arr.positions)
csd = calculate_csd2d(lfp_data=np.array(arr.voltages).mean(axis=0), delta=delta)

# check: same as the trial the optimizer scored
best_fit = np.load(os.path.join(RESULTS_DIR, "best_fit_traces.npz"))
r_check = np.corrcoef(dpl.data["agg"], best_fit["dipole_trials"][0])[0, 1]
print(f"Check vs best_fit_traces.npz trial 0: r = {r_check:.4f} (should be ~1)")
print(f"Smoothed dipole ({window_length:g} ms) vs experimental ERP: r = {r_erp:.2f}")

# ----------------------------------------------------------------------------
# Figure 1: drives | raster | dipole | CSD
# ----------------------------------------------------------------------------
times_best = drive_times(best_params)
fig, axes = plt.subplots(4, 1, sharex=True, figsize=(8, 12),
                         gridspec_kw={"height_ratios": [1, 2.5, 2, 3]},
                         constrained_layout=True)
ax_drv, ax_ras, ax_dpl, ax_csd = axes

# external drive spikes (histogram per drive) + drive time (mu) and spread (sigma)
spk_t = np.array(net.cell_response.spike_times[0])
spk_type = np.array(net.cell_response.spike_types[0])
bins = np.arange(0, tstop + 1, 1.0)
for name in DRIVE_ORDER:
    ax_drv.hist(spk_t[spk_type == name], bins=bins, color=DRIVE_COLORS[name],
                alpha=0.7, label=name)
    mu, sd = times_best[f"{name}_mu"], best_params[f"{name}_sigma"]
    ax_drv.axvline(mu, color=DRIVE_COLORS[name], ls="--", lw=1)
    ax_drv.axvspan(mu - sd, mu + sd, color=DRIVE_COLORS[name], alpha=0.08)
ax_drv.set_ylabel("Drive spikes\n(count / ms)")
ax_drv.legend(loc="upper right", fontsize=8, ncol=3)
ax_drv.set_title(f"{run_name}\nExternal drives (dashed: mu, shaded: mu ± sigma)", fontsize=10)

# spike raster of the four cell types
net.cell_response.plot_spikes_raster(ax=ax_ras, trial_idx=0, show=False)
ax_ras.legend(loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=7, frameon=False)
ax_ras.set_title("Spikes", fontsize=10)
ax_ras.set_xlabel("")

# dipole vs experimental ERP (own y axes: the fit is a correlation, only the shape counts)
ax_dpl.plot(times, dpl.data["agg"], color="0.7", lw=0.8, label="simulated (raw)")
ax_dpl.plot(times, dpl_smooth.data["agg"], color="C0", lw=2,
            label=f"simulated ({window_length:g} ms smoothing)")
ax_dpl.set_ylabel("Dipole (nAm)")
ax_exp = ax_dpl.twinx()
ax_exp.plot(times, exp_erp, color="k", ls="--", lw=1.5, label="experimental ERP")
ax_exp.set_ylabel("Experimental ERP (µV)")
lim = np.max(np.abs(dpl_smooth.data["agg"])) * 1.3
ax_dpl.set_ylim(-lim, lim)
lim = np.max(np.abs(exp_erp)) * 1.3
ax_exp.set_ylim(-lim, lim)
h = ax_dpl.get_legend_handles_labels()[0] + ax_exp.get_legend_handles_labels()[0]
ax_dpl.legend(handles=h, loc="lower right", fontsize=8)
ax_dpl.set_title(f"Dipole vs experimental ERP  (r = {r_erp:.2f})", fontsize=10)

# full CSD, surface at the top; colour scale without the start-up transient
order = np.argsort(depths)[::-1]
c = 0.8 * np.abs(csd[:, csd_times >= 10]).max()
im = ax_csd.imshow(csd[order], aspect="auto", cmap="jet_r", vmin=-c, vmax=c,
                   extent=[csd_times[0], csd_times[-1], depths.min() - 50, depths.max() + 50])
for tg in settings.get("csd_targets", []):
    ax_csd.axhline(tg["hnn_z"], color="k", ls="--", lw=0.8)
    ax_csd.text(tstop + 2, tg["hnn_z"], f"c{tg['contact']}", va="center", fontsize=8)
ax_csd.set_ylabel("HNN z (µm)  [surface = 2050]")
ax_csd.set_xlabel("Time (ms)")
title = "CSD, all 27 HNN contacts"
if settings.get("csd_targets"):
    title += " (dashed: fitted monkey CSD contacts)"
ax_csd.set_title(title, fontsize=10)
cb = fig.colorbar(im, ax=ax_csd, location="bottom", shrink=0.6, pad=0.02)
cb.set_label("CSD (a.u.): red = sink, blue = source")
ax_csd.set_xlim(0, tstop)

fig.savefig(os.path.join(RESULTS_DIR, "best_fit_overview.png"), dpi=200)
print("Saved", os.path.join(RESULTS_DIR, "best_fit_overview.png"))

# ----------------------------------------------------------------------------
# Figure 2: parameters before vs after the optimization
# ----------------------------------------------------------------------------
init_params = settings["initial_params"]
constraints = settings["constraints"]
times_init = drive_times(init_params)

# Jones 2009 defaults
jones = jones_2009_model()
add_erp_drives_to_jones_model(jones)
jones_drv = jones.external_drives
gaba_idx = pick_connection(jones, src_gids="L2_basket", target_gids="L5_pyramidal",
                           receptor="gabaa", loc="distal")[0]
jones_gaba = np.log10(jones.connectivity[gaba_idx]["nc_dict"]["A_weight"])
ZERO = -6.3     # where a zero weight (no synapse) is drawn, left of the search range


def jones_log_weight(name, cell_type, receptor):
    w = (jones_drv[name].get(f"weights_{receptor}") or {}).get(cell_type, 0.0)
    return np.log10(w) if w > 0 else ZERO


fig = plt.figure(figsize=(13, 10), constrained_layout=True)
gs = fig.add_gridspec(2, 2, width_ratios=[1, 1.4], height_ratios=[1, 2.2])
fig.suptitle(f"Parameters before vs after the optimization\n{run_name}", fontsize=11)

# (a) drive timing as Gaussians: mu ± sigma
ax_t = fig.add_subplot(gs[0, 0])
t = np.linspace(0, tstop, 1000)
rows = [("Jones 2009", {n: (jones_drv[n]["dynamics"]["mu"], jones_drv[n]["dynamics"]["sigma"])
                        for n in DRIVE_ORDER}, ":"),
        ("CMA-ES start", {n: (times_init[f"{n}_mu"], init_params[f"{n}_sigma"])
                          for n in DRIVE_ORDER}, "--"),
        ("Optimized", {n: (times_best[f"{n}_mu"], best_params[f"{n}_sigma"])
                       for n in DRIVE_ORDER}, "-")]
for k, (label, vals, ls) in enumerate(rows):
    y0 = 2 - k
    for n in DRIVE_ORDER:
        mu, sd = vals[n]
        g = np.exp(-0.5 * ((t - mu) / max(sd, 0.5)) ** 2) * 0.8
        ax_t.fill_between(t, y0, y0 + g, color=DRIVE_COLORS[n], alpha=0.35)
        ax_t.plot(t, y0 + g, color=DRIVE_COLORS[n], ls=ls, lw=1.2)
        ax_t.text(mu, y0 + 0.85, f"{mu:.0f}", ha="center", fontsize=7, color=DRIVE_COLORS[n])
ax_t.set_yticks([2.3, 1.3, 0.3], [r[0] for r in rows])
ax_t.set_xlim(0, tstop)
ax_t.set_xlabel("Time (ms)")
ax_t.set_title("(a) Drive timing: mu (number) and spread sigma (width)", fontsize=10)
for n in DRIVE_ORDER:
    ax_t.plot([], [], color=DRIVE_COLORS[n], lw=6, alpha=0.5, label=n)
ax_t.legend(loc="upper right", fontsize=8)

# (b) timing parameters as numbers (what the optimizer actually fits)
ax_tab = fig.add_subplot(gs[0, 1])
ax_tab.axis("off")
tab_rows = []
for key in ["evprox1_mu", "evdist1_delay", "evprox2_delay",
            "evprox1_sigma", "evdist1_sigma", "evprox2_sigma"]:
    lo, hi = constraints[key]
    tab_rows.append([key, f"{lo:g} – {hi:g}", f"{init_params[key]:.1f}", f"{best_params[key]:.1f}"])
for n in DRIVE_ORDER:
    tab_rows.append([f"{n} time (mu)", "", f"{times_init[n + '_mu']:.1f}", f"{times_best[n + '_mu']:.1f}"])
tab = ax_tab.table(cellText=tab_rows,
                   colLabels=["Parameter (ms)", "Search range", "CMA-ES start", "Optimized"],
                   loc="center", cellLoc="center")
tab.auto_set_font_size(False)
tab.set_fontsize(9)
tab.scale(1, 1.35)
ax_tab.set_title("(b) Timing parameters (the optimizer fits evprox1's time and the delays)",
                 fontsize=10)

# (c) all synaptic weights, log10 scale: start -> optimized, with Jones default
ax_w = fig.add_subplot(gs[1, :])
labels, y = [], 0
for n in DRIVE_ORDER:
    cts = [ct for ct in CELL_TYPES if f"{n}_{ct}_ampa" in best_params]
    for ct in cts:
        for rec, mk in [("ampa", "o"), ("nmda", "s")]:
            key = f"{n}_{ct}_{rec}"
            x0, x1 = init_params[key], best_params[key]
            ax_w.annotate("", xy=(x1, y), xytext=(x0, y),
                          arrowprops=dict(arrowstyle="->", color="0.6", lw=1))
            ax_w.plot(x0, y, mk, mfc="white", mec="0.4", ms=7)
            ax_w.plot(x1, y, mk, color=DRIVE_COLORS[n], ms=8)
            ax_w.plot(jones_log_weight(n, ct, rec), y, "x", color="k", ms=7)
            labels.append(f"{n}  →  {ct}  {rec.upper()}")
            y -= 1
    y -= 0.6
# the recurrent inhibition
key = "L2i_L5e_distal_gabaa"
x0, x1 = init_params[key], best_params[key]
ax_w.axhspan(y - 0.5, y + 0.5, color="lavender")
ax_w.annotate("", xy=(x1, y), xytext=(x0, y), arrowprops=dict(arrowstyle="->", color="0.6", lw=1))
ax_w.plot(x0, y, "D", mfc="white", mec="0.4", ms=7)
ax_w.plot(x1, y, "D", color="purple", ms=8)
ax_w.plot(jones_gaba, y, "x", color="k", ms=7)
ax_w.text(1.15, y, f"{10 ** x0:.3g} → {10 ** x1:.3g} µS\n(× {10 ** (x1 - x0):.0f})",
          va="center", fontsize=8, color="purple")
labels.append("L2 basket → L5 pyramidal\n(apical/distal) GABAA")
# y positions of the labels (same layout as the loop above: a gap between drives)
ypos, yy = [], 0
for n in DRIVE_ORDER:
    for ct in [ct for ct in CELL_TYPES if f"{n}_{ct}_ampa" in best_params]:
        for _ in ("ampa", "nmda"):
            ypos.append(yy)
            yy -= 1
    yy -= 0.6
ypos.append(yy)
ax_w.set_yticks(ypos, labels, fontsize=8)
ax_w.axvspan(-5, 1, color="0.95", zorder=-1)
ax_w.axvline(ZERO + 0.45, color="0.6", lw=0.8, ls=":")
ax_w.set_xlim(ZERO - 0.3, 2.6)
xt = [-5, -4, -3, -2, -1, 0, 1]
ax_w.set_xticks([ZERO] + xt, ["none"] + [f"{v}" for v in xt])
ax_w.set_xlabel("log10(weight, µS)   (grey band: search range; 'none': no synapse in Jones 2009)")
ax_w.set_title("(c) Synaptic weights: open = CMA-ES start, filled = optimized, x = Jones 2009 "
               "(circle AMPA, square NMDA, diamond GABAA)", fontsize=10)
ax_w.grid(axis="x", color="0.85", lw=0.5)

fig.savefig(os.path.join(RESULTS_DIR, "params_pre_vs_post.png"), dpi=200)
print("Saved", os.path.join(RESULTS_DIR, "params_pre_vs_post.png"))
plt.show()
