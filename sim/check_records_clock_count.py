"""Decode the records tb_trig_logger_clock_count.v produced with the real host driver.

Closes the loop between the RTL's record packing and the host's unpack(): the
testbench writes records_clock_count.hex straight out of the BRAM write port, and this
script decodes it with redpitaya_control.trig_logger_clock_count.unpack -- the same
function that will read the .bin files off a real run. A layout disagreement
between RTL and host shows up here instead of as a mangled energy axis weeks
into an experiment.

Run from sim/ after `xsim tbsim -runall`:

    python check_records.py

Expects redpitaya_control to be importable (it is installed, or sits next to
redpitaya_fpga -- both are tried).
"""
import os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
for cand in (os.path.join(HERE, "..", "..", "redpitaya_control"),):
    if os.path.isdir(cand):
        sys.path.insert(0, os.path.abspath(cand))

from redpitaya_control.trig_logger_clock_count import (split_markers, unpack,
                                           unpack_markers)

# What tb_trig_logger_clock_count.v drives, in testbench order.
# (energy, direction) for each record; None = do not check.
EXPECTED = [
    (4000,  -1),   # 5. first armed trigger
    (4000,  -1),   # 6. re-trigger test (second edge skipped, this is the first)
    (8000,  -1),   # 7. energy latched n_delay after the trigger
    (8000,  -1),   # 8. fourth record, fills the buffer
    (8000,  -1),   # 8. fifth record, lands in buffer 1
    (8000,  -1),   # 10. trig_invert, falling edge
    (8000,  -1),   # 11. trig_sel = 7
    (8000,   1),   # 12. the event sharing a cycle with a marker (dir_in
                   #     is driven positive for that test)
    (8000,  -1),   # 12. the event of the long-n_delay interleaving test
]

# Flip indices of section 12's markers, in write order: the two reference
# edges, the one that shared a cycle with an event, then the two of the
# long-n_delay interleaving test. A gap here would mean a marker was lost.
EXPECTED_MARKS = [0, 1, 2, 3, 4]

path = os.path.join(HERE, "records_clock_count.hex")
if not os.path.exists(path):
    sys.exit(f"{path} not found -- run `xsim tbsim -runall` in this directory first")

raw = np.array([int(l, 16) for l in open(path) if l.strip()], dtype='<u8')

# Markers carry direction code 2'b10 and must come out before anything is
# decoded as an event -- that split is itself part of the layout contract.
ev, mk = split_markers(raw)
ts, energy, direction = unpack(ev)
mts, midx = unpack_markers(mk)

errors = 0
print(f"{len(raw)} records: {len(ev)} events, {len(mk)} markers")
print(f"{'#':>3} {'timestamp':>12} {'dir':>4} {'energy':>7}   raw")
for i in range(len(ev)):
    print(f"{i:>3} {int(ts[i]):>12} {int(direction[i]):>4} "
          f"{int(energy[i]):>7}   {int(ev[i]):016x}")
print(f"{'#':>3} {'timestamp':>12} {'flip':>4}   raw   (markers)")
for i in range(len(mk)):
    print(f"{i:>3} {int(mts[i]):>12} {int(midx[i]):>4}   {int(mk[i]):016x}")

if len(ev) != len(EXPECTED):
    print(f"FAIL  expected {len(EXPECTED)} events, got {len(ev)}")
    errors += 1
else:
    for i, (e_exp, d_exp) in enumerate(EXPECTED):
        if e_exp is not None and int(energy[i]) != e_exp:
            print(f"FAIL  record {i}: energy {int(energy[i])} != {e_exp}")
            errors += 1
        if d_exp is not None and int(direction[i]) != d_exp:
            print(f"FAIL  record {i}: direction {int(direction[i])} != {d_exp}")
            errors += 1

if list(midx) != EXPECTED_MARKS:
    print(f"FAIL  marker flip indices {list(midx)} != {EXPECTED_MARKS}")
    errors += 1

# Each stream must be strictly increasing on its own. The MIXED stream need
# not be: an event carries a timestamp from n_delay cycles before it is
# stored, so a marker can be written ahead of an event with an earlier one.
# That is exactly why split_markers() comes first.
if len(ev) > 1 and not np.all(np.diff(ts.astype(np.int64)) > 0):
    print("FAIL  event timestamps are not strictly increasing")
    errors += 1
if len(mk) > 1 and not np.all(np.diff(mts.astype(np.int64)) > 0):
    print("FAIL  marker timestamps are not strictly increasing")
    errors += 1

# Evidence for why the split has to come first: in the mixed write order the
# timestamps are NOT monotonic, because an event is stored n_delay cycles
# after the instant it carries while a marker is stored almost immediately.
mixed = raw.astype(np.int64) & ((1 << 46) - 1)
back = np.diff(mixed) < 0
if back.any():
    print(f"note: the mixed stream steps backwards {int(back.sum())} time(s), "
          f"by up to {int(-np.diff(mixed).min())} cycles -- expected, and why "
          f"unwrap_ts() tests for a drop of half the span rather than any drop")

print(f"=== {errors} error(s) ===")
print("RTL AND HOST LAYOUTS AGREE" if errors == 0 else "LAYOUT MISMATCH")
sys.exit(1 if errors else 0)
