# OSI and TCP/IP models

Sources: CNP3, GFG-CN-QUESTIONS, INFOSYS-DSE-2022

## 2026-12-11T10:19:30Z

Layering purpose: split networking into layers so each problem (meaning, reliability, addressing/routing, bit transfer) can change independently. Each layer gives a service to the layer above, uses the layer below, and talks to its peer layer on the other host via a protocol. The interface between adjacent layers is the contract: replace an implementation freely as long as the interface holds.

_Session: 20261211-085832-fa9a11_

## 2026-12-11T10:19:30Z

Correction: a browser does not 'ping' a server. ping = ICMP echo request (layer 3 diagnostic). A browser resolves the name via DNS, opens a TCP connection to port 443, and sends an HTTP request over it. TLS handshake happens before the HTTP request.

_Session: 20261211-085832-fa9a11_

## 2026-12-11T10:31:49Z

OSI 7 layers bottom-up: Physical (bits over medium), Data Link (one hop, MAC, framing, error detection; Ethernet/Wi-Fi), Network (IP addressing + routing across networks; IP/ICMP/OSPF/BGP), Transport (process-to-process, ports, reliability; TCP/UDP/QUIC), Session (dialog management), Presentation (encoding/compression/encryption), Application (HTTP/DNS/SMTP). Mnemonic top-down: Please Do Not Throw Sausage Pizza Away.

_Session: 20261211-085832-fa9a11_

## 2026-12-11T10:31:49Z

Key boundaries: Network = which machine (IP); Transport = which process on that machine (port). Data Link = delivery across one link using MAC; Network = delivery across many networks using IP, and routers rebuild the link frame at each hop while the IP packet survives.

_Session: 20261211-085832-fa9a11_
