import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from redpoint.engineering.project_bundle import verify_project_bundle


class PortableBundleTests(unittest.TestCase):
    def test_localized_archive_name_and_asset_names(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Étude de référence.zip"
            files = {"project.prism": b"{}", "assets/Échantillon A.txt": b"sample"}
            manifest = {
                "format": "prism-project-bundle",
                "format_version": 1,
                "project_file": "project.prism",
                "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
            }
            with ZipFile(path, "w") as bundle:
                for name, data in files.items():
                    bundle.writestr(name, data)
                bundle.writestr("bundle.json", json.dumps(manifest))
            self.assertEqual(verify_project_bundle(path), manifest)


if __name__ == "__main__":
    unittest.main()
