# ExamGuard Block 2 • Backend and frontend handoff

This contract covers IBM_3 through backend revision `e6fd3f5`. The examples use
fictional identifiers. The browser should take IDs, counts, status and time
from the latest server response.

## First connection

1. Use the same web origin for the page, API, camera and media. In the lab
   this is `https://192.168.19.10`. VM1 terminates TLS and forwards traffic to
   VM2. On the laptop, Vite proxies API and WebSocket paths from the same port.
2. Public signup accepts a candidate only. Omit `role` or send `"user"`.
   A trusted operator creates a new examiner on VM2 with
   `python -m backend.create_admin`. Keep the existing 429 login countdown.
3. Explain the camera use before requesting permission. Video has no audio.
   A recent frame can be viewed by an examiner. A flagged event can save an
   annotated image and a silent replay of up to eight seconds. The default
   retention is seven days, subject to an earlier 500 MiB storage limit.
4. After consent, camera readiness and the PIN check, take `data.attempt_id`
   from `POST /api/v1/exams/{exam_id}/start`. Keep the browser's HttpOnly login
   cookie. The server checks origin, role, ownership, bound IP, deadline, token
   expiry and whether the attempt is still open. Never put the token in a URL.
5. Open one socket per attempt. Wait for the first state before streaming.
   Use the socket URL below and send binary JPEGs at 320 × 240, quality around
   0.6, every 400–500 ms. Skip a send if network data is already backed up.
   The API limits each JPEG to 256 KiB and keeps the newest pending frame.

```js
const url = new URL(`/ws/proctor/${attemptId}`, location.href)
url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
const socket = new WebSocket(url)
```

## Student room

Use `status` for the exam controls. Use `type` and `category` for notifications.
The server can send state updates without a new camera frame. Keep the socket
and heartbeat alive while waiting for a decision. Display plain text only.

| Status | Student UI | Frames | Timer |
| --- | --- | --- | --- |
| `IN_PROGRESS` | Enable answering and submission | Send | Running |
| `NEEDS_REVIEW` | Show review badge, allow answering and submission | May stop as agreed | Running |
| `PAUSED_BY_ADMIN` | Retain answers, disable editing and submission | Stop | Frozen |
| `LOCKED_CHEATING` | Retain answers and show the lock. A new lock has no final grade | Stop | Frozen for reversible locks |
| `SUBMITTED` | Leave the room and stop reconnecting | Stop | Finished |

An IP mismatch is a separate security lock (`LOCKED_IP_MISMATCH`). Previously
finalized attempts also remain closed. A student cannot resume or unlock an
attempt by reloading the page. The server stores the pause duration and
original start time. Typed answers currently live in the frontend until submit.
Do not unmount the form during a pause or promise recovery after a reload.

### WebSocket payloads

Messages are JSON objects without the HTTP wrapper. Example initial state

```json
{"type":"state_sync","status":"IN_PROGRESS","strikes":0,"max_strikes":3,"locked":false,"remaining_seconds":1799}
```

Example phone flag under the default supervisor policy

```json
{"type":"needs_review","status":"NEEDS_REVIEW","strikes":1,"max_strikes":3,"locked":false,"remaining_seconds":1798,"message":"A possible phone was detected. Please keep phones out of view.","priority":"critical","category":"behavior"}
```

Example examiner warning and subsequent resume, in delivery order

```json
[
  {"type":"admin_message","status":"PAUSED_BY_ADMIN","strikes":0,"max_strikes":3,"locked":false,"remaining_seconds":1220,"category":"examiner","message":"Please check your camera."},
  {"type":"unlocked","status":"IN_PROGRESS","strikes":0,"max_strikes":3,"locked":false,"remaining_seconds":1218}
]
```

Each object is delivered separately. A state change while a frame is processed
can arrive as `state_sync`. Both `unlocked` and `state_sync` carry the resulting
status. Resume can return to `NEEDS_REVIEW`. Allow up to the two-second idle
poll interval for a change to reach a connected student.

