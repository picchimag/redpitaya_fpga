# Trigger Logger, Clock-Counting (`trig_logger_clock_count`)

The clock-counting sibling of [`trig_logger`](trig_logger.md): same front end,
same 64-bit record, same ping-pong BRAM → CDMA → DDR path, plus
direction-change markers that measure the FPGA clock against a reference
square wave on IN2 (see below). It is a **separate design** -- its own
`rtl/trig_logger_clock_count*.v`, `projects/trig_logger_clock_count/`,
bitstream, `config/trig_logger_clock_count.json` and
`redpitaya_control/trig_logger_clock_count.py`. `trig_logger` is untouched and
stays that way: a marker record decoded as an event is a silent pollution of
the energy spectrum, so a design that does not need the calibration does not
carry the logic. Expect the two to diverge; port fixes across deliberately.

Not an MCA. Three inputs, one 64-bit record per external digital trigger: a
boxcar-averaged energy, a piezo direction, and a clock-cycle timestamp. Reuses
`event_logger`'s proven back end (ping-pong BRAM → CDMA → DDR → host) with a
new front end, so the host driver is a close parallel of `event_logger.py`.

```
ADC ─┬─ chA = IN1 (tdata[15:0])  ──► boxcar(n_avg) ──┐
     └─ chB = IN2 (tdata[31:16]) ──► dir thresholds ─┤
                                                     ├─► trig_logger_clock_count ─► BRAM(64b) ─┐
exp_p[7:0] ++ exp_n[7:0] ──► trig_bus ──► trig_sel ──┘                             │
                                                                      AXI BRAM Ctrl│
                                                                            └─ CDMA ┘──► DDR ──► PC
```

## Record (64-bit, little-endian)

| bits | field | notes |
|---|---|---|
| `[45:0]`  | timestamp | **clock cycles**, 8 ns at 125 MHz; 46-bit ⇒ 6.5-day wrap |
| `[47:46]` | direction | signed 2-bit: `00`=0, `01`=+1, `11`=−1; `10` = **marker** |
| `[63:48]` | energy | **signed int16**, the boxcar average as computed |

46 + 2 + 16 = 64 exactly, no spare bits and no padding.

Two deliberate differences from `event_logger`, both of which remove a footgun
that design has:

- **Energy is a plain signed int16**, the whole averaged value — not the low
  15 bits of a positive peak height. There is no 15-vs-16-bit ambiguity to get
  wrong and no silent factor of 2.
- **The timestamp is clock cycles, not microseconds.** There is no prescaler
  register at all, so there is nothing to misconfigure; the cost is the 6.5-day
  wrap. For a longer run, pass the records through `unwrap_ts()` before
  converting to seconds — the tie-point stream makes the rollover unambiguous.
  Do not assert `clear_ts` mid-run.

## Direction-change markers: calibrating this clock

With `mark_en` set, every direction change also writes a record carrying
direction code **`2'b10`** — the one code the direction encoder never produces
— with the **flip index** in place of the energy. Markers ride the same
BRAM → CDMA → DDR path as the events, so there is no new register to poll and
no record-format change.

**One signal does both jobs.** IN2 carries the 1 s-period square wave that
defines the piezo direction, and because that wave is derived from the
reference standard its edges are also instants whose absolute time is known.
So the direction column of every event record is exactly what it always was,
and the markers come free from the same transitions — no second channel to
find, nothing traded away. Markers arrive at 2 Hz, since a period has a rising
and a falling edge, and `flip_period_s` is therefore 0.5.

The point is clock calibration. Every edge is an instant whose absolute time is
known. Timestamping it with the cycle counter makes this
module a **reciprocal frequency counter gated by that reference**: the cycles
between consecutive markers are a direct measurement of what this clock
actually ran at over that interval, so the event timestamps can be corrected
onto the reference timebase in analysis.

That is what makes it unnecessary to feed the standard into `adc_clk_p_i/n_i`.
Doing so risks `pll_0` losing lock, and because `rst_0/peripheral_aresetn` is
driven from `dcm_locked`, one lost edge zeroes the whole AXI register bank and
silently stops the logger — see `LESSONSLEARNED.md`. Markers get the accuracy
without putting an external signal anywhere near the clock tree.

### What the FPGA stores, and what the host assumes

The module stores the **raw cycle count of every flip**, plus the flip index.
It assumes nothing about the waveform: shape, duty cycle and frequency are all
recovered in analysis from those numbers. The one place a shape assumption
enters is the host's conversion of flip index to reference time,
`t_ref = k · flip_period_s`, which takes every index step to be the same
amount of reference time. That holds for a symmetric square wave and for
nothing else.

