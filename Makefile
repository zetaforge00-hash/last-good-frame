# Build from an activated QNX SDP 8.0 shell with GNU make.
CC = qcc
CFLAGS = -Vgcc_ntox86_64 -D_QNX_SOURCE -std=c11 -O2 -Wall -Wextra

replay: replay.c controller.c controller.h
	$(CC) $(CFLAGS) replay.c controller.c -o replay
