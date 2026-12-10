/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "kernel.h"
#include "task.h"

bool context_probe(uint64_t pattern);
void __real_trap(struct pt_regs *regs, uint64_t irq);

void __wrap_trap(struct pt_regs *regs, uint64_t irq)
{
	static struct task_struct *seen[2];
	static unsigned entered, resumed;
	struct task_struct *task = current;

	if (!irq && regs->regs[8] == __NR_log && entered < 2 && task != seen[0]) {
		volatile uintptr_t cookie = (uintptr_t)task;
		seen[entered++] = task;
		if (!context_probe(cookie) || entered != 2 || cookie != (uintptr_t)task || current != task ||
		    regs != task_pt_regs(task))
			kernel_panic();
		if (++resumed == 2)
			printk("KERNEL CONTEXTS OK\n");
	}
	__real_trap(regs, irq);
}
