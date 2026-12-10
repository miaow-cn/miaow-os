/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef _TASK_H
#define _TASK_H

#include "context.h"
#include "abi.h"

struct mm_struct;

#define THREAD_SIZE (16 * 1024)

struct thread_stack {
	alignas(16) unsigned char space[THREAD_SIZE - sizeof(struct pt_regs)];
	struct pt_regs regs;
};

static_assert(sizeof(struct thread_stack) == THREAD_SIZE);

struct thread_struct {
	struct cpu_context cpu_context;
};

struct task_struct {
	struct thread_stack *stack;
	struct thread_struct thread;
	struct mm_struct *mm;
	uintptr_t stack_bottom;
	uintptr_t stack_top;
	bool runnable;
	bool observed;
	long exit_code;
};

extern struct task_struct *current;
void schedule(void);

static inline struct pt_regs *task_pt_regs(struct task_struct *task)
{
	return &task->stack->regs;
}

static inline int next_runnable(const struct task_struct tasks[APP_COUNT], unsigned current)
{
	for (unsigned offset = 1; offset <= APP_COUNT; offset++) {
		unsigned next = (current + offset) % APP_COUNT;
		if (tasks[next].runnable) {
			return (int)next;
		}
	}
	return -1;
}

#endif /* _TASK_H */
