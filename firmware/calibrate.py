# Load-cell calibration. Run from the laptop while the board is connected over USB:
#   1. Empty the scale:            mpremote connect COM7 exec "import calibrate; calibrate.tare()"
#   2. Put a known mass on it:     mpremote connect COM7 exec "import calibrate; calibrate.span(200)"   (grams)
#   3. Check:                      mpremote connect COM7 exec "import calibrate; calibrate.check()"
#   4. Restart the dock firmware:  mpremote connect COM7 reset
# Values are saved to scale_cal.json on the board and read by main.py at boot.
import config
from hx711 import HX711
from scale import load_cal, save_cal

hx = HX711(config.HX711_DT, config.HX711_SCK)


def tare():
    cal = load_cal(config.SCALE_CAL_FILE)
    cal.offset = hx.median(31)
    save_cal(config.SCALE_CAL_FILE, cal)
    print('Tare saved: offset =', cal.offset)


def span(grams):
    cal = load_cal(config.SCALE_CAL_FILE)
    change = hx.median(31) - cal.offset
    if abs(change) < 50:
        print('Hardly any change (%d counts). Is the mass on the scale? Not saved.' % change)
        return
    cal.counts_per_g = change / grams
    save_cal(config.SCALE_CAL_FILE, cal)
    print('Saved: %.2f counts/g (negative is fine)' % cal.counts_per_g)


def check(n=10):
    cal = load_cal(config.SCALE_CAL_FILE)
    for _ in range(n):
        raw = hx.median(5)
        g = cal.grams(raw)
        print('raw %d  ->  %s' % (raw, 'uncalibrated' if g is None else '%.1f g' % g))
