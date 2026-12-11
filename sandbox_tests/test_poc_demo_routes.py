import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from controller.poc_demo import router_demo
from ouroboros_esoteric.repository_integration import DEFAULT_EXTERNAL_REPOS, scan_external_repositories


class TestPocDemoAndVpsPaths(unittest.TestCase):
    def test_demo_run_supports_default_and_personalized_user_profile(self):
        app = FastAPI()
        app.include_router(router_demo)
        app.include_router(router_demo, prefix="/api/ouroboros")
        client = TestClient(app)

        r1 = client.post("/demo/run")
        self.assertEqual(r1.status_code, 200)
        d1 = r1.json()
        self.assertEqual(d1["anomaly"]["severity"], "CRITICAL")
        self.assertEqual(d1["resolution"]["status"], "RESOLVED")
        self.assertIn("pop-up", d1["user_message"].lower())

        r2 = client.post(
            "/api/ouroboros/demo/run",
            json={
                "inject_attack": True,
                "user_profile": {"name": "Mevrouw De Vries", "tone": "rustig", "age_group": "elderly"},
            },
        )
        self.assertEqual(r2.status_code, 200)
        d2 = r2.json()
        self.assertIn("Mevrouw De Vries", d2["user_message"])
        self.assertEqual(d2["user_profile"]["name"], "Mevrouw De Vries")

        r3 = client.post(
            "/demo/run",
            json={
                "inject_attack": True,
                "user_profile": {"name": "Philip", "tone": "zakelijk", "age_group": "developer"},
            },
        )
        self.assertEqual(r3.status_code, 200)
        self.assertIn("Philip", r3.json()["user_message"])
        self.assertIn("stil opgelost", r3.json()["user_message"])

        r4 = client.post("/demo/run", json={"inject_attack": False})
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(r4.json()["anomaly"]["severity"], "NOMINAL")

        st = client.get("/api/ouroboros/demo/state")
        self.assertEqual(st.status_code, 200)
        self.assertEqual(st.json()["latest_severity"], "NOMINAL")

    def test_vps_external_repos_resolve_inside_workspace(self):
        workspace = Path(os.getenv("WINTRIP_WORKSPACE") or Path(__file__).resolve().parents[1])
        profiles = scan_external_repositories()
        by_origin = {p.origin: p for p in profiles}
        for name in ("guaardvark", "mengram", "memoryos"):
            if (workspace / name).exists():
                self.assertTrue(by_origin[name].exists, f"{name} should be found at {DEFAULT_EXTERNAL_REPOS[name]}")
                self.assertGreater(len(by_origin[name].capabilities), 0)


if __name__ == "__main__":
    unittest.main()
