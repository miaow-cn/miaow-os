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
static struct thread_stack stacks[APP_COUNT];
static struct task_struct init_task;
struct task_struct *current = &init_task;

/**
 * @brief Enter EL0 for the first time using the exception frame at SP.
 */
void ret_from_fork(void);

/**
 * @brief Save the outgoing EL1 context and resume the incoming one.
 *
 * @param prev Outgoing context to save.
 * @param next Incoming context to restore.
 */
void cpu_switch_to(struct cpu_context *prev, const struct cpu_context *next);

static void context_switch(struct task_struct *prev, struct task_struct *next)
{
	if (prev->mm != next->mm)
		switch_mm(next->mm);
	current = next;
	cpu_switch_to(&prev->thread.cpu_context, &next->thread.cpu_context);
}

/**
 * @brief Select the next runnable task in round-robin order.
 *
 * @details Call with IRQs masked. Rearms the timer for a runnable app, even
 * if it is already current. Falls back to the boot task if none are runnable.
 */
void schedule(void)
{
	struct task_struct *prev = current;
	unsigned index = prev == &init_task ? APP_COUNT - 1 : (unsigned)(prev - tasks);
	int selected = next_runnable(tasks, index);
	struct task_struct *next = selected < 0 ? &init_task : &tasks[selected];

	if (next->mm)
		timer_rearm();
	if (next != prev)
		context_switch(prev, next);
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
	char prefix[] = "[app 0] ";
	prefix[5] = (char)('0' + (task - tasks));
	uart_puts(prefix);
	for (size_t i = 0; i < length; i++) {
		uart_putc(buffer[i]);
	}
	return (long)length;
}

/**
 * @brief Dispatch an EL0 exception with IRQs masked.
 *
 * @details Timer IRQs may preempt the task. SVC results go in saved x0;
 * an exit or unexpected synchronous exception makes the task unrunnable.
 *
 * @param regs Saved EL0 exception frame.
 * @param irq Nonzero for an IRQ; zero for a synchronous exception.
 */
void trap(struct pt_regs *regs, uint64_t irq)
{
	struct task_struct *task = current;
	unsigned index = (unsigned)(task - tasks);

	if ((regs->pstate & 0x1f) || !(read_sysreg(daif) & 0x80) || regs->sp < task->stack_bottom ||
	    regs->sp > task->stack_top || (regs->sp & 15)) {
		kernel_panic();
	}
	if (!task->observed) {
		printk("[app %u] TRAP origin=%016lx handler=%016lx\n", index, regs->pstate & 0x1f,
		       read_sysreg(CurrentEL) >> 2);
		task->observed = true;
	}
	if (irq) {
		if (timer_interrupt())
			schedule();
		return;
	}
	uint64_t syndrome = read_sysreg(esr_el1);
	if ((syndrome >> 26) != 0x15 || (syndrome & 0xffff)) {
		printk("[app %u] FAULT ESR=%016lx FAR=%016lx ELR=%016lx\n", index, syndrome, read_sysreg(far_el1),
		       regs->pc);
		task->runnable = false;
		schedule();
		kernel_panic();
	}
	switch (regs->regs[8]) {
	case __NR_log:
		regs->regs[0] = sys_log(task, regs->regs[0], regs->regs[1]);
		break;
	case __NR_exit:
		task->exit_code = (long)regs->regs[0];
		printk("[app %u] EXIT status=%ld\n", index, task->exit_code);
		task->runnable = false;
		schedule();
		kernel_panic();
	default:
		regs->regs[0] = (uint64_t)-ENOSYS;
		break;
	}
}

static int init_app(struct task_struct *task, struct thread_stack *stack, const unsigned char *image, size_t size)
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
	task->stack = stack;
	task->stack_top = STACK_TOP;
	task->stack_bottom = STACK_TOP - APP_STACK_SIZE;
	struct pt_regs *regs = task_pt_regs(task);
	*regs = (struct pt_regs){ .pc = entry, .sp = STACK_TOP, .pstate = 0x340 };
	task->thread.cpu_context.sp = (uintptr_t)regs;
	task->thread.cpu_context.pc = (uintptr_t)ret_from_fork;
	task->runnable = true;
	return 0;
}

/**
 * @brief Load and schedule the embedded EL0 applications.
 *
 * @details Skips failed loads and panics if none succeed. Stops the timer
 * and idles once no applications remain runnable. Never returns.
 */
[[noreturn]] void start_apps(void)
{
	const unsigned char *starts[] = {app0_start, app1_start, app2_start};
	const unsigned char *ends[] = {app0_end, app1_end, app2_end};
	bool loaded = false;
	for (unsigned i = 0; i < APP_COUNT; i++) {
		struct task_struct *task = &tasks[i];
		int result = init_app(task, &stacks[i], starts[i], (uintptr_t)ends[i] - (uintptr_t)starts[i]);
		if (result) {
			printk("LOAD FAILED app=%u error=%d\n", i, result);
			continue;
		}
		loaded = true;
		printk("LOADED app=%u image=%016lx stack=%016lx copy=OK\n", i, (uintptr_t)APP_LOAD_ADDR, task->stack_top);
	}
	if (!loaded) {
		printk("PANIC: no loadable apps\n");
		kernel_panic();
	}
	timer_init();
	schedule();
	timer_stop();
	if (read_sysreg(cntp_ctl_el0) & 1)
		kernel_panic();
	printk("ALL APPS DONE\n");
	for (;;) {
		__asm__ volatile("wfi");
	}
}
