import socket
import sys

ip = sys.argv[1]
msg = sys.argv[2] if len(sys.argv) > 2 else "hello from client"
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
try:
    s.connect((ip, 9000))
    s.sendall(msg.encode())
    print(s.recv(1024).decode())
except ConnectionRefusedError:
    print("Connection refused")
except OSError as e:
    print("error", e)
s.close()