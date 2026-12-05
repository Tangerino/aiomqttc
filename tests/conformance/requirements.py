"""The normative statements of MQTT 3.1.1 (Appendix B of the specification).

Identifiers are the specification's; the summaries are ours and only say
enough to recognise the statement. The text that counts is the one at
https://docs.oasis-open.org/mqtt/mqtt/v3.1.1/os/mqtt-v3.1.1-os.html

Each entry is (identifier, who it binds, scope, summary):
    who     "client" or "both" (statements that bind only a server are listed
            apart, in SERVER_ONLY: a client suite has nothing to check there)
    scope   "" for what this suite is meant to check, or why it does not:
            "qos2"       QoS 2 delivery, which the clients tested do not offer
            "websocket"  MQTT over WebSocket, not offered either
            "design"     true of any client that runs over TCP and frames
                         strings with a 2-byte length; nothing to observe
            "routing"    cannot be exercised the way the suite is built
"""

SPEC_URL = "https://docs.oasis-open.org/mqtt/mqtt/v3.1.1/os/mqtt-v3.1.1-os.html"

REQUIREMENTS = [
    ("1.5.3-1", "both", "", "UTF-8 strings are well formed, without surrogates"),
    ("1.5.3-2", "both", "", "UTF-8 strings carry no U+0000"),
    ("1.5.3-3", "both", "", "A receiver keeps the sequence EF BB BF in a string"),
    ("2.2.2-1", "both", "", "Reserved fixed header flags have the value listed"),
    ("2.2.2-2", "both", "", "A receiver closes the connection on invalid flags"),
    (
        "2.3.1-1",
        "both",
        "",
        "SUBSCRIBE, UNSUBSCRIBE and QoS>0 PUBLISH carry a non-zero Packet Identifier",
    ),
    (
        "2.3.1-2",
        "client",
        "",
        "A new packet gets a Packet Identifier that is not in use",
    ),
    ("2.3.1-3", "client", "", "A packet sent again keeps its Packet Identifier"),
    ("2.3.1-5", "both", "", "A QoS 0 PUBLISH has no Packet Identifier"),
    (
        "2.3.1-6",
        "both",
        "",
        "PUBACK, PUBREC and PUBREL carry the identifier of their PUBLISH",
    ),
    ("3.1.0-1", "client", "", "The first packet on a connection is CONNECT"),
    ("3.1.2-3", "both", "", "The reserved CONNECT flag is zero"),
    (
        "3.1.2-6",
        "both",
        "",
        "CleanSession 1 discards the previous session and its state",
    ),
    (
        "3.1.2-9",
        "client",
        "",
        "Will Flag 1: Will Topic and Will Message are in the payload",
    ),
    (
        "3.1.2-11",
        "client",
        "",
        "Will Flag 0: Will QoS and Will Retain are zero, no will in the payload",
    ),
    ("3.1.2-13", "client", "", "Will Flag 0: Will QoS is 0"),
    ("3.1.2-14", "client", "", "Will Flag 1: Will QoS is not 3"),
    ("3.1.2-15", "client", "", "Will Flag 0: Will Retain is 0"),
    ("3.1.2-18", "client", "", "User Name Flag 0: no user name in the payload"),
    ("3.1.2-19", "client", "", "User Name Flag 1: a user name is in the payload"),
    ("3.1.2-20", "client", "", "Password Flag 0: no password in the payload"),
    ("3.1.2-21", "client", "", "Password Flag 1: a password is in the payload"),
    ("3.1.2-22", "client", "", "User Name Flag 0: Password Flag is 0"),
    (
        "3.1.2-23",
        "client",
        "",
        "No longer than Keep Alive between packets; PINGREQ when idle",
    ),
    (
        "3.1.3-1",
        "client",
        "",
        "CONNECT payload order: ClientId, Will Topic, Will Message, User Name, Password",
    ),
    (
        "3.1.3-2",
        "both",
        "",
        "The ClientId identifies the session state held by client and server",
    ),
    ("3.1.3-3", "client", "", "The ClientId is present and is the first payload field"),
    ("3.1.3-4", "client", "", "The ClientId is a UTF-8 string"),
    ("3.1.3-7", "client", "routing", "An empty ClientId goes with CleanSession 1"),
    ("3.1.3-10", "client", "", "The Will Topic is a UTF-8 string"),
    ("3.1.3-11", "client", "", "The User Name is a UTF-8 string"),
    ("3.3.1-1", "both", "", "DUP is 1 on a PUBLISH that is delivered again"),
    ("3.3.1-2", "both", "", "DUP is 0 on every QoS 0 PUBLISH"),
    (
        "3.3.1-4",
        "both",
        "",
        "A PUBLISH never has both QoS bits set; a receiver closes on one",
    ),
    (
        "3.3.2-1",
        "both",
        "",
        "The Topic Name is the first PUBLISH field and a UTF-8 string",
    ),
    ("3.3.2-2", "both", "", "The Topic Name of a PUBLISH has no wildcards"),
    ("3.3.4-1", "both", "", "A PUBLISH is answered as its QoS demands"),
    ("3.6.1-1", "both", "qos2", "PUBREL fixed header flags are 0010"),
    ("3.8.1-1", "both", "", "SUBSCRIBE fixed header flags are 0010"),
    ("3.8.3-1", "client", "", "Topic Filters in a SUBSCRIBE are UTF-8 strings"),
    ("3.8.3-3", "client", "", "A SUBSCRIBE has at least one Topic Filter and QoS pair"),
    ("3.8.3-4", "both", "", "The requested QoS byte is 0, 1 or 2, reserved bits zero"),
    ("3.10.1-1", "both", "", "UNSUBSCRIBE fixed header flags are 0010"),
    ("3.10.3-1", "client", "", "Topic Filters in an UNSUBSCRIBE are UTF-8 strings"),
    ("3.10.3-2", "client", "", "An UNSUBSCRIBE has at least one Topic Filter"),
    ("3.14.4-1", "client", "", "After DISCONNECT the client closes the connection"),
    ("3.14.4-2", "client", "", "After DISCONNECT the client sends nothing more"),
    ("4.1.0-1", "both", "", "Session state is kept for the whole session"),
    ("4.1.0-2", "both", "", "A session lasts at least as long as its connection"),
    ("4.3.1-1", "both", "", "QoS 0 sender: PUBLISH with QoS 0 and DUP 0"),
    (
        "4.3.2-1",
        "both",
        "",
        "QoS 1 sender: unused identifier, DUP 0 first, unacknowledged until PUBACK",
    ),
    (
        "4.3.2-2",
        "both",
        "",
        "QoS 1 receiver: PUBACK with the identifier of the PUBLISH",
    ),
    ("4.3.3-1", "both", "qos2", "QoS 2 sender flow"),
    ("4.3.3-2", "both", "qos2", "QoS 2 receiver flow"),
    (
        "4.4.0-1",
        "both",
        "",
        "Reconnecting with CleanSession 0 sends unacknowledged PUBLISH again, same identifiers",
    ),
    (
        "4.5.0-2",
        "client",
        "",
        "Every PUBLISH received is acknowledged, processed or not",
    ),
    ("4.6.0-1", "both", "", "PUBLISH packets are sent again in their original order"),
    (
        "4.6.0-2",
        "client",
        "",
        "PUBACKs go out in the order the PUBLISH packets came in",
    ),
    (
        "4.6.0-3",
        "client",
        "qos2",
        "PUBRECs go out in the order the PUBLISH packets came in",
    ),
    ("4.6.0-4", "client", "qos2", "PUBRELs go out in the order the PUBRECs came in"),
    ("4.7.1-1", "both", "", "Wildcards are for Topic Filters, never for a Topic Name"),
    ("4.7.1-2", "both", "", "# stands alone or after a /, and is the last character"),
    ("4.7.1-3", "both", "", "+ fills a whole level of the filter"),
    (
        "4.7.3-1",
        "both",
        "",
        "Topic Names and Topic Filters have at least one character",
    ),
    ("4.7.3-2", "both", "", "Topic Names and Topic Filters have no U+0000"),
    ("4.7.3-3", "both", "design", "Topic Names and Topic Filters fit in 65535 bytes"),
    ("4.8.0-1", "both", "", "A protocol violation closes the connection it came in on"),
    (
        "4.8.0-2",
        "both",
        "",
        "A transient error while processing a packet closes the connection",
    ),
    ("6.0.0-1", "both", "websocket", "MQTT packets travel in binary WebSocket frames"),
    ("6.0.0-2", "both", "websocket", "Packets need not be aligned to WebSocket frames"),
    ("6.0.0-3", "client", "websocket", "The client offers the sub-protocol mqtt"),
    ("7.0.0-2", "both", "design", "No extension is needed to interoperate"),
    (
        "7.1.2-1",
        "client",
        "design",
        "The transport is an ordered, lossless byte stream",
    ),
]

