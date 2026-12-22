"""Annotated photo/screenshot figures and the load-cell signal figure for the report.

Photos are not in the repository (they show the user's room and face); pass the folder that holds them:
    python report/make_report_figures.py <photos_dir>
The signal figure reads report/data/sig_data.json (1 Hz medians exported from the weights table).
"""
import json
import sys
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from PIL import Image  # noqa: E402

HERE = Path(__file__).parent
FIG = HERE / "figures"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 7, "pdf.fonttype": 42})
GOLD, INK = "#f5c518", "#111111"


def load(p, crop=None, maxpx=1400):
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    im = Image.open(p).convert("RGB")
    if crop:
        w, h = im.size
        im = im.crop((int(crop[0] * w), int(crop[1] * h), int(crop[2] * w), int(crop[3] * h)))
    im.thumbnail((maxpx, maxpx))
    return im


def panel(ax, im, title, notes):
    """notes: (text, (x, y) target in 0-1 image coords, (x, y) label position in 0-1 coords)."""
    w, h = im.size
    ax.imshow(im)
    ax.set_axis_off()
    ax.set_title(title, fontsize=7.5, loc="left", pad=3)
    for text, (tx, ty), (lx, ly) in notes:
        ax.annotate(text, xy=(tx * w, ty * h), xytext=(lx * w, ly * h), fontsize=6.2, color=INK,
                    ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.25", fc=GOLD, ec="none", alpha=0.95),
                    arrowprops=dict(arrowstyle="-|>", color=GOLD, lw=1.3, shrinkA=0, shrinkB=2))


def hardware(ph):
    fig, axs = plt.subplots(1, 4, figsize=(7.16, 2.45), gridspec_kw=dict(width_ratios=[1.45, 0.62, 0.78, 0.78]))
    # (a) assembled dock: crop columns 0.15-0.95 of the photo
    c = (0.15, 0.08, 0.95, 0.92)
    def a(x, y):  # full-photo coords -> crop coords
        return ((x - c[0]) / (c[2] - c[0]), (y - c[1]) / (c[3] - c[1]))
    panel(axs[0], load(ph / "IMG_9344.JPG", c), "(a) Assembled dock", [
        ("phone in lid:\ncamera + step guide", a(0.40, 0.42), a(0.36, 0.13)),
        ("weighing pad\n(load cell below)", a(0.72, 0.48), a(0.80, 0.14)),
        ("struts hold\nthe lid up", a(0.30, 0.665), a(0.30, 0.86))])
    c2 = (0.0, 0.18, 1.0, 0.86)
    def b(x, y):
        return ((x - c2[0]) / (c2[2] - c2[0]), (y - c2[1]) / (c2[3] - c2[1]))
    panel(axs[1], load(ph / "inside.png", c2), "(b) Inside the base", [
        ("ESP32-S3", b(0.45, 0.46), b(0.72, 0.30)),
        ("HX711", b(0.27, 0.42), b(0.40, 0.21)),
        ("PN532", b(0.12, 0.64), b(0.35, 0.80)),
        ("power\nbank", b(0.06, 0.50), b(0.17, 0.27)),
        ("load-cell\nmount", b(0.62, 0.62), b(0.78, 0.53))])
    c3 = (0.0, 0.2, 1.0, 0.82)
    def cc(x, y):
        return ((x - c3[0]) / (c3[2] - c3[0]), (y - c3[1]) / (c3[3] - c3[1]))
    panel(axs[2], load(ph / "IMG_9428.HEIC", c3), "(c) Breadboard prototype", [
        ("load cell", cc(0.85, 0.54), cc(0.80, 0.72)),
        ("HX711", cc(0.38, 0.59), cc(0.45, 0.82)),
        ("PN532", cc(0.60, 0.36), cc(0.47, 0.27)),
        ("NFC tags", cc(0.88, 0.39), cc(0.88, 0.25)),
        ("ESP32-S3", cc(0.18, 0.37), cc(0.20, 0.24))])
    c4 = (0.0, 0.25, 1.0, 0.78)
    def d(x, y):
        return ((x - c4[0]) / (c4[2] - c4[0]), (y - c4[1]) / (c4[3] - c4[1]))
    panel(axs[3], load(ph / "IMG_9275.HEIC", c4), "(d) SHT31 and PN532", [
        ("SHT31\nT/RH", d(0.15, 0.44), d(0.16, 0.70)),
        ("PN532 NFC\n(I$^2$C mode)", d(0.60, 0.47), d(0.62, 0.33))])
    fig.subplots_adjust(left=0.005, right=0.995, top=0.9, bottom=0.01, wspace=0.04)
    fig.savefig(FIG / "fig_hw_photos.pdf", dpi=300)
    fig.savefig(FIG / "fig_hw_photos.png", dpi=200)


