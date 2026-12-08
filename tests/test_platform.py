import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gnometree.platform_support import ArchiveLock, data_root


class PlatformTests(unittest.TestCase):
    def test_data_root(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"XDG_DATA_HOME": temp, "LOCALAPPDATA": temp}):
                self.assertEqual(data_root(), Path(temp) / "gnometree")

    def test_lock_across_processes(self):
        script = """
import sys
from gnometree.platform_support import ArchiveLock
try:
    lock = ArchiveLock(sys.argv[1])
except ValueError:
    sys.exit(23)
else:
    lock.close()
"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "archiwum Łódź.lock"
            lock = ArchiveLock(path)
            try:
                result = subprocess.run([sys.executable, "-c", script, str(path)], timeout=15)
                self.assertEqual(result.returncode, 23)
            finally:
                lock.close()
            result = subprocess.run([sys.executable, "-c", script, str(path)], timeout=15)
            self.assertEqual(result.returncode, 0)