So for a **1 PPS pulse train** -- a rising edge on the second, a falling edge
a pulse-width later -- consecutive edges are *not* uniformly spaced, and a
single `flip_period_s` is wrong. The fix needs no new data and no rebuild:
pass `parity=0` or `parity=1` to use only one polarity of edge. Same-polarity
edges are exactly one full period apart whatever the duty cycle, and because
the index is absolute, `dk · flip_period_s` then lands on the right interval
with `flip_period_s` left at half the period. It costs half the markers
(√2 on `sigma_fit`); prefer the parity that falls on the rising edge, the
instant the standard actually specifies.

`clock_from_markers()` checks this rather than trusting it: with `parity=None`
it measures the duty cycle from the markers themselves
(`duty_from_markers()`, pure cycle counts, no reference needed) and **refuses
to fit** if it is not ~0.5. Worth refusing, because the failure is quiet: for
a 100 ms pulse in a 1 s period the fitted rate comes out 1.7 ppm off rather
than absurd -- the mean spacing is still half a period -- which is four
orders of magnitude worse than the method's own precision and entirely
plausible-looking. Only `f_inst` gives it away, swinging over the duty ratio
(25-225 MHz in the test).

`t_ref = k · flip_period_s` assumes one more thing: that the reference kept
**one rate** for the whole stretch being fitted. If it changes part way
through -- 1 Hz to 2 Hz, say -- the index keeps counting but each step is now
worth less reference time, and a single `flip_period_s` cannot describe both
halves. The duty cycle stays 0.5 either side, so that check is blind to it,
and a lost marker looks identical. `check_ref_rate()` catches it from the
cycles per index step (immune to lost markers, since `dts/dk` divides the gap
out) and `clock_from_markers()` refuses when it finds a sustained change,
naming the flip index where it starts. Split the markers there and fit each
stretch with its own `flip_period_s`. Changing the rate *between* runs is
fine: it is one constant per run.

### Where the calibration is saved

The markers are the record: raw cycle counts in `events_*.bin`, interleaved
with the events. The fitted rate is **derived**, and a run also writes it to
`clock_cal.json` beside the records (`MarkerCal`, enabled with
`run(clock_cal=dict(flip_period_s=..., parity=...))`), so a finished run
carries its own measured ppm instead of leaving it in whatever script happened
to read the markers. The file holds `ppm_fit` with its error, the duty cycle,
the cycles per flip and any rate changes, the flip-index and counter range it
covers, and the parity and `flip_period_s` used. If the fit was refused, the
reason goes in `error` and no rate is written -- a missing number beats a
wrong one. `write_clock_cal()` rebuilds it from the records at any time,
which is also how to redo it with a different parity.

It is off by default on purpose: `flip_period_s` is the period of *your*
reference, and a guessed one would put a confidently wrong ppm in a file.

Do not confuse it with `tiepoints.csv`, which is the tie to the **host** clock
(millisecond-level, from the SSH round trip) and only places the run on the
UNIX axis. `clock_cal.json` is what makes the *spacing* between events
accurate.

**Set `dir_thr_pos = dir_thr_neg = 0`** (the register default) so each
reference edge gives exactly one crossing. With a dead zone, one physical
transition produces two code changes and therefore two markers. 0 is also the
right setting for a square-wave direction drive in the first place: the dead
zone exists for a slow analog direction signal that lingers near zero, and a
square wave never does.

The exception is a **unipolar** reference (0 → +V, as a logic-level PPS
output is). It sits at ~0 V between pulses, where `dir_thr = 0` makes the
encoder a hard sign test, so ADC noise dithers the code and emits markers
continuously -- flooding the buffers and setting `mark_lost`. That one is not
an analysis problem: put `dir_thr_pos` above the noise floor and
`dir_thr_neg` below it, and each pulse then gives one rising and one falling
marker as intended.

