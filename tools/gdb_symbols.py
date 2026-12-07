# SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later

import gdb


def address(symbol):
    return int(gdb.parse_and_eval("&" + symbol)) & ((1 << 64) - 1)


def load_symbols():
    filename = gdb.current_progspace().filename
    if not filename or not gdb.selected_inferior().threads():
        raise gdb.GdbError("Open kernel.elf and connect to the stopped target first.")

    text = address("_text")
    physical = address("__kernel_load_addr")
    pc = int(gdb.parse_and_eval("(unsigned long)$pc"))
    mode = int(gdb.parse_and_eval("$cpsr")) & 0xf
    if pc >= text or mode == 0:
        return
    if physical >= text:
        raise gdb.GdbError("Kernel symbols are already relocated.")

    target = address("__mmap_switched")
    filename = '"' + filename.replace("\\", "\\\\").replace('"', '\\"') + '"'
    gdb.execute(f"symbol-file -o {physical - text:#x} {filename}", to_string=True)
    transition = gdb.Breakpoint(f"*{target:#x}", type=gdb.BP_HARDWARE_BREAKPOINT, internal=True)

    def switched(event):
        if not isinstance(event, gdb.BreakpointEvent) or transition not in event.breakpoints:
            return
        gdb.events.stop.disconnect(switched)
        transition.delete()
        gdb.execute(f"symbol-file {filename}", to_string=True)
        gdb.write("Kernel symbols switched to virtual addresses.\n")

    gdb.events.stop.connect(switched)


load_symbols()
