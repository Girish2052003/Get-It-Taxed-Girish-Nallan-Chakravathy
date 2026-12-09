/* Installer-only hardware probe. It does not read or change application data.
 * Apple documents sysctl.proc_translated and ENOENT separately from errors:
 * https://developer.apple.com/documentation/apple-silicon/about-the-rosetta-translation-environment
 * productbuild --scripts embeds this named program for distribution system.run.
 * Exit codes for --select: 10=x64, 20=arm64, 70=unknown/error. No overrides.
 */
#include <errno.h>
#include <stdio.h>
#include <string.h>

enum { GIT_X64 = 10, GIT_ARM64 = 20, GIT_UNKNOWN = 70 };
struct observation { int value; int error; };

static int select_native(struct observation cpu, struct observation arm,
                         struct observation translated, struct observation capable,
                         int process) {
    if (cpu.error || (cpu.value != 7 && cpu.value != 16777223 && cpu.value != 16777228))
        return GIT_UNKNOWN;
    if (cpu.value == 7 && (capable.error || capable.value != 1)) return GIT_UNKNOWN;
    if ((arm.error && arm.error != ENOENT) || (!arm.error && arm.value != 0 && arm.value != 1))
        return GIT_UNKNOWN;
    if ((translated.error && translated.error != ENOENT) ||
        (!translated.error && translated.value != 0 && translated.value != 1)) return GIT_UNKNOWN;
    if (!translated.error && translated.value == 1) {
        if (process != GIT_X64 || (!arm.error && arm.value == 0)) return GIT_UNKNOWN;
        return GIT_ARM64;
    }
    if ((cpu.value == 7 || cpu.value == 16777223) && process == GIT_X64 &&
        (arm.error == ENOENT || arm.value == 0)) return GIT_X64;
    if (cpu.value == 16777228 && process == GIT_ARM64 && !arm.error && arm.value == 1)
        return GIT_ARM64;
    return GIT_UNKNOWN;
}

#ifndef GETITTAXED_SELECTOR_UNIT
#if !defined(__APPLE__)
#error The native installer probe must be built for macOS.
#endif
#include <sys/types.h>
#include <sys/sysctl.h>

static struct observation observe(const char *name) {
    struct observation result = {0, 0};
    size_t size = sizeof(result.value);
    errno = 0;
    if (sysctlbyname(name, &result.value, &size, NULL, 0) != 0)
        result.error = errno ? errno : EIO;
    else if (size != sizeof(result.value)) result.error = EIO;
    return result;
}

static const char *architecture(int value) {
    return value == GIT_X64 ? "x64" : value == GIT_ARM64 ? "arm64" : "unknown";
}

int main(int argc, char **argv) {
    if (argc != 2 || (strcmp(argv[1], "--select") && strcmp(argv[1], "--json"))) return 64;
#if defined(__arm64__) || defined(__aarch64__)
    const int process = GIT_ARM64;
#elif defined(__x86_64__)
    const int process = GIT_X64;
#else
    const int process = GIT_UNKNOWN;
#endif
    struct observation cpu = observe("hw.cputype");
    struct observation arm = observe("hw.optional.arm64");
    struct observation translated = observe("sysctl.proc_translated");
    struct observation capable = {0, ENOENT};
    if (!cpu.error && cpu.value == 7) capable = observe("hw.cpu64bit_capable");
    int selected = select_native(cpu, arm, translated, capable, process);
    if (!strcmp(argv[1], "--select")) return selected;
    printf("{\"schema\":1,\"native_arch\":\"%s\",\"process_arch\":\"%s\","
           "\"observations\":{\"hw.cputype\":{\"value\":%d,\"errno\":%d},"
           "\"hw.optional.arm64\":{\"value\":%d,\"errno\":%d},"
           "\"sysctl.proc_translated\":{\"value\":%d,\"errno\":%d},"
           "\"hw.cpu64bit_capable\":{\"value\":%d,\"errno\":%d}}}\n",
           architecture(selected), architecture(process), cpu.value, cpu.error, arm.value, arm.error,
           translated.value, translated.error, capable.value, capable.error);
    return selected == GIT_UNKNOWN ? GIT_UNKNOWN : 0;
}
#endif
