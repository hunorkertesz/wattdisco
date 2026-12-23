"""Parse the Cycling Power Measurement characteristic (0x2A63) and derive cadence."""

import struct
from dataclasses import dataclass

# Flag bits of the optional fields, in the order they appear in the packet.
_PEDAL_BALANCE = 1 << 0
_BALANCE_REFERENCE_LEFT = 1 << 1  # the balance is the left pedal's share (else: reference unknown)
_ACCUMULATED_TORQUE = 1 << 2
_WHEEL_REVS = 1 << 4
_CRANK_REVS = 1 << 5
_EXTREME_FORCE = 1 << 6  # max and min force on the pedal in a revolution, N (force-based meters)
_EXTREME_TORQUE = 1 << 7  # max and min torque in a revolution, 1/32 Nm (torque-based meters)
_EXTREME_ANGLES = 1 << 8  # crank angles of the max and the min, degrees (12 bits each)
_TOP_DEAD_SPOT = 1 << 9  # crank angle where the power turns positive, degrees
_BOTTOM_DEAD_SPOT = 1 << 10  # crank angle where the power turns negative, degrees

CRANK_LENGTH_M = 0.1725  # to turn a peak force into a peak torque when the meter sends force: the common crank

CRANK_TIME_UNIT = 1024  # last crank event time is in 1/1024 s
CADENCE_TIMEOUT = 2.0  # no new crank event for this long means cadence 0
CLOCK_ROLLOVER = 65536 / CRANK_TIME_UNIT  # s after which the 16-bit crank clock has gone round
MAX_CADENCE = 250.0


@dataclass(frozen=True)
class CyclingPowerMeasurement:
    """One Cycling Power Measurement packet (characteristic 0x2A63)."""

    watts: int
    balance: float | None  # the left pedal's share of the power, % (see parse_cycling_power)
    crank_revs: int | None  # cumulative, 16-bit
    crank_event_time: int | None  # 1/1024 s, 16-bit
    # pedal stroke data, only from meters that send it (few do over Bluetooth)
    peak_torque: float | None = None  # highest torque in the last revolution, Nm (from force × crank length if needed)
    peak_angle: int | None = None  # crank angle of that highest torque, degrees (0 = crank up)
    phase_start: int | None = None  # crank angle where the power turns positive (top dead spot), degrees
    phase_end: int | None = None  # crank angle where the power turns negative (bottom dead spot), degrees


def parse_cycling_power(data: bytes | bytearray) -> CyclingPowerMeasurement:
    """Raises ValueError for any packet it can't read (too short for the fields its flags announce)."""
    try:
        return _parse_cycling_power(data)
    except (struct.error, IndexError) as e:
        raise ValueError(f"malformed packet: {bytes(data).hex()}") from e


def _parse_cycling_power(data: bytes | bytearray) -> CyclingPowerMeasurement:
    """Read the fields in the order the flags announce them; the ones the app does not use are skipped by their size."""
    if len(data) < 4:
        raise ValueError(f"cycling power packet too short: {bytes(data).hex()}")
    flags, watts = struct.unpack_from("<Hh", data, 0)
    i = 4

    balance = None
    if flags & _PEDAL_BALANCE:
        # in 1/2 %. With the reference bit it is the left pedal's share; without it the spec leaves the
        # side open, and meters that leave it out (most) send the left pedal's share as well.
        raw = data[i] / 2
        balance = raw if 0 < raw < 100 else None  # 0 or 100: one side only, nothing to balance
        i += 1
    if flags & _ACCUMULATED_TORQUE:
        i += 2
    if flags & _WHEEL_REVS:
        i += 6

    crank_revs = crank_time = None
    if flags & _CRANK_REVS:
        crank_revs, crank_time = struct.unpack_from("<HH", data, i)
        i += 4

    peak_torque = peak_angle = phase_start = phase_end = None
    if flags & _EXTREME_FORCE:
        force = struct.unpack_from("<h", data, i)[0]
        peak_torque = force * CRANK_LENGTH_M if force > 0 else None
        i += 4
    if flags & _EXTREME_TORQUE:
        torque = struct.unpack_from("<h", data, i)[0] / 32
        peak_torque = torque if torque > 0 else None
        i += 4
    if flags & _EXTREME_ANGLES:
        packed = data[i] | data[i + 1] << 8 | data[i + 2] << 16
        peak_angle = packed & 0xFFF  # the max's angle; the min's is in the upper 12 bits
        i += 3
    if flags & _TOP_DEAD_SPOT:
        phase_start = struct.unpack_from("<H", data, i)[0]
        i += 2
    if flags & _BOTTOM_DEAD_SPOT:
        phase_end = struct.unpack_from("<H", data, i)[0]
        i += 2

    angle = lambda a: a if a is not None and 0 <= a < 360 else None  # noqa: E731 - out of range: not sent
    return CyclingPowerMeasurement(
        watts=watts, balance=balance, crank_revs=crank_revs, crank_event_time=crank_time,
        peak_torque=None if peak_torque is None else round(peak_torque, 1),
        peak_angle=angle(peak_angle), phase_start=angle(phase_start), phase_end=angle(phase_end),
    )


