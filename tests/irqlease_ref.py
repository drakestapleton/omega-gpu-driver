# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Independent executable reference for lifecycle facts, not a physical-device oracle."""
import struct


def reference(data):
    bad, *ops = data
    state = 6 if bad == 1 else 7 if bad == 2 else 1
    registered = allocated = int(bad != 1)
    valid = bad != 1
    live = 1
    active = waiting = snapshot = work = queued = effects = releases = 0
    enabled = cancelled = stopped = owner_seq = owner = old = waiter = wait_seq = 0
    backing = epoch = disabled = stop_request = proof = lock = register_value = 0
    output = bytearray()

    def emit(result):
        output.extend(struct.pack('<16Q', result + 128, state, registered, allocated,
                                  active, waiting, snapshot, work, queued, live,
                                  effects, releases, enabled, cancelled, stopped,
                                  owner_seq))

    emit(-5 if bad in (1, 2) else 0)
    for op in ops:
        result = -1
        if op == 0:
            result = -4
            if valid and live and state == 1 and not backing:
                backing = 1
                result = 0
        elif op == 1:
            result = -4
            if valid and state == 1 and backing:
                result = -14 if lock else 0
                if not lock:
                    enabled, state = 1, 2
        elif op == 2:
            old, owner = owner, 0
            result = -4
            if valid and state == 2 and not lock and not active:
                owner_seq += 1
                owner = owner_seq
                active, result = 1, 0
        elif op in (3, 19):
            selected = owner if op == 3 else old
            result = -4
            if valid and active == 1 and selected and selected == owner_seq:
                result = -16 if snapshot else 0
                if not snapshot:
                    active = 0
        elif op == 4:
            waiter, result = 0, -4
            if valid and state == 2 and not lock and not waiting:
                wait_seq += 1
                waiter = wait_seq
                waiting, result = 1, 0
        elif op == 5:
            result = -4
            if valid and waiting == 1 and waiter and waiter == wait_seq:
                if state == 2:
                    waiting, result = 0, 0
                elif cancelled:
                    waiting, result = 0, -125
                else:
                    result = -16
        elif op == 6:
            result = -4
            if valid and state == 2:
                result = -14 if lock else 0
                if not lock:
                    queued += 1
        elif op == 7:
            result = -4
            if valid and state in (1, 2):
                state, epoch = 3, 1
                if bad == 3:
                    state, result = 7, -5
                else:
                    enabled, disabled = 0, 1
                    if bad == 4:
                        state, result = 7, -5
                    else:
                        cancelled = 1
                        if bad == 7 or not backing:
                            state, result = 7, -5 if bad == 7 else -1
                        else:
                            stop_request, result = 1, 0
        elif op == 8:
            result = -4
            if valid and state == 3:
                result = -16
                if not (active or waiting or snapshot or enabled) and disabled and cancelled:
                    state, result = 4, 0
        elif op == 9:
            result = 0
            if bad != 5:
                if work:
                    work -= 1
                elif queued:
                    queued -= 1
                    work = 1
                elif stop_request:
                    stopped, proof, result = 1, epoch, 1
        elif op == 10:
            result = -4
            if valid and state == 4:
                result = -16
                if stopped and proof == epoch and backing and not (work or queued):
                    state, result = 5, 0
        elif op == 11:
            result = -4
            if valid and live and state == 5 and backing:
                result = -16
                if not (active or waiting or snapshot):
                    if not (stopped and proof == epoch and not (work or queued)):
                        state = 7
                    elif bad == 6:
                        state, result = 7, -5
                    else:
                        live = registered = allocated = 0
                        releases += 1
                        state, result = 6, 0
        elif op == 12:
            lock, result = 1, 0
        elif op in (13, 14, 21, 22, 23, 24):
            result = -4
            if live and op != 21:
                if lock:
                    result = -14
                elif active == 1 and owner and owner == owner_seq and state in (2, 3):
                    if op in (22, 23):
                        result = -1
                    else:
                        effects += 1
                        result = register_value if op == 13 else 0
                        if op == 14:
                            register_value = 64
        elif op == 15:
            result = -4
            if active == 1 and state == 2 and not snapshot:
                snapshot, result = 1, 0
        elif op == 16:
            result = -4
            if snapshot:
                snapshot, result = 0, 0
        elif op == 25:
            result = -4 if stop_request else 0
            if not stop_request:
                work += 1
        elif op == 20:
            result = -4
        emit(result)
    return bytes(output)
