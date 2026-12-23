"""The CPU and network samplers: errors are logged, dead or hung threads come back,
within bounds, and readiness fails while their readings are missing or old.

Everything runs on made-up samplers or patched readings and the temporary test
database. Nothing here touches a real network.
"""
import logging
import threading
import time
from types import SimpleNamespace

import psutil
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.api import health
from backend.collectors import sampler as sampler_module
from backend.collectors.network import NetworkCollector
from backend.collectors.sampler import BackgroundSampler
from backend.collectors.system import SystemCollector
from backend.services.supervisor import WorkerSupervisor

client = TestClient(main.app)


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


class Die(BaseException):
    """Not an Exception, so it ends a sampling thread the way an unforeseen crash would."""


class FakeSampler(BackgroundSampler):
    """A sampler whose passes the test controls."""

    def __init__(self, stall_after=0.2):
        self.saved_by = []
        self.block = threading.Event()
        self.blocking = False
        self.die_next = False
        self._init_sampler("Fake sampler", retry_seconds=0.01, stall_after_seconds=stall_after)

    @property
    def passes(self):
        return len(self.saved_by)

    def _sample_step(self, generation):
        if self.die_next:
            self.die_next = False
            raise Die()
        if self.blocking:
            self.block.wait()
        if self._is_current(generation):
            self.saved_by.append(generation)
        time.sleep(0.01)


@pytest.fixture
def fake():
    sampler = FakeSampler()
    yield sampler
    sampler.blocking = False
    sampler.block.set()
    sampler.stop()


# ─── Errors are logged and do not end sampling ────────────────────────────────

def test_an_error_on_the_first_network_reading_does_not_stop_sampling(caplog):
    calls = []

    class FirstReadingFails(NetworkCollector):
        def _sample_once(self, generation=None):
            calls.append(generation)
            if len(calls) == 1:
                raise ValueError("odd adapter data")
            super()._sample_once(generation)

    with caplog.at_level(logging.INFO, logger="netwatch.collectors.sampler"):
        collector = FirstReadingFails(sample_interval=0.05)
        try:
            assert wait_until(lambda: len(calls) >= 3), "sampling continued after the first error"
            assert collector._thread.is_alive()
            assert wait_until(lambda: collector.collect().status == "LIVE")
        finally:
            collector.stop()
    messages = [r.getMessage() for r in caplog.records]
    assert "Network sampler failed. It keeps trying." in messages
    assert "Network sampler works again." in messages
    failure = next(r for r in caplog.records if r.getMessage().startswith("Network sampler failed"))
    assert failure.exc_info is not None, "the error itself is logged, with its traceback"


def test_cpu_errors_are_logged_once_and_the_recovery_too(monkeypatch, caplog):
    real = psutil.cpu_percent
    failures = {"left": 3}

    def flaky(interval=None):
        if interval is None:
            return real(interval=None)  # the constructor's priming call
        if failures["left"]:
            failures["left"] -= 1
            raise OSError("performance counters unavailable")
        return real(interval=0.05)

    monkeypatch.setattr(psutil, "cpu_percent", flaky)
    with caplog.at_level(logging.INFO, logger="netwatch.collectors.sampler"):
        collector = SystemCollector()
        thread_id = collector._thread.ident
        try:
            assert wait_until(lambda: collector.collect().cpu.is_ready)
        finally:
            collector.stop()
    # The app's own CPU sampler reads the patched function too; count only this one's.
    messages = [r.getMessage() for r in caplog.records if r.thread == thread_id]
    assert messages.count("CPU sampler failed. It keeps trying.") == 1, "logged once, not per pass"
    assert "CPU sampler works again." in messages


# ─── Dead threads are restarted ───────────────────────────────────────────────

@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_the_supervisor_restarts_a_sampler_whose_thread_died(fake):
    fake.start()
    first = fake._thread
    fake.die_next = True
    assert wait_until(lambda: not first.is_alive())
    supervisor = WorkerSupervisor({"fake": fake})
    supervisor.check()
    assert fake._thread is not first and fake._thread.is_alive()
    assert supervisor.restarts == {"fake": 1}
    before = fake.passes
    assert wait_until(lambda: fake.passes > before), "the new thread samples"


def test_the_real_samplers_are_restarted_after_dying():
    for name in ("system", "network"):
        worker = health.supervisor._workers[name]
        dead = SimpleNamespace(is_alive=lambda: False)
        # Set directly, not with monkeypatch: undoing it would point back at the thread
        # the restart retired.
        worker._thread = dead
        supervisor = WorkerSupervisor({name: worker})
        supervisor.check()
        assert worker._thread is not dead and worker._thread.is_alive(), name
        assert supervisor.restarts == {name: 1}


# ─── Hung threads are replaced, within bounds ─────────────────────────────────

