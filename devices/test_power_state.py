#!/usr/bin/env python3
"""State-machine tests for e5-power-state (ONLINE -> IDLE -> DEEP).

The daemon is loaded with runpy and driven with fake system operations and a
manual clock, so no radio, service or suspend is ever touched. Ops.suspend's
pm_test staging is exercised against a temporary sysfs tree.
"""
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
NS = runpy.run_path(str(HERE.parent / 'openwrt/overlay/usr/libexec/e5-power-state'))
Machine = NS['Machine']
Ops = NS['Ops']
load_config = NS['load_config']


class FakeOps:
    def __init__(self):
        self.policy = [True, True]
        self.client_count = 0
        self.usb = False
        self.bright = 0
        self.audio = False
        self.locks = []
        self.upgrade = False
        self.radio_error = None
        self.wifi_down_error = None
        self.suspend_error = None
        self.replay_error = None
        self.usb_cable = False
        self.charger = False
        self.usb_off_error = None
        self.usb_on_error = None
        self.on_suspend = None
        self.passwall_installed = False
        self.passwall_user_enabled = False
        self.passwall_stamp = None
        self.service_errors = {}
        self.calls = []

    def radio_policy(self):
        return list(self.policy)

    def radio_set(self, slot, enabled):
        self.calls.append(('radio', slot, enabled))
        if self.radio_error is None:
            self.policy[slot] = enabled  # data-sim persists the policy
        return self.radio_error

    def service(self, name, on):
        self.calls.append(('service', name, on))
        return self.service_errors.get((name, on))

    def passwall_available(self):
        return self.passwall_installed

    def passwall_mtime(self):
        return self.passwall_stamp

    def passwall_enabled(self):
        return self.passwall_user_enabled

    def wifi_set(self, on):
        self.calls.append(('wifi', on))
        return None if on else self.wifi_down_error

    def clients(self):
        return self.client_count

    def usb_peer(self):
        return self.usb

    def usb_cable_data(self):
        return self.usb_cable

    def brightness(self):
        return self.bright

    def audio_running(self):
        return self.audio

    def upgrade_locked(self):
        return self.upgrade

    def wakelocks(self):
        return list(self.locks)

    def charger_present(self):
        return self.charger

    def usb_power_off(self):
        self.calls.append(('usb_off',))
        return self.usb_off_error

    def usb_power_on(self):
        self.calls.append(('usb_on',))
        return self.usb_on_error

    def suspend(self, test):
        self.calls.append(('suspend', test))
        if self.on_suspend:
            self.on_suspend()
        return self.suspend_error

    def wan_resume(self):
        self.calls.append(('wan',))

    def audio_replay(self):
        self.calls.append(('audio_replay',))
        return self.replay_error

    def log(self, message):
        pass


class PowerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'e5-power.json'
        self.state_file = self.root / 'run/e5-power.json'
        self.marker = self.root / 'etc/e5/power-radio-restore.json'
        self.now = [1000.0]
        self.ops = FakeOps()
        self.write_config(idle_min=1, deep_min=0)
        self.machine = self.make_machine()

    def write_config(self, **kwargs):
        cfg = {'idle_min': 0, 'deep_min': 0, 'hold_awake_min': 5, 'inhibit': False}
        cfg.update(kwargs)
        self.config.write_text(json.dumps(cfg))
        if hasattr(self, 'machine'):
            self.machine.config_mtime = None

    def make_machine(self):
        machine = Machine(self.ops, self.config, self.state_file, self.marker,
                          clock=lambda: self.now[0], defaults_path=None)
        machine.boot()
        return machine

    def advance(self, seconds):
        self.now[0] += seconds
        self.machine.tick(self.now[0])

    def reach_idle(self):
        self.advance(301)  # boot hold expires, idle timer arms
        self.advance(60)   # idle_min = 1
        self.assertEqual(self.machine.state, 'IDLE')

    def published(self):
        return json.loads(self.state_file.read_text())

    def test_disabled_by_default(self):
        self.config.unlink()
        self.machine = self.make_machine()
        self.advance(86400)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertEqual([c for c in self.ops.calls
                          if c[0] in ('radio', 'service', 'wifi', 'suspend')], [])

    def test_idle_after_timeout(self):
        self.reach_idle()
        self.assertIn(('radio', 0, False), self.ops.calls)
        self.assertIn(('radio', 1, False), self.ops.calls)
        self.assertIn(('service', 't551m-sim-status', False), self.ops.calls)
        self.assertIn(('service', 'e5-bt', False), self.ops.calls)
        self.assertNotIn(('wifi', False), self.ops.calls)  # hotspot kept
        self.assertEqual(json.loads(self.marker.read_text()), {'enabled': [True, True]})

    def test_idle_wake_on_client(self):
        self.reach_idle()
        self.ops.client_count = 1
        self.advance(5)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertIn(('radio', 0, True), self.ops.calls)
        self.assertIn(('radio', 1, True), self.ops.calls)
        self.assertIn(('service', 'e5-bt', True), self.ops.calls)
        self.assertIn(('wan',), self.ops.calls)
        self.assertFalse(self.marker.exists())
        self.ops.client_count = 0
        self.advance(60)  # hold-awake keeps it ONLINE past idle_min
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_idle_keeps_cellular_and_bt_when_configured(self):
        self.write_config(idle_min=1, keep_radio=True, keep_bt=True)
        self.reach_idle()
        self.assertFalse([c for c in self.ops.calls if c[0] == 'radio'])
        self.assertNotIn(('service', 't551m-sim-status', False), self.ops.calls)
        self.assertNotIn(('service', 'e5-bt', False), self.ops.calls)
        self.assertFalse(self.marker.exists())
        self.advance(5)  # radios read back on; that must not self-wake
        self.assertEqual(self.machine.state, 'IDLE')

    def test_idle_keeps_bluetooth_only(self):
        self.write_config(idle_min=1, keep_bt=True)
        self.reach_idle()
        self.assertIn(('radio', 0, False), self.ops.calls)
        self.assertIn(('service', 't551m-sim-status', False), self.ops.calls)
        self.assertNotIn(('service', 'e5-bt', False), self.ops.calls)

    def test_enabling_keep_radio_in_idle_wakes(self):
        self.reach_idle()
        self.write_config(idle_min=1, keep_radio=True)
        self.advance(5)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertIn(('radio', 0, True), self.ops.calls)
        self.assertFalse(self.marker.exists())

    def test_wake_does_not_touch_wifi(self):
        self.reach_idle()
        self.ops.client_count = 2
        self.advance(5)
        self.assertEqual([c for c in self.ops.calls if c[0] == 'wifi'], [])

    def test_deep_after_idle(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.advance(60)  # deep timer arms
        self.advance(60)  # enter DEEP, fake suspend returns immediately
        self.assertIn(('wifi', False), self.ops.calls)
        self.assertIn(('suspend', False), self.ops.calls)
        self.assertIn(('audio_replay',), self.ops.calls)
        names = [c[0] for c in self.ops.calls]
        self.assertLess(names.index('suspend'), names.index('audio_replay'))
        self.assertIn(('wifi', True), self.ops.calls)
        self.assertIn(('radio', 0, True), self.ops.calls)
        self.assertIn(('service', 't551m-sim-status', True), self.ops.calls)
        self.assertIn(('wan',), self.ops.calls)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertFalse(self.marker.exists())

    def test_no_client_deep_wake_resuspends_quickly(self):
        self.write_config(idle_min=1, deep_min=1, wake_on_client=True)
        self.reach_idle()
        self.ops.on_suspend = lambda: self.now.__setitem__(0, self.now[0] + 600)
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertEqual(self.machine.deep_deadline, self.now[0] + 10)
        self.assertNotIn(('radio', 0, True), self.ops.calls)
        self.advance(15)
        self.assertEqual([c for c in self.ops.calls if c == ('suspend', False)],
                         [('suspend', False), ('suspend', False)])

    def test_quick_resume_skipped_after_suspend_failure(self):
        self.write_config(idle_min=1, deep_min=1, wake_on_client=True)
        self.reach_idle()
        self.ops.suspend_error = 'EBUSY'
        self.ops.on_suspend = lambda: self.now.__setitem__(0, self.now[0] + 600)
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertIsNone(self.machine.deep_deadline)

    def test_quick_resume_skipped_after_short_sleep(self):
        self.write_config(idle_min=1, deep_min=1, wake_on_client=True)
        self.reach_idle()
        self.ops.on_suspend = lambda: self.now.__setitem__(0, self.now[0] + 30)
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertIsNone(self.machine.deep_deadline)

    def test_deep_unbinds_usb_around_suspend(self):
        self.write_config(idle_min=1, deep_min=1, deep_usb_off=True)
        self.reach_idle()
        self.advance(60)
        self.advance(60)
        names = [call[0] for call in self.ops.calls]
        self.assertLess(names.index('usb_off'), names.index('suspend'))
        self.assertLess(names.index('suspend'), names.index('usb_on'))
        self.assertLess(names.index('usb_on'), self.ops.calls.index(('wifi', True)))

    def test_deep_keeps_usb_for_data_cable(self):
        self.write_config(idle_min=1, deep_min=1, deep_usb_off=True)
        self.reach_idle()
        self.ops.usb_cable = True
        self.advance(60)
        self.advance(60)
        self.assertIn(('suspend', False), self.ops.calls)
        self.assertNotIn(('usb_off',), self.ops.calls)
        self.assertNotIn(('usb_on',), self.ops.calls)

    def test_deep_survives_usb_off_failure(self):
        self.write_config(idle_min=1, deep_min=1, deep_usb_off=True)
        self.reach_idle()
        self.ops.usb_off_error = 'unbind failed'
        self.advance(60)
        self.advance(60)
        self.assertIn(('suspend', False), self.ops.calls)
        self.assertIn(('usb_on',), self.ops.calls)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_deep_keeps_usb_when_disabled(self):
        self.write_config(idle_min=1, deep_min=1, deep_usb_off=False)
        self.reach_idle()
        self.advance(60)
        self.advance(60)
        self.assertIn(('suspend', False), self.ops.calls)
        self.assertNotIn(('usb_off',), self.ops.calls)

    def test_deep_blocked_while_charging(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.charger = True
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertEqual(self.machine.deep_blocked, 'charger connected')
        self.assertNotIn(('wifi', False), self.ops.calls)
        self.assertNotIn(('suspend', False), self.ops.calls)
        self.assertEqual(self.published()['deep_in'], 300)

    def test_deep_test_flag_passed_to_suspend(self):
        self.write_config(idle_min=1, deep_min=1, deep_test=True)
        self.reach_idle()
        self.advance(60)
        self.advance(60)
        self.assertIn(('suspend', True), self.ops.calls)

    def test_deep_blocked_by_sipa_wakelock(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.locks = ['sipa_wakelock']
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertEqual(self.machine.deep_blocked, 'SIPA wakelock still held')
        self.assertNotIn(('suspend', False), self.ops.calls)
        self.assertEqual(self.published()['deep_in'], 300)

    def test_deep_blocked_by_wcn_shutdown_timeout(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.wifi_down_error = 'WCN SDIO shutdown timed out'
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertEqual(self.machine.last_error,
                         'hotspot off failed: WCN SDIO shutdown timed out')
        self.assertNotIn(('suspend', False), self.ops.calls)
        self.assertEqual(self.published()['deep_in'], 300)

    def test_deep_blocked_by_audio(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.audio = True
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertEqual(self.machine.deep_blocked, 'audio playing')

    def test_deep_blocked_by_unreadable_wakelocks(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.locks = ['unknown']
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'IDLE')
        self.assertEqual(self.machine.deep_blocked, 'wakelock state unreadable')
        self.assertNotIn(('suspend', False), self.ops.calls)

    def test_deep_resume_after_blocked_retry(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.locks = ['sipa']
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.deep_blocked, 'SIPA wakelock still held')
        self.ops.locks = []
        self.advance(300)
        self.assertIn(('suspend', False), self.ops.calls)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_suspend_failure_returns_online(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.suspend_error = 'write error'
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertIn('suspend failed', self.machine.last_error)
        self.assertNotIn(('audio_replay',), self.ops.calls)
        self.assertIn(('wifi', True), self.ops.calls)
        self.assertIn(('radio', 1, True), self.ops.calls)

    def test_audio_replay_failure_is_logged_without_blocking_resume(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.ops.replay_error = 'no sprdphone card'
        self.advance(60)
        self.advance(60)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertIn('audio replay failed', self.machine.last_error)

    def test_upgrade_lock_wakes(self):
        self.reach_idle()
        self.ops.upgrade = True
        self.advance(5)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertIn(('radio', 0, True), self.ops.calls)

    def test_inhibit_prevents_and_wakes(self):
        self.write_config(idle_min=1, inhibit=True)
        self.advance(3600)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.write_config(idle_min=1)
        self.reach_idle()
        self.write_config(idle_min=1, inhibit=True)
        self.advance(5)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_boot_restores_marker(self):
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.write_text(json.dumps({'enabled': [True, False]}))
        self.machine = self.make_machine()
        self.assertIn(('radio', 0, True), self.ops.calls)
        self.assertNotIn(('radio', 1, True), self.ops.calls)
        self.assertFalse(self.marker.exists())

    def test_radio_failure_aborts_idle(self):
        self.ops.radio_error = 'modem busy'
        self.advance(301)
        self.advance(60)
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertIn(('radio', 0, True), self.ops.calls)  # rolled back
        # 回滚失败时保留恢复标记，直到后续重试成功才清除
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.published()['idle_in'], 300)
        self.ops.radio_error = None
        self.advance(15)
        self.assertFalse(self.marker.exists())
        self.assertIsNone(self.machine.last_error)

    def test_deep_radio_restore_failure_keeps_marker_and_retries(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.advance(60)  # deep timer arms
        self.ops.radio_error = 'modem not ready'
        self.advance(60)  # enter DEEP, resume fails radio restore
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertTrue(self.marker.exists())
        self.assertIn('modem not ready', self.machine.last_error)
        # 重试成功前不应再次进入 IDLE
        self.ops.radio_error = None
        self.advance(15)
        self.assertFalse(self.marker.exists())
        self.assertIsNone(self.machine.last_error)
        self.assertEqual(self.ops.policy, [True, True])

    def test_short_episode_backoff(self):
        self.reach_idle()
        self.ops.client_count = 1
        self.advance(30)  # episode < 120 s
        self.assertEqual(self.machine.state, 'ONLINE')
        self.assertEqual(self.machine.multiplier, 2)
        self.ops.client_count = 0
        self.advance(301)  # hold expires, timer arms at 2x
        self.assertEqual(self.published()['idle_in'], 120)

    def test_long_episode_resets_backoff(self):
        self.reach_idle()
        self.advance(130)
        self.ops.client_count = 1
        self.advance(5)
        self.assertEqual(self.machine.multiplier, 1)

    def test_usb_peer_blocks_idle(self):
        self.ops.usb = True
        self.advance(3600)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_brightness_blocks_idle(self):
        self.ops.bright = 130
        self.advance(3600)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_unknown_clients_block_idle(self):
        self.ops.client_count = None
        self.advance(3600)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_radio_policy_change_wakes(self):
        self.reach_idle()
        self.ops.policy = [True, False]  # user re-enabled a SIM elsewhere
        self.advance(5)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_persisted_off_readback_stays_idle(self):
        self.reach_idle()
        self.assertEqual(self.ops.radio_policy(), [False, False])
        for _ in range(5):
            self.advance(5)
        self.assertEqual(self.machine.state, 'IDLE')

    def test_config_disable_wakes(self):
        self.reach_idle()
        self.write_config(idle_min=0)
        self.advance(5)
        self.assertEqual(self.machine.state, 'ONLINE')

    def test_config_deep_change_rearms(self):
        self.write_config(idle_min=1, deep_min=1)
        self.reach_idle()
        self.advance(30)
        self.write_config(idle_min=1, deep_min=5)
        self.advance(5)
        self.assertEqual(self.published()['deep_in'], 300)

    def test_state_file_published(self):
        self.advance(301)
        data = self.published()
        self.assertEqual(data['state'], 'ONLINE')
        self.assertEqual(data['idle_in'], 60)
        self.assertEqual(data['config']['idle_min'], 1)

    def test_load_config_validation(self):
        self.config.write_text('{"idle_min": -1}')
        cfg, error = load_config(self.config)
        self.assertIsNotNone(error)
        self.assertEqual(cfg['idle_min'], 0)
        self.config.write_text('{"bogus": 1}')
        cfg, error = load_config(self.config)
        self.assertIsNotNone(error)
        self.config.write_text('{"inhibit": "yes"}')
        cfg, error = load_config(self.config)
        self.assertIsNotNone(error)
        self.config.write_text('{"idle_min": 30, "deep_min": 30}')
        cfg, error = load_config(self.config)
        self.assertIsNone(error)
        self.assertEqual(cfg['deep_min'], 30)


class WifiShutdownTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ops = Ops(self.root)
        self.device = self.root / 'sys/bus/sdio/devices/mmc2:0001'
        self.device.mkdir(parents=True)
        self.ops.wifi_sdio_devices = lambda: [self.device]

    def _run(self, returncode=0, stderr=''):
        def run(args, timeout=60, stdin=None):
            return subprocess.CompletedProcess(args, returncode, '', stderr)
        self.ops.run = run

    def test_selects_only_the_sdiohal_driver(self):
        other = self.root / 'sys/bus/sdio/devices/mmc1:0001'
        other.mkdir()
        real_resolve = Path.resolve
        def resolve(path, *args, **kwargs):
            if path == self.device / 'driver':
                return Path('/sys/bus/sdio/drivers/sdiohal')
            if path == other / 'driver':
                return Path('/sys/bus/sdio/drivers/other')
            return real_resolve(path, *args, **kwargs)
        with mock.patch.object(Path, 'resolve', resolve):
            self.assertEqual(self.ops.wifi_sdio_devices(), [self.device])

    def test_waits_until_wcn_sdio_device_is_removed(self):
        self._run()
        def remove_device(_):
            self.device.rmdir()
        with mock.patch.object(NS['time'], 'sleep', side_effect=remove_device), \
                mock.patch.object(NS['time'], 'monotonic', side_effect=[0, 0]):
            self.assertIsNone(self.ops.wifi_set(False))
        self.assertFalse(self.device.exists())

    def test_timeout_prevents_suspend_when_wcn_sdio_remains(self):
        self._run()
        with mock.patch.object(NS['time'], 'monotonic', side_effect=[0, 16]):
            self.assertEqual(self.ops.wifi_set(False), 'WCN SDIO shutdown timed out')
        self.assertTrue(self.device.exists())

    def test_unreadable_sdio_state_does_not_run_wifi(self):
        self.ops.wifi_sdio_devices = lambda: None
        self._run()
        self.ops.run = mock.Mock()
        self.assertEqual(self.ops.wifi_set(False), 'WCN SDIO state unreadable')
        self.ops.run.assert_not_called()

    def test_unreadable_device_during_wait_prevents_suspend(self):
        self._run()
        real_stat = Path.stat
        def stat(path, *args, **kwargs):
            if path == self.device:
                raise PermissionError('unreadable')
            return real_stat(path, *args, **kwargs)
        with mock.patch.object(Path, 'stat', stat), \
                mock.patch.object(NS['time'], 'monotonic', return_value=0):
            self.assertEqual(self.ops.wifi_set(False), 'WCN SDIO state unreadable')


class SuspendStagingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        power = self.root / 'sys/power'
        power.mkdir(parents=True)
        (power / 'state').write_text('')
        (power / 'pm_test').write_text('none\n')
        self.ops = Ops(self.root)

    def test_real_suspend_leaves_pm_test_alone(self):
        error = self.ops.suspend(False)
        self.assertIsNone(error)
        self.assertEqual((self.root / 'sys/power/state').read_text(), 'mem\n')
        self.assertEqual((self.root / 'sys/power/pm_test').read_text(), 'none\n')

    def test_staged_suspend_resets_pm_test(self):
        error = self.ops.suspend(True)
        self.assertIsNone(error)
        self.assertEqual((self.root / 'sys/power/pm_test').read_text(), 'none\n')

    def test_staged_suspend_resets_pm_test_on_failure(self):
        state = self.root / 'sys/power/state'
        state.unlink()
        state.mkdir()  # writing raises IsADirectoryError (OSError)
        error = self.ops.suspend(True)
        self.assertIsNotNone(error)
        self.assertEqual((self.root / 'sys/power/pm_test').read_text(), 'none\n')


class ServicePathTest(unittest.TestCase):
    """Real Ops.service must invoke <root>/etc/init.d/<name>, not a str/str join."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'etc/init.d').mkdir(parents=True)
        self.ops = Ops(self.root)
        self.calls = []

    def _run(self, returncode=0, stderr=''):
        def run(args, timeout=60, stdin=None):
            self.calls.append((args, timeout))
            return subprocess.CompletedProcess(args, returncode, '', stderr)
        self.ops.run = run

    def test_start_stop_use_init_script_path(self):
        self._run()
        self.assertIsNone(self.ops.service('e5-bt', True))
        self.assertIsNone(self.ops.service('t551m-sim-status', False))
        self.assertEqual([c[0] for c in self.calls], [
            [str(self.root / 'etc/init.d/e5-bt'), 'start'],
            [str(self.root / 'etc/init.d/t551m-sim-status'), 'stop'],
        ])

    def test_failure_returns_stderr(self):
        self._run(returncode=1, stderr='init failed\n')
        self.assertEqual(self.ops.service('e5-bt', True), 'init failed\n')


class WakelockReadTest(unittest.TestCase):
    """Ops.wakelocks against a fake sysfs tree, rows in device tab format."""

    HEADER = ('name\tactive_count\tevent_count\twakeup_count\texpire_count\t'
              'active_since\ttotal_time\tmax_time\tlast_change\tprevent_suspend_time\n')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'sys/power').mkdir(parents=True)
        (self.root / 'sys/kernel/debug').mkdir(parents=True)
        (self.root / 'sys/power/wake_lock').write_text('')
        self.ops = Ops(self.root)

    def write_sources(self, rows):
        (self.root / 'sys/kernel/debug/wakeup_sources').write_text(self.HEADER + rows)

    def test_active_kernel_sipa_lock_visible_with_empty_wake_lock(self):
        self.write_sources('soc:ipa-apb:sipa-dele\t20\t20\t0\t0\t33359\t548035\t251972\t576815\t0\n')
        self.assertIn('soc:ipa-apb:sipa-dele', self.ops.wakelocks())

    def test_released_kernel_source_not_listed(self):
        self.write_sources('sipa_dele\t20480\t20480\t0\t0\t0\t548035\t251972\t576815\t0\n')
        self.assertEqual(self.ops.wakelocks(), [])

    def test_userspace_locks_still_listed(self):
        (self.root / 'sys/power/wake_lock').write_text('e5-upgrade\n')
        self.write_sources('')
        self.assertEqual(self.ops.wakelocks(), ['e5-upgrade'])

    def test_unreadable_sources_fail_closed(self):
        self.assertIn('unknown', self.ops.wakelocks())

    def test_unreadable_wake_lock_fail_closed(self):
        (self.root / 'sys/power/wake_lock').unlink()
        self.write_sources('')
        self.assertIn('unknown', self.ops.wakelocks())


class UsbPowerTest(unittest.TestCase):
    """Ops.usb_power_off/on against a fake platform driver tree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.drivers = self.root / 'sys/bus/platform/drivers'
        self.devices = self.root / 'sys/bus/platform/devices'
        for driver in ('dwc3', 'dwc3-of-simple'):
            directory = self.drivers / driver
            directory.mkdir(parents=True)
            (directory / 'bind').write_text('')
            (directory / 'unbind').write_text('')
        self.udc = self.root / 'sys/class/udc/25100000.dwc3'
        self.udc.mkdir(parents=True)
        (self.udc / 'state').write_text('not attached\n')
        self.gadget = self.root / 'sys/kernel/config/usb_gadget/linux'
        self.gadget.mkdir(parents=True)
        (self.gadget / 'UDC').write_text('25100000.dwc3\n')
        supply = self.root / 'sys/class/power_supply/battery'
        supply.mkdir(parents=True)
        (supply / 'usb_type').write_text('[Unknown] SDP DCP CDP C\n')
        self.ops = Ops(self.root)

    def link(self, device, driver):
        path = self.devices / device
        path.mkdir(parents=True, exist_ok=True)
        (path / 'driver').symlink_to(self.drivers / driver)

    def record(self, call):
        writes = []
        real = Path.write_text

        def recording(path, data, *args, **kwargs):
            writes.append((str(path), data))
            return real(path, data, *args, **kwargs)

        with mock.patch.object(Path, 'write_text', recording):
            self.result = call()
        return writes

    def test_off_unbinds_core_then_glue(self):
        self.link('25100000.dwc3', 'dwc3')
        self.link('25100000.usb3', 'dwc3-of-simple')
        writes = self.record(self.ops.usb_power_off)
        self.assertIsNone(self.result)
        self.assertEqual([(Path(path).relative_to(self.root).as_posix(), data)
                          for path, data in writes],
                         [('sys/bus/platform/drivers/dwc3/unbind', '25100000.dwc3\n'),
                          ('sys/bus/platform/drivers/dwc3-of-simple/unbind', '25100000.usb3\n')])

    def test_off_keeps_gadget_for_data_host(self):
        (self.udc / 'state').write_text('configured\n')
        writes = self.record(self.ops.usb_power_off)
        self.assertIsNone(self.result)
        self.assertEqual(writes, [])

    def test_off_keeps_gadget_for_data_cable(self):
        (self.root / 'sys/class/power_supply/battery/usb_type').write_text('[SDP] SDP DCP\n')
        writes = self.record(self.ops.usb_power_off)
        self.assertIsNone(self.result)
        self.assertEqual(writes, [])

    def test_on_binds_core_and_clears_stale_udc_name(self):
        self.link('25100000.usb3', 'dwc3-of-simple')
        (self.devices / '25100000.dwc3').mkdir(parents=True)
        (self.root / 'sys/class/power_supply/battery/usb_type').write_text('[SDP] SDP DCP\n')
        (self.root / 'sys/class/net/usb0').mkdir(parents=True)
        (self.root / 'sys/class/net/usb0/carrier').write_text('1\n')
        writes = self.record(self.ops.usb_power_on)
        self.assertIsNone(self.result)
        self.assertEqual([(Path(path).relative_to(self.root).as_posix(), data)
                          for path, data in writes],
                         [('sys/bus/platform/drivers/dwc3/bind', '25100000.dwc3\n'),
                          ('sys/kernel/config/usb_gadget/linux/UDC', '\n'),
                          ('sys/kernel/config/usb_gadget/linux/UDC', '25100000.dwc3\n')])

    def test_on_rejoins_usb0_to_lan(self):
        self.link('25100000.usb3', 'dwc3-of-simple')
        self.link('25100000.dwc3', 'dwc3')
        (self.root / 'sys/class/net/usb0').mkdir(parents=True)
        script = self.root / 'etc/hotplug.d/iface/10-e5-usb0'
        script.parent.mkdir(parents=True)
        marker = self.root / 'joined'
        script.write_text('echo "$INTERFACE $ACTION" > %s\n' % marker)
        self.record(self.ops.usb_power_on)
        self.assertIsNone(self.result)
        self.assertEqual(marker.read_text().strip(), 'lan ifupdate')

    def test_cable_data_types(self):
        path = self.root / 'sys/class/power_supply/battery/usb_type'
        for text, expected in (('[SDP] SDP DCP\n', True), ('[CDP] SDP CDP\n', True),
                               ('[DCP] SDP DCP\n', False), ('[Unknown] SDP\n', False)):
            path.write_text(text)
            self.assertEqual(self.ops.usb_cable_data(), expected)
        path.unlink()
        self.assertTrue(self.ops.usb_cable_data())


class ChargerPresentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.supply = self.root / 'sys/class/power_supply'
        (self.supply / 'battery').mkdir(parents=True)
        self.ops = Ops(self.root)

    def test_usb_online(self):
        (self.supply / 'usb').mkdir()
        online = self.supply / 'usb/online'
        online.write_text('0\n')
        self.assertFalse(self.ops.charger_present())
        online.write_text('1\n')
        self.assertTrue(self.ops.charger_present())

    def test_battery_status_without_online_files(self):
        status = self.supply / 'battery/status'
        status.write_text('Discharging\n')
        self.assertFalse(self.ops.charger_present())
        status.write_text('Charging\n')
        self.assertTrue(self.ops.charger_present())
        status.write_text('Full\n')
        self.assertTrue(self.ops.charger_present())

    def test_missing_state_is_not_charging(self):
        self.assertFalse(self.ops.charger_present())


class ClientsFilterTest(unittest.TestCase):
    def test_only_authorized_clients_count_as_activity(self):
        ops = Ops()
        payload = json.dumps({'clients': {
            'aa:bb:cc:dd:ee:01': {'auth': True, 'assoc': True, 'authorized': False},
            'aa:bb:cc:dd:ee:02': {'auth': True, 'assoc': True, 'authorized': True},
        }})
        def fake_run(args, **kw):
            if args[:2] == ['ubus', 'list']:
                return subprocess.CompletedProcess(args, 0, 'hostapd.wlan0\n', '')
            return subprocess.CompletedProcess(args, 0, payload, '')
        ops.run = fake_run
        self.assertEqual(ops.clients(), 1)

    def test_unauthorized_only_returns_zero(self):
        ops = Ops()
        payload = json.dumps({'clients': {
            'e6:d5:7e:30:12:23': {'auth': True, 'assoc': True, 'authorized': False},
        }})
        def fake_run(args, **kw):
            if args[:2] == ['ubus', 'list']:
                return subprocess.CompletedProcess(args, 0, 'hostapd.wlan0\n', '')
            return subprocess.CompletedProcess(args, 0, payload, '')
        ops.run = fake_run
        self.assertEqual(ops.clients(), 0)


class BoardDefaultsTest(unittest.TestCase):
    def test_new_flags_inherit_board_defaults(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'etc').mkdir()
        (root / 'usr/share/e5-power').mkdir(parents=True)
        (root / 'run').mkdir()
        defaults = root / 'usr/share/e5-power/defaults.json'
        defaults.write_text(json.dumps({
            'idle_min': 30, 'deep_min': 0, 'hold_awake_min': 5, 'inhibit': False,
            'wake_on_client': True, 'keep_radio': True, 'keep_bt': True, 'deep_usb_off': True}))
        config = root / 'etc/e5-power.json'
        config.write_text(json.dumps({'idle_min': 30}))
        machine = Machine(FakeOps(), config, root / 'run/e5-power.json', root / 'marker.json',
                          clock=lambda: 1000.0, defaults_path=defaults)
        self.assertTrue(machine.config['keep_radio'])
        self.assertTrue(machine.config['keep_bt'])
        self.assertTrue(machine.config['deep_usb_off'])
        pc = runpy.run_path(str(HERE.parent / 'openwrt/luci-app-t551m/root/usr/libexec/unisoc-modem/power-control'))
        ctrl = pc['Control'](root)
        self.assertTrue(ctrl.config()['deep_usb_off'])
        result = ctrl.apply({'keep_radio': False, 'keep_bt': False, 'deep_usb_off': False}, True)
        self.assertFalse(result['config']['keep_radio'])
        self.assertFalse(result['config']['keep_bt'])
        self.assertFalse(result['config']['deep_usb_off'])


class WakeOnClientTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'e5-power.json'
        self.defaults = self.root / 'defaults.json'
        self.state_file = self.root / 'run/e5-power.json'
        self.marker = self.root / 'etc/e5/power-radio-restore.json'
        self.now = [1000.0]
        self.ops = FakeOps()
        self.defaults.write_text(json.dumps({
            'idle_min': 30, 'deep_min': 0, 'hold_awake_min': 5,
            'inhibit': False, 'wake_on_client': True
        }))
        self.config.write_text(json.dumps({
            'idle_min': 1, 'deep_min': 1, 'hold_awake_min': 5, 'inhibit': False
        }))

    def make_machine(self):
        m = Machine(self.ops, self.config, self.state_file, self.marker,
                    clock=lambda: self.now[0], defaults_path=self.defaults)
        m.boot()
        return m

    def tick(self, m, seconds):
        self.now[0] += seconds
        m.tick(self.now[0])

    def test_missing_key_inherits_board_default_and_explicit_false_is_kept(self):
        m = self.make_machine()
        self.assertTrue(m.config['wake_on_client'])
        # power-control 同样继承 board defaults 并允许写入布尔开关
        pc = runpy.run_path(str(HERE.parent / 'openwrt/luci-app-t551m/root/usr/libexec/unisoc-modem/power-control'))
        ctrl = pc['Control'](self.root)
        ctrl.config_path = self.config
        ctrl.defaults_path = self.defaults
        ctrl.state_path = self.state_file
        self.assertTrue(ctrl.config()['wake_on_client'])
        res = ctrl.apply({'wake_on_client': False}, True)
        self.assertFalse(res['config']['wake_on_client'])
        self.config.write_text(json.dumps({
            'idle_min': 1, 'deep_min': 1, 'hold_awake_min': 5,
            'inhibit': False, 'wake_on_client': False
        }))
        os.utime(self.config, (1800000001, 1800000001))
        m.tick(self.now[0])
        self.assertFalse(m.config['wake_on_client'])

    def test_deep_wake_without_client_stays_idle_and_screen_on_keeps_cellular_off(self):
        m = self.make_machine()
        self.tick(m, 301)  # hold expires
        self.tick(m, 60)   # IDLE
        self.tick(m, 60)   # deep timer arms
        self.ops.calls.clear()
        self.tick(m, 60)   # DEEP -> suspend returns without clients
        self.assertEqual(m.state, 'IDLE')
        self.assertIn(('wifi', True), self.ops.calls)
        self.assertFalse(any(c[0] == 'radio' and c[2] is True for c in self.ops.calls))
        self.assertNotIn(('wan',), self.ops.calls)
        self.assertTrue(self.marker.exists())
        # 亮屏查看时间/状态：不拉起基带，但暂停深睡倒计时
        self.ops.bright = 120
        self.tick(m, 60)
        self.assertEqual(m.state, 'IDLE')
        self.assertIsNone(m.deep_deadline)
        self.assertFalse(any(c[0] == 'radio' and c[2] is True for c in self.ops.calls))
        # 息屏后继续等待，无客户端时直接重新进入 DEEP
        self.ops.bright = 0
        self.tick(m, 5)
        self.tick(m, 60)
        self.assertEqual(sum(1 for c in self.ops.calls if c == ('suspend', False)), 2)

    def test_wifi_or_usb_client_wakes_from_idle_to_online(self):
        m = self.make_machine()
        self.tick(m, 301)
        self.tick(m, 60)
        self.tick(m, 60)
        self.tick(m, 60)  # DEEP 后留在 IDLE
        self.assertEqual(m.state, 'IDLE')
        self.ops.calls.clear()
        self.ops.client_count = 1
        self.tick(m, 5)
        self.assertEqual(m.state, 'ONLINE')
        self.assertIn(('radio', 0, True), self.ops.calls)
        self.assertIn(('wan',), self.ops.calls)
        self.assertFalse(self.marker.exists())


class PasswallGateTest(unittest.TestCase):
    """IDLE stops PassWall, a client wake starts it, the user switch wins."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'e5-power.json'
        self.state_file = self.root / 'run/e5-power.json'
        self.marker = self.root / 'etc/e5/power-radio-restore.json'
        self.now = [1000.0]
        self.ops = FakeOps()
        self.ops.passwall_installed = True
        self.ops.passwall_stamp = 1
        self.config.write_text(json.dumps({
            'idle_min': 1, 'deep_min': 1, 'hold_awake_min': 5,
            'inhibit': False, 'wake_on_client': True
        }))

    def make_machine(self):
        m = Machine(self.ops, self.config, self.state_file, self.marker,
                    clock=lambda: self.now[0], defaults_path=None)
        m.boot()
        return m

    def tick(self, m, seconds):
        self.now[0] += seconds
        m.tick(self.now[0])

    def passwall_calls(self):
        return [c for c in self.ops.calls if c[0] == 'service' and c[1] == 'passwall']

    def reach_idle(self, m):
        self.tick(m, 301)
        self.tick(m, 60)
        self.assertEqual(m.state, 'IDLE')

    def test_disabled_switch_leaves_passwall_alone(self):
        m = self.make_machine()
        self.reach_idle(m)
        self.ops.client_count = 1
        self.tick(m, 5)
        self.assertEqual(m.state, 'ONLINE')
        self.assertEqual(self.passwall_calls(), [])

    def test_enabled_switch_stops_in_idle_and_starts_for_client(self):
        self.ops.passwall_user_enabled = True
        m = self.make_machine()
        self.reach_idle(m)
        self.assertEqual(self.passwall_calls(), [('service', 'passwall', False)])
        self.ops.calls.clear()
        self.ops.client_count = 1
        self.tick(m, 5)
        self.assertEqual(m.state, 'ONLINE')
        self.assertIn(('service', 'passwall', True), self.ops.calls)

    def test_wake_without_client_does_not_start(self):
        self.ops.passwall_user_enabled = True
        m = self.make_machine()
        self.reach_idle(m)
        self.ops.calls.clear()
        m.wake('config', self.now[0])
        self.assertNotIn(('service', 'passwall', True), self.ops.calls)

    def test_client_connecting_while_online_starts_gate(self):
        self.ops.passwall_user_enabled = True
        m = self.make_machine()
        self.ops.bright = 120  # 亮屏维持 ONLINE，但还没有客户端
        self.tick(m, 301)
        self.tick(m, 5)
        self.assertEqual(m.state, 'ONLINE')
        self.assertEqual(self.passwall_calls(), [])
        self.ops.client_count = 1
        self.tick(m, 5)
        self.assertIn(('service', 'passwall', True), self.ops.calls)

    def test_turning_switch_on_later_activates_gate(self):
        m = self.make_machine()
        self.ops.bright = 120
        self.ops.client_count = 1
        self.tick(m, 301)
        self.assertEqual(self.passwall_calls(), [])
        self.ops.passwall_user_enabled = True
        self.ops.passwall_stamp = 2
        self.tick(m, 5)
        self.assertIn(('service', 'passwall', True), self.ops.calls)

    def test_service_stop_does_not_restart_passwall(self):
        self.ops.passwall_user_enabled = True
        m = self.make_machine()
        self.reach_idle(m)
        self.ops.calls.clear()
        self.ops.client_count = 1
        m.wake('service stop', self.now[0])
        self.assertNotIn(('service', 'passwall', True), self.ops.calls)

    def test_start_failure_waits_before_retrying(self):
        self.ops.passwall_user_enabled = True
        self.ops.service_errors[('passwall', True)] = 'boom'
        m = self.make_machine()
        self.reach_idle(m)
        self.ops.calls.clear()
        self.ops.client_count = 1
        self.tick(m, 5)
        starts = [c for c in self.ops.calls if c == ('service', 'passwall', True)]
        self.assertEqual(len(starts), 1)
        self.tick(m, 5)
        self.assertEqual(len([c for c in self.ops.calls if c == ('service', 'passwall', True)]), 1)
        self.ops.service_errors.clear()
        self.tick(m, 300)
        self.assertEqual(len([c for c in self.ops.calls if c == ('service', 'passwall', True)]), 2)


if __name__ == '__main__':
    unittest.main()