SECTIONS
{
  .hook 0x08000e04 : { hook.o(.text.hook) }
  .cave 0x0800b200 : { cave.o(.text.cave) }
  /DISCARD/ : { *(.ARM.attributes) }
}