def test_a_hung_sampler_is_replaced_and_the_stuck_thread_saves_nothing(fake):
    fake.start()
    assert wait_until(lambda: fake.passes > 0)
    fake.blocking = True
    assert wait_until(lambda: fake.seconds_since_pass_began() > 0.3)
    stuck, stuck_generation = fake._thread, fake._generation
    fake.blocking = False  # the replacement can sample

    supervisor = WorkerSupervisor({"fake": fake})
    supervisor.check()
    assert supervisor.restarts == {"fake": 1}
    assert fake._thread is not stuck and fake._thread.is_alive()
    assert stuck.is_alive(), "a Python thread cannot be killed; it is left to finish"
    assert wait_until(lambda: fake._generation in fake.saved_by), "the replacement samples"

    released_at = fake.passes
    fake.block.set()  # the stuck call returns
    assert wait_until(lambda: not stuck.is_alive()), "the replaced thread exits once unblocked"
    assert stuck_generation not in fake.saved_by[released_at:], "it saved nothing after it was replaced"


def test_no_new_replacement_while_an_earlier_replaced_thread_still_runs(fake, monkeypatch):
    monkeypatch.setattr(sampler_module, "REPLACEMENT_COOLDOWN_SECONDS", 0.0)
    fake.blocking = True  # every thread hangs
    fake.start()
    assert wait_until(lambda: fake.seconds_since_pass_began() > 0.3)
    supervisor = WorkerSupervisor({"fake": fake})
    supervisor.check()
    assert supervisor.restarts == {"fake": 1}
    assert wait_until(lambda: fake.seconds_since_pass_began() > 0.3), "the replacement hangs too"
    for _ in range(5):
        supervisor.check()
    assert supervisor.restarts == {"fake": 1}, "the first stuck thread still runs: no third thread"
    assert len([t for t in threading.enumerate() if t.name == "Fake sampler"]) == 2


def test_replacements_are_limited_by_the_cooldown(fake, monkeypatch):
    monkeypatch.setattr(sampler_module, "REPLACEMENT_COOLDOWN_SECONDS", 3600.0)
    fake.start()
    assert wait_until(lambda: fake.passes > 0)
    fake.blocking = True
    assert wait_until(lambda: fake.seconds_since_pass_began() > 0.3)
    first_stuck = fake._thread
    first_block = fake.block
    fake.block = threading.Event()  # the replacement will hang on a new event
    supervisor = WorkerSupervisor({"fake": fake})
    supervisor.check()
    assert supervisor.restarts == {"fake": 1}
    first_block.set()  # the first stuck thread finishes, so only the cooldown stands in the way
    assert wait_until(lambda: not first_stuck.is_alive())
    assert wait_until(lambda: fake.seconds_since_pass_began() > 0.3), "the replacement hangs"
    supervisor.check()
    assert supervisor.restarts == {"fake": 1}, "a second replacement waits for the cooldown"


def test_a_sampler_that_keeps_sampling_is_not_replaced(fake):
    fake.start()
    assert wait_until(lambda: fake.passes > 0)
    supervisor = WorkerSupervisor({"fake": fake})
    for _ in range(3):
        supervisor.check()
        time.sleep(0.1)
    assert supervisor.restarts == {}


def test_a_stopped_sampler_is_neither_restarted_nor_replaced(fake):
    fake.start()
    fake.stop()
    assert not fake._thread.is_alive()
    supervisor = WorkerSupervisor({"fake": fake})
    supervisor.check()
    assert supervisor.restarts == {} and not fake._thread.is_alive()


def test_a_replaced_cpu_thread_does_not_save_its_late_reading(monkeypatch):
    collector = SystemCollector()
    try:
        assert wait_until(lambda: collector.collect().cpu.is_ready)
        monkeypatch.setattr(psutil, "cpu_percent", lambda interval=None: 99.9)
        with collector._lock:
            before = collector._last_sample_mono
        collector._sample_step(collector._generation - 1)  # a retired generation
        assert collector._last_sample_mono == before
        assert collector._last_cpu_percent != 99.9
    finally:
        collector.stop()


def test_a_replaced_network_thread_does_not_save_its_late_reading(monkeypatch):
    collector = NetworkCollector(sample_interval=3600)
    try:
        assert wait_until(lambda: collector._interfaces_throughput)
        late = {"eth-test": SimpleNamespace(bytes_recv=123_456_789, bytes_sent=1, packets_recv=1, packets_sent=1)}
        monkeypatch.setattr(psutil, "net_io_counters", lambda pernic=True: late)
        monkeypatch.setattr(psutil, "net_if_stats", lambda: {})
        time.sleep(0.05)  # Windows' monotonic clock moves in steps of about 16 ms
        with collector._lock:
            before = collector._last_read_mono
        collector._sample_once(collector._generation - 1)  # a retired generation
        assert collector._last_read_mono == before
        assert collector._bytes_recv_total != 123_456_789, "the late reading was not saved"
    finally:
        collector.stop()


# ─── Readiness needs current CPU and network readings ─────────────────────────

@pytest.fixture
def storing(monkeypatch):
    """Samples are being stored, so only the samplers decide readiness."""
    monkeypatch.setattr(health.storage_worker, "telemetry_status", lambda: "LIVE")