| Message type | Display guidance |
| --- | --- |
| `advisory` | Friendly lighting or head-position tip |
| `warning` | Behavior warning. Use the returned strike count |
| `needs_review` | Supervisor review. Lighting can trigger this with zero strikes |
| `locked` | A strict policy lock. A manual lock can arrive as `state_sync` |
| `technical_error` | Camera, processing or recording problem. No strike |
| `admin_message` | Examiner text, including while paused |
| `state_sync`, `unlocked` | Reconcile controls, count and clock |

Camera message categories are `lighting`, `tip`, `behavior` and `technical`.
Examiner messages use `examiner`. Render the server's `max_strikes` dynamically.
Hand-only notes, observation details, internal reasons and media keys stay off
the student channel.

Send `{"sent_at":1760000000000}` with the current `Date.now()` value to
`POST /api/v1/exams/{exam_id}/heartbeat`. Reconcile `data.status` and
`data.remaining_seconds`. Stop any local auto-submit countdown while frozen.
New screen violations still call `POST /api/v1/exams/{exam_id}/violation`.
They now return a reversible lock with `score: null`. Avoid the old zero-mark
message. Submitted work cannot be reopened.

On a transient disconnect, retry with backoff. Cooldowns survive a short
reconnect on the same worker for 60 seconds. The database retains strikes.
A denied handshake may surface as HTTP 403 or a generic browser error. Check
`GET /api/v1/auth/me` and the attempt before retrying. A 30-minute login can
expire during longer exams, including paused time. Reauthentication and answer
preservation need a coordinated UI flow before a long exam. Socket close codes
1003 and 1009 mean incorrect format and excessive size. Code 1008 means the
attempt or session no longer qualifies. Code 1013 means retry later.

## Examiner wall

All API paths in this section start at `/api/v1/admin`. Requests use the
same login cookie. ExamGuard's `frontend/src/api.js` unwraps JSON responses.
Use a same-origin image or video URL for media, or use `fetch` and read the
blob. The JSON helper cannot decode JPEG or WebM bytes.

| Request | Use |
| --- | --- |
| `GET /proctor-report?exam_id=4&limit=50&offset=0` | Attempts newest first, events oldest first. Maximum 100 attempts per page |
| `GET /proctor-report?attempt_id=7` | One dossier in an array. An empty array means no matching attempt |
| `GET /socket-logs?exam_id=4&limit=100` | Recent TCP alerts in ascending order. Optional `attempt_id` filter |
| `GET /socket-logs?exam_id=4&after_id=22` | Newer entries. Advance the cursor using the last ID returned. Maximum 500 per request |
| `GET /attempts/7/live-peek` | A JPEG less than two seconds old, or 204. Clear a stale picture on 204 and stop polling after closing the viewer |
| `GET /attempts/7/evidence/21/snapshot` | Private annotated JPEG |
| `GET /attempts/7/evidence/21/replay` | Silent VP8 WebM. Range requests can return 206 for seeking |
| `POST /attempts/7/actions` | Apply one decision to the attempt |

Use the URLs returned by the report. A 404 for expired media should leave the
event visible. Avoid links into `/uploads`. No evidence directory is mounted
publicly. Only the latest frame is held for Live Peek. A private recording is
saved when the policy requests evidence.

### Example report

```json
{
  "success": true,
  "data": [{
    "attempt_id": 7,
    "exam_id": 4,
    "student_id": 12,
    "student_name": "Demo Candidate",
    "status": "NEEDS_REVIEW",
    "strikes": 1,
    "max_strikes": 3,
    "remaining_seconds": 1798,
    "connected": true,
    "events": [{
      "event_id": 21,
      "type": "PROCTOR_NEEDS_REVIEW",
      "created_at": "2026-12-29T16:20:11Z",
      "details": {
        "event_type": "needs_review",
        "rules": ["phone"],
        "message": "A possible phone was detected. Please keep phones out of view.",
        "strikes": 1,
        "max_strikes": 3,
        "strike_delta": 1,
        "priority": "critical",
        "save_evidence": true,
        "alert": true,
        "admin_only": false,
        "incident_id": "1234567890abcdef1234567890abcdef",
        "observation": {
          "face_count": 1, "brightness": 125.8, "yaw_deg": 2.5,
          "pitch_deg": -4.1, "phone": 0.80078125, "book": 0.0
        }
      },
      "snapshot_url": "/api/v1/admin/attempts/7/evidence/21/snapshot",
      "replay_url": "/api/v1/admin/attempts/7/evidence/21/replay",
      "dismissed": false
    }]
  }],
  "error": null
}
```

