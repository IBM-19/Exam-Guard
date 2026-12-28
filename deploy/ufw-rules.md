# UFW Firewall Rules (Phase 3 Hardening)

Use the VirtualBox consoles. Before enabling UFW, record the baseline from the host
and inspect `sudo ufw show added` on each VM. Remove any previous broad SSH
allowance (for example, `sudo ufw delete allow 22/tcp` if present). A narrower
allow rule alone will leave the old allowance active. Check for broad IPv6 and
OpenSSH profile rules too. Never allow PostgreSQL or the alert daemon externally.

Run this on the host before and after enabling UFW and retain both outputs.

```bash
nmap -Pn -p 22,80,443,8000,5432 192.168.19.10 192.168.19.20
```

## VM1 - `bsai25019-web` (`192.168.19.10`)

| Port / Proto | Source | Purpose |
| --- | --- | --- |
| 22/tcp | `192.168.19.1` only | SSH administration |
| 80/tcp | Anywhere | HTTP (301 redirect to HTTPS) |
| 443/tcp | Anywhere | HTTPS (Nginx reverse proxy & WebSockets) |

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.19.1 to any port 22 proto tcp
sudo ufw allow 80/tcp comment 'HTTP redirect to HTTPS'
sudo ufw allow 443/tcp comment 'HTTPS'
sudo ufw enable
sudo ufw status verbose
sudo ufw status numbered
```

## VM2 - `bsai25019-api` (`192.168.19.20`)

| Port / Proto | Source | Purpose |
| --- | --- | --- |
| 22/tcp | `192.168.19.1` only | SSH administration |
| 8000/tcp | `192.168.19.10` only | Gunicorn FastAPI backend (VM1 Nginx only) |

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.19.1 to any port 22 proto tcp
sudo ufw allow from 192.168.19.10 to any port 8000 proto tcp comment 'Gunicorn API from VM1 Nginx only'
sudo ufw enable
sudo ufw status verbose
sudo ufw status numbered
```

## Block 1 verification on 28 December 2026

The initial scan found VM1 serving HTTP with UFW inactive. VM2 already had UFW
enabled and filtered 8000 and 5432 from the host. Its original SSH allowance
covered every source. The baseline therefore predates the SSH restriction on
VM2 but does not show VM2 with UFW disabled.

| Source | Destination | Expected | Observed |
| --- | --- | --- | --- |
| Host | VM1 TCP 443 | Allowed | HTTPS health returned 200 with database available |
| Host | VM2 TCP 8000 | Blocked | Direct request to /api/v1/auth/me timed out |
| VM1 | VM2 TCP 8000 | Allowed | TCP connection succeeded |
| Host | VM2 TCP 5432 | Blocked | Filtered |
| VM1 | VM2 TCP 5432 | Blocked | Connection timed out |
| VM2 | localhost TCP 5432 | Allowed | pg_isready accepted connections |
| Host | VM1 TCP 8080 | Blocked | Filtered |

Through VM1, the same unauthenticated /api/v1/auth/me request returned HTTP
401. A signed-in student received 403 on POST /api/v1/exams. Both responses
came from the application. The direct connection to VM2 timed out before an
HTTP response could be returned.
