"""Robot tool semantics. All mutable state belongs to the asyncio event loop."""

import asyncio
import contextlib
import logging
import time
import uuid

from board.config import Config

LOG = logging.getLogger(__name__)
TURN_DIRECTIONS = ("left", "right")
WALK_DIRECTIONS = ("forward", "backward")
WALK_STEPS = ("normal", "little")


class RosError(Exception):
    """Unavailable service, failed request, or unknown request outcome."""


def result(ok, message, **fields):
    return {"ok": ok, "message": message, **fields}


def _positive(value):
    # bool is an int in Python; true is not an angle. NaN fails the comparison.
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


class RobotControl:
    def __init__(self, ros, config=None, clock=time.monotonic):
        self.ros = ros
        self.config = config or Config()
        self.clock = clock
        self.lease_id = None
        self.lease_deadline = 0.0
        self.generation = 0
        self.busy = False
        self.describing = False
        self.idle_required = False
        self.idle_error = None
        self.idle_attempts = 0
        self.next_idle_retry = 0.0
        self.mode_lock = asyncio.Lock()
        self.watchdog_task = None
        self.motion_task = None

    def start(self):
        self.watchdog_task = asyncio.create_task(self._watchdog())

    async def close(self):
        if self.watchdog_task:
            self.watchdog_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.watchdog_task
        await self.stop()
        if self.motion_task is not None:
            await asyncio.shield(self.motion_task)

    def _invalidate(self):
        self.generation += 1
        self.lease_id = None
        self.lease_deadline = 0.0

    async def _ensure_idle(self):
        self.idle_required = True
        self.idle_attempts += 1
        try:
            async with self.mode_lock:
                reply = await self.ros.switch_mode("idle")
                if not reply["success"] or reply["active_mode"] != "idle":
                    raise RosError(reply["message"] or "Idle was not confirmed")
            self.idle_required = False
            self.idle_error = None
            return result(True, reply["message"], mode="idle")
        except RosError as exc:
            self.idle_error = str(exc)
            self.next_idle_retry = self.clock() + self.config.idle_retry_interval
            LOG.error("Idle not confirmed: %s", exc)
            return result(False, str(exc), mode=None, idle_pending=True)
        finally:
            self.idle_attempts -= 1

    async def stop(self):
        self._invalidate()
        return await self._ensure_idle()

    async def check_watchdog(self):
        if self.lease_id and self.clock() >= self.lease_deadline:
            LOG.warning("Control lease expired; requesting idle")
            await self.stop()
        elif self.idle_required and not self.idle_attempts and self.clock() >= self.next_idle_retry:
            await self._ensure_idle()

    async def _watchdog(self):
        while True:
            await asyncio.sleep(self.config.watchdog_interval)
            await self.check_watchdog()

    async def renew_control_lease(self, lease_id):
        if self.lease_id and self.clock() >= self.lease_deadline:
            await self.stop()
            return result(False, "Lease expired; request following explicitly to restart")
        if not self.lease_id or lease_id != self.lease_id:
            return result(False, "Unknown or invalidated control lease")
        self.lease_deadline = self.clock() + self.config.lease_seconds
        return result(True, "Control lease renewed", expires_in_seconds=self.config.lease_seconds)

    async def get_robot_status(self):
        # Reading status never renews a lease or changes the robot's mode.
        mode_reply, actions_reply = await asyncio.gather(
            self.ros.get_mode(), self.ros.discover_actions(), return_exceptions=True
        )
        errors = [str(value) for value in (mode_reply, actions_reply) if isinstance(value, Exception)]
        remaining = max(0.0, self.lease_deadline - self.clock()) if self.lease_id else 0.0
        return result(
            not errors,
            "; ".join(errors) if errors else "Robot controller status retrieved",
            mode=None if isinstance(mode_reply, Exception) else mode_reply["active_mode"],
            available_modes=[] if isinstance(mode_reply, Exception) else mode_reply["available_modes"],
            available_actions=[] if isinstance(actions_reply, Exception) else actions_reply,
            robot_connected=None,
            target_observation_age_seconds=self.ros.observation_age(),
            lease={"active": bool(self.lease_id and remaining > 0), "expires_in_seconds": remaining},
            operation_in_progress=self.busy,
            describing=self.describing,
            idle_pending=self.idle_required,
            idle_error=self.idle_error,
        )

    async def set_mode(self, mode):
        if mode == "idle":
            return await self.stop()
        if mode == "object_follow":
            return await self.start_following()
        return result(False, "Unsupported mode; use idle or object_follow")

    def _admit(self, following):
        if self.busy:
            return result(False, "Another action or follow operation is in progress")
        if self.describing:
            # A describe pauses perception; a forward walk would stop with "lost camera view".
            return result(False, "Describing the scene; try again after it finishes")
        if self.idle_required or self.idle_attempts:
            return result(False, "Idle has not been confirmed; motion requests are blocked")
        if following and self.lease_id:
            return result(False, "A control lease already exists; stop before starting another")
        self.busy = True
        return None

    async def start_following(self):
        return await self._run_action("go_home", following=True)

    async def perform_action(self, action):
        return await self._run_action(action, following=False)

    async def _run_action(self, action, following):
        async def precheck():
            # Discovery happens before idle, so an unknown action changes nothing.
            actions = await self.ros.discover_actions()
            if action not in actions:
                return result(False, f"Action is not available: {action}", available_actions=actions)
            return None

        async def dispatch(guard):
            return await self.ros.perform_action(action, guard=guard), dict(action=action)

        return await self._run_motion(dispatch, following, precheck)

    async def turn(self, direction, degrees):
        """Turn in place; left is positive (counter-clockwise) for the controller."""
        if direction not in TURN_DIRECTIONS:
            return result(False, f"Unsupported direction; use {' or '.join(TURN_DIRECTIONS)}")
        if not _positive(degrees):
            return result(False, "degrees must be a positive number")
        signed = degrees if direction == "left" else -degrees

        async def dispatch(guard):
            reply = await self.ros.turn(signed, guard=guard)
            fields = dict(direction=direction, degrees=degrees,
                          duration_sec=round(reply.get("duration_sec", 0.0), 2))
            return reply, fields

        return await self._run_motion(dispatch, following=False)

    async def walk(self, direction, step="normal"):
        if direction not in WALK_DIRECTIONS:
            return result(False, f"Unsupported direction; use {' or '.join(WALK_DIRECTIONS)}")
        if step not in WALK_STEPS:
            return result(False, f"Unsupported step; use {' or '.join(WALK_STEPS)}")
        seconds = self.config.walk_normal_seconds if step == "normal" else self.config.walk_little_seconds

        async def dispatch(guard):
            reply = await self.ros.walk(seconds, direction == "backward", guard=guard)
            return reply, dict(direction=direction, step=step, seconds=seconds)

        return await self._run_motion(dispatch, following=False)

    async def describe_scene(self, question=""):
        """Describe the camera view, or answer `question` about it, with the detector's InternVL3.

        Never changes the mode or the lease: following continues (the dog pauses while the
        detector's perception is paused for the description). Refused during a walk, turn or
        action, since the pause would stop a forward walk with "lost camera view"."""
        if not isinstance(question, str):
            return result(False, "question must be text")
        question = " ".join(question.split())
        if len(question) > self.config.describe_question_max_chars:
            return result(False, f"question is longer than {self.config.describe_question_max_chars} characters")
        if self.busy:
            return result(False, "A walk, turn or action is in progress; describe after it finishes")
        if self.describing:
            return result(False, "A scene description is already in progress")
        self.describing = True
        try:
            reply = await self.ros.describe(question)
        except RosError as exc:
            return result(False, str(exc))
        finally:
            self.describing = False
        if not reply["success"]:
            return result(False, reply["message"] or "Describe failed", question=question or None)
        return result(True, reply["message"], description=reply["description"],
                      latency_sec=round(reply["latency_sec"], 2), question=question or None)

    async def _run_motion(self, dispatch, following, precheck=None):
        rejected = self._admit(following)
        if rejected:
            return rejected
        self.motion_task = asyncio.create_task(self._motion_worker(dispatch, following, precheck, self.generation))
        try:
            return await asyncio.shield(self.motion_task)
        except asyncio.CancelledError:
            # Cancelling an HTTP request cannot cancel a dispatched ROS action.
            # Retain the busy operation until its ROS reply/deadline, and prevent follow activation.
            self._invalidate()
            await asyncio.shield(self._ensure_idle())
            raise

    async def _motion_worker(self, dispatch, following, precheck, generation):
        """Precheck, idle, dispatch; then stay idle or (following) activate the lease.

        `precheck()` returns a rejection result, or None to go ahead; it runs
        before anything changes. `dispatch(guard)` sends the ROS request and
        returns (reply, result fields).
        """
        try:
            if precheck and (rejection := await precheck()):
                return rejection
            if generation != self.generation:
                return result(False, "Operation interrupted by stop")
            self._invalidate()
            generation = self.generation
            idle = await self._ensure_idle()
            if not idle["ok"]:
                return idle
            if generation != self.generation:
                return result(False, "Operation interrupted by stop")
            reply, fields = await dispatch(lambda: generation == self.generation)
            if not reply["success"]:
                return result(False, reply["message"], **fields)
            if generation != self.generation:
                return result(False, "Stop interrupted this operation; the dispatched action may have completed", **fields)
            if not following:
                return result(True, reply["message"], **fields, mode="idle")
            async with self.mode_lock:
                if generation != self.generation:
                    return result(False, "Follow activation interrupted by stop")
                self.lease_id = uuid.uuid4().hex
                self.lease_deadline = self.clock() + self.config.lease_seconds
                reply = await self.ros.switch_mode("object_follow", guard=lambda: generation == self.generation)
                if not reply["success"] or reply["active_mode"] != "object_follow":
                    raise RosError(reply["message"] or "Following was not confirmed")
            if generation != self.generation or self.clock() >= self.lease_deadline:
                await self.stop()
                return result(False, "Follow activation interrupted or lease expired")
            return result(True, reply["message"], mode="object_follow", lease_id=self.lease_id,
                          expires_in_seconds=max(0, self.lease_deadline - self.clock()))
        except RosError as exc:
            # A timed-out mode change may have reached ROS. Always follow it with idle.
            await self.stop()
            return result(False, str(exc))
        except Exception as exc:
            LOG.exception("Robot operation failed")
            await self.stop()
            return result(False, f"Robot operation failed: {exc}")
        finally:
            self.busy = False
