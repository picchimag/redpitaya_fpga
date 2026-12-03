

## Vivado

- SmartConnect takes a lot of LUT, AXI Interconnect much less
- AXI Interconnect doesn't handle automatic word length, go to advanced options
- AXI Interconnectcant handle different size words on slave/master, choose. so if using that can have direct acces to bram, maybe.
- CDMA data path (BRAM ctrl + DDR) needs SmartConnect; control path (CDMA lite + module regs) can use the lighter AXI Interconnect. Mixing the two saves resources on the xc7z010.
- Timing failures on `axi_interconnect` crossbar: add register slices (`CONFIG.MXX_HAS_REGSLICE {1}`) or remove unused master ports to shrink the crossbar.
- Hierarchy procs (`create_hier_cell_*`) must be added live in the GUI via `source` + proc call — pasting the call into `bd.tcl` fails `validate_bd_design` because boundary pins (clocks, resets) aren't wired yet.
- **Editing an `rtl/*.v` behind a module-reference block does NOT invalidate that block's out-of-context synthesis run.** `build.tcl` (`reset_run impl_1`) re-runs the top synth, which then just black-boxes the module-reference stub and links the *stale* `.dcp` — you get a bitstream mixing new top-level logic with an old module, silently. Re-run `make_project.tcl` (it wipes `build/`) before `build.tcl` after any RTL edit. To check an existing build, compare mtimes of `build/<proj>.runs/synth_1/` against `build/<proj>.runs/system_<module>_0_0_synth_1/`; the latter being older means the bitstream is stale. Bit us on the event_logger veto change (2026-08-20): the shipped `.bit` had the pre-veto record layout, which showed up on the host as chB appearing where the veto bit should be and an energy axis off by 2×.
- **Long design names break out-of-context synthesis on Windows (260-char path limit).** Vivado names each module-reference run `<bd>_<cell>_0_synth_1` and writes an `in_context.xdc` under `.Xil/Vivado-<pid>-<tag>/dcp0/` inside it, so the project name appears twice in the path and the BD cell name twice more. `trig_logger_clock_count` with cell `trig_logger_clock_count_axi_wrap_0` overshot by 4 bytes and synthesis died with `[Common 17-680] Path length exceeds 260-Byte maximum allowed by Windows` -- nothing to do with the RTL, and the top-level run looks fine until you open the failed OOC run's log. Fix: shorten the **BD cell** name, not the module, the project or the files. The cell name is invisible to the host, the register map and the bitstream, and it survives `write_bd_tcl` because it is part of the design. `trig_logger_clock_count`'s cell is therefore `tlcc_axi_wrap_0` (226 bytes, ~34 to spare) while the module stays `trig_logger_clock_count_axi_wrap`. The address segment in `bd.tcl` follows the cell name (`event_log/tlcc_axi_wrap_0/s_axi/reg0`), so rename it there too, and keep the offset at `0x40004000` or the config's `base` stops matching.

## Verilog

- Don't drive the same `reg` array from two `always` blocks (e.g. writable regs in one, read-only status in another). Synthesis silently drops one driver. Merge into a single `always` block.

