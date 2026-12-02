"""Run the optional Chromium check with temporary war data; requires Node + Playwright."""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS))
from test_campaigns import make_data_dir
import admin
import server


def main():
    with tempfile.TemporaryDirectory(prefix="hfwar-page-reset-") as tmp:
        root = Path(tmp)
        data = make_data_dir(root)
        config = root / "config.json"
        token = secrets.token_urlsafe(24)
        os.environ["HF_WAR_ADMIN_TOKEN"] = token
        config.write_text(json.dumps({"base": "frozen", "gweScope": "used", "autoPairEffects": True,
            "officialAssignments": False, "officialNews": False, "configFirst": True,
            "planets": [{"index": 97, "owner": 2, "effects": [1306]},
                        {"index": 9000, "owner": 3, "effects": [1430]}], "customPlanets": [
            {"index": 97, "mode": "override", "label": "Saved label", "position": {"x": .2, "y": .4},
             "regions": [{"settingsHash": 123456}]},
            {"index": 9000, "mode": "new", "settingsHash": 721718208, "hidden": True}]}), encoding="utf-8")
        war = server.WarState(data, config, data / "state.json")
        admin.SERVER = server
        panel = admin.Admin(war)
        code, _ = panel.set_orders({"assignments": [{"title": "Browser check", "hours": 24, "_newsId": 70001,
            "tasks": [{"type": 11, "values": [1, 1, 97], "valueTypes": [3, 11, 12]}]}],
            "news": [{"id": 70001, "message": "Saved news"}]})
        assert code == 200
        with server.WarHTTPServer(("127.0.0.1", 0), war, server.RateLimiter(1000), panel) as httpd:
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            try:
                return subprocess.run(["node", str(TESTS / "ui" / "page_reset.cjs")], timeout=110,
                                      env={**os.environ, "HF_TEST_URL": f"http://127.0.0.1:{httpd.server_port}",
                                           "HF_TEST_TOKEN": token}).returncode
            finally:
                httpd.shutdown()
                worker.join(3)


if __name__ == "__main__":
    sys.exit(main())
