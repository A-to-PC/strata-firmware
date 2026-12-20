#!/bin/sh
# Strata's mainboard firmware from FlashForge's stock mainBoardGD.hex:
#   build.sh STOCK.hex OUT.hex WORKDIR
# Assembles hook.S and cave.S with the bare-metal ARM binutils from
# docker/Dockerfile.build, links them at their flash addresses (patch.ld;
# ret_skip/ret_main are the two places in FlashForge's code the routine
# returns to) and writes OUT.hex with make_patched.py. pkgs/board-firmware
# runs it and checks OUT.hex against its pin; nothing here reaches a printer
# any other way.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
in=$1 out=$2 w=$3
mkdir -p "$w"
arm-none-eabi-as -mcpu=cortex-m7 -mfpu=fpv5-d16 -mthumb -o "$w/cave.o" "$here/cave.S"
arm-none-eabi-as -mcpu=cortex-m7 -mthumb -o "$w/hook.o" "$here/hook.S"
( cd "$w" && arm-none-eabi-ld -o patch.elf -T "$here/patch.ld" \
    --defsym=ret_skip=0x08000e7a --defsym=ret_main=0x08000e1e hook.o cave.o )
arm-none-eabi-objcopy -O binary -j .hook "$w/patch.elf" "$w/hook.bin"
arm-none-eabi-objcopy -O binary -j .cave "$w/patch.elf" "$w/cave.bin"
python3 "$here/make_patched.py" "$in" "$out" "$w/hook.bin" "$w/cave.bin"
