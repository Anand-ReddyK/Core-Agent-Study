window.FLASHCARDS_DATA = {
 "schema_version": 1,
 "generated_at": "2026-12-17T08:26:57Z",
 "title": "CS Core Fresher Interview Curriculum",
 "subjects": [
  {
   "id": "db",
   "title": "Databases",
   "order": 1,
   "topics": [
    {
     "id": "db.foundations",
     "title": "Database Foundations",
     "order": 1,
     "subtopics": [
      {
       "id": "db.foundations.purpose",
       "title": "DBMS purpose and advantages"
      },
      {
       "id": "db.foundations.relational",
       "title": "Relational model and terminology"
      },
      {
       "id": "db.foundations.architecture",
       "title": "DBMS architecture and data independence"
      }
     ]
    },
    {
     "id": "db.modeling",
     "title": "Data Modelling and Normalization",
     "order": 2,
     "subtopics": [
      {
       "id": "db.modeling.er",
       "title": "ER modelling and keys"
      },
      {
       "id": "db.modeling.constraints",
       "title": "Constraints and referential integrity"
      },
      {
       "id": "db.modeling.normalization",
       "title": "Functional dependencies and normalization through 3NF"
      },
      {
       "id": "db.modeling.bcnf",
       "title": "BCNF and deliberate denormalization"
      }
     ]
    },
    {
     "id": "db.sql",
     "title": "SQL Queries and Problems",
     "order": 3,
     "subtopics": [
      {
       "id": "db.sql.select",
       "title": "SELECT, filtering, sorting, DISTINCT, and LIMIT"
      },
      {
       "id": "db.sql.aggregates",
       "title": "Aggregation, GROUP BY, and HAVING"
      },
      {
       "id": "db.sql.joins",
       "title": "Inner, outer, cross, and self joins"
      },
      {
       "id": "db.sql.subqueries",
       "title": "Subqueries, EXISTS, IN, and CTEs"
      },
      {
       "id": "db.sql.window",
       "title": "Window functions and ranking"
      },
      {
       "id": "db.sql.dml",
       "title": "INSERT, UPDATE, DELETE, and schema commands"
      }
     ]
    },
    {
     "id": "db.indexes",
     "title": "Indexes and Query Processing",
     "order": 4,
     "subtopics": [
      {
       "id": "db.indexes.purpose",
       "title": "Index purpose and trade-offs"
      },
      {
       "id": "db.indexes.btree",
       "title": "B-tree/B+ tree intuition and index types"
      },
      {
       "id": "db.indexes.explain",
       "title": "Query plans and EXPLAIN basics"
      }
     ]
    },
    {
     "id": "db.transactions",
     "title": "Transactions and Concurrency",
     "order": 5,
     "subtopics": [
      {
       "id": "db.transactions.acid",
       "title": "Transactions and ACID"
      },
      {
       "id": "db.transactions.isolation",
       "title": "Isolation levels and concurrency anomalies"
      },
      {
       "id": "db.transactions.concurrency",
       "title": "Locking, deadlocks, serializability, and MVCC"
      },
      {
       "id": "db.transactions.recovery",
       "title": "Logging and crash recovery"
      },
      {
       "id": "db.transactions.distributed",
       "title": "Distributed database transactions"
      }
     ]
    }
   ]
  },
  {
   "id": "oop",
   "title": "Object-Oriented Programming",
   "order": 2,
   "topics": [
    {
     "id": "oop.foundations",
     "title": "Objects and Abstraction",
     "order": 1,
     "subtopics": [
      {
       "id": "oop.foundations.objects",
       "title": "Objects, classes, state, behaviour, and identity"
      },
      {
       "id": "oop.foundations.encapsulation",
       "title": "Encapsulation and access control"
      },
      {
       "id": "oop.foundations.abstraction",
       "title": "Abstraction versus encapsulation"
      }
     ]
    },
    {
     "id": "oop.relationships",
     "title": "Object Relationships and Polymorphism",
     "order": 2,
     "subtopics": [
      {
       "id": "oop.relationships.inheritance",
       "title": "Inheritance and substitutability"
      },
      {
       "id": "oop.relationships.composition",
       "title": "Association, aggregation, composition, and delegation"
      },
      {
       "id": "oop.relationships.polymorphism",
       "title": "Compile-time and runtime polymorphism"
      }
     ]
    },
    {
     "id": "oop.java",
     "title": "Java OOP Mechanics",
     "order": 3,
     "subtopics": [
      {
       "id": "oop.java.constructors",
       "title": "Constructors, this, super, and object initialization"
      },
      {
       "id": "oop.java.overriding",
       "title": "Overloading, overriding, hiding, and covariant returns"
      },
      {
       "id": "oop.java.interfaces",
       "title": "Interfaces and abstract classes"
      },
      {
       "id": "oop.java.keywords",
       "title": "static and final in object design"
      },
      {
       "id": "oop.java.contracts",
       "title": "equals, hashCode, toString, and immutability"
      },
      {
       "id": "oop.java.exceptions",
       "title": "Exceptions as object behaviour"
      }
     ]
    },
    {
     "id": "oop.design",
     "title": "Object-Oriented Design",
     "order": 4,
     "subtopics": [
      {
       "id": "oop.design.solid",
       "title": "Practical SOLID principles"
      },
      {
       "id": "oop.design.uml",
       "title": "UML class modelling"
      },
      {
       "id": "oop.design.lld",
       "title": "Small low-level design and machine coding"
      },
      {
       "id": "oop.design.patterns",
       "title": "Strategy, Factory, and Observer patterns"
      },
      {
       "id": "oop.design.generics",
       "title": "Generics and type-safe object APIs"
      },
      {
       "id": "oop.design.concurrent",
       "title": "Concurrent object design"
      }
     ]
    }
   ]
  },
  {
   "id": "os",
   "title": "Operating Systems",
   "order": 3,
   "topics": [
    {
     "id": "os.foundations",
     "title": "OS Foundations",
     "order": 1,
     "subtopics": [
      {
       "id": "os.foundations.role",
       "title": "OS roles, kernel, and resource management"
      },
      {
       "id": "os.foundations.system-calls",
       "title": "User mode, kernel mode, system calls, and interrupts"
      },
      {
       "id": "os.foundations.virtualization",
       "title": "Limited direct execution and virtualization"
      }
     ]
    },
    {
     "id": "os.processes",
     "title": "Processes and Threads",
     "order": 2,
     "subtopics": [
      {
       "id": "os.processes.states",
       "title": "Processes, PCB, and process states"
      },
      {
       "id": "os.processes.threads",
       "title": "Processes versus threads"
      },
      {
       "id": "os.processes.context",
       "title": "Context switching and CPU state"
      },
      {
       "id": "os.processes.ipc",
       "title": "Inter-process communication"
      }
     ]
    },
    {
     "id": "os.scheduling",
     "title": "CPU Scheduling",
     "order": 3,
     "subtopics": [
      {
       "id": "os.scheduling.algorithms",
       "title": "FCFS, SJF, SRTF, priority, and Round Robin"
      },
      {
       "id": "os.scheduling.metrics",
       "title": "Waiting, turnaround, response time, and starvation"
      },
      {
       "id": "os.scheduling.mlfq",
       "title": "Multi-level feedback queues and multiprocessor scheduling"
      }
     ]
    },
    {
     "id": "os.synchronization",
     "title": "Synchronization and Deadlocks",
     "order": 4,
     "subtopics": [
      {
       "id": "os.sync.races",
       "title": "Concurrency, race conditions, and critical sections"
      },
      {
       "id": "os.sync.locks",
       "title": "Mutexes, locks, and condition variables"
      },
      {
       "id": "os.sync.semaphores",
       "title": "Semaphores and producer-consumer"
      },
      {
       "id": "os.sync.deadlock",
       "title": "Deadlock conditions and handling"
      },
      {
       "id": "os.sync.bankers",
       "title": "Banker's algorithm and safe states"
      }
     ]
    },
    {
     "id": "os.memory",
     "title": "Memory Management",
     "order": 5,
     "subtopics": [
      {
       "id": "os.memory.allocation",
       "title": "Address spaces, allocation, and fragmentation"
      },
      {
       "id": "os.memory.paging",
       "title": "Paging, page tables, and address translation"
      },
      {
       "id": "os.memory.tlb",
       "title": "TLB and effective access time"
      },
      {
       "id": "os.memory.replacement",
       "title": "Demand paging and page replacement"
      },
      {
       "id": "os.memory.thrashing",
       "title": "Virtual memory and thrashing"
      }
     ]
    },
    {
     "id": "os.storage",
     "title": "Files and Persistence",
     "order": 6,
     "subtopics": [
      {
       "id": "os.storage.files",
       "title": "Files, directories, descriptors, and inodes"
      },
      {
       "id": "os.storage.allocation",
       "title": "File allocation and free-space management"
      },
      {
       "id": "os.storage.journaling",
       "title": "Journaling and crash consistency"
      }
     ]
    }
   ]
  },
  {
   "id": "cn",
   "title": "Computer Networks",
   "order": 4,
   "topics": [
    {
     "id": "cn.foundations",
     "title": "Network Models and Devices",
     "order": 1,
     "subtopics": [
      {
       "id": "cn.foundations.models",
       "title": "OSI and TCP/IP models"
      },
      {
       "id": "cn.foundations.devices",
       "title": "Hosts, repeaters, hubs, switches, routers, and gateways"
      },
      {
       "id": "cn.foundations.encapsulation",
       "title": "Frames, packets, segments, and encapsulation"
      }
     ]
    },
    {
     "id": "cn.addressing",
     "title": "Addressing and Local Networks",
     "order": 2,
     "subtopics": [
      {
       "id": "cn.addressing.mac-arp",
       "title": "MAC addressing, switching, and ARP"
      },
      {
       "id": "cn.addressing.ip",
       "title": "IPv4, IPv6, prefixes, and special addresses"
      },
      {
       "id": "cn.addressing.subnetting",
       "title": "Subnetting and CIDR problems"
      },
      {
       "id": "cn.addressing.dhcp-nat",
       "title": "DHCP and NAT"
      }
     ]
    },
    {
     "id": "cn.transport",
     "title": "Transport and Reliable Delivery",
     "order": 3,
     "subtopics": [
      {
       "id": "cn.transport.tcp-udp",
       "title": "Ports, TCP, and UDP"
      },
      {
       "id": "cn.transport.handshake",
       "title": "TCP connection setup and teardown"
      },
      {
       "id": "cn.transport.reliability",
       "title": "Sequence numbers, acknowledgements, and retransmission"
      },
      {
       "id": "cn.transport.flow-congestion",
       "title": "Flow control and congestion control"
      }
     ]
    },
    {
     "id": "cn.application",
     "title": "Application Protocols and the Web",
     "order": 4,
     "subtopics": [
      {
       "id": "cn.application.dns",
       "title": "DNS resolution and records"
      },
      {
       "id": "cn.application.http",
       "title": "HTTP requests, responses, methods, status, and caching"
      },
      {
       "id": "cn.application.tls",
       "title": "HTTPS, TLS, certificates, and encryption"
      },
      {
       "id": "cn.application.url-journey",
       "title": "What happens when a URL is opened"
      }
     ]
    },
    {
     "id": "cn.routing",
     "title": "Routing and Troubleshooting",
     "order": 5,
     "subtopics": [
      {
       "id": "cn.routing.tables",
       "title": "Routing tables, longest-prefix match, and default routes"
      },
      {
       "id": "cn.routing.troubleshooting",
       "title": "ICMP, ping, traceroute, and layered diagnosis"
      },
      {
       "id": "cn.routing.algorithms",
       "title": "Distance-vector and link-state routing"
      },
      {
       "id": "cn.routing.bgp",
       "title": "Autonomous systems and BGP policy"
      }
     ]
    }
   ]
  }
 ],
 "cards": [
  {
   "id": "card-f6e9d0d572",
   "target": "db.foundations.purpose",
   "front": "Two users read the same file row marked 'available' and both write 'borrowed'. What is this failure called and which DBMS feature prevents it?",
   "back": "Lost update (race condition); prevented by DBMS concurrency control/locking — reads and writes are serialized so the second user sees 'borrowed'.",
   "due_at": "2026-12-09T13:18:53Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-09T13:18:53Z"
  },
  {
   "id": "card-4450a053ec",
   "target": "db.foundations.purpose",
   "front": "Why does a DBMS survive a crash mid-update while a text file can be left half-rewritten?",
   "back": "Updates run as transactions: the log is written before changes commit, so crash recovery can roll back uncommitted work (atomicity + durability).",
   "due_at": "2026-12-09T13:18:53Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-09T13:18:53Z"
  },
  {
   "id": "card-7c4fcc83ba",
   "target": "db.foundations.purpose",
   "front": "A transfer deducts from account A then crashes before crediting B. Which two DBMS transaction properties prevent this, and what do they each guarantee?",
   "back": "Atomicity: the two writes are one unit — uncommitted work is rolled back, so A is never debited without B credited. Durability: once committed, the change survives crashes (guaranteed by writing the log before commit).",
   "due_at": "2026-12-09T13:41:53Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-09T13:41:53Z"
  },
  {
   "id": "card-aafe727058",
   "target": "oop.foundations.objects",
   "front": "In Java, which parts of an object are unique per instance and which are shared across instances?",
   "back": "State (field values) is unique per instance; method definitions are shared — stored once in the class, executed with this bound to the calling object.",
   "due_at": "2026-12-09T18:23:54Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-09T18:23:54Z"
  },
  {
   "id": "card-af10cf62bf",
   "target": "os.foundations.role",
   "front": "Program vs process vs thread — define each.",
   "back": "Program: passive executable file on disk. Process: a running instance of a program — owns an address space and at least one thread. Thread: the unit the scheduler runs; has its own stack and shares the process's address space.",
   "due_at": "2026-12-10T06:07:41Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-10T06:07:41Z"
  },
  {
   "id": "card-de88913cf8",
   "target": "os.foundations.role",
   "front": "What state defines a thread's position in execution, and where does it live?",
   "back": "The program counter (next instruction address) plus CPU register values and stack — together the thread's context. The PC is a CPU register, not something the thread 'holds'; the OS saves the whole context on a context switch.",
   "due_at": "2026-12-17T06:36:55Z",
   "interval_days": 7,
   "streak": 1,
   "created_at": "2026-12-10T06:07:41Z"
  },
  {
   "id": "card-7f05c647e2",
   "target": "os.foundations.role",
   "front": "What translates a virtual address to a physical one, and when?",
   "back": "The CPU's MMU, using that process's page table (maintained by the OS) — on every memory access; the TLB caches recent translations. The process only ever holds virtual addresses.",
   "due_at": "2026-12-10T06:07:41Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-10T06:07:41Z"
  },
  {
   "id": "card-09f1c01a1d",
   "target": "os.foundations.role",
   "front": "How does a process request a kernel service such as opening a file?",
   "back": "Via a system call: the process executes a trap instruction, the CPU switches to kernel mode, the kernel performs the service (e.g. open()), and returns to user mode with the result.",
   "due_at": "2026-12-13T06:23:00Z",
   "interval_days": 3,
   "streak": 1,
   "created_at": "2026-12-10T06:07:41Z"
  },
  {
   "id": "card-4747f8b001",
   "target": "os.foundations.role",
   "front": "How does a process get created, and what happens when it terminates?",
   "back": "Created: the parent calls fork()/exec() (POSIX) — the kernel constructs the process: address space, page table, at least one thread. Terminates: the process calls exit() (or is killed by a signal); the kernel closes its file descriptors, frees its pages, destroys its page table, removes it from the scheduler's run queues, and notifies the parent via wait().",
   "due_at": "2026-12-10T06:45:47Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-10T06:45:47Z"
  },
  {
   "id": "card-7676b43f81",
   "target": "os.foundations.system-calls",
   "front": "Does every system call require a context switch? What changes on a simple call-and-return path?",
   "back": "No. A simple system call requires user→kernel→user mode transitions while usually the same thread executes. A context switch requires scheduler involvement to run a different thread, for example if the caller blocks or is preempted.",
   "due_at": "2026-12-11T06:20:59Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T06:20:59Z"
  },
  {
   "id": "card-7d18c6d7ac",
   "target": "os.foundations.system-calls",
   "front": "How does an ordinary user-space function call differ from a system call in control transfer and privilege?",
   "back": "An ordinary call jumps to a function while retaining user-mode privilege and usually saves return state on the user stack. A system call executes a controlled CPU entry instruction, preserves resumable user state, elevates to kernel mode, and enters a fixed kernel entry point for validation and dispatch.",
   "due_at": "2026-12-11T06:27:51Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T06:27:51Z"
  },
  {
   "id": "card-0d489c9a11",
   "target": "os.foundations.system-calls",
   "front": "How do a system call, an exception, and a hardware interrupt differ by origin and timing?",
   "back": "System call: the current instruction deliberately requests a kernel service; synchronous. Exception: the current instruction causes a condition needing attention; synchronous. Hardware interrupt: a device or timer signals independently; asynchronous with the current instruction stream.",
   "due_at": "2026-12-11T06:35:11Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T06:35:11Z"
  },
  {
   "id": "card-21ec0cc50a",
   "target": "os.foundations.system-calls",
   "front": "Why can batching many small write() calls improve performance, and why is the speedup not necessarily proportional to the reduction in calls?",
   "back": "Batching reduces repeated user↔kernel transitions, state preservation, dispatch, and validation. Actual I/O, caching, buffering, data copying, blocking, and device costs remain, so total speedup is workload-dependent rather than automatically proportional.",
   "due_at": "2026-12-11T06:51:55Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T06:51:55Z"
  },
  {
   "id": "card-9f9af9cd47",
   "target": "cn.foundations.models",
   "front": "Name the 7 OSI layers, bottom-up.",
   "back": "Physical, Data Link, Network, Transport, Session, Presentation, Application. (Top-down mnemonic: Please Do Not Throw Sausage Pizza Away.)",
   "due_at": "2026-12-11T11:01:10Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T11:01:10Z"
  },
  {
   "id": "card-1caa231fd3",
   "target": "cn.foundations.models",
   "front": "Which OSI layers collapse into the TCP/IP application layer?",
   "back": "Session, Presentation and Application (5, 6, 7). TCP/IP has no separate session or presentation layer; those concerns are handled by application protocols and libraries such as TLS.",
   "due_at": "2026-12-11T11:01:10Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T11:01:10Z"
  },
  {
   "id": "card-f9cf18fcc3",
   "target": "cn.foundations.models",
   "front": "OSI model vs TCP/IP model: what distinguishes them?",
   "back": "OSI = 7-layer reference model, protocol-independent, used as the vocabulary for describing responsibilities and failures. TCP/IP = 4- or 5-layer implementation model describing the stack the Internet actually runs. OSI won the vocabulary; TCP/IP won deployment.",
   "due_at": "2026-12-11T11:01:10Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T11:01:10Z"
  },
  {
   "id": "card-5754accb71",
   "target": "cn.foundations.models",
   "front": "What question does the network layer answer, and what does the transport layer answer?",
   "back": "Network: which machine (IP address). Transport: which process on that machine (port number).",
   "due_at": "2026-12-11T11:01:10Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T11:01:10Z"
  },
  {
   "id": "card-d44cc1bc99",
   "target": "cn.foundations.models",
   "front": "How does the scope of delivery differ between the data link layer and the network layer?",
   "back": "Data link: delivery across one link/hop using MAC addresses, with framing and error detection. Network: delivery across many networks using IP addresses and routing. A router rebuilds the link frame at every hop while the IP packet survives.",
   "due_at": "2026-12-11T11:01:10Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-11T11:01:10Z"
  },
  {
   "id": "card-67a50d8653",
   "target": "db.foundations.relational",
   "front": "Relational term for a row / column / header definition?",
   "back": "Tuple / attribute / relation schema",
   "due_at": "2026-12-12T05:46:13Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T05:46:13Z"
  },
  {
   "id": "card-ec160bb6c4",
   "target": "db.foundations.relational",
   "front": "How do you find rows where a column is missing (NULL) in SQL?",
   "back": "WHERE col IS NULL (not = NULL, because NULL is unknown and comparisons with it are UNKNOWN)",
   "due_at": "2026-12-12T06:07:56Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T06:07:56Z"
  },
  {
   "id": "card-99480a22c6",
   "target": "db.foundations.relational",
   "front": "Terminology (good to know): super key vs candidate key?",
   "back": "Super key: any set of attributes that uniquely identifies a tuple. Candidate key: a minimal super key (remove any attribute and uniqueness breaks).",
   "due_at": "2026-12-12T06:07:56Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T06:07:56Z"
  },
  {
   "id": "card-7de29a98a8",
   "target": "db.foundations.relational",
   "front": "Terminology (good to know): degree vs cardinality of a relation?",
   "back": "Degree = number of attributes (columns). Cardinality = number of tuples (rows).",
   "due_at": "2026-12-12T06:07:56Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T06:07:56Z"
  },
  {
   "id": "card-685bbbfa39",
   "target": "oop.foundations.encapsulation",
   "front": "What is encapsulation?",
   "back": "Bundling state with the behaviour that maintains it, and exposing only that behaviour. In simple words: keep the data private and let the class's own methods be the only way to read or change it, so the rules live in one place.",
   "due_at": "2026-12-12T17:32:30Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T17:32:30Z"
  },
  {
   "id": "card-a120058cbd",
   "target": "oop.foundations.encapsulation",
   "front": "What is an invariant in OOP, and who is responsible for keeping it?",
   "back": "A condition that must hold for every object at every observable point (e.g. balance >= 0). The class that owns the state enforces it, inside its own methods, so no caller can break it.",
   "due_at": "2026-12-12T17:32:30Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T17:32:30Z"
  },
  {
   "id": "card-74a679c292",
   "target": "oop.foundations.encapsulation",
   "front": "What are Java's four access levels and who can see each?",
   "back": "| Modifier | Same class | Same package | Subclass in another package | Everywhere |\n|---|---|---|---|---|\n| private | yes | no | no | no |\n| (none) package-private | yes | yes | no | no |\n| protected | yes | yes | yes | no |\n| public | yes | yes | yes | yes |\n\nFields default to private; protected exists for subclasses, not convenience.",
   "due_at": "2026-12-12T17:38:34Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T17:38:34Z"
  },
  {
   "id": "card-032cc99b1b",
   "target": "oop.foundations.encapsulation",
   "front": "Terminology (good to know): What is package-private access in Java?",
   "back": "Access with no modifier written: the member is visible to every class in the same package and to nothing outside it.",
   "due_at": "2026-12-12T17:38:34Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T17:38:34Z"
  },
  {
   "id": "card-d337af8d1f",
   "target": "oop.foundations.encapsulation",
   "front": "Does a getter break encapsulation? When?",
   "back": "Only when it returns a reference to mutable internal state (List, Date, a mutable object): the caller can then change private fields through it. Fix: return an unmodifiable view or a copy. Returning a primitive or an immutable object is safe.",
   "due_at": "2026-12-12T17:44:58Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-12T17:44:58Z"
  },
  {
   "id": "card-092593bb9b",
   "target": "oop.foundations.abstraction",
   "front": "Encapsulation vs abstraction - one line each",
   "back": "Encapsulation: hide and protect internal state; all mutation goes through methods that enforce invariants. Abstraction: expose only the essential behaviour, in the caller's terms, leaving out how. Independent axes.",
   "due_at": "2026-12-13T05:42:44Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T05:42:44Z"
  },
  {
   "id": "card-5d8228341f",
   "target": "oop.foundations.abstraction",
   "front": "What must an abstraction never hide?",
   "back": "The contract: that an operation can fail and how it reports failure (named exception or boolean), plus its preconditions. Hide how and why, not what is guaranteed.",
   "due_at": "2026-12-13T05:42:44Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T05:42:44Z"
  },
  {
   "id": "card-aa5db62c0d",
   "target": "oop.foundations.abstraction",
   "front": "What makes a public method a leaky abstraction?",
   "back": "Its signature exposes the implementation mechanism (Connection, ResultSet, SQL strings, file handles, internal arrays) or returns internal storage, so callers end up depending on how the class is built.",
   "due_at": "2026-12-13T05:42:45Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T05:42:45Z"
  },
  {
   "id": "card-b1e0545750",
   "target": "oop.foundations.abstraction",
   "front": "Terminology (good to know): leaky abstraction",
   "back": "An abstraction whose interface exposes details of its implementation, so callers depend on those details. Example: a repository with a public runQuery(String sql).",
   "due_at": "2026-12-13T05:42:45Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T05:42:45Z"
  },
  {
   "id": "card-cabffd1a5f",
   "target": "oop.foundations.abstraction",
   "front": "Should rotateFile() be public, protected, or private in a logger?",
   "back": "Private. When to rotate is internal policy (size or date threshold) configured at construction (maxBytes). If an operator must force it, expose a domain-level operation such as flush() or close(), not the mechanism.",
   "due_at": "2026-12-13T06:00:13Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T06:00:13Z"
  },
  {
   "id": "card-98f389810c",
   "target": "oop.foundations.abstraction",
   "front": "getBytesWritten() vs a record count - which belongs in a logger's interface, and why?",
   "back": "Record count. Bytes measure the file mechanism; the number of records written survives moving to a network log service. If no caller needs either, expose neither.",
   "due_at": "2026-12-13T06:00:13Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T06:00:13Z"
  },
  {
   "id": "card-45eb5f04b7",
   "target": "oop.foundations.abstraction",
   "front": "Terminology (good to know): fragile base class",
   "back": "A superclass whose internal details subclasses depend on (through protected fields or methods), so changing the superclass breaks subclasses you never wrote.",
   "due_at": "2026-12-13T06:00:13Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T06:00:13Z"
  },
  {
   "id": "card-cb9a1175d8",
   "target": "oop.foundations.abstraction",
   "front": "Where do retries belong in OrderService.placeOrder, and what does the contract need?",
   "back": "Inside the class, so callers must not retry again; the interface must state how final failure is reported (e.g. throws OrderPlacementException). Retries require an idempotency key (the order id) so a redelivered order is placed exactly once.",
   "due_at": "2026-12-13T06:13:14Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-13T06:13:14Z"
  },
  {
   "id": "card-63b78e29a9",
   "target": "os.processes.states",
   "front": "What is the difference between ready and blocked?",
   "back": "Ready can execute but needs a CPU; blocked cannot execute until a required event occurs, after which it becomes ready.",
   "due_at": "2026-12-15T04:33:46Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-15T04:33:46Z"
  },
  {
   "id": "card-4682bd96e0",
   "target": "os.processes.states",
   "front": "What saved CPU context does a PCB need so a process can resume?",
   "back": "At minimum, the program counter, CPU register values, and stack pointer, alongside the process's memory/address-space information.",
   "due_at": "2026-12-15T04:33:46Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-15T04:33:46Z"
  },
  {
   "id": "card-baf7a64dd5",
   "target": "os.processes.states",
   "front": "What is the difference between a program and a process?",
   "back": "A program is passive executable code; a process is an active instance with execution state and OS-managed resources. One program can have multiple processes.",
   "due_at": "2026-12-15T05:00:09Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-15T05:00:09Z"
  },
  {
   "id": "card-3dede221c4",
   "target": "os.processes.threads",
   "front": "What is shared vs private across threads in one process?",
   "back": "Shared: address space (code, globals, heap), open file descriptors, PID. Private: stack (locals, call frames), registers (PC, SP), thread ID.",
   "due_at": "2026-12-15T16:22:04Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-15T16:22:04Z"
  },
  {
   "id": "card-c57251d6c4",
   "target": "os.processes.threads",
   "front": "Why do threads in one process lack failure isolation, while processes have it?",
   "back": "Threads share one address space; a segfault or heap corruption in one thread can terminate the whole process. Separate processes have separate address spaces, so a crash kills only that process.",
   "due_at": "2026-12-15T16:31:12Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-15T16:31:12Z"
  },
  {
   "id": "card-72a945ee42",
   "target": "os.processes.context",
   "front": "What extra work does a process context switch do beyond a same-process thread switch, and what costs does it create?",
   "back": "Loads the new process's page-table base register (e.g. CR3) into the MMU; old TLB entries become invalid (flush or address-space tag), causing TLB misses/refills and cold caches. Page tables themselves stay in RAM.",
   "due_at": "2026-12-16T05:42:57Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-16T05:42:57Z"
  },
  {
   "id": "card-9622665ed9",
   "target": "os.processes.context",
   "front": "What is a scheduler quantum (time slice)?",
   "back": "The maximum continuous CPU time a runnable thread gets before the timer interrupt forces the scheduler to reconsider. A thread can leave earlier by blocking, yielding, or finishing. Typical values: 1–100 ms. Shorter = more responsive but more switch overhead.",
   "due_at": "2026-12-16T05:55:30Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-16T05:55:30Z"
  },
  {
   "id": "card-d0c69448e7",
   "target": "os.processes.ipc",
   "front": "What does read() do on an empty pipe when (a) a write end is still open, (b) all write ends are closed?",
   "back": "(a) It blocks: the process enters the Blocked state until data arrives. (b) It returns 0, which is how EOF is signalled.",
   "due_at": "2026-12-16T17:20:29Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-16T17:20:29Z"
  },
  {
   "id": "card-a4cae7650c",
   "target": "os.processes.ipc",
   "front": "Why can one read(fd, buf, 8) on a pipe return only 4 bytes?",
   "back": "A pipe read returns as soon as any data is available; it does not wait to fill the buffer. That is a short read. A write of up to PIPE_BUF (4096 B on Linux) is atomic, so a 4-byte write cannot arrive split.",
   "due_at": "2026-12-16T17:20:29Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-16T17:20:29Z"
  },
  {
   "id": "card-66a3e24507",
   "target": "os.processes.ipc",
   "front": "Does a pipe preserve message boundaries? How do you get them back?",
   "back": "No. A pipe is an ordered byte stream; separate write() calls may merge or split across reads. The sender must frame messages (length prefix, delimiter, or fixed-size records), or use a message queue, which preserves boundaries.",
   "due_at": "2026-12-16T17:20:29Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-16T17:20:29Z"
  },
  {
   "id": "card-5f3288b02a",
   "target": "os.processes.ipc",
   "front": "Terminology (good to know): anonymous pipe vs named pipe (FIFO)",
   "back": "Anonymous pipe: created with pipe() before fork(), so only related processes can share it. Named pipe (FIFO): has a filesystem path created by mkfifo(), so unrelated processes can open it.",
   "due_at": "2026-12-16T17:20:30Z",
   "interval_days": 0,
   "streak": 0,
   "created_at": "2026-12-16T17:20:30Z"
  }
 ],
 "mastery": {
  "db.foundations.purpose": {
   "mastery": 3.0,
   "confidence": 0.4866,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-09T13:41:45Z",
   "recall_streak": 2,
   "lapses": 0
  },
  "db.foundations.relational": {
   "mastery": 2.6392,
   "confidence": 0.8111,
   "last_score": 3.5,
   "last_assessed_at": "2026-12-12T06:07:55Z",
   "recall_streak": 1,
   "lapses": 1
  },
  "db.foundations.architecture": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.modeling.er": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.modeling.constraints": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.modeling.normalization": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.modeling.bcnf": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.sql.select": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.sql.aggregates": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.sql.joins": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.sql.subqueries": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.sql.window": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.sql.dml": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.indexes.purpose": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.indexes.btree": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.indexes.explain": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.transactions.acid": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.transactions.isolation": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.transactions.concurrency": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.transactions.recovery": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "db.transactions.distributed": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.foundations.objects": {
   "mastery": 3.16,
   "confidence": 0.6321,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-09T18:33:38Z",
   "recall_streak": 3,
   "lapses": 0
  },
  "oop.foundations.encapsulation": {
   "mastery": 2.5762,
   "confidence": 0.8647,
   "last_score": 2.5,
   "last_assessed_at": "2026-12-12T18:01:59Z",
   "recall_streak": 6,
   "lapses": 0
  },
  "oop.foundations.abstraction": {
   "mastery": 3.344,
   "confidence": 0.7364,
   "last_score": 4.0,
   "last_assessed_at": "2026-12-13T06:13:14Z",
   "recall_streak": 4,
   "lapses": 0
  },
  "oop.relationships.inheritance": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.relationships.composition": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.relationships.polymorphism": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.java.constructors": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.java.overriding": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.java.interfaces": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.java.keywords": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.java.contracts": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.java.exceptions": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.design.solid": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.design.uml": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.design.lld": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.design.patterns": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.design.generics": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.design.concurrent": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.foundations.role": {
   "mastery": 2.4192,
   "confidence": 0.8111,
   "last_score": 2.0,
   "last_assessed_at": "2026-12-10T06:45:47Z",
   "recall_streak": 5,
   "lapses": 0
  },
  "os.foundations.system-calls": {
   "mastery": 2.2,
   "confidence": 0.8647,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-11T06:51:49Z",
   "recall_streak": 6,
   "lapses": 0
  },
  "os.foundations.virtualization": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.processes.states": {
   "mastery": 2.2,
   "confidence": 0.6321,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-15T05:00:09Z",
   "recall_streak": 3,
   "lapses": 0
  },
  "os.processes.threads": {
   "mastery": 2.26,
   "confidence": 0.6321,
   "last_score": 2.5,
   "last_assessed_at": "2026-12-15T16:36:23Z",
   "recall_streak": 3,
   "lapses": 0
  },
  "os.processes.context": {
   "mastery": 2.84,
   "confidence": 0.6321,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-16T06:08:31Z",
   "recall_streak": 3,
   "lapses": 0
  },
  "os.processes.ipc": {
   "mastery": 2.9181,
   "confidence": 0.8647,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-16T17:43:19Z",
   "recall_streak": 6,
   "lapses": 0
  },
  "os.scheduling.algorithms": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.scheduling.metrics": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.scheduling.mlfq": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.sync.races": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.sync.locks": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.sync.semaphores": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.sync.deadlock": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.sync.bankers": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.memory.allocation": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.memory.paging": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.memory.tlb": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.memory.replacement": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.memory.thrashing": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.storage.files": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.storage.allocation": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "os.storage.journaling": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.foundations.models": {
   "mastery": 1.924,
   "confidence": 0.7364,
   "last_score": 2.5,
   "last_assessed_at": "2026-12-11T11:35:40Z",
   "recall_streak": 3,
   "lapses": 1
  },
  "cn.foundations.devices": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.foundations.encapsulation": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.addressing.mac-arp": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.addressing.ip": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.addressing.subnetting": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.addressing.dhcp-nat": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.transport.tcp-udp": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.transport.handshake": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.transport.reliability": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.transport.flow-congestion": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.application.dns": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.application.http": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.application.tls": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.application.url-journey": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.routing.tables": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.routing.troubleshooting": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.routing.algorithms": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  },
  "cn.routing.bgp": {
   "mastery": 0.0,
   "confidence": 0.0,
   "last_score": null,
   "last_assessed_at": null,
   "recall_streak": 0,
   "lapses": 0
  }
 },
 "policy": {
  "due_soon_days": 1,
  "stale_assessment_days": null,
  "weak_level": 1.5
 }
};
