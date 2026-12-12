# ExamGuard Phase 2 deployment

Lab network: 192.168.XX.0/24, host-only, no gateway. Replace XX with the last two digits of Partner A's roll number.

| Host | Name | IP |
|---|---|---|
| Laptop | host | 192.168.XX.1 |
| VM1 | ROLLNO-web | 192.168.XX.10 |
| VM2 | ROLLNO-api | 192.168.XX.20 |

## Netplan (both VMs)

Find the host-only interface name with `ip link`, then edit `/etc/netplan/*.yaml`. Use .10 on VM1 and .20 on VM2. No gateway.

```yaml
network:
  version: 2
  ethernets:
    enp0s8:
      dhcp4: false
      addresses: [192.168.XX.10/24]
```

Apply with `sudo netplan apply`, then check `ip addr`, `ip route`, `ip neigh` and ping both ways.

## VM1: name resolution and Nginx

Add this line to `/etc/hosts`:

```
192.168.XX.20 api.lab.local
```

```
sudo apt install nginx
sudo cp deploy/nginx-lab.conf /etc/nginx/sites-available/lab
sudo ln -s /etc/nginx/sites-available/lab /etc/nginx/sites-enabled/lab
sudo rm /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx
```

Copy the frontend build from the laptop:

```
scp -r frontend/dist/* USER@192.168.XX.10:/tmp/app/
sudo mkdir -p /var/www/app
sudo rm -rf /var/www/app/*
sudo cp -r /tmp/app/* /var/www/app/
```

## VM2: database

In `postgresql.conf`:

```
listen_addresses = 'localhost'
```

In `pg_hba.conf`:

```
host examguard_db examguard 127.0.0.1/32 scram-sha-256
```

## VM2: backend

`.env` on VM2:

```
DATABASE_URL=postgresql+psycopg2://examguard:PASSWORD@127.0.0.1:5432/examguard_db
JWT_SECRET=...
FERNET_KEY=...
SERVER_IP=192.168.XX.20
TRUSTED_PROXY=192.168.XX.10
COOKIE_SECURE=false
```

```
sudo cp deploy/examguard-sock.service /etc/systemd/system/
sudo cp deploy/examguard-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now examguard-sock examguard-api
```

## Checks

```
sudo ss -tulnp
curl http://192.168.XX.10/api/v1/health
curl http://192.168.XX.10/api/v1/whoami
```

Expected: FastAPI on 192.168.XX.20:8000, PostgreSQL on 127.0.0.1:5432, socket daemon on 127.0.0.1:9000, Nginx on 0.0.0.0:80. The whoami reply shows peer_ip 192.168.XX.10 and x_real_ip 192.168.XX.1.

## Reboot test

```
sudo reboot
systemctl status examguard-api examguard-sock postgresql nginx
```
