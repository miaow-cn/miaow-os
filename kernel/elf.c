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

struct elf64_hdr {
	unsigned char e_ident[16];
	uint16_t e_type, e_machine;
	uint32_t e_version;
	uint64_t e_entry, e_phoff, e_shoff;
	uint32_t e_flags;
	uint16_t e_ehsize, e_phentsize, e_phnum;
	uint16_t e_shentsize, e_shnum, e_shstrndx;
};

struct elf64_phdr {
	uint32_t p_type, p_flags;
	uint64_t p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align;
};

static_assert(sizeof(struct elf64_hdr) == 64);
static_assert(sizeof(struct elf64_phdr) == 56);

static bool valid_load(const struct elf64_phdr *p, size_t size)
{
	const uintptr_t limit = APP_LOAD_ADDR + APP_IMAGE_SIZE;
	if (p->p_offset > size || p->p_filesz > size - p->p_offset || p->p_filesz > p->p_memsz ||
	    p->p_vaddr < APP_LOAD_ADDR || p->p_vaddr >= limit || p->p_memsz > limit - p->p_vaddr) {
		return false;
	}
	if ((p->p_vaddr ^ p->p_offset) & (PAGE_SIZE - 1)) {
		return false;
	}
	if (p->p_align > 1 && ((p->p_align & (p->p_align - 1)) ||
			       ((p->p_vaddr ^ p->p_offset) & (p->p_align - 1)))) {
		return false;
	}
	return p->p_flags == PF_R || p->p_flags == (PF_R | PF_X) || p->p_flags == (PF_R | PF_W);
}

/**
 * @brief Load the segments of a static AArch64 ELF64 executable.
 *
 * @details Maps loadable segments with their requested permissions and
 * zero-filled tails. The caller must clean up any partial mappings on failure.
 *
 * @param mm Address space to populate.
 * @param image ELF image to load.
 * @param size Size of the ELF image in bytes.
 * @param entry Output for the user virtual entry address, written on success.
 * @retval 0 Success.
 * @retval -EINVAL The image is invalid, unsupported, or overlaps a mapping.
 * @retval -ENOMEM A page or page table could not be allocated.
 */
int load_user_elf(struct mm_struct *mm, const unsigned char *image, size_t size, uintptr_t *entry)
{
	static const unsigned char ident[] = {0x7f, 'E', 'L', 'F', 2, 1, 1};
	struct elf64_hdr h;
	if (size < sizeof(h)) {
		return -EINVAL;
	}
	memcpy(&h, image, sizeof(h));
	if (memcmp(h.e_ident, ident, sizeof(ident)) || h.e_type != ET_EXEC || h.e_machine != EM_AARCH64 ||
	    h.e_version != 1 || h.e_ehsize != sizeof(h) || h.e_phentsize != sizeof(struct elf64_phdr) ||
	    !h.e_phnum || h.e_phoff < sizeof(h) || h.e_phoff > size ||
	    h.e_phnum > (size - h.e_phoff) / h.e_phentsize || (h.e_entry & 3)) {
		return -EINVAL;
	}

	bool entry_valid = false;
	for (unsigned i = 0; i < h.e_phnum; i++) {
		struct elf64_phdr p;
		memcpy(&p, image + h.e_phoff + i * sizeof(p), sizeof(p));
		if (p.p_type == PT_INTERP || p.p_type == PT_DYNAMIC || p.p_type == PT_TLS ||
		    (p.p_type == PT_GNU_STACK && (p.p_flags & PF_X))) {
			return -EINVAL;
		}
		if (p.p_type != PT_LOAD || (!p.p_filesz && !p.p_memsz)) {
			continue;
		}
		if (!valid_load(&p, size)) {
			return -EINVAL;
		}
		pgprot_t prot = p.p_flags & PF_X ? PAGE_READONLY_EXEC :
				(p.p_flags & PF_W ? PAGE_SHARED : PAGE_READONLY);
		int result = map_user_segment(mm, p.p_vaddr, p.p_memsz, image + p.p_offset, p.p_filesz, prot);
		if (result) {
			return result;
		}
		if ((p.p_flags & PF_X) && p.p_filesz >= 4 && h.e_entry >= p.p_vaddr &&
		    h.e_entry - p.p_vaddr <= p.p_filesz - 4) {
			entry_valid = true;
		}
	}
	if (!entry_valid) {
		return -EINVAL;
	}
	*entry = h.e_entry;
	return 0;
}
