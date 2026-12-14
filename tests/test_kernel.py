# SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import re
import selectors
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.support import verifies


ROOT = Path(__file__).resolve().parents[1]
PAGE_OFFSET = 0xffffffc000000000
KERNEL_START = PAGE_OFFSET + 0x80000
KERNEL_LIMIT = PAGE_OFFSET + 0x08000000
APP_LOAD_ADDR = 0x400000
APP_IMAGE_SIZE = 0x10000
APP_STACK_SIZE = 0x4000
STACK_TOP = 0x8000000000
QEMU = [
    "qemu-system-aarch64", "-machine",
    "virt-10.1,gic-version=3,virtualization=off,secure=off,its=off",
    "-cpu", "cortex-a710", "-smp", "1", "-m", "128M",
    "-display", "none", "-serial", "stdio", "-monitor", "none", "-no-reboot",
]


def build(directory, *options, target="kernel_image"):
    """Configure and build; return the build step output."""
    for command in (
        ["cmake", "-S", str(ROOT), "-B", str(directory),
         *(f"-D{option}" for option in options)],
        ["cmake", "--build", str(directory), "--parallel", "2", "--target", target],
    ):
        result = subprocess.run(
            command, cwd=ROOT, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, timeout=60,
        )
        if result.returncode:
            raise AssertionError(result.stdout)
    return result.stdout


def host(name, *sources):
    with tempfile.TemporaryDirectory() as directory:
        executable = Path(directory) / name
        result = subprocess.run(
            ["cc", "-std=c23", "-Wall", "-Wextra", "-Werror", "-ffreestanding", "-fno-builtin",
             "-Iinclude", "-Ikernel", *sources, "-o", str(executable)],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        if result.returncode:
            raise AssertionError(result.stderr)
        result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)


def emulate(image, marker, extra=(), occurrences=1):
    """Run until marker has occurred often enough and its last line is complete."""
    output = bytearray()
    needle = marker.encode()
    with subprocess.Popen(
        [*QEMU, *extra, "-kernel", str(image)], cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    ) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                deadline = time.monotonic() + 10
                while (output.count(needle) < occurrences
                       or b"\n" not in output[output.rfind(needle):]):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise AssertionError(f"QEMU timed out:\n{output.decode(errors='replace')}")
                    chunk = os.read(process.stdout.fileno(), 4096)
                    if not chunk:
                        raise AssertionError(f"QEMU ended:\n{output.decode(errors='replace')}")
                    output.extend(chunk)
        finally:
            process.terminate()
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
    return output.decode(errors="replace")


def debug(image, scenario, *arguments):
    with tempfile.TemporaryDirectory() as directory:
        serial = Path(directory) / "serial.log"
        qemu = QEMU.copy()
        qemu[qemu.index("-serial") + 1] = f"file:{serial}"
        with socket.socket() as address:
            address.bind(("127.0.0.1", 0))
            port = address.getsockname()[1]
        qemu += ["-kernel", str(image), "-S", "-gdb", f"tcp:127.0.0.1:{port}"]
        command = [
            os.environ.get("GDB", "gdb"), "-nx", "-q", "-batch", str(image.with_suffix(".elf")),
            "-ex", "set pagination off", "-ex", "set confirm off",
            "-ex", "set tcp auto-retry on", "-ex", "set tcp connect-timeout 5",
            "-ex", f"target remote 127.0.0.1:{port}",
            "-ex", f"source {ROOT / 'tests/gdb_checks.py'}",
            "-ex", f"python {scenario}({', '.join(repr(argument) for argument in arguments)})",
        ]
        with subprocess.Popen(qemu, cwd=ROOT, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as process:
            try:
                result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, timeout=20)
            finally:
                process.terminate()
                try:
                    process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
        output = serial.read_text() if serial.exists() else ""
        if result.returncode:
            raise AssertionError(result.stdout + output)
        return output, result.stdout