Precision: an edge is localised to ±1 cycle, σ = 8 ns/√12 = 2.3 ns, and an
interval has two of those, so a single interval of length *T* has fractional
precision ≈ 3.3×10⁻⁹/*T*. One 0.5 s gate is therefore ~6.6×10⁻⁹ — well above
the oscillator's own short-term instability, so **the per-interval numbers are
mostly counting noise and must be smoothed before being read as anything
physical.** A least-squares fit over *N* markers spanning *T* does far better,
σ ≈ 2.3×10⁻⁹·√(12/*N*)/*T*, which for an hour of 2 Hz markers is around
10⁻¹³. `clock_from_markers()` returns both, with its own precision estimate.

**The mixed stream is not monotonic.** An event record is stored `n_delay`
cycles after the instant it carries, while a marker is stored almost at once,
so a marker can be written ahead of an event bearing an earlier timestamp —
the testbench demonstrates an 11-cycle backwards step. Events alone are
strictly increasing and markers alone are strictly increasing, so the host
calls `split_markers()` first and `unwrap_ts()` tests for a drop of half the
counter span rather than for any drop at all. `unpack()` refuses a stream that
still contains markers, because one decoded as an event would be a
direction-0 record with a nonsense energy — a silent pollution of the energy
spectrum.

An event record wins the BRAM port; a pending marker takes the next free
cycle. `status[7]` (`mark_lost`) is sticky and set only if a second change
arrives before the pending marker reached the port, i.e. chatter within a
cycle or two — impossible with a clean square wave. A marker lost because both
buffers were full counts in `dropped` and shows up as a gap in the flip index,
which `clock_from_markers()` uses to keep the interval correct rather than
reading it as a clock that ran twice as fast.

## Front end

- **Boxcar** — running sum plus a BRAM delay line, `n_avg = 2^log_n_avg` so the
  divide is an exact right shift (no divider, no rounding error). Ceiling is
  `MAX_LOG_AVG` = 11, i.e. 2048 samples = 16.4 µs. The delay line is one power
  of two deeper than the largest window so the read pointer never collides with
  the address being written, which keeps the design off any reliance on
  inferred-BRAM read-before-write behaviour.

  The window is **primed** after reset and after any `log_n_avg` change: the
  subtracted sample is forced to 0 for the first `n_avg` samples, so the sum is
  a true `n_avg`-sample sum the moment `avg_ready` rises. Triggers before
  `avg_ready` are rejected, so no record ever carries a half-filled window —
  the first record of a run is as trustworthy as the last.

- **Direction** — `IN2 ≥ dir_thr_pos` ⇒ +1, `IN2 ≤ dir_thr_neg` ⇒ −1, between
  ⇒ 0, sampled at the trigger edge. Both thresholds reset to 0, which means the
  **default is a hard sign test with no dead zone** — set them before arming if
  the piezo signal sits near zero. If the pair is crossed over (`pos` < `neg`),
  +1 wins.

- **Trigger** — `trig_bus[trig_sel]`, XORed with `trig_invert`, 2FF-synchronised
  and rising-edge detected. `trig_sel` runs 0–15 over `exp_p[0..7]` then
  `exp_n[0..7]`, so **which DIO pin you use is a register write, not a
  rebuild** — worth knowing because no other project in this repo has ever
  wired the expansion pins into the fabric, so the pin numbering is untested in
  hardware. `status[6]` (`trig_level`) reads the synchronised pin state, which
  is the quickest way to confirm you are on the right pin before arming.

## Timing

```
trigger edge ──► latch timestamp + direction
                 wait n_delay cycles
                 latch boxcar output ──► write record ──► trig_dead holdoff
```

The timestamp and direction are the values **at the trigger edge**; the energy
is the boxcar output **`n_delay` cycles later**. The boxcar itself costs 3
clock cycles of pipeline, so the latched value is the average of the `n_avg`
samples ending ~3 cycles before the `n_delay` deadline — fold that into
`n_delay` if it matters at your pulse shape. The record reaches BRAM one cycle
after the latch.

**Dead time is `n_delay + trig_dead`.** A trigger arriving inside it is ignored
and counted in `skipped`; it is not queued and not logged. So `skipped` is a
*rate* problem (triggers faster than the module can service) and `dropped` is a
*host* problem (both BRAM buffers full because the PC did not drain in time) —
two different counters for two different failures, worth checking separately.
`trig_dead` also doubles as debounce for a noisy trigger.

## Back end

Unchanged from `event_logger`: ping-pong double buffer (2 × 4096 × 64-bit),
fills one while the PS drains the other, swaps on full or on the `flush_ticks`
timeout so a low trigger rate still yields data. A full buffer whose
predecessor has not been acked is held, not overwritten. `snap` latches the
counter for a coherent 46-bit read, and the host keeps writing `tiepoints.csv`
exactly as before.

`flush_ticks` counts **clock cycles**, not microseconds — there is no
prescaler. 100 ms = 12 500 000. `TrigLoggerClockCount.configure(flush_ms=...)` does this
conversion for you.

## Register map (base `0x40004000` + 4·index)

| off | reg | fields |
|---|---|---|
| 0x00 | control | `[0]`arm `[1]`clear_ts `[2]`reset `[3]`snap `[4]`ack `[5]`mark_en |
| 0x04 | frame_len | records/buffer, 1..4096 (`2^(ADDR_BITS-1)`) |
| 0x08 | flush_ticks | **clock cycles** before a partial-buffer swap (0=never) |
| 0x0C | log_n_avg | `[3:0]` boxcar = 2^log_n_avg samples, clamped to 11 |
| 0x10 | n_delay | `[31:0]` cycles from trigger to energy latch |
| 0x14 | trig_dead | `[31:0]` holdoff cycles after a record |
| 0x18 / 0x1C | dir_thr_pos / dir_thr_neg | signed (both reset to 0) |
| 0x20 | trig_cfg | `[3:0]`trig_sel `[4]`trig_invert |
| 0x30 | status (ro) | `[0]`ready `[1]`ready_buf `[2]`dropped≠0 `[3]`skipped≠0 `[4]`busy `[5]`avg_ready `[6]`trig_level `[7]`mark_lost |
| 0x34 / 0x38 | ready_count / dropped | ro |
| 0x3C / 0x40 | ts_snap_lo / hi | ro (tie-point read; hi = ts`[45:32]`, 14 bits) |
| 0x44 / 0x48 | events_lo / hi | ro |
| 0x4C | skipped | ro (triggers ignored: busy, dead, or not primed) |
| 0x50 | live | ro `[15:0]`energy_now (signed) `[17:16]`dir_now |
| 0x54 | marks | ro direction changes seen while `mark_en` (lifetime) |

The register bank is 32 words (`LOG_NPAR=5`), regs 0–11 writable and 12–31
read-only, so there is room to add fields without moving anything.

## Simulation

`rtl/trig_logger_clock_count.v` has a self-checking testbench — 68 checks covering the
boxcar (constants, a known 4-sample window, negative input, priming, re-priming,
clamping), direction coding, record packing, the `n_delay` latch, re-trigger
rejection, the ping-pong/ack cycle, `trig_invert`, `trig_sel`, and the direction-change markers (enable/disable,
code and flip index, the interval identity against an independently counted
reference, event-vs-marker port arbitration, and the non-monotonic
interleaving). It also dumps
`records_clock_count.hex`, which `sim/check_records_clock_count.py` decodes with the **real host
driver**, so an RTL-vs-host layout disagreement fails in simulation instead of
surfacing as a mangled energy axis weeks into an experiment. See
[../sim/README.md](../sim/README.md).

```bash
cd sim
xvlog tb_trig_logger_clock_count.v ../rtl/trig_logger_clock_count.v && xelab tb_trig_logger_clock_count -s ccsim
xsim ccsim -runall && python check_records_clock_count.py

# or, without Vivado:
iverilog -g2005 -o tb.out tb_trig_logger_clock_count.v ../rtl/trig_logger_clock_count.v
./tb.out && python3 check_records_clock_count.py
```

`sim/tb_trig_logger_clock_count_axi.v` covers the wrapper over a real
AXI4-Lite master -- 27 checks, the 25 of `trig_logger`'s plus `mark_en`
round-tripping and `marks` (regs[21]) rejecting writes:

```bash
xvlog tb_trig_logger_clock_count_axi.v ../rtl/trig_logger_clock_count_axi_wrap.v ../rtl/trig_logger_clock_count.v
xelab tb_trig_logger_clock_count_axi -s ccaxisim && xsim ccaxisim -runall
```

On the host side `redpitaya_control/tests/test_clock_count_markers.py` runs
without a board: 22 checks over the record layout, the split, and the
measurement itself against a simulated oscillator with a known fractional
error and a known drift -- so a wrong recovered rate fails rather than merely
being self-consistent.

## Block design

`projects/trig_logger_clock_count/bd.tcl` is `projects/trig_logger/bd.tcl` with
the module reference swapped to `trig_logger_clock_count_axi_wrap`, so the
wiring is the one that design already proved: `exp_p_tri_io[7:0]` and
`exp_n_tri_io[7:0]` as input ports into `xlconcat_0` (`In0` = `exp_p`,
`In1` = `exp_n`) giving `trig_bus[15:0]`, `adc/Dout0` → `x_in` (IN1),
`adc/Dout1` → `dir_in` (IN2), the BRAM Port-B pins to `bram_interface_0`, and
`s_axi` at `0x40004000` with the record BRAM at `0x41000000`. The markers need
no block-design change at all -- IN2 and the BRAM port are already wired, and
`mark_en` is a control-register bit.

The one deliberate difference: the cell is named **`tlcc_axi_wrap_0`**, not
`trig_logger_clock_count_axi_wrap_0`. Vivado puts the cell name twice into the
out-of-context synthesis run path, and the full name pushed that past
Windows' 260-character limit (`[Common 17-680]`), which kills synthesis with
nothing wrong in the RTL. The cell name is invisible to the host, the register
map and the bitstream, so shortening it is free -- but the address segment in
`bd.tcl` follows it (`event_log/tlcc_axi_wrap_0/s_axi/reg0`), and the offset
must stay `0x40004000` or the config's `base` stops matching. See
`LESSONSLEARNED.md`.

Regenerate and build:

```bash
vivado -mode batch -source scripts/make_project.tcl -tclargs trig_logger_clock_count
vivado -mode batch -source scripts/build.tcl -tclargs trig_logger_clock_count
cp projects/trig_logger_clock_count/trig_logger_clock_count.bit ../redpitaya_control/bitfiles/
```

> **Re-run `make_project.tcl`, not just `build.tcl`, after any edit to
> `rtl/trig_logger_clock_count.v`.** Editing the RTL behind a module-reference block does
> not invalidate that block's out-of-context synthesis run, so `build.tcl`
> alone links the stale `.dcp` and silently ships a bitstream mixing new
> top-level logic with an old module. See `LESSONSLEARNED.md` -- this is exactly
> what produced the `event_logger` veto-tag mismatch.

## Host usage

```python
from redpitaya_control import redpitaya_dev
from redpitaya_control.trig_logger_clock_count import (
    TrigLoggerClockCount, unpack, load_run, unwrap_ts, fit_clock, counter_to_unix,
    split_markers, unpack_markers, clock_from_markers, counter_to_ref,
    duty_from_markers, check_ref_rate, write_clock_cal)

dev = redpitaya_dev("171.64.56.120", "config/trig_logger_clock_count.json")
dev.base.load_bitfile()

log = TrigLoggerClockCount(dev)
log.configure(n_avg=4,          # boxcar samples, power of two, <= 2048
              n_delay=16,       # CYCLES, trigger -> energy latch (16 = 128 ns)
              dir_thr=0.0,      # KEEP AT 0 while marking: a dead zone turns
                                # one reference edge into two markers
              trig_sel=0,       # exp_p[0]
              flush_ms=100,
              mark_en=True)     # mark every direction change on IN2
print(log.status())             # check trig_level / avg_ready before arming
log.run(duration=60, output_dir="run1",    # None = until Ctrl+C
        clock_cal=dict(flip_period_s=0.5))   # also write run1/clock_cal.json

# split_markers() FIRST -- unpack() refuses a stream that still holds markers,
# because one decoded as an event is a direction-0 record with a nonsense
# energy, i.e. a silent pollution of the energy spectrum.
events, markers = split_markers(load_run("run1/events_*.bin"))
ts, energy, direction = unpack(events)
a, b, ppm = fit_clock("run1/tiepoints.csv")       # b ~ 8.0 ns/cycle
t_abs = counter_to_unix(unwrap_ts(ts), a, b)      # host-clock timebase

# ... and the same events on the REFERENCE timebase, which is the point:
m_ts, m_idx = unpack_markers(markers)
print(duty_from_markers(m_ts, m_idx))          # ~0.5 = symmetric square wave
print(check_ref_rate(m_ts, m_idx))            # changes == [] = one rate
clk = clock_from_markers(m_ts, m_idx, flip_period_s=0.5)   # 1 s period
print(clk['ppm_fit'], clk['sigma_fit'], clk['n_lost'])
t_ref = counter_to_ref(unwrap_ts(ts), m_ts, m_idx, flip_period_s=0.5)

# Not a symmetric wave (a 1 PPS pulse, say)? Same data, one argument:
# clock_from_markers(m_ts, m_idx, flip_period_s=0.5, parity=0)

# The same summary the run wrote to clock_cal.json, rebuilt from the records
# -- the way to redo it with a different parity, or for an older run:
# write_clock_cal("run1/events_*.bin", flip_period_s=0.5, parity=0)
```

`flip_period_s` is the time between **edges**, so a 1 Hz square wave gives
0.5. Quote `ppm_fit`, not a single `f_inst`: one 0.5 s gate is ~6.6e-9 of
counting noise, far above anything the oscillator is doing.

`log.status()` is the bring-up tool: `trig_level` confirms the pin, `avg_ready`
confirms the boxcar primed, `energy_now` / `dir_now` show the live front end
without arming, and `skipped` vs `dropped` separate a rate problem from a host
problem.
