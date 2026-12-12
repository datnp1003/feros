#!/usr/bin/env python3
"""split-kernel.py — split a kernel ELF into FerFS-sized chunks
for `ferra-pkg kernel-install` (FerFS max file size is 136192
bytes, the kernel ELF is larger). Usage:
    split-kernel.py <kernel.elf> <out-prefix>
Writes <out-prefix>0, <out-prefix>1, ... (130048 bytes each).
"""
import sys

data = open(sys.argv[1], "rb").read()
prefix = sys.argv[2]
n = 0
for i in range(0, len(data), 130048):
    open(f"{prefix}{n}", "wb").write(data[i:i + 130048])
    n += 1
print(f"split-kernel: {len(data)} bytes in {n} chunks")
