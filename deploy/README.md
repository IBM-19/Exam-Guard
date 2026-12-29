# ExamGuard Phase 3 deployment

## Block 2 verification and handoff

See the [student and examiner API contract](../docs/block2-proctoring.md)
for the state transitions, JSON examples, media requests, lab results and
checks to repeat after the frontend merge.

Run from the repository root in the API virtual environment. Install the
models first using the steps below. Keep the TCP daemon on loopback and
use the FastAPI test client dependency for the test suite.

```sh
python -m deploy.download_proctor_models --check
python -m unittest backend.test_registration backend.test_proctor_ai backend.test_proctor_policy backend.test_proctor_recorder backend.test_proctor_routes backend.test_proctor_admin deploy.test_proctor_setup
python -m deploy.verify_proctor
python -m deploy.verify_proctor_flow
```

The first verifier processes 40 synthetic JPEGs after three warmups and
decodes a full VP8 replay in a temporary folder. The second needs a running
`examguard-sock` daemon on `127.0.0.1:9000` and a recent `websockets` client
with the synchronous API and `proxy` option. It runs an isolated API on a
random loopback port, creates temporary SQLite accounts and an exam, sends
synthetic frames, and checks examiner actions and final submission. Expect
one `ALERT TEST` entry in the local TCP daemon. Neither command uses a webcam.
Run each in a fresh process. Check the real HTTPS route separately.

## Block 2 model setup

Run from the project root using the same account and Python environment as the API.
Use Python 3.12 on VM2. From an activated virtual environment on Windows or Linux, run

```sh
python -m pip install -r requirements.txt
python -m deploy.download_proctor_models
python -m deploy.download_proctor_models --check
python -m unittest -v deploy.test_proctor_setup
```

On Linux, `bash deploy/download_proctor_models.sh` runs the same installer. The
first run downloads about 16 MB from Google. Repeating setup reuses valid models
and replaces damaged files only after verifying the replacement. The offline
`--check` verifies file hashes. The tests also process a generated JPEG on the CPU
without a camera or database.

MediaPipe 0.10.31 keeps the headless OpenCV build as the only provider of
`cv2`. Its Windows and Linux packages both contain an internal
`cp39-cp39-linux_x86_64` tag. This causes a platform warning from `pip check`
or `uv pip check` even where the model tests pass. Verify the tests on each host.

The defaults are `private_storage/models` and `private_storage/evidence`.
Override them using `PROCTOR_MODELS_DIR` and `EVIDENCE_DIR` in the environment
or project `.env`. Relative paths start at the repository root. Keep both
directories outside public uploads and exclude them from submission archives
and container builds. Model setup does not capture or delete evidence.

### Private proctor recordings

The API creates one recorder per worker. Keep the single-worker service setting
while buffers and write locks live in process memory. The WebSocket opens one
recording session per attempt. A second connection for the same attempt is
rejected. Encoding runs in a worker thread. Pausing clears the buffer and
disconnecting releases it.
Live Peek returns a JPEG only while a frame is less than two seconds old.

Each flag produces a private `snapshot.jpg` and silent VP8 `replay.webm`
(`video/webm`). The clip covers up to eight seconds, with shorter clips at
startup or after a gap. Only authenticated, authorized handlers should expose
these files. Never mount the evidence directory as static content.

The API sweeps on startup, hourly and before publishing new evidence. The default
retention is seven days. The 500 MiB limit applies to published recording pairs.
The oldest pairs may expire sooner to make room. Leave extra disk space for a
temporary encoding. Treat missing files as expired when displaying past events.
Run `python -m unittest -v backend.test_proctor_recorder` for synthetic tests.

### Supervisor review policy

Use the defaults in `.env.example` for supervisor review. At three strikes the
policy requests review and leaves the exam running. Set `AUTO_LOCK_ON_MAX_STRIKES=true`
to request a lock at the cap. Independently, `INSTANT_LOCK_HIGH_CONF=true` requests
a lock on one phone detection at or above both 75% and the configured threshold,
or on sustained multiple faces. Books still require consecutive detections.
Restart the service after editing settings.

| Observation | Default trigger | Cooldown | Result |
| --- | --- | --- | --- |
| No face | 5 seconds | 15 seconds | Warning and one strike |
| Multiple faces | 3 seconds | 20 seconds | High-priority review and one strike |
| Phone or book | Same object class at least 75% for 2 consecutive frames | 20 seconds per class | Critical review and one strike |
| Head turned | 30° sideways or 25° vertically | 15 seconds | Tip at 1 second, warning and one strike at 5 seconds |
| Hand near ear or mouth | 4 seconds | 25 seconds | Examiner-only note, no strike |
| Brightness below 35 | Immediate tip, review after 9 seconds | 20 seconds | No strike |

