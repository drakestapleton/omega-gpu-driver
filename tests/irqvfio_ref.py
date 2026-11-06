# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Verification-only Linux/AArch64 UAPI emulator over a child-owned memfd.

No device is opened. Real eventfd/read/write/poll/mmap execute in the kernel.
Only ENOTTY responses to the memfd's VFIO ioctls are replaced. This is NOT a
VFIO device, firmware emulator, interrupt delivery test, or hardware receipt.
Constants/layout: Linux asm-generic/unistd.h, linux/ptrace.h, linux/vfio.h,
and asm/ptrace.h (user_pt_regs); the compiler lane's C oracle is independent.
"""
import ctypes as C
import errno
import os
import signal
import struct

libc = C.CDLL(None, use_errno=True)
libc.ptrace.restype = C.c_long
libc.ptrace.argtypes = (C.c_uint, C.c_int, C.c_void_p, C.c_void_p)

class Registers(C.Structure):
    _fields_ = [('r', C.c_ulonglong * 31), ('sp', C.c_ulonglong),
                ('pc', C.c_ulonglong), ('pstate', C.c_ulonglong)]

class Iovec(C.Structure):
    _fields_ = [('base', C.c_void_p), ('length', C.c_size_t)]

def ptrace(request, pid, address=0, data=0):
    C.set_errno(0)
    result = libc.ptrace(request, pid, address, data)
    error = C.get_errno()
    if result == -1 and error:
        raise OSError(error, os.strerror(error))
    return result

def registers(pid):
    regs = Registers()
    vec = Iovec(C.cast(C.pointer(regs), C.c_void_p), C.sizeof(regs))
    ptrace(0x4204, pid, 1, C.cast(C.pointer(vec), C.c_void_p))
    return regs

def setregisters(pid, regs):
    vec = Iovec(C.cast(C.pointer(regs), C.c_void_p), C.sizeof(regs))
    ptrace(0x4205, pid, 1, C.cast(C.pointer(vec), C.c_void_p))

def fetch(pid, address, count):
    result = bytearray()
    for offset in range(0, count, 8):
        result += struct.pack('<Q', C.c_ulonglong(ptrace(2, pid, address + offset)).value)
    return bytes(result[:count])

def store(pid, address, data):
    for offset in range(0, len(data), 8):
        part = data[offset:offset + 8]
        if len(part) < 8:
            part += fetch(pid, address + offset, 8)[len(part):]
        ptrace(5, pid, address + offset, struct.unpack('<Q', part)[0])

def expected(mode):
    fields = [0] * 16
    fields[0] = 128
    fields[12] = 1
    if mode in (9, 10):
        fields[0] += -1 if mode == 9 else -95
        fields[12] = 0
        return tuple(fields)
    query_error = {1: -5, 2: -95, 3: -1, 13: -1, 14: -1,
                   15: -1, 16: -95, 17: -95, 18: -95, 19: -95}
    if mode in query_error:
        fields[1] = 128 + query_error[mode]
        return tuple(fields)
    if mode in (4, 5, 11, 20):
        fields[1] = 123
        fields[9] = 7 if mode in (11, 20) else 6
        if mode in (11, 20):
            fields[10] = int(mode == 11)
            fields[11] = 1
            fields[13] = int(mode == 11)
            fields[14] = 1
        return tuple(fields)
    fields[1] = 128
    fields[2] = 123 if mode == 8 else 128
    fields[9:12] = [7, 1, 1]
    fields[13:15] = [int(mode in (6, 8)), 1]
    if mode == 8:
        return tuple(fields)
    fields[3:9] = [128, 192, 128, 128, 129, 123 if mode in (6, 7) else 33]
    fields[15] = 2
    return tuple(fields)

def exercise(binary, mode):
    output_r, output_w = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            os.close(output_r)
            os.dup2(output_w, 1)
            os.close(output_w)
            ptrace(0, 0)
            os.kill(os.getpid(), signal.SIGSTOP)
            os.execv(str(binary), [str(binary), chr(65 + mode)])
        finally:
            os._exit(90)
    os.close(output_w)
    failures, records = [], []
    device = eventfd = -1
    injected = writes = closes = 0
    active = True
    call = request = fd = address = 0
    incoming = b''
    try:
        _, status = os.waitpid(child, 0)
        if not os.WIFSTOPPED(status):
            raise AssertionError(('initial stop', status))
        ptrace(0x4200, child, 0, 1 | (1 << 20))
        while True:
            ptrace(24, child)
            _, status = os.waitpid(child, 0)
            if os.WIFEXITED(status):
                rc = os.WEXITSTATUS(status)
                break
            if not os.WIFSTOPPED(status):
                raise AssertionError(('unexpected status', status))
            sig = os.WSTOPSIG(status)
            if sig == signal.SIGTRAP:
                continue
            if sig != (signal.SIGTRAP | 0x80):
                raise AssertionError(('unexpected signal', sig))
            regs = registers(child)
            if active:
                call, fd, request, address = regs.r[8], regs.r[0], regs.r[1], regs.r[2]
                incoming = b''
                if call == 19 and (fd != 0 or request != (os.O_CLOEXEC | os.O_NONBLOCK)):
                    failures.append('eventfd initial/flags')
                if call == 29:
                    if request == 15210:
                        device = fd
                        if fetch(child, address, len(b'model-device\0')) != b'model-device\0':
                            failures.append('GET_DEVICE_FD name')
                    elif request in (15212, 15213, 15214):
                        if fd != device:
                            failures.append('ioctl device provenance')
                        size = struct.unpack('<I', fetch(child, address, 4))[0]
                        incoming = fetch(child, address, size)
                        records.append((request, incoming))
                        if request == 15212 and struct.unpack('<IIIIQQ', incoming) != (32, 0, 0, 0, 0, 0):
                            failures.append('GET_REGION request')
                        if request == 15213 and struct.unpack('<IIII', incoming) != (16, 0, 0, 0):
                            failures.append('GET_IRQ_INFO request')
                        if request == 15214:
                            argsz, flags, index, start, count = struct.unpack('<IIIII', incoming[:20])
                            wanted_start, wanted_count = (0, 64) if mode == 12 else (3, 1)
                            if index != 0:
                                failures.append('IRQ index')
                            if flags == 36:
                                if (argsz, start, count) != (20 + 4 * wanted_count, wanted_start, wanted_count):
                                    failures.append('bind range/size')
                                descriptors = struct.unpack('<' + 'i' * count, incoming[20:])
                                if any(value != eventfd for value in descriptors):
                                    failures.append('bind actual owned eventfd')
                            elif flags == 33:
                                if (argsz, start, count) != (20, 0, 0):
                                    failures.append('disable shape')
                            elif flags in (9, 17):
                                if (argsz, start, count) != (20, wanted_start, wanted_count):
                                    failures.append('mask/unmask range')
                            else:
                                failures.append('unexpected IRQ flags')
                    else:
                        failures.append('unexpected ioctl')
                if call == 64 and fd == eventfd:
                    writes += 1
                    if address != 8 or fetch(child, request, 8) != struct.pack('<Q', 1):
                        failures.append('cancellation wake payload')
                if call == 57 and fd == eventfd:
                    closes += 1
            else:
                result = C.c_longlong(regs.r[0]).value
                replacement = None
                if call == 19 and result >= 0:
                    eventfd = result
                if call == 29:
                    if result != -errno.ENOTTY:
                        failures.append('VFIO fixture must be memfd ENOTTY')
                    if request == 15210:
                        replacement = device
                        injected += 1
                    elif request == 15212:
                        flags = 3 if mode == 10 else 7
                        size = 2048 if mode == 9 else 4096
                        store(child, address, struct.pack('<IIIIQQ', 32, flags, 0, 0, size, 0))
                        replacement = 0
                    elif request == 15213:
                        flags = {2: 0, 18: 1, 19: 2}.get(mode, 3)
                        size = 0 if mode == 17 else 16
                        index = 1 if mode == 16 else 0
                        count = 0 if mode == 3 else 64
                        store(child, address, struct.pack('<IIII', size, flags, index, count))
                        replacement = -5 if mode == 1 else 0
                    elif request == 15214:
                        flags = struct.unpack('<I', incoming[4:8])[0]
                        fail = ((mode in (4, 11, 20) and flags == 36) or
                                (mode == 5 and flags == 9) or
                                (mode in (6, 11) and flags == 33) or
                                (mode == 8 and flags == 17))
                        replacement = -5 if fail else 0
                if call == 64 and fd == eventfd and mode == 7 and writes == 2:
                    replacement = -5
                if call == 57 and fd == eventfd and mode == 20:
                    replacement = -5
                if replacement is not None:
                    regs.r[0] = C.c_ulonglong(replacement).value
                    setregisters(child, regs)
            active = not active
        data = os.read(output_r, 4096)
        if rc != 0:
            raise AssertionError(('fixture must terminate normally', mode, rc, data))
        if len(data) != 128:
            raise AssertionError(('fixture output length', mode, len(data)))
        observed = struct.unpack('<16Q', data)
        if observed != expected(mode):
            failures.append(('state/output', observed, expected(mode)))
        if injected != 1:
            failures.append(('GET_DEVICE_FD injection', injected))
        if closes != int(mode in (4, 5, 20)):
            failures.append(('close exactly once and only after disable ACK', closes))
        if mode == 20 and closes != 1:
            failures.append('ambiguous close was retried')
        expected_flags = []
        if mode not in (1, 2, 3, 9, 10, 13, 14, 15, 16, 17, 18, 19):
            expected_flags = [36]
            if mode not in (4, 11, 20):
                expected_flags += [9]
            if mode in (4, 5, 11, 20):
                expected_flags += [33]
            elif mode not in (4, 5, 11, 20):
                expected_flags += [17]
                if mode != 8:
                    expected_flags += [33]
        actual_flags = [struct.unpack('<I', b[4:8])[0] for req, b in records if req == 15214]
        if actual_flags != expected_flags:
            failures.append(('ordered IRQ effects', actual_flags, expected_flags))
        return failures, records
    finally:
        os.close(output_r)
        try:
            os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)
        except ProcessLookupError:
            pass
        except ChildProcessError:
            pass
