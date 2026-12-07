/*
 * SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "abi.h"

ENTRY(_start)
PHDRS
{
	text PT_LOAD FLAGS(5);
	rodata PT_LOAD FLAGS(4);
	data PT_LOAD FLAGS(6);
	stack PT_GNU_STACK FLAGS(6);
}
SECTIONS
{
	. = APP_LOAD_ADDR;
	.text : { *(.text) KEEP(*(.text.start)) *(.text.*) } :text
	. = ALIGN(0x1000);
	.rodata : { *(.rodata .rodata.*) } :rodata
	. = ALIGN(0x1000);
	.data : { *(.data .data.* .sdata .sdata.*) } :data
	.bss (NOLOAD) : { *(.bss .bss.* .sbss .sbss.*) } :data
	ASSERT(. - APP_LOAD_ADDR <= APP_IMAGE_SIZE, "Application image exceeds limit")
	.forbidden : {
		*(COMMON)
		*(.tdata* .tbss* .init* .fini* .ctors* .dtors* .got* .dynamic .dynsym .dynstr)
		*(.iplt .igot.plt .rela.*)
	}
	ASSERT(SIZEOF(.forbidden) == 0, "Application unsupported section")
	.debug_info 0 : { *(.debug_info) }
	.debug_abbrev 0 : { *(.debug_abbrev) }
	.debug_line 0 : { *(.debug_line) }
	.debug_line_str 0 : { *(.debug_line_str) }
	.debug_str 0 : { *(.debug_str) }
	.debug_aranges 0 : { *(.debug_aranges) }
	.debug_rnglists 0 : { *(.debug_rnglists) }
	.debug_loclists 0 : { *(.debug_loclists) }
	.debug_frame 0 : { *(.debug_frame) }
	/DISCARD/ : { *(.comment .note* .eh_frame* .ARM.attributes) }
}