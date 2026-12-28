"""Optional UDP output never shares a socket with required inbound telemetry."""
import errno
import socket


class DatagramSender:
    """Best-effort visualization output, including an absent/restarting viewer.

    Winsock can report an ICMP Port Unreachable from an earlier send as
    WSAECONNRESET/WSAECONNREFUSED. Those errors apply to optional output only;
    other socket errors still propagate to the session supervisor.
    """
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def sendto(self, packet, destination):
        try:
            return self.sock.sendto(packet, destination)
        except OSError as exc:
            if (getattr(exc, "winerror", None) in (10054, 10061)
                    or exc.errno in (errno.ECONNRESET, errno.ECONNREFUSED)):
                return 0
            raise

    def close(self):
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
