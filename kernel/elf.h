/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef _KERNEL_ELF_H
#define _KERNEL_ELF_H

#include <stddef.h>
#include <stdint.h>

struct mm_struct;
int load_user_elf(struct mm_struct *mm, const unsigned char *image, size_t size, uintptr_t *entry);

#endif