Use the attempt ID to select the student, the event ID to load a specific
recording and `details.incident_id` to dismiss related flags together.
Multiple events may share one incident. Observation fields can be null when
analysis was skipped. Evidence links, observation and dismissal fields are
conditional. `connected` means a socket session exists. Check Live Peek for
frame freshness. Use the existing `GET /api/v1/exams/{exam_id}/attempts`
for heartbeat, grading and network information.

### Example TCP log entry

```json
{
  "id": 22,
  "attempt_id": 7,
  "created_at": "2026-12-29T16:20:12Z",
  "details": {
    "incident_id": "1234567890abcdef1234567890abcdef",
    "delivered": true,
    "port": 9000,
    "payload": "ALERT PROCTOR attempt=7 user=12 incident=1234567890abcdef1234567890abcdef rules=phone status=NEEDS_REVIEW strikes=1"
  }
}
```

The HTTP response wraps entries in a `data` array. `delivered` records a
daemon acknowledgment. A failed delivery leaves the incident intact. Older
rows can lack the payload. The browser never connects to port 9000 directly.

### Action bodies

Send one row's JSON as the request body. Any row may include an optional
private `reason` of 1–500 characters. Only `warn` accepts `message` and only
`dismiss` accepts `incident_id`. The maximum message length is 500 characters.

| Body | Expected result |
| --- | --- |
| `{"action":"warn","message":"Please check your camera."}` | Queue a live examiner message for a connected socket. No strike |
| `{"action":"pause"}` | Pause an active or reviewed attempt and hide Live Peek |
| `{"action":"resume"}` | Return from pause to the previous state, unless its review has been cleared |
| `{"action":"lock","reason":"Unauthorized material confirmed"}` | Freeze work and leave the score unset |
| `{"action":"unlock","reason":"Verified false alarm"}` | Return from a reversible lock to active work. Strikes are unchanged |
| `{"action":"dismiss","incident_id":"1234567890abcdef1234567890abcdef"}` | Remove at most one actual strike. A lighting-only review removes zero. Keep evidence and audit history |

Example dismissal response

```json
{
  "success": true,
  "data": {
    "attempt_id": 7,
    "action": "dismiss",
    "incident_id": "1234567890abcdef1234567890abcdef",
    "admin_id": 3,
    "previous_status": "NEEDS_REVIEW",
    "status": "IN_PROGRESS",
    "strikes": 0,
    "strike_delta": -1,
    "remaining_seconds": 1790
  },
  "error": null
}
```

A dismissal alone never reopens a pause or lock. When other review incidents
remain, retain the review badge. Use the response and refresh the report
instead of subtracting locally. The history records `ADMIN_WARN`, `ADMIN_PAUSE`,
`ADMIN_RESUME`, `ADMIN_LOCK`, `ADMIN_UNLOCK` and `ADMIN_DISMISS`. A warning
being queued does not prove the student read it.

| HTTP code | UI handling |
| --- | --- |
| 400 | Show the validation error and check the action's fields |
| 401 | Sign in again. Preserve in-progress input where applicable |
| 403 | Check the role and attempt restrictions |
| 404 | Refresh the attempt, or display that the recording is unavailable |
| 409 | Refresh state. Examples include a second dismissal, an offline warning and an invalid transition |
| 429 | Honor the login retry countdown |

## Lab verification before the frontend merge

