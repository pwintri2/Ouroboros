import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from controller.api.trainer_pipeline_routes import init_trainer_pipeline
from controller.apprenticeship_service import get_apprenticeship_status, run_apprenticeship
from controller.trainer_jobs import JobState, TrainerMethod, archive_failed_jobs, create_job, update_job_state


class TestApprenticeshipPipeline(unittest.TestCase):
    def test_apprenticeship_status_and_mock_cycle_create_artifacts(self):
        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="ouroboros-appr-") as tmp:
            tmp_path = Path(tmp)
            shutil.copytree(repo_root / "scenarios", tmp_path / "scenarios")
            shutil.copytree(repo_root / "demonstrations", tmp_path / "demonstrations")

            status = get_apprenticeship_status(root=tmp_path)
            self.assertEqual(status["status"], "online")
            self.assertGreaterEqual(status["scenario_count"], 1)
            self.assertFalse(status["fake_success"])

            result = run_apprenticeship(
                scenario="scenarios/virus_popup.yaml",
                adapter="mock",
                sync_to_hippocampus=False,
                root=tmp_path,
            )
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["total_cycles"], 1)
            self.assertEqual(result["passed_cycles"], 1)
            self.assertEqual(result["runtime_actions"], [])
            self.assertEqual(result["external_calls"], [])
            self.assertTrue((tmp_path / "learner" / "virus_popup_panic.json").exists())
            self.assertTrue((tmp_path / "critics" / "virus_popup_panic.json").exists())
            self.assertTrue((tmp_path / "reflections" / "virus_popup_panic.json").exists())
            self.assertTrue((tmp_path / "memory_rules" / "virus_popup_panic.json").exists())
            self.assertTrue((tmp_path / "logs" / "learning_cycles.jsonl").exists())

    def test_apprenticeship_rejects_path_traversal(self):
        with self.assertRaises(ValueError):
            run_apprenticeship(scenario="../etc/passwd", adapter="mock")

    def test_archive_failed_jobs_requires_akkoord(self):
        with tempfile.TemporaryDirectory(prefix="ouroboros-jobs-") as tmp:
            with patch.dict(os.environ, {"WINTRIP_WORKSPACE": tmp}):
                j1 = create_job(base_model="gemma4:latest", method=TrainerMethod.UNSLOOTH)
                update_job_state(j1["job_id"], JobState.FAILED, "no gpu")
                j2 = create_job(base_model="ouroboros:latest", method=TrainerMethod.APPRENTICESHIP)
                update_job_state(j2["job_id"], JobState.ONLINE, "ok")

                blocked = archive_failed_jobs(approval="nee")
                self.assertEqual(blocked["status"], "blocked")

                archived = archive_failed_jobs(approval="Akkoord")
                self.assertEqual(archived["status"], "archived")
                self.assertEqual(archived["archived_count"], 1)
                self.assertEqual(archived["remaining_count"], 1)
                self.assertTrue(Path(archived["archive_path"]).exists())

    def test_trainer_pipeline_exposes_apprenticeship_http_routes(self):
        app = FastAPI()
        init_trainer_pipeline(app)
        client = TestClient(app)

        st = client.get("/trainer/apprenticeship/status")
        self.assertEqual(st.status_code, 200)
        self.assertIn("hardware", st.json())

        bad = client.post("/trainer/apprenticeship/run", json={"scenario": "../secret.yaml", "adapter": "mock"})
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
