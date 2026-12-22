# UFW Firewall Rules (Phase 3 Hardening)

Default policy on both VMs: `deny incoming`, `allow outgoing`, `disabled (routed)`.

## VM1 - `bsai25019-web` (`192.168.19.10`)

| Port / Proto | Source | Purpose |
| --- | --- | --- |
| 22/tcp | Anywhere | SSH administration |
| 80/tcp | Anywhere | HTTP (301 redirect to HTTPS) |
| 443/tcp | Anywhere | HTTPS (Nginx reverse proxy & WebSockets) |

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp comment 'SSH'
sudo ufw allow 80/tcp comment 'HTTP redirect to HTTPS'
sudo ufw allow 443/tcp comment 'HTTPS'
sudo ufw --force enable
```

## VM2 - `bsai25019-api` (`192.168.19.20`)

| Port / Proto | Source | Purpose |
| --- | --- | --- |
| 22/tcp | Anywhere | SSH administration |
| 8000/tcp | `192.168.19.10` only | Gunicorn FastAPI backend (VM1 Nginx only) |

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp comment 'SSH'
sudo ufw allow from 192.168.19.10 to any port 8000 proto tcp comment 'Gunicorn API from VM1 Nginx only'
sudo ufw --force enable
```
