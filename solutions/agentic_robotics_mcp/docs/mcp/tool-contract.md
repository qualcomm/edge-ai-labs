# MCP tool contract

The bridge uses the Python MCP SDK on the desktop and the VENTUNO Q. It sends
robot requests through PuppyPi ROS 2 services. The ROS controller publishes
`/cmd_vel`, and the PuppyPi driver communicates with the Pi's control services.

| Tool | Behavior |
| --- | --- |
| `get_robot_status()` | Current mode, available modes/actions, observation age, lease state, pending operation/idle failure. |
| `start_following()` | Idle → `go_home` → `object_follow`; returns `lease_id`. |
| `stop()` | Invalidates lease/pending follow activation and requests idle. |
| `perform_action(action)` | Validates live discovery, requests idle, executes the Trigger, stays idle. |
| `turn(direction, degrees)` | `left`/`right`, degrees > 0 (controller caps at 360). Requests idle, then calls `/robot_controller/turn`; returns when the turn is done, with `duration_sec`. Open-loop: accuracy is the controller's `turn.yaw_deg_per_sec` calibration. Stays idle. |
| `walk(direction, step)` | `forward`/`backward`; step `normal` (3 s, "move forward") or `little` (1 s, "a little closer"), set by `walk_normal_seconds`/`walk_little_seconds` in `board/config.py`. Requests idle, then calls `/robot_controller/walk`; stays idle. |
| `describe_scene(question)` | Optional `question` (≤ 160 characters; empty = the detector's default two-sentence description). Calls `/object_detector/describe` (InternVL3-2B on the detector's latest camera frame, 30 s deadline) and returns `description` and `latency_sec`. Never changes the mode or lease. Refused while a walk, turn or action runs, and blocks new motion while it runs. Each scene question, follow-ups included ("what color is the bed?"), is a new call: a description leaves out most details, so the agent is told never to answer from an earlier one. |
| `set_mode(mode)` | `idle` delegates to stop; `object_follow` delegates to start-following. Other values fail. |
| `renew_control_lease(lease_id)` | Renews only the current unexpired lease. Intended for client housekeeping. |

Results include `ok` and `message`, plus relevant fields. Failed calls set MCP
`isError` and preserve ROS error messages. Results appear as both JSON text and
`structuredContent`. Invalid tool arguments are rejected by the SDK.

Discovery includes only immediate child `std_srvs/srv/Trigger` services under
`/puppypi_control`, including `go_home`. Nested services and SetBool toggles
are excluded. Action arguments are strings validated against live discovery.
An empty graph waits up to three seconds before reporting an empty action list.
Advertised services prove ROS availability, not the Pi connection: status
reports `robot_connected: null`. Observation age comes only from receipt of
`/detections/target_x`; `null` means no observation received, and an old value
does not distinguish a missing person from a stopped detector.

Only one follow lease is active at a time. A second follow request fails until
stop; a discrete action may end the current follow lease. Overlapping motion
operations are rejected rather than queued. An invalid action leaves the
current robot behavior unchanged.

Lease expiry is measured with a monotonic clock: three seconds without renewal
requests idle on the next 100 ms watchdog tick. If idle fails, new motion is
blocked and idle is retried one second after each failed attempt. Stop/expiry
invalidates pending follow activation, including a delayed `go_home` reply.
The client must explicitly request following again after expiry or reconnect.

Service discovery/mode requests have three-second deadlines; actions have a
40-second total deadline, including up to three seconds waiting for availability.
An action missing from the graph fails immediately; a new DDS client gets up to
three seconds to discover its server. Stop invalidation is checked again just
before dispatch. Actions are never
retried automatically. A timeout reports unknown completion. Cancelling a tool
request does not cancel a dispatched robot action; the bridge retains its busy
operation until its response/deadline. Mode changes are serialized so an
in-flight follow response cannot overwrite a later stop.

`turn` and `walk` are different: `robot_controller` publishes the Twists
(this bridge still never does), and any `switch_mode` ends them, so `stop`
interrupts one and its result reports `ok: false` with
`stopped after … s: mode switch to 'idle'`. They also stop early, with
`stopped after … s: person within stop distance (area …)`, when the detector
sees a person within the follow arrival distance
(`object_follow.arrive_area_fraction` for `arrive_frames` detections).
Forward walks also stop, or are refused before they start, when anything is
close in front: any RF-DETR object in the middle of the frame
(`walk.obstacle_area_fraction`), the Depth Anything center ratio
(`walk.obstacle_depth_ratio`), or no detections for
`walk.perception_timeout_sec`. The message then reads `something close in
front: …`, `something is in front of me: …`, `lost camera view` or `can't see
ahead`. Backward walks and turns don't use these checks, so the dog can always
back away. Tune the thresholds with the debug stream (`runtime_up.sh
--stream`); RF-DETR only knows COCO classes, so a bare wall may not stop it.

`describe_scene` takes about 2.5–6 s, depending on answer length. While it runs, the detector
pauses RF-DETR and Depth Anything, so its detections go silent. During following, the dog stops
for that time and then resumes; the lease is unaffected. That pause is also why a describe is
refused while a walk, turn or action runs (a forward walk would end with `lost camera view`),
and why motion is refused while a describe runs. It needs the runtime's detector to have
InternVL3 loaded (`vlm_enabled: true` in `puppypi.yaml`, the default); otherwise the result
reports `describe unavailable…`.

Stop/lease expiry cannot interrupt a running Trigger animation. Disconnect
handling requires the bridge and ROS controller to remain operational and does
not provide an independent hardware stop after bridge-process failure. Existing
robot watchdogs remain part of the PuppyPi runtime. Other ROS clients must not
independently change mode during bridge-controlled sessions.
