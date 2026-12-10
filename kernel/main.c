/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "kernel.h"

/* GDB boot check probe: must land in .bss and stay zero after clearing. */
static volatile uint64_t bss_probe;

/* Stored from x0 by boot.S; QEMU passes the flattened device tree there at reset. */
uintptr_t __fdt_pointer;

/**
 * @brief Mask exceptions, print EL1 fault registers, and halt without returning.
 */
[[noreturn]] void kernel_panic(void)
{
	__asm__ volatile("msr daifset, #15");
	printk("PANIC EL1 ESR=%016lx FAR=%016lx ELR=%016lx\n", read_sysreg(esr_el1), read_sysreg(far_el1),
	       read_sysreg(elr_el1));
	for (;;) {
		__asm__ volatile("wfi");
	}
}

/**
 * @brief Initialize memory and launch applications after the MMU switch.
 *
 * @details Entered from boot assembly, with BSS cleared and the EL1 exception vectors installed.
 */
[[noreturn]] void start_kernel(void)
{
	uintptr_t stack;
	__asm__ volatile("mov %0, sp" : "=r"(stack));
	printk("BOOT EL=%u SCTLR=%016lx VBAR=%016lx SP=%016lx DTB=%016lx\n",
	       (unsigned int)(read_sysreg(CurrentEL) >> 2), read_sysreg(sctlr_el1), read_sysreg(vbar_el1), stack,
	       (uintptr_t)__va(__fdt_pointer));
	printk("BOOT OK\n");
	mem_init();
	start_apps();
}
