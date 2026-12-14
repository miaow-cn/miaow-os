/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "kernel.h"
#include "abi.h"

#include <miaow/mm.h>
#include <miaow/pgtable.h>
#include <miaow/slab.h>

/**
 * @brief Allocate one zeroed page from the buddy allocator.
 *
 * @return Linear-map address of the page, or null when no page is free.
 */
static void *get_zeroed_page(void)
{
	struct page *page = alloc_pages(0);

	if (!page) {
		return nullptr;
	}
	return memset(page_address(page), 0, PAGE_SIZE);
}

/**
 * @brief Return one page to the buddy allocator.
 *
 * @param address Linear-map address of the page.
 */
static void free_page(void *address)
{
	__free_pages(virt_to_page(address), 0);
}

/**
 * @brief Follow a table entry, allocating the next-level table if it is empty.
 *
 * @param entry L1 or L2 entry to follow or populate.
 * @return Linear-map address of the next-level table, or null on allocation failure.
 */
static uint64_t *table_alloc(uint64_t *entry)
{
	if (!*entry) {
		void *table = get_zeroed_page();

		if (!table) {
			return nullptr;
		}
		/* The walker must not see the table before its zeroes. */
		__asm__ volatile("dsb ishst" : : : "memory");
		*entry = __pa(table) | PMD_TYPE_TABLE;
	}
	return __va(*entry & PTE_ADDR_MASK);
}

static pgd_t *pgd_offset(const struct mm_struct *mm, uintptr_t addr)
{
	return mm->pgd + pgd_index(addr);
}

static pmd_t *pmd_offset(const pgd_t *pgd, uintptr_t addr)
{
	pmd_t *pmd = __va(*pgd & PTE_ADDR_MASK);
	return pmd + pmd_index(addr);
}

static pte_t *pte_offset_kernel(const pmd_t *pmd, uintptr_t addr)
{
	pte_t *pte = __va(*pmd & PTE_ADDR_MASK);
	return pte + pte_index(addr);
}

/**
 * @brief Allocate a zeroed L1 root table.
 *
 * @param mm Address space that will own the root; not used yet.
 * @return Kernel linear-map virtual address of the root, or null on failure.
 */
pgd_t *pgd_alloc([[maybe_unused]] struct mm_struct *mm)
{
	return get_zeroed_page();
}

/**
 * @brief Free a root and all L2/L3 tables below it.
 *
 * @details Mapped pages are not freed. The root must not be live in TTBR0.
 *
 * @param mm Address space that owns the root; not used yet.
 * @param pgd Kernel linear-map virtual address returned by pgd_alloc().
 */
void pgd_free([[maybe_unused]] struct mm_struct *mm, pgd_t *pgd)
{
	for (unsigned i = 0; i < PTRS_PER_PGD; i++) {
		if (!pgd[i]) {
			continue;
		}
		pmd_t *pmd = __va(pgd[i] & PTE_ADDR_MASK);
		for (unsigned j = 0; j < PTRS_PER_PMD; j++) {
			if (pmd[j]) {
				free_page(__va(pmd[j] & PTE_ADDR_MASK));
			}
		}
		free_page(pmd);
	}
	free_page(pgd);
}

/**
 * @brief Walk to the leaf entry for @p addr, allocating missing L2/L3 tables.
 *
 * @param mm Address space to walk.
 * @param addr User virtual address whose leaf entry is requested.
 * @return Kernel linear-map virtual address of the L3 entry, or null on
 * allocation failure.
 */
pte_t *pte_alloc(struct mm_struct *mm, uintptr_t addr)
{
	pmd_t *pmd = table_alloc(pgd_offset(mm, addr));

	if (!pmd) {
		return nullptr;
	}
	pte_t *pte = table_alloc(pmd + pmd_index(addr));
	return pte ? pte + pte_index(addr) : nullptr;
}

/**
 * @brief Clear a leaf entry and invalidate its local TLB translation.
 *
 * @param mm Address space that owns @p ptep; not used yet.
 * @param addr User virtual address mapped by @p ptep.
 * @param ptep Kernel linear-map virtual address of the leaf entry to clear.
 */
void pte_clear([[maybe_unused]] struct mm_struct *mm, uintptr_t addr, pte_t *ptep)
{
	*ptep = 0;
	flush_tlb_page(addr);
}

/**
 * @brief Install a leaf entry and make it visible to the table walker.
 *
 * @details Break-before-make: clear and flush an existing valid entry if the
 * new descriptor differs.
 *
 * @param mm Address space that owns @p ptep.
 * @param addr User virtual address mapped by @p ptep.
 * @param ptep Kernel linear-map virtual address of the leaf entry to write.
 * @param pte New descriptor, including the mapped page's physical address
 * if valid.
 */
void set_pte_at(struct mm_struct *mm, uintptr_t addr, pte_t *ptep, pte_t pte)
{
	if ((*ptep & PTE_VALID) && *ptep != pte) {
		pte_clear(mm, addr, ptep);
	}
	*ptep = pte;
	__asm__ volatile("dsb ishst\n\t"
			 "isb"
			 :
			 :
			 : "memory");
}

