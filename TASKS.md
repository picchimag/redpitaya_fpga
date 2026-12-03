

## Live streaming

### Verilog module

- [ ] Optimize BRAM access timing
- [ ] use dma for faster stream

### Python Interface To-Do List

- [ ] Script to read timetraces when works in hardware
- [x] CDMA-based fast acquisition working (8-9 Hz with live plot, 21 Hz raw)
- [ ] Create optimized redpitaya_base functions:
  - [ ] `read_cdma_frame`: Arm capture, smart wait (only if acquisition_time > 1ms), CDMA transfer via base64/SSH, return data
  - [ ] `setup_cdma(sampling_frequency, frame_len, n_of_frames)`: Configure CDMA once, calculate/return actual sampling freq & frame time based on log_div quantization
- [ ] make little app that plots live timetrace and spectrum, allows setting of scale, sampling rate, averaging...
  - [ ] Enhanced live plot with PSD:
    - Top: 4-channel time-domain (with matplotlib blitting for speed)
    - Bottom: Power Spectral Density with averaging over N frames
    - Controls: averaging window, frequency zoom, save data/screenshots
  - [ ] Simple GUI app:
    - Start/Stop acquisition, sampling frequency selector, frame length selector
    - Live plot display (time + PSD), frame rate indicator
    - Save configuration/data options
    - Consider tkinter (simple) or PyQt (more features)



## Noise performance improvement

### Verilog Module
 - [ ] make CIC decimator (3rd order, LOG_DIV)
 - [ ] make CIC interpolator


  
PS C:\Users\magrini\Documents\programming\redpitaya> git commit -m "Added mca, works; Added sreaming functionality through dma on feedbacks, works; fixe saturation of filers and pid outputs, now works (as long as the internal state does not saturate!); restructured the python module, now its installable, "

## Trigger logger (`trig_logger`)

Digitally triggered 3-input logger: IN1 boxcar energy, IN2 piezo direction,
DIO pulse trigger. Record = 46-bit cycle timestamp + 2-bit direction + signed
int16 energy. Design notes in `docs/trig_logger.md`.

- [x] `rtl/trig_logger.v` + `rtl/trig_logger_axi_wrap.v`
- [x] Simulated: 43 module checks + 25 AXI checks, plus an RTL-vs-host record
      layout cross-check (`sim/`)
- [x] `redpitaya_control`: `config/trig_logger.json`, `trig_logger.py`,
      `examples/trig_logger_example.py`
- [x] **Block design wired** -- `exp_p_tri_io[7:0]` and `exp_n_tri_io[7:0]` as
      input ports -> `xlconcat_0` (In0 = exp_p, In1 = exp_n) -> `trig_bus`,
      `chb_raw` -> `dir_in`, MCA removed, `trig_logger_axi_wrap_0` at
      `0x40000000` and the record BRAM at `0x41000000` (64K in both the PS and
      the CDMA space). Recipe re-exported to `projects/trig_logger/bd.tcl`.
- [x] Bitstream built and staged to `projects/trig_logger/trig_logger.bit` and
      `redpitaya_control/bitfiles/trig_logger.bit`. Timing met (WNS +0.691 ns,
      WHS +0.022 ns), 0 routing errors, 47% LUT / 32% FF / 30% BRAM. The only
      critical warnings are the shared `constr/ports.xdc` XADC pin constraints
      and the IIR/PID multicycle paths, neither of which this design contains.
- [ ] **Deploy to the board** -- not yet loaded on real hardware.
- [ ] Hardware bring-up: confirm the DIO pin numbering (`trig_sel` 0-15 over
      `exp_p[0..7]` then `exp_n[0..7]`) -- no project in this repo has ever
      used the expansion pins, so the mapping is untested. `status.trig_level`
      reads the live pin.
- [ ] Set `dir_thr_pos`/`dir_thr_neg` against the real piezo signal; they reset
      to 0, which is a hard sign test with no dead zone.

## Trigger logger, clock-counting (`trig_logger_clock_count`)

