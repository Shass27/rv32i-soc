/* Harvard: .text goes to inst_mem, everything else to data_memory (clear of TOHOST at 0x1c0) */
MEMORY { IMEM (rx) : ORIGIN = 0, LENGTH = 16K   DMEM (rw) : ORIGIN = 0x200, LENGTH = 0xF600 }
ENTRY(_start)
SECTIONS {
  .text : { *(.text.init) *(.text .text.*) } > IMEM
  .data : { *(.rodata .rodata.* .srodata .srodata.*) *(.data .data.* .sdata .sdata.*)
            *(.bss .bss.* .sbss .sbss.* COMMON) . = ALIGN(4);
            __out_start = .; KEEP(*(.out)) . = ALIGN(4); __out_end = .; } > DMEM
  /DISCARD/ : { *(.comment) *(.riscv.attributes) *(.eh_frame*) *(.note*) }
}
