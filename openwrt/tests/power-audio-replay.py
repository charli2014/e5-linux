#!/usr/bin/env python3
"""enter_deep must re-apply DSP profiles/routes after a real resume, never on a
failed suspend, and must surface a replay failure without blocking the wake."""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import json
import sys
import tempfile

source = (Path(sys.argv[1]) if len(sys.argv) > 1 else
          Path(__file__).resolve().parents[1] / 'overlay/usr/libexec/e5-power-state')
spec = spec_from_file_location('e5_power_state', source,
                               loader=SourceFileLoader('e5_power_state', str(source)))
module = module_from_spec(spec)
spec.loader.exec_module(module)


class FakeOps:
    def __init__(self, suspend_error=None, replay_error=None):
        self.suspend_error = suspend_error
        self.replay_error = replay_error
        self.order = []
        self.logs = []

    def wakelocks(self): return []
    def charger_present(self): return False
    def audio_running(self): return False
    def usb_peer(self): return False
    def usb_cable_data(self): return False
    def usb_power_off(self): return None
    def usb_power_on(self): return None
    def wifi_set(self, on): return None
    def clients(self): return 0

    def suspend(self, test):
        self.order.append('suspend')
        return self.suspend_error

    def audio_replay(self):
        self.order.append('replay')
        return self.replay_error

    def log(self, message): self.logs.append(message)


def machine(ops):
    directory = tempfile.TemporaryDirectory()
    root = Path(directory.name)
    (root / 'e5-power.json').write_text(json.dumps({'wake_on_client': True}))
    result = module.Machine(ops, root / 'e5-power.json', root / 'state.json',
                            root / 'marker.json', clock=lambda: 1000.0)
    return result, directory


def check(condition, message):
    if not condition:
        raise SystemExit(message)


ops = FakeOps()
m, kept = machine(ops)
m.enter_deep(1000.0)
check(ops.order == ['suspend', 'replay'], 'Replay did not follow the resume')
check(m.state == 'IDLE', 'Wake went to %s instead of IDLE' % m.state)

ops = FakeOps(suspend_error='EBUSY')
m, kept = machine(ops)
m.enter_deep(1000.0)
check(ops.order == ['suspend'], 'Failed suspend still replayed')
check((m.last_error or '').startswith('suspend failed'), 'Suspend failure not reported')

ops = FakeOps(replay_error='no sprdphone card')
m, kept = machine(ops)
m.enter_deep(1000.0)
check(ops.order == ['suspend', 'replay'], 'Replay missing')
check('audio replay failed' in (m.last_error or ''), 'Replay failure not reported')
check(any('audio replay failed' in line for line in ops.logs), 'Replay failure not logged')
check(m.state == 'IDLE', 'Replay failure blocked the wake')

print('PASS: replay runs only after a successful resume, its failure is logged '
      'and never blocks the wake')
