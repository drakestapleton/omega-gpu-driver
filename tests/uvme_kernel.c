/* SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
 * Test-only Linux ioctl consumer. NEVER run without explicit CUSE-node authority.
 * No NVIDIA headers or implementation: measured uvm_ioctl.h ABI in uvms-abi.txt.
 * Production endpoint is entirely Omega. This checks the remaining kernel hop.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>

static void u32(unsigned char *p, uint32_t v) { memcpy(p, &v, sizeof v); }
static void u64(unsigned char *p, uint64_t v) { memcpy(p, &v, sizeof v); }
static int request(int fd, unsigned long cmd, unsigned char *arg, size_t status, uint32_t want) {
    uint32_t got;
    int r = ioctl(fd, cmd, arg);
    if (r != 0) { perror("ioctl kernel hop"); return 1; }
    memcpy(&got, arg + status, sizeof got);
    if (got != want) { fprintf(stderr, "cmd=%lu rmStatus=%u expected=%u\n", cmd, got, want); return 1; }
    return 0;
}
static int client(const char *path) {
    unsigned char arg[9264];
    int fd = open(path, O_RDWR | O_CLOEXEC);
    if (fd < 0) { perror("open explicit CUSE test node"); return 1; }
    memset(arg, 0, sizeof arg);
    if (request(fd, 805306369UL, arg, 8, 0)) return 1;
    memset(arg, 0, sizeof arg);
    if (request(fd, 805306369UL, arg, 8, 23)) return 1;
    memset(arg, 0, sizeof arg);
    for (unsigned int i = 0; i < 16; ++i) arg[i] = (unsigned char)(i + 1);
    u32(arg + 24, 7); u32(arg + 28, 11);
    if (request(fd, 37, arg, 36, 0)) return 1;
    memset(arg, 0, sizeof arg);
    if (request(fd, 23, arg, 8, 0)) return 1;
    uint64_t group; memcpy(&group, arg, sizeof group);
    if (group != 1) { fprintf(stderr, "range-group namespace leaked\n"); return 1; }
    memset(arg, 0, sizeof arg);
    for (unsigned int i = 0; i < 16; ++i) arg[i] = (unsigned char)(i + 1);
    u32(arg + 16, 7); u32(arg + 20, 11); u32(arg + 24, 19);
    if (request(fd, 25, arg, 28, 0)) return 1;
    memset(arg, 0, sizeof arg);
    u64(arg, UINT64_C(4294967296)); u64(arg + 8, 4096);
    for (unsigned int i = 0; i < 16; ++i) arg[24 + i] = (unsigned char)(i + 1);
    u64(arg + 9240, 1); u32(arg + 9248, 7); u32(arg + 9252, 11); u32(arg + 9256, 23);
    /* No production trusted RM resolver yet: must REFUSE, never fabricate a PA. */
    if (request(fd, 33, arg, 9260, 31)) return 1;
    memset(arg, 0, sizeof arg); u64(arg, UINT64_C(4294967296)); u64(arg + 8, 4096);
    if (request(fd, 34, arg, 16, 31)) return 1;
    memset(arg, 0, sizeof arg);
    for (unsigned int i = 0; i < 16; ++i) arg[i] = (unsigned char)(i + 1);
    if (request(fd, 38, arg, 16, 0)) return 1;
    memset(arg, 0, sizeof arg);
    if (request(fd, 39, arg, 4, 0)) return 1;
    errno = 0;
    if (ioctl(fd, 999UL, arg) != -1 || errno != EINVAL) {
        fprintf(stderr, "unknown command not refused\n"); return 1;
    }
    errno = 0;
    if (ioctl(fd, 39UL, (void *)0) != -1 || errno != EFAULT) {
        fprintf(stderr, "null user pointer not refused\n"); return 1;
    }
    if (close(fd) != 0) return 1;
    return 0;
}
int main(int argc, char **argv) {
    if (argc != 2 || strcmp(argv[1], "/dev/omega-uvm-test") != 0) {
        fprintf(stderr, "explicit authorized /dev/omega-uvm-test path required\n"); return 64;
    }
    pid_t children[2];
    for (unsigned int i = 0; i < 2; ++i) {
        children[i] = fork();
        if (children[i] < 0) return 1;
        if (children[i] == 0) _exit(client(argv[1]));
    }
    for (unsigned int i = 0; i < 2; ++i) {
        int status;
        if (waitpid(children[i], &status, 0) != children[i] || !WIFEXITED(status) || WEXITSTATUS(status) != 0) return 1;
    }
    puts("UVME KERNEL PASS two real ioctl clients; trusted RM mapping and chip NOT_RUN");
    return 0;
}
