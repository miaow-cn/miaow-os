/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "app.h"

static char text[] = "static storage OK\n";
static volatile unsigned char bss[8193];

int app_main(void)
{
	for (unsigned i = 0; i < sizeof(bss); i++) {
		if (bss[i] != 0) {
			return 1;
		}
	}
	bss[8192] = 1;
	text[0] = 'S';
	return syscall(__NR_log, (uintptr_t)text, sizeof(text) - 1) != sizeof(text) - 1 ||
	       log_text("rodata OK\n") != 10;
}