def app(ph):
    fig, axs = plt.subplots(1, 4, figsize=(7.16, 3.35))
    shot = (0.0, 0.0, 1.0, 0.92)
    panel(axs[0], load(ph / "IMG_0080.PNG", shot), "(a) Today: plan + scale", [
        ("routine planned\nfrom conditions", (0.40, 0.19), (0.62, 0.075)),
        ("live readings\nfrom the dock", (0.75, 0.56), (0.45, 0.70))])
    panel(axs[1], load(ph / "cov.png", (0.0, 0.0, 1.0, 1.0)), "(b) Guided step + coverage", [
        ("not yet covered\n(red)", (0.62, 0.33), (0.72, 0.45)),
        ("scan > weigh > apply", (0.60, 0.66), (0.50, 0.57)),
        ("timer", (0.20, 0.83), (0.75, 0.75)),
        ("thumbs-up to finish\n(wet hands)", (0.20, 0.93), (0.62, 0.86))])
    panel(axs[2], load(ph / "productimage1.png"), "(c) Label read by OCR", [
        ("words found\non the label", (0.62, 0.52), (0.45, 0.30))])
    panel(axs[3], load(ph / "screenimage1.png"), "(d) Matched products", [
        ("ranked matches from\nOpen Beauty Facts", (0.82, 0.31), (0.52, 0.055))])
    fig.subplots_adjust(left=0.005, right=0.995, top=0.93, bottom=0.01, wspace=0.05)
    fig.savefig(FIG / "fig_app_screens.pdf", dpi=300)
    fig.savefig(FIG / "fig_app_screens.png", dpi=200)


def signal():
    d = json.loads((HERE / "data" / "sig_data.json").read_text())
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(3.5, 1.7), gridspec_kw=dict(width_ratios=[1, 1.25]))
    n = d["noise"]
    m = sum(n) / len(n)
    sd = d["noise_sd"]
    a1.plot(range(len(n)), n, lw=0.9, color="#1f5fbf")
    a1.axhspan(m - sd, m + sd, color="#1f5fbf", alpha=0.15, lw=0)
    a1.set_xlabel("time (s)")
    a1.set_ylabel("mass (g)")
    a1.set_title(f"(a) Empty pad: SD {sd:.3f} g", fontsize=7, loc="left")
    a1.set_ylim(m - 0.6, m + 0.6)
    t0 = datetime.fromisoformat(d["dose"][0][0])
    ts = [(datetime.fromisoformat(t) - t0).total_seconds() for t, _ in d["dose"]]
    ys = [v for _, v in d["dose"]]
    mb, ma = 61.51, 61.18    # stable (median of settled samples) before and after this application
    a2.plot(ts, ys, ".-", ms=2.5, lw=0.8, color="#1f5fbf")
    a2.set_ylim(-5, 72)
    a2.set_xlabel("time (s)")
    a2.set_title(f"(b) A cleanser dose: {mb - ma:.2f} g", fontsize=7, loc="left")
    a2.annotate("lifted to dispense", xy=(19, 0), xytext=(19, 25), ha="center", fontsize=6,
                arrowprops=dict(arrowstyle="-|>", lw=0.8))
    a2.text(10, 65.5, f"{mb:.2f} g", fontsize=6, color="#555", ha="center")
    a2.text(30, 65.5, f"{ma:.2f} g", fontsize=6, color="#c0392b", ha="center")
    for ax in (a1, a2):
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(labelsize=6)
    fig.tight_layout(pad=0.3)
    fig.savefig(FIG / "fig_e5_loadcell_signal.pdf")
    fig.savefig(FIG / "fig_e5_loadcell_signal.png", dpi=200)


if __name__ == "__main__":
    signal()
    if len(sys.argv) > 1 and sys.argv[1] != "--wiring":
        hardware(Path(sys.argv[1]))
        app(Path(sys.argv[1]))
    print("figures written to", FIG)


