import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from redpoint.engineering.project_bundle import verify_project_bundle


class DuplicateBundleManifestTests(unittest.TestCase):
    def test_duplicate_fields_are_rejected_at_both_levels(self):
        data = b'plain synthetic file'
        digest = hashlib.sha256(data).hexdigest()
        manifest = (
            '{"format":"prism-project-bundle","format_version":1,'
            '"project_file":"project.prism","files":{"project.prism":"%s"}}' % digest
        )
        cases = (
            manifest,
            manifest.replace('"format_version":1', '"format_version":0,"format_version":1'),
            manifest.replace('"project.prism":"'+digest, '"project.prism":"'+('0' * 64)+'","project.prism":"'+digest),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bundle.zip'
            for index, content in enumerate(cases):
                with self.subTest(index=index):
                    with ZipFile(path, 'w') as archive:
                        archive.writestr('bundle.json', content)
                        archive.writestr('project.prism', data)
                    if index == 0:
                        self.assertEqual(verify_project_bundle(path)['format_version'], 1)
                    else:
                        with self.assertRaisesRegex(ValueError, 'Duplicate bundle manifest field'):
                            verify_project_bundle(path)