def _samplers_current():
    return not health.system_collector.is_stale() and not health.network_collector.is_stale()


def test_ready_while_storage_and_both_samplers_are_current(storing):
    assert wait_until(_samplers_current)
    response = client.get("/api/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_not_ready_when_cpu_readings_are_old_even_though_samples_are_stored(storing, monkeypatch):
    monkeypatch.setattr(health.system_collector, "_last_sample_mono", time.monotonic() - 600)
    monkeypatch.setattr(health.system_collector, "_sample_step", lambda generation: time.sleep(0.05))
    response = client.get("/api/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}, "the public format is unchanged"


def test_not_ready_when_network_readings_are_old(storing, monkeypatch):
    monkeypatch.setattr(health.network_collector, "_last_read_mono", time.monotonic() - 600)
    monkeypatch.setattr(health.network_collector, "_sample_step", lambda generation: time.sleep(0.05))
    assert client.get("/api/health/ready").status_code == 503


@pytest.mark.parametrize("name", ["system_collector", "network_collector"])
def test_not_ready_when_a_sampler_thread_is_dead(storing, monkeypatch, name):
    monkeypatch.setattr(getattr(health, name), "_thread", SimpleNamespace(is_alive=lambda: False))
    assert client.get("/api/health/ready").status_code == 503


def test_an_unreachable_ping_target_does_not_make_the_server_unready(storing, monkeypatch):
    old = health.latency_collector._last_snapshot.model_copy(update={"timestamp": time.time() - 600})
    monkeypatch.setattr(health.latency_collector, "_last_snapshot", old)
    assert wait_until(_samplers_current)
    assert client.get("/api/health/ready").status_code == 200


def test_detailed_health_reports_old_cpu_readings(monkeypatch):
    from backend.tests.conftest import AUTH_HEADERS

    monkeypatch.setattr(health.system_collector, "_last_sample_mono", time.monotonic() - 600)
    monkeypatch.setattr(health.system_collector, "_sample_step", lambda generation: time.sleep(0.05))
    body = client.get("/api/health/detailed", headers=AUTH_HEADERS).json()
    assert body["details"]["workers"]["system"] == "stale"
    assert body["status"] == "degraded"


# ─── End to end on the real CPU sampler: hang, unready, replaced, ready, no leak ──

def _alive(name):
    return [t for t in threading.enumerate() if t.name == name and t.is_alive()]


def test_a_hung_cpu_sampler_is_replaced_and_readiness_recovers(storing, monkeypatch):
    from backend.collectors import system as system_module

    collector = health.system_collector
    monkeypatch.setattr(system_module, "_CPU_STALE_SECONDS", 1.0)
    monkeypatch.setattr(collector, "_stall_after_seconds", 1.0)
    monkeypatch.setattr(collector, "_last_replacement", None)
    monkeypatch.setattr(collector, "_abandoned", None)
    assert wait_until(lambda: client.get("/api/health/ready").status_code == 200)
    # Other tests leave their own SystemCollector threads running, so follow this
    # collector's threads by identity rather than counting by name.
    stuck = collector._thread

    real_step = collector._sample_step
    hung_generation = collector._generation
    release = threading.Event()

    def step(generation):
        if generation == hung_generation:
            release.wait()  # stuck, as inside an operating-system call that never returns
            return
        real_step(generation)

    monkeypatch.setattr(collector, "_sample_step", step)
    try:
        assert wait_until(lambda: client.get("/api/health/ready").status_code == 503, timeout=10), \
            "readiness fails while CPU readings stop"
        supervisor = WorkerSupervisor({"system": collector})
        supervisor.check()
        assert supervisor.restarts == {"system": 1}
        replacement = collector._thread
        assert replacement is not stuck and replacement.is_alive() and stuck.is_alive(), \
            "the stuck thread and its replacement"
        assert wait_until(lambda: client.get("/api/health/ready").status_code == 200, timeout=10), \
            "readiness recovers once the replacement takes readings"
        for _ in range(10):
            supervisor.check()
        assert supervisor.restarts == {"system": 1}, "a working replacement is left alone"
        assert collector._thread is replacement, "no further thread was started"
    finally:
        release.set()
    assert wait_until(lambda: not stuck.is_alive()), "the stuck thread exits once released"
    assert collector._thread is replacement and replacement.is_alive()


def test_supervision_of_healthy_samplers_creates_no_threads():
    assert wait_until(_samplers_current)
    before = {name: len(_alive(name)) for name in ("CPU sampler", "Network sampler")}
    supervisor = WorkerSupervisor({"system": health.system_collector, "network": health.network_collector})
    for _ in range(50):
        supervisor.check()
    assert supervisor.restarts == {}
    # Earlier tests leave stopped collectors asleep in a one-hour wait, so compare counts
    # before and after rather than expecting exactly one thread each.
    assert {name: len(_alive(name)) for name in before} == before
