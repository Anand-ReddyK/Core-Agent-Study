# Inter-process communication

Sources: OSTEP, GFG-OS-QUESTIONS

## 2026-12-16T17:20:29Z

Pipe = kernel-side byte stream, one direction, two file descriptors. A read returns as soon as ANY data is available (short read), never waits to fill the buffer. Empty pipe + a write end open -> reader blocks (Blocked state). All write ends closed -> read returns 0 (EOF). A write of <= PIPE_BUF (4096 B on Linux) is atomic, so it cannot be split across reads; larger writes can.

_Session: 20261216-165324-58a358_

## 2026-12-16T17:20:29Z

Pipes preserve order, not message boundaries: the sender must frame messages (length prefix, delimiter, fixed size). Message queues preserve boundaries but cost more per message.

_Session: 20261216-165324-58a358_

## 2026-12-16T17:28:40Z

Scope boundary: in OS, a socket is an IPC mechanism (file descriptor, kernel buffer, send/recv system calls, two-way, addressable across hosts). How bytes cross the wire reliably - TCP handshake, sequence numbers, flow/congestion control, routing, DNS - belongs to Computer Networks. Unix domain sockets are the same-machine-only flavour.

_Session: 20261216-165324-58a358_

## 2026-12-16T17:43:19Z

Many writers to one reader: an anonymous pipe needs kinship (fork inheritance), so use a FIFO per writer or one shared FIFO, or a Unix domain socket. A write of <= PIPE_BUF bytes is atomic, so short lines written in one write() do not interleave in a shared FIFO. A pipe carries no sender identity: add an ID per line or use one FIFO per writer. Message queues give boundaries plus a type/sender field at higher per-message cost.

_Session: 20261216-165324-58a358_
