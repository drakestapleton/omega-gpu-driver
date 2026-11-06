/* SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception */
/* Test-only state-transition oracle. Never linked into the Omega driver.
 * Vendor contract: SWGEN0 (bit 6) is cleared before event handling, not after;
 * lockdown ends register access. All other sources remain unsupported here.
 * Queue arrivals/failures are explicit model inputs, not hardware observations.
 */
#include <stdint.h>
#include <stdio.h>

struct peer {
    unsigned raw, mask, dest, queued, done, edge, fail, lock, tail, inactive;
    unsigned mode, state, acks, reads, masks, progress, pending;
};

static unsigned pending(struct peer *p)
{
    ++p->reads;
    if (p->tail && p->reads == 2) {
        p->tail = 0;
        p->raw |= 64;
        ++p->queued;
    }
    return p->raw & p->mask & p->dest;
}

static int stop(struct peer *p, int code)
{
    p->mask = 0;
    ++p->masks;
    p->state = 2;
    return code;
}

static int service(struct peer *p, unsigned generation, unsigned budget)
{
    if (!budget || budget > 64) return -1;
    if (generation != 7) return -10;
    if (p->state == 2) return -12;
    if (p->state == 3) return -14;
    if (p->mode || p->inactive) return -9;
    p->progress = 0;
    p->pending = pending(p);
    if (!p->pending) return 0;
    if (p->pending & ~64U) return stop(p, -13);
    p->raw &= ~64U;
    ++p->acks;
    while (p->done != p->queued) {
        if (p->progress == budget) return stop(p, -11);
        if (p->done + 1 == p->fail) return stop(p, -15);
        ++p->done;
        ++p->progress;
        if (p->edge && p->done == p->edge) {
            p->edge = 0;
            p->raw |= 64;
            ++p->queued;
        }
        if (p->done == p->lock) {
            p->state = 3;
            return (int)p->progress;
        }
    }
    p->pending = pending(p);
    return (int)p->progress;
}

static void put(unsigned char *out, unsigned at, uint64_t v)
{
    for (unsigned i = 0; i < 8; ++i) out[at + i] = (unsigned char)(v >> (8*i));
}

int main(void)
{
    unsigned char in[16], out[128] = {0};
    if (fread(in, 1, sizeof in, stdin) != sizeof in) return 2;
    struct peer p = {
        .raw=in[0], .mask=in[1], .dest=in[2], .queued=in[3],
        .edge=in[5], .fail=in[6], .lock=in[7], .tail=in[8],
        .inactive=in[9], .mode=in[10], .state=1,
    };
    int r = service(&p, in[11] ? 8 : 7, in[4]);
    put(out, 0, (uint64_t)(r+32));
    put(out, 8, p.state); put(out, 16, p.pending); put(out, 24, p.progress);
    put(out, 32, p.done); put(out, 40, p.raw); put(out, 48, p.acks);
    put(out, 56, p.reads); put(out, 64, p.masks);
    r = in[12] ? service(&p, 7, in[4]) : -4;
    put(out, 72, (uint64_t)(r+32));
    put(out, 80, p.pending); put(out, 88, p.done); put(out, 96, p.acks);
    put(out, 104, p.reads); put(out, 112, p.masks);
    if (fwrite(out, 1, sizeof out, stdout) != sizeof out) return 4;
    return 0;
}
