window.FLASHCARDS_DATA = {
 "schema_version": 1,
 "generated_at": "2026-12-18T19:07:36Z",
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
 "cards": [],
 "mastery": {
  "db.foundations.purpose": {
   "mastery": 1.5525,
   "confidence": 0.0,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-09T13:41:45Z",
   "recall_streak": 0,
   "lapses": 0
  },
  "db.foundations.relational": {
   "mastery": 1.3399,
   "confidence": 0.0,
   "last_score": 3.5,
   "last_assessed_at": "2026-12-12T06:07:55Z",
   "recall_streak": 0,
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
   "mastery": 1.6048,
   "confidence": 0.0,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-09T18:33:38Z",
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.foundations.encapsulation": {
   "mastery": 1.3407,
   "confidence": 0.0,
   "last_score": 2.5,
   "last_assessed_at": "2026-12-12T18:01:59Z",
   "recall_streak": 0,
   "lapses": 0
  },
  "oop.foundations.abstraction": {
   "mastery": 1.604,
   "confidence": 0.0,
   "last_score": 4.0,
   "last_assessed_at": "2026-12-13T06:13:14Z",
   "recall_streak": 0,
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
   "mastery": 1.0881,
   "confidence": 0.0,
   "last_score": 2.0,
   "last_assessed_at": "2026-12-10T06:45:47Z",
   "recall_streak": 0,
   "lapses": 0
  },
  "os.foundations.system-calls": {
   "mastery": 1.0534,
   "confidence": 0.0,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-11T06:51:49Z",
   "recall_streak": 0,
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
   "mastery": 1.0591,
   "confidence": 0.0,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-15T05:00:09Z",
   "recall_streak": 0,
   "lapses": 0
  },
  "os.processes.threads": {
   "mastery": 1.0875,
   "confidence": 0.0,
   "last_score": 2.5,
   "last_assessed_at": "2026-12-15T16:36:23Z",
   "recall_streak": 0,
   "lapses": 0
  },
  "os.processes.context": {
   "mastery": 1.5357,
   "confidence": 0.0,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-16T06:08:31Z",
   "recall_streak": 0,
   "lapses": 0
  },
  "os.processes.ipc": {
   "mastery": 1.5449,
   "confidence": 0.0,
   "last_score": 3.0,
   "last_assessed_at": "2026-12-16T17:43:19Z",
   "recall_streak": 0,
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
   "mastery": 1.1789,
   "confidence": 0.0581,
   "last_score": 2.0,
   "last_assessed_at": "2026-12-18T18:39:59Z",
   "recall_streak": 0,
   "lapses": 4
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