Each continuous observation fires once. A new occurrence must satisfy its own
trigger and cooldown. Overlapping rules and flags within two seconds share an
incident ID and at most one strike. A gap of 1.5 seconds or longer breaks
continuity. Timers use server time. At 2.5 frames per second the second frame
arrives about 0.4 seconds after the first.

The API loads one shared analyzer at startup and keeps a separate policy per
attempt. Disconnects break consecutive observations. Cooldowns survive a
reconnect for 60 seconds on the same worker. Strike counts survive API restarts
in `exam_attempts.violation_count`. Supervisor-only notes stay off the student
socket. The text grader loads on the first subjective submission.

Run `python -m unittest -v backend.test_proctor_policy` to test the rules offline.

### Student camera WebSocket

After consent and exam start, open `wss://<web-host>/ws/proctor/{attempt_id}`
on the same origin as the exam page. Use the attempt ID returned by start.
The browser sends its existing login cookie. The API checks the student role,
ownership, bound IP, exam deadline and session expiry, including while idle.
The existing login lasts 30 minutes. A fresh login is needed after expiry.
Keep the trusted proxy, original host and forwarded scheme in the lab setup.

Send binary 320×240 JPEGs at 2–2.5 frames per second, up to 256 KiB each.
The server keeps only the latest waiting frame while processing the current
one. On connection and on an external state change, expect a message like

```json
{"type":"state_sync","status":"IN_PROGRESS","strikes":0,"max_strikes":3,"locked":false}
```

State updates also include `remaining_seconds` from the server. Camera
events keep those fields and add `message`, `priority` and `category`.
The event types are `advisory`, `warning`, `needs_review`, `locked` and
`technical_error`. Use `category` to style `lighting`, `tip`, `technical` and
`behavior` messages. Use the server's strike count. A review can have zero
strikes. Student messages never include private media keys.

| Status | Student behavior |
| --- | --- |
| `IN_PROGRESS` | Send frames and allow answers. |
| `NEEDS_REVIEW` | Keep the socket open and allow answers. The client can stop frames during review without generating camera-loss warnings. |
| `PAUSED_BY_ADMIN` | Keep the socket open, retain typed answers and stop frames. Heartbeats continue. Submission returns HTTP 409. |
| `LOCKED_CHEATING` | Stop frames, freeze the clock and block submission. Keep answers and the socket open. New locks leave the score unset. |
| `SUBMITTED` | Stop streaming and reconnect attempts. Submitted attempts cannot reopen this socket. |

The server checks status every two seconds when idle. Text messages close
the socket with 1003, oversized frames with 1009 and lost authorization with
1008. A rejected handshake can appear as HTTP 403. Unavailable models or
recording failures return a technical message and 1013. Check the session
and attempt before retrying. Avoid repeated retries after submission.

The API rechecks the attempt under a database row lock before saving a flag.
`PROCTOR_*` telemetry stores event details, including an incident ID for
grouping related flags and a private recording key when evidence exists.
For review or lock, the API commits the event before sending a TCP alert
to `127.0.0.1:9000`. The separate `SOCKET_ALERT` log records whether the
daemon acknowledged it. An unreachable daemon leaves the flag intact.

### Examiner controls

API startup adds the `attempt_controls` table through the existing SQLAlchemy
table setup. No existing rows need rewriting. Keep one API worker. Restart it
after deploying these changes and verify the database account can create
the new table. Existing submitted, previously finalized and IP-locked
attempts stay closed.

All routes below require the examiner login cookie. JSON responses use
the existing `data` wrapper. Keep media requests on the same origin.

| Method and path under `/api/v1/admin` | Result |
| --- | --- |
| `GET /proctor-report?exam_id=1` | Attempts with names, status, strike count, remaining time, socket connection and chronological events. Filter by `attempt_id` or page with `offset` and `limit` (default 50, maximum 100). |
| `GET /socket-logs?exam_id=1` | Recent TCP alert records in ascending order. Pass the highest received ID as `after_id` for later polls. Also accepts `attempt_id` and `limit`. Older records may lack the payload. |
| `GET /attempts/{id}/live-peek` | Latest JPEG or HTTP 204 if there is no fresh frame. Clear the viewer on 204. |
| `GET /attempts/{id}/evidence/{event_id}/snapshot` | Annotated JPEG. |
| `GET /attempts/{id}/evidence/{event_id}/replay` | WebM clip with byte-range support for seeking. |
| `POST /attempts/{id}/actions` | Apply one examiner action and record the examiner ID, time, previous and new status, and strike change. |

Use the report's `snapshot_url` and `replay_url` directly. Evidence may expire
before its audit record, in which case the media route returns HTTP 404.
Private files stay outside `/uploads/`. The browser never needs storage keys.

