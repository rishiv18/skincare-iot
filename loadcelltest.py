from machine import Pin, disable_irq, enable_irq
import time

dt = Pin(5, Pin.IN)
sck = Pin(4, Pin.OUT, value=0)



def read_raw():
    # Wait for a fresh HX711 reading.
    start = time.ticks_ms()
    while dt.value():
        if time.ticks_diff(time.ticks_ms(), start) > 2000:
            raise RuntimeError(
                "HX711 timeout: check power, DT=4 and SCK=5"
            )
        time.sleep_ms(1)

    value = 0
    irq_state = disable_irq()

    try:
        # Read 24 bits, most significant bit first.
        for _ in range(24):
            sck.value(1)
            time.sleep_us(1)
            bit = dt.value()
            sck.value(0)
            value = (value << 1) | bit
            time.sleep_us(1)

        # Pulse 25 selects channel A, gain 128.
        sck.value(1)
        time.sleep_us(1)
        sck.value(0)

    finally:
        sck.value(0)
        enable_irq(irq_state)

    # Convert signed 24-bit value.
    if value & 0x800000:
        value -= 0x1000000

    if value in (-8388608, 8388607):
        raise RuntimeError(
            "HX711 reading saturated: check load-cell wiring"
        )

    return value


def sample(count=15):
    readings = [read_raw() for _ in range(count)]
    readings.sort()
    median = readings[len(readings) // 2]
    span = readings[-1] - readings[0]
    return median, span


try:
    print("\nLOAD CELL TEST — DT=4, SCK=5")
    print("Leave the empty platform fitted to the load cell.")
    time.sleep(2)

    input("Remove all objects, then press Enter to tare: ")
    time.sleep(2)
    offset, empty_span = sample()
    print("Tare offset:", offset)
    print("Empty-platform raw span:", empty_span)

    mass = float(input("Enter your reference object's mass in grams: "))
    if mass <= 0:
        raise ValueError("Reference mass must be greater than zero")

    input("Place that object on the platform, then press Enter: ")
    time.sleep(2)
    loaded, loaded_span = sample()

    change = loaded - offset
    if abs(change) < 50:
        raise RuntimeError(
            "Very little response to the weight. "
            "Check mounting and load-cell wiring."
        )

    counts_per_gram = change / mass
    print("Calibration factor:", counts_per_gram, "counts/g")
    print("A negative factor is valid.")
    print("\nLive readings — Ctrl+C or Stop to finish.")
    print("Remove and replace the object to check repeatability.\n")

    while True:
        raw, span = sample(7)
        grams = (raw - offset) / counts_per_gram
        variation = span / abs(counts_per_gram)

        print(
            "Mass: {:.1f} g | sample span: {:.1f} g | raw: {}".format(
                grams, variation, raw
            )
        )
        time.sleep_ms(300)

except KeyboardInterrupt:
    print("\nTest stopped.")

except Exception as error:
    print("\nTEST ERROR:", error)

finally:
    sck.value(0)