class KernelTests(unittest.TestCase):
    @verifies("REQ-TOOL-004")
    def test_gdb_boot_symbols(self):
        with tempfile.TemporaryDirectory(prefix="miaow build ") as directory:
            build(directory)
            _, observations = debug(Path(directory) / "kernel.bin", "boot_symbols")
        self.assertIn("Kernel symbols switched to virtual addresses.", observations)
        self.assertIn("GDB BOOT SYMBOLS OK", observations)

    @verifies("REQ-BOOT-001", "REQ-PRINT-001", "REQ-MM-004", "REQ-MM-005", "REQ-LIB-001")
    def test_boot_el1_mmu_off(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory)
            output, observations = debug(Path(directory) / "kernel.bin", "boot")
        self.assertIn("GDB BOOT OK", observations)
        match = re.search(r"BOOT EL=([0-9a-f]+) SCTLR=([0-9a-f]+) VBAR=([0-9a-f]+) SP=([0-9a-f]+) DTB=([0-9a-f]+)\n", output)
        self.assertIsNotNone(match, output)
        level, control, vectors, stack, _ = (int(value, 16) for value in match.groups())
        self.assertEqual(level, 1)
        self.assertEqual(control & 1, 1)
        self.assertEqual(vectors % 2048, 0)
        self.assertGreaterEqual(vectors, KERNEL_START)
        self.assertEqual(stack % 16, 0)
        self.assertGreater(stack, vectors)
        self.assertLess(stack, KERNEL_LIMIT)

    @verifies("REQ-MM-004", "REQ-MM-005", "REQ-MM-001")
    def test_identity_mappings(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="memory_test_image")
            output = emulate(Path(directory) / "memory_test.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)
        self.assertNotIn("FAIL", output)
        self.assertIn("MMU SELFTEST OK ram=32768 device=49 user=0\n", output)
        self.assertIn("MM SELFTEST OK\n", output)
        match = re.search(
            r"MMU TCR=([0-9a-f]+) MAIR=([0-9a-f]+) TTBR0=([0-9a-f]+) "
            r"TTBR1=([0-9a-f]+) tables=([0-9a-f]+)-([0-9a-f]+)", output,
        )
        self.assertIsNotNone(match, output)
        tcr, _, user, kernel, start, end = (int(value, 16) for value in match.groups())
        self.assertEqual(tcr & ~((0x3f << 8) | (0x3f << 24)), 25 | (25 << 16) | (2 << 30))
        for root in (user, kernel):
            self.assertTrue(start <= root < end, hex(root))
        self.assertNotEqual(user, kernel)
        self.assertEqual(start % 4096, 0)
        self.assertGreaterEqual(start, 0x40080000)
        self.assertLessEqual(end, 0x48000000)
        reserved = [(int(low, 16), int(high, 16))
                    for low, high in re.findall(r"resv: ([0-9a-f]+)-([0-9a-f]+)", output)]
        self.assertTrue(any(low <= start < end <= high for low, high in reserved), reserved)
        control = re.search(r"BOOT EL=1 SCTLR=([0-9a-f]+)", output)
        self.assertIsNotNone(control, output)
        self.assertEqual(int(control.group(1), 16) & 1, 1)
        for index in range(3):
            self.assertIn(f"[app {index}] EXIT status=0\n", output)

    @verifies("REQ-MM-007")
    def test_cache_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="memory_test_image")
            output = emulate(Path(directory) / "memory_test.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)
        self.assertNotIn("FAIL", output)
        self.assertIn("MMU SELFTEST OK ram=32768 device=49 user=0\n", output)
        self.assertIn("TLB SELFTEST OK\n", output)
        match = re.search(r"MMU TCR=([0-9a-f]+) MAIR=([0-9a-f]+)", output)
        self.assertIsNotNone(match, output)
        tcr, mair = (int(value, 16) for value in match.groups())
        walk_attributes = (0x3f << 8) | (0x3f << 24)
        self.assertEqual(tcr & walk_attributes, (1 << 8) | (1 << 10) | (3 << 12)
                         | (1 << 24) | (1 << 26) | (3 << 28))
        self.assertEqual(mair, 0xff00)
        control = re.search(r"BOOT EL=1 SCTLR=([0-9a-f]+)", output)
        self.assertIsNotNone(control, output)
        self.assertEqual(int(control.group(1), 16) & 0x1004, 0x1004)

    @verifies("REQ-MM-007", "REQ-APP-001")
    def test_application_cache_synchronization(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory)
            output, observations = debug(Path(directory) / "kernel.bin", "cache")
        self.assertNotIn("PANIC", output)
        self.assertIn("GDB CACHE BOOT OK", observations)
        self.assertIn("GDB CACHE OK", observations)
        self.assertEqual(re.findall(r"GDB CACHE app=(\d) page=0 lines=\d+ OK", observations), ["0", "1", "2"])

    @verifies("REQ-APP-001", "REQ-SYS-001", "REQ-BUILD-001", "REQ-PRINT-001",
              "REQ-MM-004", "REQ-MM-005", "REQ-MM-007", "REQ-VM-001")
    def test_independent_demos(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory)
            for index in range(3):
                app = (Path(directory) / f"apps/{index}.elf").read_bytes()
                self.assertEqual(app[:4], b"\x7fELF")
                self.assertNotEqual(int.from_bytes(app[24:32], "little"), APP_LOAD_ADDR)
            output = emulate(Path(directory) / "kernel.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)
        for index in range(3):
            self.assertIn(f"LOADED app={index} image={APP_LOAD_ADDR:016x} stack={STACK_TOP:016x} copy=OK", output)
            self.assertEqual(output.count(f"[app {index}] EXIT status=0"), 1)
        self.assertIn("[app 0] sequence result=4500001500000\n", output)
        self.assertIn("[app 1] primes result=9592\n", output)
        self.assertIn("[app 2] checksum result=510000000\n", output)

    @verifies("REQ-VM-001", "REQ-APP-001", "REQ-MM-005", "REQ-MM-006", "REQ-MM-007")
    def test_per_task_address_spaces(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, *(f"APP{index}=tests/fixtures/spin.S" for index in range(3)))
            output, observations = debug(Path(directory) / "kernel.bin", "address_spaces")
        self.assertNotIn("PANIC", output)
        self.assertIn("GDB VM OK", observations)
        switches = re.findall(r"GDB VM switch=(\d+) app=(\d) ttbr0=([0-9a-f]{16}) OK", observations)
        self.assertEqual([int(number) for number, _, _ in switches], list(range(1, 10)))
        self.assertEqual([int(task) for _, task, _ in switches], [1, 2, 0] * 3)
        self.assertEqual(len({root for _, _, root in switches}), 3)

    @verifies("REQ-VM-001", "REQ-SYS-001")
    def test_logging_same_virtual_address(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, *(f"APP{index}=tests/fixtures/user_vm.S" for index in range(3)))
            output, observations = debug(Path(directory) / "kernel.bin", "same_va")
        self.assertIn("GDB SAME VA OK", observations)
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)
        for index, character in enumerate("ABC"):
            self.assertIn(f"[app {index}] {character}", output)
            self.assertIn(f"[app {index}] EXIT status=0", output)

    @verifies("REQ-VM-001", "REQ-SYS-001", "REQ-EXC-001")
    def test_cross_task_and_former_slot_access(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, *(f"APP{index}=tests/fixtures/user_vm.S" for index in range(3)))
            output, observations = debug(Path(directory) / "kernel.bin", "cross_task")
        self.assertIn("GDB CROSS TASK OK", observations)
        self.assertNotIn("PANIC", output)
        self.assertNotIn("EXIT", output)
        probes = {int(task): int(address, 16) for task, address in re.findall(
            r"GDB PROBE app=(\d) address=([0-9a-f]{16})", observations)}
        faults = {int(task): (int(syndrome, 16), int(address, 16))
                  for task, syndrome, address in re.findall(
                      r"\[app (\d)\] FAULT ESR=([0-9a-f]{16}) FAR=([0-9a-f]{16})", output)}
        self.assertEqual(set(probes), {0, 1, 2}, observations)
        self.assertEqual(set(faults), set(probes), output)
        self.assertEqual(probes[2], 0x41020000)
        for task, (syndrome, address) in faults.items():
            self.assertEqual((syndrome >> 26, syndrome & 0x3f), (0x24, 0x05))
            self.assertEqual(address, probes[task])

    @verifies("REQ-APP-001", "REQ-VM-001", "REQ-MM-007")
    def test_multi_page_application(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, "APP0=tests/fixtures/large_app.c")
            output = emulate(Path(directory) / "kernel.bin", "ALL APPS DONE\n")
            _, observations = debug(Path(directory) / "kernel.bin", "cache")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)
        self.assertIn("[app 0] multi-page image OK\n", output)
        self.assertIn("[app 0] EXIT status=0", output)
        pages = re.findall(r"GDB CACHE app=0 page=(\d+) lines=\d+ OK", observations)
        self.assertEqual([int(page) for page in pages], [0, 1, 2])
        self.assertIn("GDB CACHE OK", observations)

    @verifies("REQ-APP-001", "REQ-BUILD-001", "REQ-MM-006", "REQ-SYS-001")
    def test_elf_static_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, "APP0=tests/fixtures/static_app.c")
            image = Path(directory) / "kernel.bin"
            output = emulate(image, "ALL APPS DONE\n")
            _, observations = debug(image, "elf_static")
        self.assertIn("[app 0] Static storage OK\n", output)
        self.assertIn("[app 0] EXIT status=0\n", output)
        self.assertIn("GDB ELF STATIC OK", observations)

    @verifies("REQ-APP-001")
    def test_rejects_invalid_embedded_elf(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory)
            root = Path(directory)
            original = (root / "kernel.bin").read_bytes()
            app = (root / "apps/0.elf").read_bytes()
            self.assertEqual(original.count(app), 1)
            image = root / "invalid.bin"
            for offset, fmt, value in (
                (32, "<Q", len(app) - 8),  # Truncated program header table
                (72, "<Q", len(app)),  # Segment file range outside the ELF
                (68, "<I", 7),  # Writable and executable
                (64 + 56, "<I", 3),  # Interpreter after a valid load segment
                (24, "<Q", APP_LOAD_ADDR + 4096),  # Entry in rodata
            ):
                with self.subTest(offset=offset):
                    damaged = bytearray(app)
                    struct.pack_into(fmt, damaged, offset, value)
                    image.write_bytes(original.replace(app, damaged, 1))
                    output = emulate(image, "ALL APPS DONE\n")
                    self.assertIn("LOAD FAILED app=0 error=-22\n", output)
                    self.assertNotIn("LOADED app=0", output)
                    self.assertNotIn("PANIC", output)
                    for index in (1, 2):
                        self.assertIn(f"[app {index}] EXIT status=0\n", output)

    @verifies("REQ-VM-001", "REQ-VM-002", "REQ-APP-001")
    def test_address_space_allocation_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory)
            for number in range(1, 11):
                with self.subTest(allocation=number):
                    output, observations = debug(Path(directory) / "kernel.bin", "allocation_failure", number)
                    self.assertIn(f"GDB ALLOCATION FAILURE {number} OK", observations)
                    self.assertIn("LOAD FAILED app=0 error=-12\n", output)
                    self.assertNotIn("LOADED app=0", output)
                    self.assertNotIn("PANIC", output)
                    for index in (1, 2):
                        self.assertIn(f"[app {index}] EXIT status=0\n", output)

    @verifies("REQ-SCHED-001", "REQ-SCHED-002", "REQ-EXC-001", "REQ-PRINT-001", "REQ-MM-004", "REQ-MM-007")
    def test_preempts_without_syscalls(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, *(f"APP{index}=tests/fixtures/spin.S" for index in range(3)))
            free_run = emulate(Path(directory) / "kernel.bin",
                               "handler=0000000000000001\n", occurrences=3)
            output, observations = debug(Path(directory) / "kernel.bin", "preempt")
        self.assertNotIn("PANIC", free_run)
        for task in range(3):
            self.assertIn(f"[app {task}] TRAP", free_run)
        self.assertNotIn("PANIC", output)
        self.assertIn("GDB PREEMPT OK", observations)
        ticks = re.findall(r"GDB TICK app=(\d) progress=([0-9a-f]+) context=OK", observations)
        self.assertEqual([int(task) for task, _ in ticks[:9]], [0, 1, 2] * 3)
        for task in range(3):
            counts = [int(count, 16) for identifier, count in ticks if int(identifier) == task]
            self.assertGreater(counts[0], 0)
            self.assertTrue(all(after > before for before, after in zip(counts, counts[1:])))
            self.assertIn(f"[app {task}] TRAP origin=0000000000000000 handler=0000000000000001", output)
        frequency, quantum = re.search(r"TIMER frequency=([0-9a-f]+) quantum=([0-9a-f]+)", output).groups()
        self.assertEqual(int(quantum, 16), int(frequency, 16) // 100)

    @verifies("REQ-SYS-001", "REQ-EXC-001", "REQ-SCHED-001", "REQ-PRINT-001", "REQ-MM-007")
    def test_syscalls_and_task_fault(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, "APP0=tests/fixtures/syscalls.c", "APP1=tests/fixtures/fault.c")
            output = emulate(Path(directory) / "kernel.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("ERROR", output)
        self.assertIn("[app 0] " + "Z" * 256 + "[app 0] \n", output)
        self.assertIn("[app 0] syscalls OK\n", output)
        self.assertIn("[app 0] EXIT status=0", output)
        self.assertRegex(output, r"\[app 1\] FAULT ESR=[0-9a-f]{16} FAR=[0-9a-f]{16} ELR=000000000040[0-9a-f]{4}")
        self.assertNotIn("[app 1] EXIT", output)
        self.assertIn("[app 2] checksum result=510000000", output)
        self.assertIn("[app 2] EXIT status=0", output)

    @verifies("REQ-EXC-001", "REQ-SYS-001")
    def test_syscall_preserves_registers(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, *(f"APP{index}=tests/fixtures/syscall_registers.S" for index in range(3)))
            output = emulate(Path(directory) / "kernel.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)
        for index in range(3):
            self.assertIn(f"[app {index}] EXIT status=0", output)

    @verifies("REQ-VM-002", "REQ-EXC-001")
    def test_reclaims_address_spaces_on_exit_and_fault(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, "APP0=tests/fixtures/static_app.c", "APP1=tests/fixtures/bad_stack.S")
            output, observations = debug(Path(directory) / "kernel.bin", "address_space_exit")
        self.assertIn("GDB VM RECLAIM OK", observations)
        self.assertNotIn("PANIC", output)
        self.assertIn("[app 0] Static storage OK\n", output)
        self.assertIn("[app 0] EXIT status=0\n", output)
        fault = re.search(r"\[app 1\] FAULT ESR=([0-9a-f]{16}) FAR=0000000000001000", output)
        self.assertIsNotNone(fault, output)
        self.assertEqual(int(fault.group(1), 16) >> 26, 0x24)
        self.assertNotIn("[app 1] EXIT", output)
        survivor = "[app 2] checksum result=510000000"
        self.assertIn(survivor, output)
        self.assertLess(fault.start(), output.index(survivor))
        self.assertIn("[app 2] EXIT status=0\n", output)

    @verifies("REQ-EXC-001", "REQ-PRINT-001")
    def test_kernel_fault_halts(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="fault_test_image")
            output = emulate(Path(directory) / "fault_test.bin", "PANIC EL1 ")
        self.assertNotIn("FAULT SELFTEST FAIL", output)
        self.assertNotIn("LOADED", output)
        self.assertNotIn("ALL APPS DONE", output)
        match = re.search(r"PANIC EL1 ESR=([0-9a-f]{16}) FAR=([0-9a-f]{16}) ELR=([0-9a-f]{16})\n", output)
        self.assertIsNotNone(match, output)
        syndrome, address, link = (int(value, 16) for value in match.groups())
        # Data abort from EL1: level 3 permission fault on a write to _text.
        self.assertEqual(syndrome >> 26, 0x25)
        self.assertEqual(syndrome & 0x7f, 0x4f)
        self.assertEqual(address, KERNEL_START)
        self.assertTrue(KERNEL_START <= link < KERNEL_LIMIT, hex(link))

    @verifies("REQ-MM-006", "REQ-EXC-001", "REQ-MM-007")
    def test_kernel_page_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="fault_test_image")
            output = emulate(Path(directory) / "fault_test.bin", "PANIC EL1 ")
        probes = {name: tuple(int(value, 16) for value in values) for name, *values in re.findall(
            r"PROBE (\S+) address=([0-9a-f]{16}) ESR=([0-9a-f]{16}) FAR=([0-9a-f]{16})\n", output)}
        # Exception class and ISS bits 6:0 (WnR and fault status code) per probe.
        expected = {
            "write-text": (0x25, 0x4f), "write-rodata": (0x25, 0x4f),
            "exec-rodata": (0x21, 0x0f), "exec-data": (0x21, 0x0f),
            "exec-stack": (0x21, 0x0f), "exec-user": (0x21, 0x0f),
            "read-unmapped": (0x25, 0x07),
        }
        self.assertEqual(set(probes), set(expected), output)
        for name, (exception_class, status) in expected.items():
            with self.subTest(probe=name):
                address, syndrome, fault_address = probes[name]
                self.assertEqual(syndrome >> 26, exception_class)
                self.assertEqual(syndrome & 0x7f, status)
                self.assertEqual(fault_address, address)
        self.assertEqual(probes["write-text"][0], KERNEL_START)
        self.assertEqual(probes["exec-user"][0], APP_LOAD_ADDR)
        self.assertEqual(probes["read-unmapped"][0], APP_LOAD_ADDR + APP_IMAGE_SIZE)

    @verifies("REQ-MM-006", "REQ-EXC-001", "REQ-MM-007")
    def test_user_page_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, "APP0=tests/fixtures/user_fault.c", "APP1=tests/fixtures/user_fault_stack.c",
                  "APP2=tests/fixtures/user_fault_kernel.c")
            output = emulate(Path(directory) / "kernel.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("ERROR", output)
        self.assertNotIn("EXIT", output)
        faults = {int(task): tuple(int(value, 16) for value in values) for task, *values in re.findall(
            r"\[app (\d)\] FAULT ESR=([0-9a-f]{16}) FAR=([0-9a-f]{16}) ELR=([0-9a-f]{16})\n", output)}
        self.assertEqual(set(faults), {0, 1, 2}, output)
        # App 0 writes its own code: data abort from EL0, write, level 3 permission fault.
        syndrome, address, link = faults[0]
        self.assertEqual((syndrome >> 26, syndrome & 0x7f), (0x24, 0x4f))
        self.assertTrue(APP_LOAD_ADDR <= address < APP_LOAD_ADDR + APP_IMAGE_SIZE, hex(address))
        self.assertTrue(APP_LOAD_ADDR <= link < APP_LOAD_ADDR + APP_IMAGE_SIZE, hex(link))
        # App 1 branches into its stack: instruction abort from EL0.
        syndrome, address, link = faults[1]
        self.assertEqual((syndrome >> 26, syndrome & 0x7f), (0x20, 0x0f))
        self.assertTrue(STACK_TOP - APP_STACK_SIZE <= address < STACK_TOP, hex(address))
        self.assertEqual(link, address)
        # App 2 reads the kernel image.
        syndrome, address, _ = faults[2]
        self.assertEqual((syndrome >> 26, syndrome & 0x7f), (0x24, 0x0f))
        self.assertEqual(address, KERNEL_START)

    @verifies("REQ-BOOT-001")
    def test_rejects_el2_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory)
            output = emulate(Path(directory) / "kernel.bin", "PANIC unsupported entry EL\n",
                             extra=("-machine", "virtualization=on"))
        self.assertNotIn("BOOT OK", output)

    @verifies("REQ-BUILD-001", "REQ-BUILD-002")
    def test_rejects_unsupported_app_sections(self):
        for case in range(3, 7):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(AssertionError, "Application (unsupported section|image exceeds limit)"):
                    build(directory, "APP0=tests/fixtures/forbidden.c", f"EXTRA_CFLAGS=-DCASE={case}")

    @verifies("REQ-BUILD-001")
    def test_test_images_share_production_objects(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory)
            root = Path(directory)
            image = root / "kernel.bin"
            original = image.read_bytes()
            for name in ("memory", "fault", "timer", "context"):
                self.assertFalse((root / f"{name}_test.bin").exists())
            objects = [path for name in ("kernel", "lib", "mm")
                       for path in (root / name).rglob("*.obj")]
            self.assertTrue(objects)
            before = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in objects}
            for name in ("memory", "fault", "timer", "context"):
                build(directory, target=f"{name}_test_image")
                self.assertTrue((root / f"{name}_test.bin").is_file())
            self.assertEqual(image.read_bytes(), original)
            self.assertEqual(
                {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in objects}, before,
            )
            for marker in (b"SELFTEST", b"SPURIOUS OK", b"context=OK", b"SWITCH %u"):
                self.assertNotIn(marker, original)
            self.assertIn(b"STRING SELFTEST OK", (root / "memory_test.bin").read_bytes())
            output = emulate(image, "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)

    @verifies("REQ-BUILD-002")
    def test_kbuild_style_output(self):
        with tempfile.TemporaryDirectory() as directory:
            lines = build(directory).splitlines()
            source = Path(directory) / "app.c"
            source.write_text("int app_main(void) { return 0; }\n")
            rebuild = build(directory, f"APP0={source}").splitlines()
        for line in lines + rebuild:
            self.assertRegex(line, r"^  (CC|AS|LDS|LD|OBJCOPY) +\S+$")
        for line in ("  LDS     kernel/linker.ld", "  AS      kernel/boot.o",
                     "  CC      kernel/main.o", "  LD      apps/0.elf",
                     "  LD      kernel.elf", "  OBJCOPY kernel.bin"):
            self.assertIn(line, lines)
        self.assertEqual(rebuild[-2:], ["  LD      kernel.elf", "  OBJCOPY kernel.bin"])
        self.assertIn("  CC      app.o", rebuild)

    @verifies("REQ-BUILD-001")
    def test_repackages_changed_app(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "app.c"
            source.write_text("int app_main(void) { return 0; }\n")
            build(directory, f"APP0={source}")
            image = Path(directory) / "kernel.bin"
            before = image.read_bytes()
            app_before = (Path(directory) / "apps/0.elf").read_bytes()
            artifacts = [Path(directory) / name for name in (
                "kernel.elf", "kernel.bin", "apps/0.elf", "apps/1.elf", "apps/2.elf",
            )]
            timestamps = [artifact.stat().st_mtime_ns for artifact in artifacts]
            build(directory, f"APP0={source}")
            self.assertEqual(
                [artifact.stat().st_mtime_ns for artifact in artifacts], timestamps,
            )
            source.write_text("int app_main(void) { return 7; }\n")
            build(directory, f"APP0={source}")
            self.assertNotEqual((Path(directory) / "apps/0.elf").read_bytes(), app_before)
            self.assertNotEqual(image.read_bytes(), before)
            self.assertEqual(
                [artifact.stat().st_mtime_ns for artifact in artifacts[3:]], timestamps[3:],
            )
            output = emulate(image, "ALL APPS DONE\n")
        self.assertIn("[app 0] EXIT status=7\n", output)

    @verifies("REQ-BUILD-001")
    def test_reconfigures_app_and_flags(self):
        with tempfile.TemporaryDirectory(prefix="miaow build ") as directory:
            source = Path(directory) / "replacement.c"
            source.write_text("int app_main(void) { return APP_STATUS; }\n")
            build(directory)
            for status in (7, 9):
                build(directory, f"APP0={source}", f"EXTRA_CFLAGS=-DAPP_STATUS={status}")
                output = emulate(Path(directory) / "kernel.bin", "ALL APPS DONE\n")
                self.assertIn(f"[app 0] EXIT status={status}\n", output)
                self.assertNotIn("sequence result=", output)

    @verifies("REQ-PRINT-001")
    def test_formatter_on_host(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "format"
            result = subprocess.run(
                ["cc", "-std=c23", "-Wall", "-Wextra", "-Werror", "-ffreestanding",
                 "-fno-builtin", "-Iinclude", "lib/vsprintf.c", "tests/fixtures/format.c",
                 "-o", str(executable)],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FORMAT OK\n", result.stdout)

    @verifies("REQ-SCHED-001")
    def test_scheduler_all_states(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "scheduler"
            result = subprocess.run(
                ["cc", "-std=c23", "-Wall", "-Wextra", "-Werror", "-Iinclude", "-Ikernel",
                 "tests/fixtures/scheduler.c", "-o", str(executable)],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)

    @verifies("REQ-SCHED-001")
    def test_single_survivor_and_spurious_interrupt(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, "APP0=tests/fixtures/syscall_registers.S", "APP1=tests/fixtures/fault.c",
                  "APP2=tests/fixtures/spin.S")
            output, observations = debug(Path(directory) / "kernel.bin", "survivor")
            build(directory, target="timer_test_image")
            spurious = emulate(Path(directory) / "timer_test.bin", "SPURIOUS OK\n")
        self.assertIn("GDB SURVIVOR OK", observations)
        self.assertNotIn("PANIC", output)
        self.assertNotIn("PANIC", spurious)
        self.assertIn("SPURIOUS OK\n", spurious)
        self.assertIn("[app 0] EXIT status=0", output)
        self.assertIn("[app 1] FAULT", output)
        switches = re.findall(r"GDB SWITCH (\d) -> (\d)", observations)
        survivor = switches.index(("2", "2"))
        self.assertTrue(all(pair == ("2", "2") for pair in switches[survivor:]))
        self.assertNotIn("ALL APPS DONE", output)

    @verifies("REQ-SCHED-002")
    def test_kernel_contexts_resume_after_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="context_test_image")
            output = emulate(Path(directory) / "context_test.bin", "ALL APPS DONE\n")
        self.assertIn("KERNEL CONTEXTS OK\n", output)
        self.assertNotIn("PANIC", output)

    @verifies("REQ-LIB-001")
    def test_memory_primitives_on_host(self):
        host("string", "lib/string.c", "tests/fixtures/string.c", "tests/fixtures/string_host.c")

    @verifies("REQ-LIB-001", "REQ-MM-004")
    def test_memory_primitives_on_target(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="memory_test_image")
            output = emulate(Path(directory) / "memory_test.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAULT", output)
        self.assertNotIn("FAIL", output)
        self.assertIn("STRING SELFTEST OK\n", output)
        self.assertIn("MM SELFTEST OK\n", output)
        match = re.search(r"BOOT EL=1 SCTLR=([0-9a-f]+)", output)
        self.assertIsNotNone(match, output)
        control = int(match.group(1), 16)
        self.assertEqual(control & 3, 1)
        self.assertEqual(control & ((1 << 3) | (1 << 4)), (1 << 3) | (1 << 4))
        for index in range(3):
            self.assertIn(f"[app {index}] EXIT status=0\n", output)

    @verifies("REQ-LIB-001")
    def test_list_on_host(self):
        host("list", "tests/fixtures/list.c")

    @verifies("REQ-MM-001")
    def test_memblock_on_host(self):
        host("memblock", "lib/string.c", "mm/memblock.c", "tests/fixtures/memblock.c")

    @verifies("REQ-MM-002")
    def test_buddy_on_host(self):
        host("buddy", "lib/string.c", "mm/page_alloc.c", "tests/fixtures/buddy.c")

    @verifies("REQ-MM-003")
    def test_kmalloc_on_host(self):
        host("kmalloc", "lib/string.c", "mm/page_alloc.c", "mm/slab.c",
             "tests/fixtures/kmalloc.c")

    @verifies("REQ-MM-008")
    def test_runtime_page_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="memory_test_image")
            output = emulate(Path(directory) / "memory_test.bin", "ALL APPS DONE\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("FAIL", output)
        self.assertIn("PGTABLE SELFTEST OK\n", output)

    @verifies("REQ-MM-001", "REQ-MM-002", "REQ-MM-003", "REQ-PRINT-001", "REQ-MM-004", "REQ-MM-005", "REQ-MM-007")
    def test_memory_map_and_allocators(self):
        with tempfile.TemporaryDirectory() as directory:
            build(directory, target="memory_test_image")
            output = emulate(Path(directory) / "memory_test.bin", "MM SELFTEST OK\n")
        self.assertNotIn("PANIC", output)
        self.assertNotIn("MM SELFTEST FAIL", output)
        banner = re.search(r"BOOT EL=.* DTB=([0-9a-f]+)", output)
        self.assertIsNotNone(banner, output)
        device_tree = int(banner.group(1), 16) - PAGE_OFFSET + 0x40000000
        self.assertEqual(device_tree % 8, 0)
        self.assertTrue(0x40000000 <= device_tree < 0x48000000, output)
        summary = re.search(r"phy: ([0-9a-f]+)-([0-9a-f]+) map: ([0-9a-f]+) dtb: ([0-9a-f]+)", output)
        self.assertIsNotNone(summary, output)
        start, end, page_map, reported = (int(value, 16) for value in summary.groups())
        self.assertEqual((start, end), (0x40000000, 0x48000000))
        self.assertEqual(reported, device_tree)
        reserved = [(int(low, 16), int(high, 16))
                    for low, high in re.findall(r"resv: ([0-9a-f]+)-([0-9a-f]+)", output)]
        self.assertEqual(reserved, sorted(reserved))
        self.assertTrue(all(low < high for low, high in reserved))
        # The firmware area, the kernel image and the page map are one reserved range.
        self.assertTrue(any(low == 0x40000000 and high > page_map > 0x40080000
                            for low, high in reserved), reserved)
        self.assertTrue(all(high <= 0x41000000 or low >= 0x41060000 for low, high in reserved), reserved)
        # Reserving the blob proves the kernel found the device tree magic there.
        self.assertTrue(any(low <= device_tree < high for low, high in reserved), reserved)
        free = int(re.search(r"free: \d+ pg = (\d+) KiB", output).group(1))
        self.assertLess(free, 128 * 1024)
        self.assertGreater(free, 100 * 1024)