| Action body | Effect |
| --- | --- |
| `{"action":"warn","message":"Please check your camera."}` | Queue a live warning for the connected socket. The student receives `admin_message`. An offline student returns HTTP 409. |
| `{"action":"pause"}` | Freeze the remaining time and clear Live Peek. |
| `{"action":"resume"}` | Restore the pre-pause state, including a pending review. |
| `{"action":"lock"}` | Block work and freeze the timer until an examiner unlocks the attempt. |
| `{"action":"unlock"}` | Reopen a reversible lock without changing strikes. |
| `{"action":"dismiss","incident_id":"<details.incident_id>"}` | Dismiss all related flags once. Remove at most the strike actually charged. Evidence remains available. A pause or lock still requires a separate resume or unlock. |

Any action can include a private `reason`. Render warnings as plain text.
When a state changes, follow the returned `status` and `remaining_seconds`.
The socket sends `state_sync` or `unlocked` when work resumes. The idle poll
interval is two seconds. Keep typed answers in the exam room during pauses
and locks. A screen violation now triggers a reversible lock without a zero
or automatic submission. Refresh the report after a conflicting action (409).

Run the isolated tests with the FastAPI test client dependency installed.

```sh
python -m unittest -v backend.test_proctor_routes backend.test_proctor_admin
```

## Block 1 network setup

The checked-in files use XX = 19 on the host-only network. Keep the host-only interface without a gateway. Back up existing site and service files before replacing them. Take the baseline scan in [ufw-rules.md](ufw-rules.md) before changing either firewall.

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
sudo install -d /etc/nginx/ssl
# First installation only. Keep the existing pair on subsequent deployments.
sudo openssl req -x509 -newkey rsa:3072 -nodes -days 365 \
  -subj /CN=bsai25019-web \
  -addext 'subjectAltName=DNS:bsai25019-web,IP:192.168.19.10' \
  -keyout /etc/nginx/ssl/web.key -out /etc/nginx/ssl/web.crt
sudo install -m 644 deploy/ratelimit.conf /etc/nginx/conf.d/ratelimit.conf
sudo install -m 644 deploy/nginx-lab.conf /etc/nginx/sites-available/examguard
# Enable this site once. Disable any old default or duplicate lab site first.
sudo ln -sfn /etc/nginx/sites-available/examguard /etc/nginx/sites-enabled/examguard
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx
```

Build with `npm ci` and `npm run build` in frontend on the laptop. The Block 1 build uses frontend revision `897cdea` for the login countdown without the later camera client. Updating VM2 alone leaves VM1's installed frontend unchanged. After reviewing the merged client, copy its build to VM1 and install the assets before the entry point.

```
# Laptop
scp -r frontend/dist bsai25019-web@192.168.19.10:~/block1-dist
# VM1
sudo mkdir -p /var/www/examguard
sudo cp -r ~/block1-dist/assets /var/www/examguard/
sudo cp ~/block1-dist/index.html /var/www/examguard/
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
SERVER_IP=192.168.19.20
TRUSTED_PROXY=192.168.19.10
COOKIE_SECURE=true
```

```
sudo cp deploy/examguard-sock.service /etc/systemd/system/
sudo cp deploy/examguard-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now examguard-sock examguard-api
sudo systemctl restart examguard-api
```

## Checks from the host

Apply [the firewall rules](ufw-rules.md) at the consoles. Copy only the public web.crt from VM1 and compare its SHA-256 fingerprint with the console copy. Keep web.key on VM1. Use Bash for these checks.

```
curl -I http://192.168.19.10/api/v1/health
curl -vk https://192.168.19.10/api/v1/health
openssl s_client -connect 192.168.19.10:443 -servername bsai25019-web \
  -CAfile web.crt -verify_hostname bsai25019-web -verify_return_error -brief </dev/null
curl -v --cacert web.crt --resolve bsai25019-web:443:192.168.19.10 https://bsai25019-web/api/v1/health
for i in {1..20}; do
  curl -sS --cacert web.crt -o /dev/null -w "$i %{http_code}\n" \
    -H 'Content-Type: application/json' -d '{}' https://192.168.19.10/api/v1/auth/login
done
```

Port 80 redirects old links to HTTPS with 301. TLS ends at VM1. VM1 forwards HTTP to VM2 on port 8000. PostgreSQL and the alert daemon listen on loopback ports 5432 and 9000. Check with `sudo ss -lntp` on VM2.

After a minute without logins, the first four empty requests reach validation (400). The remaining 16 return 429. Match the timestamps with `sudo grep 'limiting requests' /var/log/nginx/error.log` on VM1. Keep Retry-After in sync with the 5 requests/minute rate. Check the Secure, HttpOnly and Strict session cookie flags after login. Redact cookie values from evidence.

## Reboot test

```
# After a planned restart, on VM1
systemctl status nginx ufw
# On VM2
systemctl status examguard-api examguard-sock postgresql ufw
```
