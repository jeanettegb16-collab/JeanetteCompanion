import socket
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from companion.core.local_inference import Llama, LocalInference, MemoryProtection, NInfer, Options, reserve_floors
from companion.routers.local_inference import create_local_inference_router


class LocalInferenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.exe = self.root / 'engine.exe'
        self.exe.touch()
        self.model = self.root / 'test model.ninfer'
        self.model.write_bytes(b'x')
        self.config = {'env': {'ui_auth_token': 'test-token'}, 'paths': {'data': str(self.root)},
                       'local_inference': {'model_dirs': [str(self.root)],
                                           'engines': {'ninfer': str(self.exe), 'llama': str(self.exe)}}}
        self.manager = LocalInference(self.config)
        self.options = Options(model=str(self.model))
        self.hw = {'ram': {'total_mib': 16384, 'available_mib': 8192},
                   'gpus': [{'index': 0, 'total_mib': 8192, 'free_mib': 7000, 'shared_used_mib': 5000},
                            {'index': 1, 'total_mib': 24576, 'free_mib': 20000}]}
        telemetry = patch('companion.core.local_inference.telemetry', return_value=self.hw)
        self.telemetry = telemetry.start()
        self.addCleanup(telemetry.stop)
        self.addCleanup(self.manager.stop)

    def test_watchdog_detects_ready_engine_without_status_poll(self):
        child = self.manager.child = Mock()
        child.poll.return_value = None
        watch = self.manager.watch = Mock()
        watch.wait.side_effect = [False, True]
        self.manager.state = 'loading'
        self.manager.model_id = 'fixture-model'
        self.manager.started = 0
        with patch.object(self.manager, '_request', return_value={'data': [{'id': 'fixture-model'}]}) as probe:
            with patch('companion.core.local_inference.time.monotonic', return_value=601):
                self.manager._monitor(watch, {'RAM': 4096}, [], {})
        self.assertEqual(self.manager.state, 'ready')
        child.terminate.assert_not_called()
        probe.assert_called_once_with('/models')

    def test_watchdog_discards_readiness_from_replaced_child(self):
        self.manager.child = Mock()
        self.manager.child.poll.return_value = None
        watch = self.manager.watch = Mock()
        watch.wait.return_value = False
        self.manager.state, self.manager.model_id = 'loading', 'fixture'
        replacement = Mock()
        replacement.poll.return_value = 0

        def replaced(_path):
            self.manager.watch = Mock()
            self.manager.child = replacement
            return {'data': [{'id': 'fixture'}]}

        with patch.object(self.manager, '_request', side_effect=replaced):
            self.manager._monitor(watch, {'RAM': 4096}, [], {})
        self.assertEqual(self.manager.status()['state'], 'loading')
        replacement.terminate.assert_not_called()

    def test_ninfer_pairs_kv_headroom_with_auto_capacity(self):
        argv = NInfer.args(self.model, self.options, 8080, 2048)
        self.assertEqual(argv[argv.index('--kv-capacity') + 1], 'auto')
        self.assertEqual(argv[argv.index('--kv-headroom-mib') + 1], '2048')

    def test_explicit_pinned_budget_cannot_spend_ram_reserve(self):
        options = Options(model=str(self.model), experts='host', expert_host=4500)
        with self.assertRaisesRegex(ValueError, 'exceeds RAM available'):
            self.manager.start(options, plan=True)

    def test_hardware_fallback_preserves_missing_wddm_counters(self):
        from companion.core import hardware
        command = Mock(return_value='0, NVIDIA GPU, 8192, [N/A], [N/A]')
        with patch.multiple(hardware, psutil=None, nvml=None):
            result = hardware.inventory(command, Mock(return_value={'total_mib': 16384, 'free_mib': 8192}))
        self.assertEqual(result['ram']['free_mib'], 8192)
        self.assertEqual(result['gpus'][0]['total_mib'], 8192)
        for field in ('used_mib', 'free_mib', 'shared_used_mib'):
            self.assertIsNone(result['gpus'][0][field])

    def test_protection_api_persists_and_checks_range(self):
        app = FastAPI()
        app.include_router(create_local_inference_router(self.config, self.manager))
        url = '/api/local-inference/protection'
        with TestClient(app) as client:
            self.assertIn(client.get(url).status_code, (401, 403))
            headers = {'X-Auth-Token': 'test-token'}
            self.assertEqual(client.get(url, headers=headers).json()['ram_percent'], 25)
            for bad in (4, 51, 5.5):
                self.assertEqual(client.put(url, headers=headers, json={'vram_percent': bad}).status_code, 422)
            saved = {'ram_percent': 30, 'vram_percent': 20, 'gpu_percent': {'1': 22}}
            self.assertEqual(client.put(url, headers=headers, json=saved).json(), saved)
        self.assertEqual(LocalInference(self.config).protection().model_dump(mode='json'), saved)

    def test_mixed_gpus_and_cpu_only_reserves(self):
        policy = MemoryProtection(gpu_percent={1: 20})
        self.assertEqual(reserve_floors(self.hw, self.options, 'ninfer', policy)[0],
                         {'RAM': 4096, 'GPU 0': 3687, 'GPU 1': 3687})
        self.assertEqual(reserve_floors(self.hw, self.options, 'llama', policy)[0],
                         {'RAM': 4096, 'GPU 0': 1229, 'GPU 1': 4916})
        cpu = self.options.model_copy(update={'layers': 0, 'kv_cpu': True})
        self.assertEqual(reserve_floors({'ram': self.hw['ram']}, cpu, 'llama', policy), ({'RAM': 4096}, []))

    def test_llama_fit_targets_follow_selected_gpu_order(self):
        model = self.root / 'model.gguf'
        model.touch()
        options = Options(model=str(model), devices=[1, 0])
        self.manager.save_protection(MemoryProtection(gpu_percent={1: 20}))
        with patch.object(self.manager, 'llama_fit_targets', return_value=True), patch('companion.core.local_inference.Thread'), patch('companion.core.local_inference.sp.Popen') as launch:
            self.manager.start(options)
            argv = launch.call_args.args[0]
            self.assertEqual(argv[argv.index('--fit-target') + 1], '4916,1229')
            self.assertEqual(launch.call_args.kwargs['env']['CUDA_VISIBLE_DEVICES'], '1,0')
            launch.return_value.poll.return_value = 0

    def test_missing_or_insufficient_dedicated_memory_refuses_spawn(self):
        with patch('companion.core.local_inference.sp.Popen') as launch:
            for free, error in [(None, 'telemetry is missing'), (3600, 'MiB reserved')]:
                self.hw['gpus'][0]['free_mib'] = free
                with self.assertRaisesRegex(ValueError, error):
                    self.manager.start(self.options, plan=True)
            launch.assert_not_called()

    def test_native_preflight_rejects_over_budget_and_can_recover(self):
        with patch('companion.core.local_inference.Thread'), patch('companion.core.local_inference.sp.Popen') as launch:
            child = launch.return_value
            child.poll.return_value = 0
            self.manager.start(self.options)
            self.assertEqual(self.manager.state, 'preflight')
            with self.assertRaisesRegex(ValueError, 'Unload or cancel'):
                self.manager.save_protection(MemoryProtection())
            report = 'device 0 | weights 4 GiB | KV 1 GiB\ndevice 1 | weights 1 GiB'
            watch = self.manager.watch
            with patch.object(watch, 'wait', return_value=False), patch.object(self.manager, 'tail', return_value=report):
                self.manager._monitor(watch, {'RAM': 4096, 'GPU 0': 3687, 'GPU 1': 3687}, [], {})
            self.assertEqual(self.manager.state, 'error')
            self.assertIn('Native plan: GPU 0', self.manager.detail)
            self.assertEqual(launch.call_count, 1)
            self.manager.restart()
            watch = self.manager.watch
            with patch.object(watch, 'wait', side_effect=[False, True]), patch.object(self.manager, 'tail', return_value=report.replace('4 GiB', '1 GiB')):
                self.manager._monitor(watch, {'RAM': 4096, 'GPU 0': 3687, 'GPU 1': 3687}, [str(self.exe)], {})
            self.assertEqual(self.manager.state, 'loading')
            self.assertEqual(launch.call_count, 3)

    def test_watchdog_recovers_from_transient_loss_then_stops_owned_child(self):
        with patch('companion.core.local_inference.Thread'), patch('companion.core.local_inference.sp.Popen') as launch:
            launch.return_value.poll.return_value = None
            for samples, message in [([{}, self.hw, {}, {}, {}], 'three consecutive'),
                                     ([{'ram': {'free_mib': 1}}], 'MiB reserved')]:
                self.telemetry.side_effect = None
                self.manager.start(self.options)
                watch = self.manager.watch
                self.telemetry.side_effect = samples
                with patch.object(watch, 'wait', side_effect=[False] * len(samples)):
                    self.manager._monitor(watch, {'RAM': 4096}, [], {})
                self.assertEqual(self.manager.state, 'error')
                self.assertIn(message, self.manager.detail)
                self.assertIsNone(self.manager.child)
            self.assertEqual(launch.return_value.terminate.call_count, 2)

    def test_discovery_and_presets(self):
        for file in ['model-00001-of-00002.gguf', 'model-00002-of-00002.gguf', 'mmproj-test.gguf']:
            (self.root / file).write_bytes(b'x')
        self.assertEqual([m['name'] for m in self.manager.models()],
                         ['model-00001-of-00002.gguf', self.model.name])
        self.manager.save(self.options)
        self.assertEqual(self.manager.presets()[str(self.model)]['context'], 4096)

    def test_plan_excludes_second_operation_and_cancel_releases_child(self):
        child = Mock(pid=123)
        child.poll.return_value = None
        with patch('companion.core.local_inference.sp.Popen', return_value=child) as launch:
            self.manager.start(self.options, plan=True)
            self.assertIn('--memory-plan', launch.call_args.args[0])
            self.assertEqual(self.manager.status()['state'], 'planning')
            with self.assertRaisesRegex(ValueError, 'Unload or cancel'):
                self.manager.start(self.options)
            self.manager.stop()
        child.terminate.assert_called_once()
        self.assertIsNone(self.manager.status()['pid'])

    def test_targeted_cancel_only_stops_matching_planner(self):
        app = FastAPI()
        app.include_router(create_local_inference_router(self.config, self.manager))
        child = Mock(pid=123)
        child.poll.return_value = None
        headers = {'X-Auth-Token': 'test-token'}
        cancel = '/api/local-inference/cancel?planner_pid='
        with TestClient(app) as client, patch('companion.core.local_inference.sp.Popen', return_value=child):
            self.manager.start(self.options, plan=True)
            self.assertEqual(client.post(cancel + '321', headers=headers).json()['state'], 'planning')
            self.assertEqual(client.post(cancel + '123', headers=headers).json()['state'], 'idle')
            self.manager.start(self.options)
            pending = client.post(cancel + '123', headers=headers).json()
            self.assertEqual(pending['pid'], 123)
            child.terminate.assert_called_once()
            self.manager.stop()

    def test_external_listener_blocks_load_without_spawn(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            self.manager.port = listener.getsockname()[1]
            with patch('companion.core.local_inference.sp.Popen') as launch:
                with self.assertRaisesRegex(ValueError, 'port is already in use'):
                    self.manager.start(self.options)
                launch.assert_not_called()

    def test_llama_requires_split_to_match_selected_gpus(self):
        with self.assertRaisesRegex(ValueError, 'one GPU split weight'):
            Llama.args(self.model, Options(model=str(self.model), devices=[0, 1], split='1'), 8080)

    def test_routes_require_existing_app_auth(self):
        app = FastAPI()
        app.include_router(create_local_inference_router(self.config, self.manager))
        with TestClient(app) as client:
            path = '/api/local-inference/models'
            self.assertIn(client.get(path).status_code, (401, 403))
            result = client.get(path, headers={'X-Auth-Token': 'test-token'})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(len(result.json()['models']), 1)
