import ctypes
import mmap
import sys
import unittest
import uuid
from unittest.mock import patch

import wolf


@unittest.skipUnless(sys.platform == "win32", "Windows shared memory")
class StartupTest(unittest.TestCase):
    def test_wolf_before_game_and_relaunch(self):
        from pyLMUSharedMemory import lmu_data
        name = "WolfTest_" + uuid.uuid4().hex
        size = ctypes.sizeof(lmu_data.LMULayout)
        with patch.object(lmu_data.LMUConstants, "LMU_SHARED_MEMORY_FILE", name):
            for _ in range(2):
                with self.assertRaises(FileNotFoundError):
                    wolf.LiveReader()
                with mmap.mmap(-1, size, tagname=name) as game:
                    reader = wolf.LiveReader()
                    try:
                        self.assertIsNone(reader.read())
                        game[0] = 42
                        self.assertEqual(ctypes.string_at(reader.map.address, 1), b"*")
                    finally:
                        reader.close()
                with self.assertRaises(FileNotFoundError):
                    wolf.LiveReader()
