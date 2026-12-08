#define _POSIX_C_SOURCE 200809L
#include "controller.h"
#include <errno.h>
#include <inttypes.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __QNXNTO__
#include <sys/neutrino.h>
#define BACKEND "qnx-native"
#else
#include <sys/socket.h>
#define BACKEND "posix-reference"
#endif

struct peer { pid_t pid; int connection; };
static void die(const char *what) { perror(what); exit(EXIT_FAILURE); }
static int64_t now_ns(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) < 0) die("clock_gettime");
    return (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}
static struct reply call(struct peer peer, struct message m)
{
    struct reply r;
#ifdef __QNXNTO__
    if (MsgSend(peer.connection, &m, sizeof m, &r, sizeof r) < 0) die("MsgSend");
#else
    if (send(peer.connection, &m, sizeof m, 0) != sizeof m) die("request");
    if (recv(peer.connection, &r, sizeof r, 0) != sizeof r) die("reply");
#endif
    return r;
}
static void serve(int endpoint, int worker_epoch, enum policy policy)
{
    struct controller state = {.policy = policy, .epoch = 1};
    for (;;) {
        struct message m;
#ifdef __QNXNTO__
        union { struct message m; struct _pulse pulse; } packet;
        int rcvid = MsgReceive(endpoint, &packet, sizeof packet, NULL);
        if (rcvid < 0 && errno == EINTR) continue;
        if (rcvid < 0) die("MsgReceive");
        if (!rcvid) continue;
        m = packet.m;
#else
        ssize_t n = recv(endpoint, &m, sizeof m, 0);
        if (!n) break;
        if (n < 0 && errno == EINTR) continue;
        if (n != sizeof m) die("receive");
#endif
        struct reply r = {0};
        if (m.op == INSPECT && worker_epoch) {
            /* The authored test label carries 'A' on conforming cartons. */
            r.sample = (struct evidence){worker_epoch, m.seq, m.carton, m.label == 'A'};
        } else if (!worker_epoch) {
            control(&state, &m, &r);
        }
        r.observed_ns = now_ns();
#ifdef __QNXNTO__
        if (MsgReply(rcvid, 0, &r, sizeof r) < 0) die("MsgReply");
#else
        if (send(endpoint, &r, sizeof r, 0) != sizeof r) die("send reply");
#endif
        if (m.op == STOP) break;
    }
    _exit(0);
}
static struct peer start_peer(int epoch, enum policy policy)
{
    int fd[2];
#ifdef __QNXNTO__
    if (pipe(fd) < 0) die("startup pipe");
#else
    if (socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) < 0) die("socketpair");
#endif
    pid_t pid = fork();
    if (pid < 0) die("fork");
    if (!pid) {
        close(fd[0]);
#ifdef __QNXNTO__
        int channel = ChannelCreate(0);
        if (channel < 0 || write(fd[1], &channel, sizeof channel) != sizeof channel)
            die("create channel");
        close(fd[1]);
        serve(channel, epoch, policy);
#else
        serve(fd[1], epoch, policy);
#endif
    }
    close(fd[1]);
#ifdef __QNXNTO__
    int channel;
    if (read(fd[0], &channel, sizeof channel) != sizeof channel) die("child startup");
    close(fd[0]);
    int connection = ConnectAttach(0, pid, channel, _NTO_SIDE_CHANNEL, 0);
    if (connection < 0) die("ConnectAttach");
#else
    int connection = fd[0];
#endif
    return (struct peer){pid, connection};
}
static void stop_peer(struct peer p)
{
    call(p, (struct message){.op = STOP});
#ifdef __QNXNTO__
    if (ConnectDetach(p.connection) < 0) die("ConnectDetach");
#else
    close(p.connection);
#endif
    int status;
    if (waitpid(p.pid, &status, 0) != p.pid || !WIFEXITED(status) || WEXITSTATUS(status))
        die("child exit");
}
static int parse_policy(const char *s)
{
    const char *names[] = {"latest", "id", "qualified", "pair"};
    for (int i = 0; i < 4; ++i) if (!strcmp(s, names[i])) return i;
    return -1;
}
int main(int argc, char **argv)
{
    int policy = argc == 2 ? parse_policy(argv[1]) : -1;
    if (policy < 0) { fputs("usage: replay latest|id|qualified|pair < events.txt\n", stderr); return 2; }
    /* Captures outlive worker restarts; the runner emulates a buffered transport. */
    enum { MAX_CARTON = 4096 };
    static struct evidence captures[MAX_CARTON + 1];
    int epoch = 1, last_tick = -1, line_no = 0, ok = 1;
    struct peer controller = start_peer(0, policy), worker = start_peer(epoch, policy);
    char line[256], action[16], label, extra;
    puts("backend,policy,tick,event,carton,worker_pid,controller_pid,epoch,seq,source,inspection_pass,released,reason,observed_ns");
    while (fgets(line, sizeof line, stdin)) {
        int tick, carton = 0, seq, cutoff;
        struct reply r = {0};
        ++line_no;
        if (sscanf(line, "%d %15s", &tick, action) != 2 || tick < last_tick || tick < 0) { ok = 0; break; }
        last_tick = tick;
        struct message m = {.tick = tick};
        if (!strcmp(action, "restart")) {
            if (sscanf(line, "%*d %*s %c", &extra) == 1) { ok = 0; break; }
            stop_peer(worker);
            worker = start_peer(++epoch, policy);
            m.op = RESTART;
            r = call(controller, m);
        } else {
            if (sscanf(line, "%*d %*s %d", &carton) != 1 || carton < 1 || carton > MAX_CARTON) { ok = 0; break; }
            m.carton = carton;
            if (!strcmp(action, "arrive")) {
                if (sscanf(line, "%*d %*s %*d %d %d %c %c", &seq, &cutoff, &label, &extra) != 3 ||
                    seq < 1 || cutoff < tick || captures[carton].origin || (label != 'A' && label != 'B')) { ok = 0; break; }
                for (int i = 1; i <= MAX_CARTON; ++i) {
                    if (captures[i].epoch == epoch && captures[i].seq == seq) {
                        ok = 0;
                        break;
                    }
                }
                if (!ok) break;
                m.op = ARRIVE; m.seq = seq; m.cutoff = cutoff; m.label = label;
                call(controller, m);
                m.op = INSPECT;
                r = call(worker, m);
                captures[carton] = r.sample;
            } else {
                if (!captures[carton].origin || sscanf(line, "%*d %*s %*d %c", &extra) == 1) { ok = 0; break; }
                if (!strcmp(action, "deliver")) {
                    m.op = DELIVER; m.sample = captures[carton];
                    r = call(controller, m); r.sample = m.sample;
                } else if (!strcmp(action, "gate")) {
                    m.op = GATE; r = call(controller, m);
                } else { ok = 0; break; }
            }
        }
        printf("%s,%s,%d,%s,%d,%ld,%ld,%d,%d,%d,%d,%d,%d,%" PRId64 "\n",
               BACKEND, argv[1], tick, action, carton, (long)worker.pid, (long)controller.pid,
               r.sample.epoch, r.sample.seq, r.sample.origin, r.sample.pass, r.pass, r.reason, r.observed_ns);
    }
    if (ferror(stdin) || ferror(stdout)) ok = 0;
    stop_peer(worker); stop_peer(controller);
    if (!ok) { fprintf(stderr, "invalid or incomplete input/output at line %d\n", line_no); return 2; }
    return 0;
}
