#ifndef LAST_GOOD_FRAME_CONTROLLER_H
#define LAST_GOOD_FRAME_CONTROLLER_H

#include <stdint.h>

enum { CAPACITY = 64 };
enum policy { LATEST, ID_ONLY, QUALIFIED, CAPTURE_PAIR };
enum operation { ARRIVE = 1, INSPECT, DELIVER, GATE, RESTART, STOP };

/* origin is a diagnostic tag. The decision logic may only match epoch and seq. */
struct evidence {
    int epoch, seq, origin, pass;
};
struct message {
    int op, tick, carton, seq, cutoff, label;
    struct evidence sample;
};
struct reply {
    int pass, reason;
    struct evidence sample;
    int64_t observed_ns;
};
enum reason { NO_RESULT, MATCH, FAILED_LABEL, TOO_LATE, UNKNOWN_CARTON };
struct slot {
    int carton, epoch, seq, cutoff, has_sample;
    struct evidence sample;
};
struct controller {
    enum policy policy;
    int epoch, has_latest;
    struct evidence latest;
    struct slot pending[CAPACITY];
};
void control(struct controller *, const struct message *, struct reply *);
#endif