Run the commands in [the deployment guide](../deploy/README.md#block-2-verification-and-handoff)
from the project root. Test data uses synthetic images without audio.

| Check | Windows development host | Ubuntu 24.04 VM2 |
| --- | --- | --- |
| Python / OpenCV | 3.13.7 / 4.13.0 | 3.12.3 / 4.13.0 |
| Model file checks | Three passed | Three passed |
| Automated suite | 81 passed | 81 passed |
| Median analysis time | 77.71 ms | 224.41 ms |
| 95th percentile analysis time | 107.69 ms | 278.13 ms |
| Private replay | VP8, 20 frames at 2.5 FPS, 8 seconds | VP8, 20 frames at 2.5 FPS, 8 seconds |
| Synthetic exam and TCP acknowledgment | Passed | Passed |

The timing run measures elapsed time around the CPU analyzer, including JPEG
decoding. It uses a moving shape on a bright background at 320 × 240 with
three warmup frames and 40 measured frames. It excludes network, database and
evidence encoding time. The 95th percentile is the time at or below which 95%
of these frames completed. This is a single-stream check. Faces, hands and
simultaneous students can increase the cost. At 2.5 FPS each stream adds a
frame every 400 ms. Run a multi-student trial before claiming class capacity.

The replay check uses a fixed eight-second arrival timeline, then reads
every frame back and checks the codec, count, dimensions and frame rate.
The VM's FFmpeg build prints a VP80 tag warning. The saved WebM decoded
successfully as VP8. Actual incident clips may be shorter after startup or a
camera gap. Check seeking in the merged browser player.

The isolated workflow starts a fresh loopback API with its own SQLite file,
accounts, evidence and random login credentials. It sends real JPEG inputs
through a WebSocket and confirms one missing-face strike and a zero-strike
lighting review. It checks Live Peek, denial of both recordings to the
candidate, examiner retrieval, a labeled TCP alert to port 9000, pause,
warning, dismissal, resume, lock, unlock, grading and rejection of an unlock
after submission. Neither the local nor the VM run uses a student's webcam
or creates accounts in the deployed database.

### VM2 recovery and deployed checks

VM2 was stuck at Ubuntu's driver loading stage after a reset and a cold
boot. Changing the VirtualBox CPU count from three to one allowed Ubuntu
to boot. VM2 retains 4096 MiB RAM and one virtual CPU. This is a working
configuration. The exact cause of the earlier stall remains unconfirmed.
The API uses one Gunicorn worker so the shared analyzer, camera buffers and
connected-session checks stay in the same process.

The backend was backed up and updated on VM2. A graceful Gunicorn reload
activated the code. The HTTPS checks through VM1 used the lab certificate
and returned the following results.

| Request | Observed |
| --- | --- |
| `GET /` | 200 |
| `GET /api/v1/health` | 200, hostname `bsai25019-api`, database available |
| `GET /api/v1/whoami` | 200, host-only client IP preserved |
| Unsigned report, socket logs, Live Peek, snapshot and replay | 401 on all five |
| Unsigned WebSocket upgrade to `/ws/proctor/7` | 403 |

The authenticated synthetic workflow ran separately on loopback. A real
student and examiner session through VM1 with the merged UI remains a
post-merge check.

## Joint review checklist

Use a disposable exam and separate browser profiles for the two roles.
Keep the lab certificate trusted for the test session. Do not put cookies,
credentials or identifiable student footage in the submitted report.

- [ ] Build the merged frontend and confirm that VM1 serves the new assets.
- [ ] Remove the public examiner selector. Verify both signup aliases reject an admin role.
- [ ] Display the recording notice before camera permission. Check denied camera access and reconnect handling.
- [ ] Verify the authenticated WSS upgrade through VM1, initial state, network address, real camera frames and heartbeat.
- [ ] Compare a warning, a lighting tip and a technical error. Check that lighting adds zero strikes.
- [ ] Open a dossier in the examiner profile. Confirm a fresh Live Peek, the annotated snapshot, replay seeking and TCP acknowledgment.
- [ ] Type an answer, pause, send a warning and resume. Check the answer and server time. Repeat with a reversible lock and a screen event.
- [ ] Dismiss one incident twice. The second request should return 409. Check that a candidate cannot access the same media URLs.
- [ ] Submit once and verify the grading report and scorecard. Confirm a submitted attempt cannot be unlocked.
- [ ] Test a session crossing the 30-minute login boundary and measure concurrent streams before a full class trial.