def wiring():
    """Appendix wiring diagram, from firmware/config.py: I2C0 SDA=GPIO8, SCL=GPIO9 (100 kHz) shared by the
    SHT31 (0x44) and PN532 (0x24); HX711 DT=GPIO4, SCK=GPIO5."""
    from matplotlib.patches import FancyBboxPatch
    fig, ax = plt.subplots(figsize=(7.16, 3.6))
    ax.set_xlim(0, 7.3)
    ax.set_ylim(0, 4.15)
    ax.set_axis_off()
    C = dict(v="#d62728", g="#222222", sda="#1f77b4", scl="#e6a700", dt="#2ca02c", sck="#9467bd")

    def box(x0, y0, x1, y1, title, sub=""):
        ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, boxstyle="round,pad=0.02,rounding_size=0.06",
                                    fc="#f4f4f4", ec="#333", lw=1))
        ax.text((x0 + x1) / 2, y1 - 0.13, title, ha="center", va="top", fontsize=7.5, weight="bold")
        if sub:
            ax.text((x0 + x1) / 2, y1 - 0.33, sub, ha="center", va="top", fontsize=6, color="#555")

    def pin(x, y, name, side):
        ax.plot(x, y, "o", ms=2.6, color="#333")
        ax.text(x + (-0.06 if side == "r" else 0.06), y, name, fontsize=6, va="center",
                ha="right" if side == "r" else "left")

    def wire(pts, c, lw=1.4):
        xs, ys = zip(*pts)
        ax.plot(xs, ys, color=c, lw=lw, solid_capstyle="round", zorder=1)

    def dot(x, y, c):
        ax.plot(x, y, "o", ms=3.2, color=c, zorder=3)

    # power bank and ESP32-S3
    box(0.1, 1.55, 1.15, 2.55, "Power bank", "USB 5 V")
    box(1.75, 0.3, 3.15, 3.95, "ESP32-S3", "dev board, MicroPython")
    wire([(1.15, 2.05), (1.75, 2.05)], C["g"], 2.2)
    ax.text(1.45, 2.12, "USB-C", fontsize=5.5, ha="center")
    E = {"3V3": 3.45, "GND": 3.15, "GPIO8 (SDA)": 2.6, "GPIO9 (SCL)": 2.3, "GPIO4 (DT)": 1.2, "GPIO5 (SCK)": 0.9}
    for k, y in E.items():
        pin(3.15, y, k, "r")
    bus = {"v": 3.55, "g": 3.7, "sda": 3.85, "scl": 4.0}
    for key, pn in (("v", "3V3"), ("g", "GND"), ("sda", "GPIO8 (SDA)"), ("scl", "GPIO9 (SCL)")):
        wire([(3.15, E[pn]), (bus[key], E[pn])], C[key])
        dot(bus[key], E[pn], C[key])
        wire([(bus[key], 0.95 if key in "vg" else 1.85), (bus[key], E[pn])], C[key])
    # SHT31
    box(4.55, 2.85, 5.75, 3.95, "SHT31", "T/RH, I$^2$C 0x44")
    S = {"VIN": 3.3, "GND": 3.15, "SCL": 3.0, "SDA": 2.92}
    S = {"VIN": 3.45, "GND": 3.3, "SCL": 3.15, "SDA": 3.0}
    # PN532
    box(4.55, 1.6, 5.75, 2.7, "PN532", "NFC, I$^2$C 0x24")
    P = {"VCC": 2.2, "GND": 2.05, "SDA": 1.9, "SCL": 1.75}
    # HX711
    box(4.55, 0.1, 5.75, 1.45, "HX711", "24-bit ADC")
    X = {"VCC": 1.0, "GND": 0.85, "DT": 0.55, "SCK": 0.3}
    for dev, pins in ((S, {"VIN": "v", "GND": "g", "SCL": "scl", "SDA": "sda"}),
                      (P, {"VCC": "v", "GND": "g", "SDA": "sda", "SCL": "scl"}),
                      (X, {"VCC": "v", "GND": "g"})):
        for name, key in pins.items():
            y = dev[name]
            pin(4.55, y, name, "l")
            wire([(bus[key], y), (4.55, y)], C[key])
            dot(bus[key], y, C[key])
    for name in ("DT", "SCK"):
        pin(4.55, X[name], name, "l")
    wire([(3.15, E["GPIO4 (DT)"]), (3.3, E["GPIO4 (DT)"]), (3.3, X["DT"]), (4.55, X["DT"])], C["dt"])
    wire([(3.15, E["GPIO5 (SCK)"]), (3.42, E["GPIO5 (SCK)"]), (3.42, X["SCK"]), (4.55, X["SCK"])], C["sck"])
    for y in (3.45, 3.3, 3.15, 3.0):
        pass
    # bus vertical extents
    wire([(bus["v"], 0.95), (bus["v"], 3.45)], C["v"])
    wire([(bus["g"], 0.8), (bus["g"], 3.3)], C["g"])
    wire([(bus["g"], 0.85), (bus["g"], 0.85)], C["g"])
    wire([(bus["sda"], 1.9), (bus["sda"], 3.0)], C["sda"])
    wire([(bus["scl"], 1.75), (bus["scl"], 3.15)], C["scl"])
    # load cell (Wheatstone bridge)
    LC = {"E+": 0.95, "E-": 0.8, "A-": 0.6, "A+": 0.45}
    lc_col = {"E+": "#d62728", "E-": "#222222", "A-": "#999999", "A+": "#2ca02c"}
    for name, y in LC.items():
        pin(5.75, y, name, "r")
        wire([(5.75, y), (6.25, y)], lc_col[name])
    box(6.25, 0.2, 7.2, 1.45, "Load cell", "strain-gauge bridge")
    ax.text(6.72, 0.6, "under the\nweighing pad", fontsize=5.8, ha="center", color="#555")
    ax.text(6.72, 1.55, "red E+, black E-\nwhite A-, green A+", fontsize=5.4, ha="center", va="bottom",
            color="#555")
    # notes
    ax.text(4.55, 0.02, "", fontsize=5)
    ax.text(0.1, 1.35, "I$^2$C0, 100 kHz, shared\nby SHT31 and PN532\n(PN532 switch set to I$^2$C)."
            "\n\nHX711 RATE tied low:\n10 samples/s.\n\nSensor boards on 3V3.",
            fontsize=6, va="top", color="#333")
    fig.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.01)
    fig.savefig(FIG / "fig_wiring.pdf")
    fig.savefig(FIG / "fig_wiring.png", dpi=200)


if __name__ == "__main__" and "--wiring" in sys.argv:
    wiring()