/**
 * @brief Switch the active user address space and flush the local TLB.
 *
 * @details Converts the root's kernel virtual address to the physical address
 * required by TTBR0_EL1. TTBR1 is unchanged.
 *
 * @param mm Address space to activate, or null to install an empty root.
 */
void switch_mm(struct mm_struct *mm)
{
	if (!mm) {
		cpu_uninstall_idmap();
		return;
	}
	write_sysreg(__pa(mm->pgd), ttbr0_el1);
	__asm__ volatile("isb" : : : "memory");
	flush_tlb_all();
}

static pte_t *pte_lookup(const struct mm_struct *mm, uintptr_t addr)
{
	const pgd_t *pgd = pgd_offset(mm, addr);
	if ((*pgd & PMD_TYPE_TABLE) != PMD_TYPE_TABLE) {
		return nullptr;
	}
	const pmd_t *pmd = pmd_offset(pgd, addr);
	if ((*pmd & PMD_TYPE_TABLE) != PMD_TYPE_TABLE) {
		return nullptr;
	}
	return pte_offset_kernel(pmd, addr);
}

/**
 * @brief Map a user segment backed by newly allocated pages.
 *
 * @details Copies initial data into zeroed pages and synchronizes the
 * instruction cache for EL0-executable pages. On failure, partial mappings
 * and tables remain for the caller to free.
 *
 * @param mm Address space to populate.
 * @param addr User virtual start address; need not be page-aligned.
 * @param memsz In-memory size of the segment in bytes.
 * @param source Kernel virtual address of the initial data, or null if @p filesz is zero.
 * @param filesz Number of bytes to copy, at most @p memsz.
 * @param prot Page attributes and access permissions.
 * @retval 0 Success.
 * @retval -ENOMEM A page or page table could not be allocated.
 * @retval -EINVAL A target leaf entry is already populated.
 */
int map_user_segment(struct mm_struct *mm, uintptr_t addr, size_t memsz,
		     const unsigned char *source, size_t filesz, pgprot_t prot)
{
	for (uintptr_t va = addr & ~(PAGE_SIZE - 1UL); va < addr + memsz; va += PAGE_SIZE) {
		pte_t *pte = pte_alloc(mm, va);
		if (!pte) {
			return -ENOMEM;
		}
		if (*pte) {
			return -EINVAL;
		}
		unsigned char *page = get_zeroed_page();
		if (!page) {
			return -ENOMEM;
		}
		uintptr_t first = va < addr ? addr : va;
		size_t offset = first - addr;
		if (offset < filesz) {
			size_t bytes = filesz - offset;
			size_t room = PAGE_SIZE - (first - va);
			memcpy(page + (first - va), source + offset, bytes < room ? bytes : room);
		}
		set_pte_at(mm, va, pte, __pa(page) | prot);
		if (!(prot & PTE_UXN)) {
			flush_icache_range((uintptr_t)page, (uintptr_t)page + PAGE_SIZE);
		}
	}
	return 0;
}

static void free_user_pages(struct mm_struct *mm, uintptr_t start, uintptr_t end)
{
	for (uintptr_t addr = start; addr < end; addr += PAGE_SIZE) {
		pte_t *pte = pte_lookup(mm, addr);
		if (pte && (*pte & PTE_VALID)) {
			free_page(__va(*pte & PTE_ADDR_MASK));
		}
	}
}

/**
 * @brief Free a user address space and its backing pages.
 *
 * @details The root must never have been installed, or must be inactive
 * with its translations already invalidated.
 *
 * @param mm Address space containing the image and stack.
 */
void free_user_mm(struct mm_struct *mm)
{
	free_user_pages(mm, APP_LOAD_ADDR, APP_LOAD_ADDR + APP_IMAGE_SIZE);
	free_user_pages(mm, STACK_TOP - APP_STACK_SIZE, STACK_TOP);
	pgd_free(mm, mm->pgd);
	kfree(mm);
}

/**
 * @brief Copy bytes from a user address space into a kernel buffer.
 *
 * @details Reads through the kernel linear map, so @p mm need not be active.
 * A failed copy may leave @p dest partially filled.
 *
 * @param mm Address space to read from.
 * @param dest Kernel virtual address of a buffer of at least @p length bytes.
 * @param addr User virtual address of the first byte to read.
 * @param length Number of bytes to copy.
 * @retval true  All requested bytes were copied.
 * @retval false The range is outside user space or a page lacks a valid,
 * user-accessible mapping.
 */
bool read_user(const struct mm_struct *mm, void *dest, uintptr_t addr, size_t length)
{
	if (addr >= TASK_SIZE || length > TASK_SIZE - addr) {
		return false;
	}
	unsigned char *out = dest;
	while (length) {
		const pte_t *pte = pte_lookup(mm, addr);
		if (!pte || (*pte & (PTE_VALID | PTE_USER)) != (PTE_VALID | PTE_USER)) {
			return false;
		}
		size_t offset = addr & (PAGE_SIZE - 1);
		size_t bytes = PAGE_SIZE - offset;
		if (bytes > length) {
			bytes = length;
		}
		memcpy(out, __va((*pte & PTE_ADDR_MASK) + offset), bytes);
		out += bytes;
		addr += bytes;
		length -= bytes;
	}
	return true;
}