SERVER_ONLY = (
    "2.3.1-4 2.3.1-7 3.1.0-2 3.1.2-1 3.1.2-2 3.1.2-4 3.1.2-5 3.1.2-8 3.1.2-10 "
    "3.1.2-12 3.1.2-16 3.1.2-17 3.1.2-24 3.1.3-5 3.1.3-6 3.1.3-8 3.1.3-9 "
    "3.1.4-1 3.1.4-2 3.1.4-3 3.1.4-4 3.1.4-5 3.2.0-1 3.2.2-1 3.2.2-2 3.2.2-3 "
    "3.2.2-4 3.2.2-5 3.2.2-6 3.3.1-3 3.3.1-5 3.3.1-6 3.3.1-7 3.3.1-8 3.3.1-9 "
    "3.3.1-10 3.3.1-11 3.3.1-12 3.3.2-3 3.3.5-1 3.3.5-2 3.8.3-2 3.8.4-1 "
    "3.8.4-2 3.8.4-3 3.8.4-4 3.8.4-5 3.8.4-6 3.9.3-1 3.9.3-2 3.10.4-1 "
    "3.10.4-2 3.10.4-3 3.10.4-4 3.10.4-5 3.10.4-6 3.12.4-1 3.14.1-1 3.14.4-3 "
    "4.5.0-1 4.6.0-5 4.6.0-6 4.7.2-1 4.7.3-4 6.0.0-4 7.0.0-1 7.1.1-1"
).split()

SCOPES = {
    "qos2": "QoS 2 is not offered",
    "websocket": "WebSocket transport is not offered",
    "design": "holds by construction, nothing to observe",
    "routing": "the suite tells scenarios apart by ClientId, so it cannot be empty",
}
