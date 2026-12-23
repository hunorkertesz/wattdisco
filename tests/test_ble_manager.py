import asyncio

import pytest

from wattdisco.ble import ftms, sources
from wattdisco.ble.sources import BleManager
from wattdisco.core.bus import Bus
from wattdisco.core.clock import ManualClock
from wattdisco.models import Device, TrainerCommand

REAL_RUN = sources.LiveSensor.run


@pytest.fixture(autouse=True)
def no_bluetooth(monkeypatch):
    """LiveSensor.run without a radio: connect at once, then wait until cancelled."""
    async def fake_run(self):
        self.client = object()
        self._set_state("connected")
        await asyncio.Event().wait()

    monkeypatch.setattr(sources.LiveSensor, "run", fake_run)
    monkeypatch.setattr(sources, "CONNECT_STAGGER", 0)


def found():
    return [
        (Device("kickr", "KICKR", {"power", "cadence", "control"}), object(), -50),
        (Device("pm", "PM", {"power", "cadence"}), object(), -60),
        (Device("hrm", "HRM", {"heart_rate"}), object(), -70),
    ]


def test_reconnects_wanted_devices_only_and_connects_on_demand():
    async def go():
        bus = Bus()
        events = []
        bus.subscribe("device", lambda d: events.append((d.id, d.state)))
        manager = BleManager(wanted=["hrm", "kickr"], found=found())
        task = asyncio.create_task(manager.run(bus, ManualClock()))
        for _ in range(10):
            await asyncio.sleep(0)
        states = {d.id: d.state for d in manager.devices}
        assert states == {"kickr": "connected", "pm": "found", "hrm": "connected"}
        assert [e for e in events if e[1] == "connecting"][0][0] == "hrm"  # straps before trainers

        manager.connect("pm")
        await asyncio.sleep(0)
        assert manager._device("pm").state == "connected"
        manager.disconnect("kickr")
        assert manager._device("kickr").state == "disconnected"
        with pytest.raises(KeyError):
            manager.connect("nope")
        with pytest.raises(ValueError):
            await manager.zero_offset("hrm")  # not a power meter
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())


def test_battery_level_updates_the_device():
    from wattdisco.ble.sources import LiveSensor
    from wattdisco.core.bus import Bus
    from wattdisco.core.clock import Clock
    from wattdisco.models import Device

    bus, seen = Bus(), []
    bus.subscribe("device", lambda d: seen.append(d.battery))
    sensor = LiveSensor(Device(id="pm", name="Assioma", roles={"power"}), None, bus, Clock())
    sensor._on_battery(None, bytearray([57]))
    sensor._on_battery(None, bytearray([57]))  # unchanged: no new message
    sensor._on_battery(None, bytearray([250]))  # not a percentage: ignored
    assert sensor.device.battery == 57 and seen == [57]


def trainer_loop(client, command, seconds, bus=None):
    """The real control loop and controller over a fake connection; returns once `seconds` have passed."""
    from wattdisco.core.clock import Clock

    async def go():
        sensor = sources.LiveSensor(Device("t", "T", {"control"}), None, bus or Bus(), Clock())
        sensor._on_trainer_command(command)
        task = asyncio.create_task(sensor._control(client))
        await asyncio.sleep(seconds)
        if client.then is not None:
            sensor._on_trainer_command(client.then)
            await asyncio.sleep(0.05)
        assert not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())


class RefusingTrainer:
    """No gradient simulation (the feature bit is off) and, with `refuse`, "operation failed" to every target power."""

    def __init__(self, refuse=False, then=None):
        self.refuse, self.then, self.targets = refuse, then, []

    async def read_gatt_char(self, uuid):
        if uuid == ftms.SUPPORTED_POWER_RANGE:
            raise KeyError(uuid)  # an optional characteristic
        return bytes(8)

    async def start_notify(self, _uuid, callback):
        self.callback = callback

    async def write_gatt_char(self, _uuid, data, response=True):
        if data[0] == 0x05:
            self.targets.append(int.from_bytes(data[1:3], "little"))
        result = 0x04 if self.refuse and data[0] == 0x05 else 0x01
        asyncio.get_running_loop().call_soon(self.callback, None, bytearray([0x80, data[0], result]))