The same logger plus direction-change markers: with `mark_en` set, every
direction change on IN2 writes a record carrying direction code `2'b10` and
the flip index in place of the energy. Against a reference square wave from a
rubidium or GPS standard that makes the design a reciprocal frequency counter
gated by the reference, so event timestamps can be put on that timebase in
analysis -- without feeding the standard into `adc_clk_p_i/n_i`, where a lost
edge takes `pll_0` out of lock and zeroes the register bank
(`LESSONSLEARNED.md`). Design notes in `docs/trig_logger_clock_count.md`.

A **separate design** from `trig_logger`, on purpose: own RTL, project,
bitstream, config, driver and example. `trig_logger` is byte-for-byte
unchanged and stays that way, because a marker decoded as an event is a silent
pollution of the energy spectrum. The two are expected to diverge; port fixes
across deliberately.

- [x] `rtl/trig_logger_clock_count.v` + `rtl/trig_logger_clock_count_axi_wrap.v`
      (copies of the `trig_logger` pair + the marker path: `mark_en` on
      control bit 5, `marks` at `0x54`, `mark_lost` on status bit 7)
- [x] Simulated: 68 module checks + 27 AXI checks, plus the RTL-vs-host record
      layout cross-check through `sim/records_clock_count.hex` (`sim/`)
- [x] `redpitaya_control`: `config/trig_logger_clock_count.json`,
      `trig_logger_clock_count.py`,
      `examples/trig_logger_clock_count_example.py`, and
      `tests/test_clock_count_markers.py` (22 board-free checks, including the
      recovered rate against a simulated oscillator with a known error)
- [x] `scripts/check_regmap.py`: 32 offsets agree between the wrapper and the
      config
- [x] **Block design** -- `projects/trig_logger_clock_count/bd.tcl` is
      `projects/trig_logger/bd.tcl` with the module reference swapped. The cell
      is `tlcc_axi_wrap_0`, not the full name: Vivado puts the cell name twice
      into the out-of-context synthesis run path and the long version overshot
      Windows' 260-character limit, killing synthesis with nothing wrong in the
      RTL (`LESSONSLEARNED.md`). Markers need no block-design change -- IN2 and
      the BRAM port were already wired.
- [x] Bitstream built and staged to
      `projects/trig_logger_clock_count/trig_logger_clock_count.bit` and
      `redpitaya_control/bitfiles/trig_logger_clock_count.bit`. Timing met
      (WNS +0.576 ns, WHS +0.020 ns), 0 failing endpoints of 38 553 setup /
      38 525 hold, 48% LUT / 32% FF / 30% BRAM / 0 DSP. Built from scratch
      (`make_project.tcl` wipes `build/`), so the module's out-of-context run
      is newer than the RTL and the bitstream is not stale. The only DRC
      warning is the 66 no-routable-load nets on the `event_log` BRAM `doutb`
      and the CDMA datamover, which `trig_logger` has too.
- [ ] **Deploy to the board** -- not yet loaded on real hardware.
- [ ] Hardware bring-up, same unknowns as `trig_logger`: the DIO pin numbering
      behind `trig_sel` is still unconfirmed.
- [ ] Markers on real hardware: feed the rubidium/GPS reference into IN2 and
      check `marks` climbs at twice its frequency with `mark_lost` clear. For
      a symmetric bipolar square wave keep `dir_thr_pos`/`dir_thr_neg` at 0,
      so each edge gives exactly one crossing. For a **unipolar** reference
      (a logic-level 1 PPS) 0 is wrong: the baseline sits at the sign-test
      threshold and ADC noise emits markers continuously. Put the thresholds
      either side of the noise floor, and on the host pass `parity=` so only
      one polarity of edge is used -- `duty_from_markers()` says which case
      you are in, from the data. Then confirm `clock_from_markers()` returns a
      `ppm_fit` consistent with `fit_clock()`'s host-clock estimate -- they
      measure the same oscillator by completely different routes, so a
      disagreement means one of the two is wrong.
