/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "kernel.h"
#include "elf.h"
#include "task.h"

#include <miaow/mm.h>
#include <miaow/pgtable.h>
#include <miaow/slab.h>

extern const unsigned char app0_start[], app0_end[], app1_start[], app1_end[], app2_start[], app2_end[];

static struct task_struct tasks[APP_COUNT];
static unsigned current;

static void task_prefix(void)
{
	char prefix[] = "[app 0] ";

	prefix[5] = (char)('0' + current);
	uart_puts(prefix);
}

static struct pt_regs *schedule(void)
{
	int next = next_runnable(tasks, current);
	if (next >= 0) {
		current = (unsigned)next;
		switch_mm(tasks[current].mm);
		timer_rearm();
		return &tasks[next].regs;
	}
	timer_stop();
	if (read_sysreg(cntp_ctl_el0) & 1) {
		kernel_panic();
	}
	printk("ALL APPS DONE\n");
	for (;;) {
		__asm__ volatile("wfi");
	}
}

static long sys_log(struct task_struct *task, uintptr_t pointer, size_t length)
{
	if (length > LOG_LIMIT) {
		return -EINVAL;
	}
	if (!length) {
		return 0;
	}
	char buffer[LOG_LIMIT];
	if (!read_user(task->mm, buffer, pointer, length)) {
		return -EFAULT;
	}
	task_prefix();
	for (size_t i = 0; i < length; i++) {
		uart_putc(buffer[i]);
	}
	return (long)length;
}

struct pt_regs *trap(struct pt_regs *regs, uint64_t irq)
{
	struct task_struct *task = &tasks[current];
	if ((regs->pstate & 0x1f) || !(read_sysreg(daif) & 0x80) || regs->sp < task->stack_bottom ||
	    regs->sp > task->stack_top || (regs->sp & 15)) {
		kernel_panic();
	}
	task->regs = *regs;
	if (!task->observed) {
		printk("[app %u] TRAP origin=%016lx handler=%016lx\n", current, regs->pstate & 0x1f,
		       read_sysreg(CurrentEL) >> 2);
		task->observed = true;
	}
	if (irq) {
		if (!timer_interrupt()) {
			return &task->regs;
		}
		return schedule();
	}
	uint64_t syndrome = read_sysreg(esr_el1);
	if ((syndrome >> 26) != 0x15 || (syndrome & 0xffff)) {
		printk("[app %u] FAULT ESR=%016lx FAR=%016lx ELR=%016lx\n", current, syndrome, read_sysreg(far_el1),
		       regs->pc);
		task->runnable = false;
		return schedule();
	}
	switch (regs->regs[8]) {
	case __NR_log:
		task->regs.regs[0] = sys_log(task, regs->regs[0], regs->regs[1]);
		break;
	case __NR_exit:
		task->exit_code = (long)regs->regs[0];
		printk("[app %u] EXIT status=%ld\n", current, regs->regs[0]);
		task->runnable = false;
		return schedule();
	default:
		task->regs.regs[0] = (uint64_t)-ENOSYS;
		break;
	}
	return &task->regs;
}

static int init_app(struct task_struct *task, const unsigned char *image, size_t size)
{
	struct mm_struct *mm = kzalloc(sizeof(*mm));
	if (!mm) {
		return -ENOMEM;
	}
	mm->pgd = pgd_alloc(mm);
	if (!mm->pgd) {
		kfree(mm);
		return -ENOMEM;
	}

	uintptr_t entry;
	int result = load_user_elf(mm, image, size, &entry);
	if (!result) {
		result = map_user_segment(mm, STACK_TOP - APP_STACK_SIZE, APP_STACK_SIZE, nullptr, 0, PAGE_SHARED);
	}
	if (result) {
		free_user_image(mm);
		kfree(mm);
		return result;
	}

	task->mm = mm;
	task->stack_top = STACK_TOP;
	task->stack_bottom = STACK_TOP - APP_STACK_SIZE;
	task->regs.pc = entry;
	task->regs.sp = STACK_TOP;
	task->regs.pstate = 0x340;
	task->runnable = true;
	return 0;
}

[[noreturn]] void start_apps(void)
{
	const unsigned char *starts[] = {app0_start, app1_start, app2_start};
	const unsigned char *ends[] = {app0_end, app1_end, app2_end};
	int first = -1;
	for (unsigned i = 0; i < APP_COUNT; i++) {
		struct task_struct *task = &tasks[i];
		int result = init_app(task, starts[i], (uintptr_t)ends[i] - (uintptr_t)starts[i]);
		if (result) {
			printk("LOAD FAILED app=%u error=%d\n", i, result);
			continue;
		}
		if (first < 0) {
			first = (int)i;
		}
		printk("LOADED app=%u image=%016lx stack=%016lx copy=OK\n", i, (uintptr_t)APP_LOAD_ADDR, task->stack_top);
	}
	if (first < 0) {
		printk("PANIC: no loadable apps\n");
		kernel_panic();
	}
	current = (unsigned)first;
	timer_init();
	switch_mm(tasks[current].mm);
	ret_to_user(&tasks[current].regs);
}
