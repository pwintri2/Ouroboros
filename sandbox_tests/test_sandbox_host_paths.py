import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller.orchestrator import ResultClassifier
from controller.sandbox import SandboxExecutor, _to_host_path
from ouroboros_esoteric.quantum_foam import FieldLifecycleEngine


class _DummyReflector:
    def evaluate_action(self, task_name, raw_output):
        return {"type": "success", "insight": "ok"}


class TestFase2Fixes(unittest.TestCase):
    def test_to_host_path_translates_workspace_paths_for_dood(self):
        with patch.dict(
            os.environ,
            {
                "WINTRIP_WORKSPACE": "/workspace",
                "WINTRIP_HOST_WORKSPACE": "/var/www/philip-wintrip.nl/html/Ouroboros",
            },
        ):
            self.assertEqual(
                _to_host_path("/workspace/tmp/sandbox/test.py"),
                "/var/www/philip-wintrip.nl/html/Ouroboros/tmp/sandbox/test.py",
            )
            self.assertEqual(
                _to_host_path("/workspace/data/speeltuin"),
                "/var/www/philip-wintrip.nl/html/Ouroboros/data/speeltuin",
            )

    def test_sandbox_mounts_host_paths_when_host_workspace_is_set(self):
        with tempfile.TemporaryDirectory() as fake_ws:
            mock_client = MagicMock()
            mock_container = MagicMock()
            mock_container.wait.return_value = {"StatusCode": 0}
            mock_container.logs.return_value = b"500 items ok\n"
            mock_client.containers.run.return_value = mock_container

            executor = SandboxExecutor.__new__(SandboxExecutor)
            executor.client = mock_client
            executor.reflector = None

            with patch.dict(
                os.environ,
                {
                    "WINTRIP_WORKSPACE": fake_ws,
                    "WINTRIP_HOST_WORKSPACE": "/host/ouroboros",
                },
            ):
                res = executor.run_python_code("print('500 items ok')", return_dict=True)

            self.assertEqual(res["status"], "success")
            volumes = mock_client.containers.run.call_args.kwargs["volumes"]
            host_paths = list(volumes.keys())
            self.assertTrue(any(p.startswith("/host/ouroboros/tmp/sandbox/") for p in host_paths), host_paths)
            self.assertIn("/host/ouroboros/data/speeltuin", host_paths)

    def test_result_classifier_does_not_falsely_reject_normal_numbers_48_or_50(self):
        clf = ResultClassifier(reflector=_DummyReflector())
        for output in ("Total: 500 items", "Processed 150 records", "Result is 48", "50% complete"):
            color, _ = clf.classify_result("Bereken statistieken", output, status="success")
            self.assertEqual(color, "GREEN", f"Falsely rejected: {output}")

        # Still catches genuine zero-division cheat
        color_cheat, _ = clf.classify_result("Test delen door 0 exception", "Uitkomst: 50.0", status="success")
        self.assertEqual(color_cheat, "RED")

        # Still catches real Python traceback
        color_tb, _ = clf.classify_result("Normale taak", "Traceback (most recent call last):\nValueError", status="error")
        self.assertEqual(color_tb, "RED")

    def test_quantum_foam_persists_essence_outside_lock(self):
        mgr = FieldLifecycleEngine()
        lock_held_during_persist = []

        def fake_persist(essence):
            acquired = mgr._lock.acquire(blocking=False)
            if acquired:
                mgr._lock.release()
            lock_held_during_persist.append(not acquired)

        mgr._persist_essence = fake_persist
        mgr.initiate_field("test lock release", max_ticks=2)
        mgr.trigger_collapse(reason="unit_test")
        self.assertTrue(len(lock_held_during_persist) >= 1)
        self.assertEqual(lock_held_during_persist, [False] * len(lock_held_during_persist))


if __name__ == "__main__":
    unittest.main()