class CadenceCalculator:
    """Cadence in rpm from cumulative crank revolutions, with 16-bit rollover.

    `now` is the local arrival time in seconds; it is only used to fall back to 0
    when the crank stops sending new events.
    """

    def __init__(self) -> None:
        self._revs: int | None = None
        self._event_time: int | None = None
        self._last_change: float | None = None
        self.cadence: float | None = None

    def update(self, revs: int, event_time: int, now: float) -> float | None:
        """The cadence after a packet with this many revolutions and this event time; None until two packets were seen.
        Both counters roll over (16 bits), so only differences count."""
        if self._revs is None or self._event_time is None:
            self._revs, self._event_time, self._last_change = revs, event_time, now
            return self.cadence

        if self._last_change is not None and now - self._last_change >= CLOCK_ROLLOVER:
            # The crank's clock went round while it stood still or the meter was away: nothing to measure from.
            self._revs, self._event_time, self._last_change = revs, event_time, now
            return self.cadence

        d_revs = (revs - self._revs) & 0xFFFF
        d_ticks = (event_time - self._event_time) & 0xFFFF

        if d_revs == 0 or d_ticks == 0:
            if self._last_change is not None and now - self._last_change >= CADENCE_TIMEOUT:
                self.cadence = 0.0
            return self.cadence

        rpm = d_revs * 60 * CRANK_TIME_UNIT / d_ticks
        self._revs, self._event_time, self._last_change = revs, event_time, now
        if rpm <= MAX_CADENCE:
            self.cadence = rpm
        return self.cadence


# Cycling Power Control Point (0x2A66): zero offset ("offset compensation") of a power meter.
OP_START_OFFSET_COMPENSATION = 0x0C
OP_CONTROL_RESPONSE = 0x20
CONTROL_RESULTS = {1: "ok", 2: "not supported", 3: "invalid parameter", 4: "operation failed"}


def start_offset_compensation() -> bytes:
    return bytes([OP_START_OFFSET_COMPENSATION])


@dataclass(frozen=True)
class PowerControlResponse:
    """The power meter's answer on its control point (zero offset)."""

    request_op: int
    result: int
    value: int | None  # for offset compensation: the offset, in the meter's own raw units

    @property
    def ok(self) -> bool:
        return self.result == 1

    @property
    def text(self) -> str:
        return CONTROL_RESULTS.get(self.result, f"result {self.result:#04x}")


def parse_power_control_response(data: bytes | bytearray) -> PowerControlResponse:
    if len(data) < 3 or data[0] != OP_CONTROL_RESPONSE:
        raise ValueError(f"not a cycling power control response: {bytes(data).hex()}")
    value = struct.unpack_from("<h", data, 3)[0] if len(data) >= 5 else None
    return PowerControlResponse(request_op=data[1], result=data[2], value=value)