def test_a_climb_on_a_trainer_without_simulation_does_not_freeze_the_app():
    bus, said = Bus(), []

    def heard(status):
        said.append(status.message)
        if len(said) > 100:
            raise SystemExit("the control loop spins")  # not an Exception: the bus would swallow it

    bus.subscribe("trainer_status", heard)
    client = RefusingTrainer(then=TrainerCommand("erg", 200))
    trainer_loop(client, TrainerCommand("sim", grade=5.0), 0.05, bus)
    assert said == ["this trainer can't simulate climbs", "ok"]  # said once, and the next command still works
    assert client.targets == [200]


def test_a_refused_command_is_sent_again_only_after_a_while(monkeypatch):
    monkeypatch.setattr(sources, "REFUSED_RETRY", 0.1)
    client = RefusingTrainer(refuse=True)
    trainer_loop(client, TrainerCommand("erg", 200), 0.35)
    assert 2 <= len(client.targets) <= 4

    monkeypatch.setattr(sources, "REFUSED_RETRY", 60)
    client = RefusingTrainer(refuse=True, then=TrainerCommand("erg", 210))
    trainer_loop(client, TrainerCommand("erg", 200), 0.05)
    assert client.targets == [200, 210]  # a new command does not wait


def test_any_error_while_connecting_is_tried_again(monkeypatch):
    tries = []

    class Client:
        def __init__(self, *_, **__):
            pass

        async def __aenter__(self):
            tries.append(1)
            raise ValueError("something the Bluetooth stack never said it would raise")

        async def __aexit__(self, *_):
            pass

    monkeypatch.setattr(sources, "BleakClient", Client)
    monkeypatch.setattr(sources, "RECONNECT_BACKOFF", (0.01,))

    async def go():
        device = Device("pm", "PM", {"power"})
        task = asyncio.create_task(REAL_RUN(sources.LiveSensor(device, object(), Bus(), ManualClock())))
        await asyncio.sleep(0.1)
        assert not task.done() and device.state == "lost" and len(tries) > 1
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())


def test_a_trainer_that_gives_no_control_is_asked_again(monkeypatch):
    class Busy(RefusingTrainer):
        asked = 0

        async def write_gatt_char(self, uuid, data, response=True):
            if data[0] == 0x00:
                self.asked += 1
                if self.asked == 1:  # another app still holds it
                    asyncio.get_running_loop().call_soon(self.callback, None, bytearray([0x80, 0x00, 0x05]))
                    return
            await super().write_gatt_char(uuid, data, response)

    monkeypatch.setattr(sources, "SETUP_RETRY", 0.02)
    bus, said = Bus(), []
    bus.subscribe("trainer_status", lambda s: said.append((s.ok, s.message)))
    client = Busy()
    trainer_loop(client, TrainerCommand("erg", 200), 0.1, bus)
    assert client.asked == 2 and client.targets == [200]
    assert said[0][0] is False and said[0][1].startswith("no trainer control: ") and len(said[0][1]) > 20
    assert said[-1] == (True, "ok")


def test_a_device_found_again_connects_with_what_the_scan_just_saw():
    first, second = object(), object()
    device = Device("pm", "PM", {"power"})

    async def go():
        manager = BleManager(wanted=["pm"], found=[(device, first, -60)])
        task = asyncio.create_task(manager.run(Bus(), ManualClock()))
        await asyncio.sleep(0.01)
        assert manager._sensors["pm"].ble_device is first
        await manager._add_found([(Device("pm", "PM", {"power"}), second, -50)])
        assert manager._sensors["pm"].ble_device is second
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())
