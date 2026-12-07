/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "abi.h"
#include "elf.h"
#include "kernel.h"

#include <miaow/pgtable.h>

enum {
	ET_EXEC = 2,
	EM_AARCH64 = 183,
	PT_LOAD = 1,
	PT_DYNAMIC = 2,
	PT_INTERP = 3,
	PT_TLS = 7,
	PT_GNU_STACK = 0x6474e551,
	PF_X = 1,
	PF_W = 2,
	PF_R = 4,
};

struct elf_header {
	unsigned char ident[16];
	uint16_t type, machine;
	uint32_t version;
	uint64_t entry, phoff, shoff;
	uint32_t flags;
	uint16_t ehsize, phentsize, phnum;
	uint16_t shentsize, shnum, shstrndx;
};

struct program_header {
	uint32_t type, flags;
	uint64_t offset, vaddr, paddr, filesz, memsz, align;
};

static_assert(sizeof(struct elf_header) == 64);
static_assert(sizeof(struct program_header) == 56);

static bool valid_load(const struct program_header *p, size_t size)
{
	const uintptr_t limit = APP_LOAD_ADDR + APP_IMAGE_SIZE;
	if (p->offset > size || p->filesz > size - p->offset || p->filesz > p->memsz ||
	    p->vaddr < APP_LOAD_ADDR || p->vaddr >= limit || p->memsz > limit - p->vaddr) {
		return false;
	}
	if ((p->vaddr ^ p->offset) & (PAGE_SIZE - 1)) {
		return false;
	}
	if (p->align > 1 && ((p->align & (p->align - 1)) ||
			     ((p->vaddr ^ p->offset) & (p->align - 1)))) {
		return false;
	}
	return p->flags == PF_R || p->flags == (PF_R | PF_X) || p->flags == (PF_R | PF_W);
}

int load_user_elf(struct mm_struct *mm, const unsigned char *image, size_t size, uintptr_t *entry)
{
	static const unsigned char ident[] = {0x7f, 'E', 'L', 'F', 2, 1, 1};
	struct elf_header h;
	if (size < sizeof(h)) {
		return -EINVAL;
	}
	memcpy(&h, image, sizeof(h));
	if (memcmp(h.ident, ident, sizeof(ident)) || h.type != ET_EXEC || h.machine != EM_AARCH64 ||
	    h.version != 1 || h.ehsize != sizeof(h) || h.phentsize != sizeof(struct program_header) ||
	    !h.phnum || h.phoff < sizeof(h) || h.phoff > size ||
	    h.phnum > (size - h.phoff) / h.phentsize || (h.entry & 3)) {
		return -EINVAL;
	}

	bool entry_valid = false;
	for (unsigned i = 0; i < h.phnum; i++) {
		struct program_header p;
		memcpy(&p, image + h.phoff + i * sizeof(p), sizeof(p));
		if (p.type == PT_INTERP || p.type == PT_DYNAMIC || p.type == PT_TLS ||
		    (p.type == PT_GNU_STACK && (p.flags & PF_X))) {
			return -EINVAL;
		}
		if (p.type != PT_LOAD || (!p.filesz && !p.memsz)) {
			continue;
		}
		if (!valid_load(&p, size)) {
			return -EINVAL;
		}
		pgprot_t prot = p.flags & PF_X ? PAGE_READONLY_EXEC :
				(p.flags & PF_W ? PAGE_SHARED : PAGE_READONLY);
		int result = map_user_segment(mm, p.vaddr, p.memsz, image + p.offset, p.filesz, prot);
		if (result) {
			return result;
		}
		if ((p.flags & PF_X) && p.filesz >= 4 && h.entry >= p.vaddr &&
		    h.entry - p.vaddr <= p.filesz - 4) {
			entry_valid = true;
		}
	}
	if (!entry_valid) {
		return -EINVAL;
	}
	*entry = h.entry;
	return 0;
}
