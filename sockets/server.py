import socket
import sys
from datetime import datetime

host = sys.argv[1] if len(sys.argv) > 1 else "0.0.0.0"
port = 9000

s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind((host, port))
s.listen(5)
print("listening on", host, port)

while True:
    c, a = s.accept()
    cip = a[0]
    sip = c.getsockname()[0]
    kind = "LOCAL" if cip == sip or cip.startswith("127.") else "REMOTE"
    print("client", cip + ":" + str(a[1]), kind)
    c.settimeout(2)
    try:
        d = c.recv(1024).decode().strip()
    except OSError:
        d = ""
    if d.startswith("ALERT"):
        print("[ExamGuard ALERT]", datetime.now().strftime("%H:%M:%S"), d)
    elif d:
        print("message:", d)
    c.sendall(kind.encode())
    c.close()