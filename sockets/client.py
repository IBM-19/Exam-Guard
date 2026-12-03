import socket
import sys

ip = sys.argv[1]
msg = sys.argv[2] if len(sys.argv) > 2 else ""
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
try:
    s.connect((ip, 9000))
    print(s.recv(1024).decode())
    if msg:
        s.sendall(msg.encode())
except ConnectionRefusedError:
    print("Connection refused")
except OSError as e:
    print("error", e)
s.close()