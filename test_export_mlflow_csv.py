import csv
import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import export_mlflow_csv as exporter


class ExportTest(unittest.TestCase):
    def response(self, req, timeout):
        url = urlsplit(req.full_url)
        args = parse_qs(url.query)
        if url.path.endswith("/runs/search"):
            self.assertEqual(req.get_method(), "POST")
            body = json.loads(req.data)
            self.assertEqual(body["experiment_ids"], ["7"])
            if "page_token" not in body:
                result = {"runs": [self.run_data("a", "same")], "next_page_token": "next"}
            else:
                result = {"runs": [self.run_data("b", "same"), self.run_data("c", "other")]}
        else:
            self.assertEqual(req.get_method(), "GET")
            if url.path.endswith("/experiments/get-by-name"):
                result = {"experiment": {"experiment_id": "7"}}
            elif url.path.endswith("/metrics/get-history"):
                result = {"metrics": [{"step": 2, "value": 0.2}, {"step": 1, "value": 0.8}]}
            elif url.path.endswith("/artifacts/list"):
                if "path" in args:
                    result = {"files": [{"path": "src/model.py", "file_size": 4}]}
                elif "page_token" in args:
                    result = {"files": [{"path": "src", "is_dir": True}]}
                else:
                    result = {"files": [{"path": "model.pt"}], "next_page_token": "more"}
            else:
                self.assertEqual(url.path, "/get-artifact")
                self.assertIn(args["path"][0], ("src/model.py", "model.pt"))
                response = io.BytesIO(b"test")
                response.headers = Message()
                return response
        return io.BytesIO(json.dumps(result).encode())

    @staticmethod
    def run_data(run_id, name):
        return {"info": {"run_id": run_id, "run_name": name},
                "data": {"params": [{"key": "lr", "value": "0.01"}],
                         "metrics": [] if run_id == "c" else [{"key": "train/loss"}]}}

    def test_export(self):
        with tempfile.TemporaryDirectory() as temp, patch.multiple(
            exporter, OUTPUT_DIR=Path(temp), EXPERIMENT_NAME="demo", RUN_NAMES=[],
            urlopen=self.response
        ):
            self.assertEqual(exporter.main(), 0)
            base = Path(temp)
            self.assertEqual({p.name for p in base.iterdir()}, {"same__a", "same__b", "other"})
            for folder in base.iterdir():
                self.assertEqual((folder / "artifacts/src/model.py").read_bytes(), b"test")
                self.assertFalse((folder / "artifacts/model.pt").exists())
                self.assertEqual(json.loads((folder / "params.json").read_text()), {"lr": "0.01"})
            with (base / "same__a/metrics.csv").open(encoding="utf-8-sig") as stream:
                self.assertEqual(list(csv.reader(stream)),
                                 [["epoch", "train/loss"], ["1", "0.8"], ["2", "0.2"]])
            with patch.multiple(exporter, RUN_NAMES=["other"], ARTIFACT_EXTENSIONS=None):
                self.assertEqual(exporter.main(), 0)
                self.assertTrue((base / "other_2/artifacts/model.pt").exists())
                self.assertEqual(len(list(base.iterdir())), 4)

    def test_invalid_paths(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(
            exporter, "pages", return_value=[{"path": "../outside.py"}, {"path": "C:/outside.py"}]
        ), patch.object(exporter, "urlopen") as request:
            self.assertEqual(len(exporter.write_artifacts("id", Path(temp))), 2)
            request.assert_not_called()
