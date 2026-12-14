/* SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com> */
/* SPDX-License-Identifier: GPL-3.0-or-later */

.text
.global app_main
app_main:
	mov x0, #0x1000
	mov sp, x0
	ldr x0, [sp]
	brk #0
.section .note.GNU-stack, "", %progbits
