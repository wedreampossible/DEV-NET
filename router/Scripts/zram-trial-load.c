/* Fixed 64 MiB private mapping. All test data and state live in RAM. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>
#include <signal.h>

enum { page_size = 4096, pattern_words = 256, pages = 16384, batch = 512, steps = 120 };
static unsigned char revision[pages];

static void pattern(unsigned page, uint32_t *words)
{
    uint32_t seed = (page + 1u) * 2654435761u;
    for (size_t i = 0; i < pattern_words; ++i) {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        words[i] = seed;
    }
}

static int check_page(unsigned page, const unsigned char *data)
{
    uint32_t words[pattern_words];
    pattern(page, words);
    for (size_t i = 0; i < page_size; i += sizeof(words)) {
        if (i == 0) ((unsigned char *)words)[0] ^= revision[page];
        if (memcmp(data + i, words, sizeof(words))) return -1;
        if (i == 0) ((unsigned char *)words)[0] ^= revision[page];
    }
    return 0;
}

static int pageout(unsigned char *start, size_t bytes)
{
    if (madvise(start, bytes, MADV_COLD) || madvise(start, bytes, MADV_PAGEOUT)) {
        perror("madvise");
        return -1;
    }
    return 0;
}

int main(void)
{
    const size_t bytes = (size_t)pages * page_size;
    pid_t parent = getppid();
    if (prctl(PR_SET_PDEATHSIG, SIGTERM) || getppid() != parent || parent == 1) return 1;
    alarm(65);
    if (sysconf(_SC_PAGESIZE) != page_size) return 1;
    unsigned char *data = mmap(NULL, bytes, PROT_READ | PROT_WRITE,
                               MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (data == MAP_FAILED) { perror("mmap"); return 1; }
    uint32_t words[pattern_words];
    for (unsigned page = 0; page < pages; ++page) {
        pattern(page, words);
        for (size_t i = 0; i < page_size; i += sizeof(words))
            memcpy(data + (size_t)page * page_size + i, words, sizeof(words));
    }
    if (pageout(data, bytes)) return 1;
    int ready = open("ready", O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (ready < 0 || close(ready)) { perror("ready"); return 1; }
    struct timespec deadline;
    if (clock_gettime(CLOCK_MONOTONIC, &deadline)) return 1;
    for (unsigned step = 0; step < steps; ++step) {
        const unsigned first = (step * batch) % pages;
        for (unsigned page = first; page < first + batch; ++page) {
            unsigned char *ptr = data + (size_t)page * page_size;
            if (check_page(page, ptr)) { fprintf(stderr, "Mismatch on page %u\n", page); return 1; }
            ptr[0] ^= revision[page];
            ptr[0] ^= ++revision[page];
        }
        if (pageout(data + (size_t)first * page_size, (size_t)batch * page_size)) return 1;
        deadline.tv_nsec += 250000000;
        if (deadline.tv_nsec >= 1000000000) { ++deadline.tv_sec; deadline.tv_nsec -= 1000000000; }
        if (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, NULL)) return 1;
    }
    for (unsigned page = 0; page < pages; ++page) {
        if (check_page(page, data + (size_t)page * page_size)) return 1;
    }
    if (munmap(data, bytes)) return 1;
    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage)) return 1;
    printf("PASS %u pages, %u rolling batches verified, minor faults %ld, major faults %ld\n",
           pages, steps, usage.ru_minflt, usage.ru_majflt);
    return 0;
}
