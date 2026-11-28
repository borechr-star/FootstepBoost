"""Edge cases the offline bench has to survive before this ships.

  S1 distant shots (small amplitude, quiet room) - the echo gate must not
     latch onto room noise and eat footsteps for a second
  S2 full-auto burst (8 shots / 100 ms apart) - no NaN, gains stay down,
     recovery is clean afterwards
  S3 loud noise burst out of silence (loading screen / explosion) - how long
     does the duck hold afterwards
  S4 five seconds of steady pink noise - gains must sit near 0 dB (no pumping)
"""
import numpy as np

from tools.measure_dsp import make_shot, make_steps, pink, run_chain, FS, BLK


def rms_db(x):
    r = float(np.sqrt(np.mean(np.square(x))) + 1e-12) if len(x) else -90.0
    return 20 * np.log10(r)


def seg(x, t0, t1):
    return x[int(t0 * FS):int(t1 * FS)]


def report_gain(out, ref, t0, t1, d=0):
    """processed vs dry over the same audio, compensating the look-ahead."""
    return rms_db(seg(out, t0 + d / FS, t1 + d / FS)) - rms_db(seg(ref, t0, t1))


def case_distant(rng):
    n = int(4.0 * FS)
    room = 0.0012 * pink(n, rng)
    base = np.stack([room, room * 0.7], axis=1).astype(np.float32)
    shot = make_shot(n, int(1.0 * FS), rng, peak=0.06)   # far away
    x = base.copy()
    x[:, 0] += shot[:, 0]
    x[:, 1] += shot[:, 1]
    steps = make_steps(n, [int(1.45 * FS), int(1.95 * FS)], rng, amp=0.008)
    xs = x.copy()
    xs[:, 0] += steps
    xs[:, 1] += steps * 0.9

    out, d, _ = run_chain(x)
    outs, _, _ = run_chain(xs)
    print("S1 distant shot:    blast %+.1f dB   echo %+.1f dB" % (
        report_gain(out, x, 1.01, 1.12, d), report_gain(out, x, 1.20, 1.65, d)))
    for t in (1.45, 1.95):
        w = slice(int(t * FS) + d, int(t * FS) + int(0.08 * FS) + d)
        have = np.sqrt(np.mean((outs[w, 0] - out[w, 0]) ** 2))
        want = np.sqrt(np.mean(steps[int(t * FS):int(t * FS) + int(0.08 * FS)] ** 2))
        print("S1 step +%.2fs:      %+.1f dB vs unprocessed" % (t - 1.0, 20 * np.log10((have + 1e-12) / (want + 1e-12))))


def case_burst(rng):
    t0 = 1.0
    n = int(3.2 * FS)
    x = np.stack([0.0012 * pink(n, rng), 0.0012 * pink(n, rng)], axis=1).astype(np.float32)
    for i in range(8):
        sh = make_shot(n, int((t0 + 0.10 * i) * FS), rng, peak=0.8)
        x[:, 0] += sh[:, 0]
        x[:, 1] += sh[:, 1]
    out, d, cpu = run_chain(x)
    print("S2 burst nan=%s   blast %+.1f dB   tail 0.1-0.5s after %+.1f dB   +1.2s %+.1f dB" % (
        np.isnan(out).any(),
        report_gain(out, x, 1.01, 1.75, d),
        report_gain(out, x, 1.80, 2.20, d),
        report_gain(out, x, 2.90, 3.15, d)))


def case_loadscreen(rng):
    n = int(3.4 * FS)
    x = np.zeros((n, 2), dtype=np.float32)
    x[:, 0] = 0.0015 * pink(n, rng)
    x[:, 1] = x[:, 0] * 0.8
    # 0.5 s of loud broadband noise, then back to the quiet bed
    x[int(1.0 * FS):int(1.5 * FS), 0] += 0.35 * rng.normal(0, 1, int(0.5 * FS))
    out, d, _ = run_chain(x)
    for t0, t1 in ((1.10, 1.45), (1.55, 1.75), (1.85, 2.10), (2.30, 2.60)):
        print("S3 %.2f-%.2fs  %+.1f dB" % (t0, t1, report_gain(out, x, t0, t1, d)))


def case_steady(rng):
    n = int(5.0 * FS)
    x = np.stack([0.004 * pink(n, rng), 0.004 * pink(n, rng)], axis=1).astype(np.float32)
    out, d, _ = run_chain(x)
    for a, b in ((0.4, 1.0), (1.0, 2.0), (2.0, 3.0), (3.0, 4.0), (4.0, 4.9)):
        print("S4 steady %.1f-%.1fs  %+.2f dB" % (a, b, report_gain(out, x, a, b, d)))


def main():
    rng = np.random.default_rng(7)
    case_distant(rng)
    case_burst(rng)
    case_loadscreen(rng)
    case_steady(rng)


if __name__ == "__main__":
    main()
