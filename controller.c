#include "controller.h"

void control(struct controller *c, const struct message *m, struct reply *r)
{
    if (m->op == RESTART) {
        ++c->epoch;
        return;
    }
    if (m->op == DELIVER) {
        c->latest = m->sample;
        c->has_latest = 1;
    }
    for (int i = 0; i < CAPACITY; ++i) {
        struct slot *s = &c->pending[i];
        if (m->op == ARRIVE && !s->carton) {
            *s = (struct slot){.carton = m->carton, .epoch = c->epoch,
                               .seq = m->seq, .cutoff = m->cutoff};
            return;
        }
        if (!s->carton) continue;
        if (m->op == DELIVER && s->seq == m->sample.seq) {
            if (c->policy == QUALIFIED && s->epoch != c->epoch) continue;
            if ((c->policy == QUALIFIED || c->policy == CAPTURE_PAIR) &&
                (s->epoch != m->sample.epoch || m->tick >= s->cutoff || s->has_sample)) continue;
            s->sample = m->sample;
            s->has_sample = 1;
        }
        if (m->op != GATE || m->carton != s->carton) continue;
        int present = s->has_sample;
        r->sample = s->sample;
        if (c->policy == LATEST) {
            present = c->has_latest;
            r->sample = c->latest;
        }
        if ((c->policy == QUALIFIED && s->epoch != c->epoch) ||
            ((c->policy == QUALIFIED || c->policy == CAPTURE_PAIR) && m->tick > s->cutoff)) {
            r->reason = TOO_LATE;
        } else if (present) {
            r->pass = r->sample.pass;
            r->reason = r->pass ? MATCH : FAILED_LABEL;
        } else {
            r->reason = NO_RESULT;
        }
        *s = (struct slot){0};
        return;
    }
    if (m->op == GATE) r->reason = UNKNOWN_CARTON;
}
