/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

.text
.global context_probe
.type context_probe, %function
context_probe:
	sub sp, sp, #112
	.irp reg,19,20,21,22,23,24,25,26,27,28,29,30
	str x\reg, [sp, #(8 * (\reg - 19))]
	.endr
	str x0, [sp, #96]
	.irp reg,19,20,21,22,23,24,25,26,27,28,29
	add x\reg, x0, #\reg
	.endr
	bl schedule
	ldr x1, [sp, #96]
	mov w0, #0
	.irp reg,19,20,21,22,23,24,25,26,27,28,29
	add x2, x1, #\reg
	cmp x\reg, x2
	b.ne 1f
	.endr
	mov w0, #1
1:
	.irp reg,19,20,21,22,23,24,25,26,27,28,29,30
	ldr x\reg, [sp, #(8 * (\reg - 19))]
	.endr
	add sp, sp, #112
	ret
.size context_probe, . - context_probe
.section .note.GNU-stack, "", %progbits
