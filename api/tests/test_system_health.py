import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import system_health


class HealthSnapshotCachingTests(unittest.TestCase):
    def setUp(self):
        system_health._cache = None
        system_health._cache_at = 0.0

    def tearDown(self):
        system_health._cache = None
        system_health._cache_at = 0.0

    @patch("api.system_health.get_disk_stats")
    @patch("api.system_health.get_container_status")
    @patch("api.system_health.get_gpu_stats")
    def test_two_calls_within_ttl_only_shell_out_once(self, mock_gpu, mock_containers, mock_disk):
        mock_gpu.return_value = [{"index": 0, "name": "GPU0", "utilization_pct": 10,
                                   "vram_used_mb": 1000, "vram_total_mb": 24000, "temp_c": 40}]
        mock_containers.return_value = [{"name": "ollama", "status": "healthy"}]
        mock_disk.return_value = [{"label": "models", "path": "/opt/ComfyUI/models",
                                    "total_gb": 500.0, "used_gb": 250.0, "used_pct": 50}]

        first = system_health.get_health_snapshot()
        second = system_health.get_health_snapshot()

        self.assertEqual(first, second)
        mock_gpu.assert_called_once()
        mock_containers.assert_called_once()
        mock_disk.assert_called_once()

    @patch("api.system_health.time.monotonic")
    @patch("api.system_health.get_disk_stats")
    @patch("api.system_health.get_container_status")
    @patch("api.system_health.get_gpu_stats")
    def test_a_call_after_ttl_elapses_re_shells(self, mock_gpu, mock_containers, mock_disk, mock_monotonic):
        mock_gpu.return_value = []
        mock_containers.return_value = []
        mock_disk.return_value = []
        mock_monotonic.side_effect = [0.0, 10.0]  # first call, then well past the 2s TTL

        system_health.get_health_snapshot()
        system_health.get_health_snapshot()

        self.assertEqual(mock_gpu.call_count, 2)
        self.assertEqual(mock_disk.call_count, 2)
        self.assertEqual(mock_containers.call_count, 2)


class VramWarningTests(unittest.TestCase):
    def test_free_vram_gb_uses_the_tightest_gpu(self):
        from api.main import _free_vram_gb

        gpu_stats = [
            {"vram_used_mb": 1000, "vram_total_mb": 24000},
            {"vram_used_mb": 20000, "vram_total_mb": 24000},  # this one's tight
        ]
        self.assertAlmostEqual(_free_vram_gb(gpu_stats), 4000 / 1024)

    def test_free_vram_gb_is_none_with_no_gpu(self):
        from api.main import _free_vram_gb

        self.assertIsNone(_free_vram_gb([]))

    def test_vram_warning_fires_when_model_exceeds_free_vram(self):
        import asyncio

        from api.main import _vram_warning

        with patch("api.main.models_download.list_models") as mock_list_models, \
             patch("api.main.system_health.get_health_snapshot") as mock_snapshot:
            mock_list_models.return_value = [{"key": "flux", "size_gb": 17.5}]
            mock_snapshot.return_value = {"gpu": [{"vram_used_mb": 20000, "vram_total_mb": 24000}]}

            warning = asyncio.run(_vram_warning("image", "flux"))

        self.assertIsNotNone(warning)
        self.assertIn("17.5", warning)

    def test_vram_warning_is_none_when_enough_free_vram(self):
        import asyncio

        from api.main import _vram_warning

        with patch("api.main.models_download.list_models") as mock_list_models, \
             patch("api.main.system_health.get_health_snapshot") as mock_snapshot:
            mock_list_models.return_value = [{"key": "base", "size_gb": 6.5}]
            mock_snapshot.return_value = {"gpu": [{"vram_used_mb": 1000, "vram_total_mb": 24000}]}

            warning = asyncio.run(_vram_warning("image", "base"))

        self.assertIsNone(warning)

    def test_vram_warning_is_none_without_gpu_telemetry(self):
        import asyncio

        from api.main import _vram_warning

        with patch("api.main.models_download.list_models") as mock_list_models, \
             patch("api.main.system_health.get_health_snapshot") as mock_snapshot:
            mock_list_models.return_value = [{"key": "flux", "size_gb": 17.5}]
            mock_snapshot.return_value = {"gpu": []}

            warning = asyncio.run(_vram_warning("image", "flux"))

        self.assertIsNone(warning)


def _diskstats_line(major, minor, name, reads, sectors_read, writes, sectors_written, io_ms):
    # major minor name reads reads_merged sectors_read ms_reading writes writes_merged
    # sectors_written ms_writing ios_in_progress ms_doing_io weighted_ms_doing_io
    return f"{major} {minor} {name} {reads} 0 {sectors_read} 0 {writes} 0 {sectors_written} 0 0 {io_ms} 0\n"


class DiskStatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mount_dir = Path(self.tmp.name).resolve()
        self.addCleanup(self.tmp.cleanup)

        self.mounts_file = self.mount_dir / "mounts"
        self.diskstats_file = self.mount_dir / "diskstats"
        self.mounts_file.write_text(f"/dev/sdz9 {self.mount_dir} ext4 rw 0 0\n/dev/sda1 / ext4 rw 0 0\n")
        self.diskstats_file.write_text(_diskstats_line(8, 1, "sdz9", 100, 2000, 50, 1000, 20))

        self._mounts_patcher = patch("api.system_health._MOUNTS_PATH", self.mounts_file)
        self._diskstats_patcher = patch("api.system_health._DISKSTATS_PATH", self.diskstats_file)
        self._mounts_patcher.start()
        self._diskstats_patcher.start()
        self.addCleanup(self._mounts_patcher.stop)
        self.addCleanup(self._diskstats_patcher.stop)

        system_health._prev_io = {}
        self.addCleanup(setattr, system_health, "_prev_io", {})

    def test_reports_total_used_and_pct_for_the_matched_mount(self):
        with patch("api.system_health._DISK_PATHS", {"models": self.mount_dir}):
            disks = system_health.get_disk_stats()

        self.assertEqual(len(disks), 1)
        disk = disks[0]
        self.assertEqual(disk["mount"], str(self.mount_dir))
        self.assertEqual(disk["device"], "/dev/sdz9")
        self.assertEqual(disk["sources"], ["models"])
        self.assertGreater(disk["total_gb"], 0)
        self.assertGreaterEqual(disk["used_pct"], 0)
        self.assertLessEqual(disk["used_pct"], 100)

    def test_first_call_ever_has_no_io_rates_to_diff_against(self):
        with patch("api.system_health._DISK_PATHS", {"models": self.mount_dir}):
            disk = system_health.get_disk_stats()[0]

        self.assertEqual(disk["read_kb_s"], 0.0)
        self.assertEqual(disk["write_kb_s"], 0.0)
        self.assertEqual(disk["reads_per_sec"], 0.0)
        self.assertEqual(disk["util_pct"], 0.0)

    @patch("api.system_health.time.monotonic")
    def test_second_call_computes_live_io_rates_from_the_delta(self, mock_monotonic):
        mock_monotonic.return_value = 100.0
        with patch("api.system_health._DISK_PATHS", {"models": self.mount_dir}):
            system_health.get_disk_stats()  # seeds _prev_io, no rates yet

            # 1 second later, this device did 50 more reads (1000 more sectors ~
            # 500KB) and was 100% busy the whole second.
            mock_monotonic.return_value = 101.0
            self.diskstats_file.write_text(_diskstats_line(8, 1, "sdz9", 150, 3000, 50, 1000, 1020))
            disk = system_health.get_disk_stats()[0]

        self.assertEqual(disk["reads_per_sec"], 50.0)
        self.assertEqual(disk["writes_per_sec"], 0.0)
        self.assertEqual(disk["read_kb_s"], 500.0)
        self.assertEqual(disk["write_kb_s"], 0.0)
        self.assertEqual(disk["util_pct"], 100.0)

    def test_two_paths_on_the_same_mount_collapse_into_one_entry_with_both_sources(self):
        with patch("api.system_health._DISK_PATHS", {"a": self.mount_dir, "b": self.mount_dir}):
            disks = system_health.get_disk_stats()

        self.assertEqual(len(disks), 1)
        self.assertEqual(sorted(disks[0]["sources"]), ["a", "b"])

    def test_missing_path_walks_up_to_an_existing_ancestor_before_matching_a_mount(self):
        missing = self.mount_dir / "does" / "not" / "exist"
        with patch("api.system_health._DISK_PATHS", {"models": missing}):
            disks = system_health.get_disk_stats()

        self.assertEqual(len(disks), 1)
        self.assertEqual(disks[0]["mount"], str(self.mount_dir))

    def test_missing_mounts_file_returns_no_disks_instead_of_crashing(self):
        with patch("api.system_health._MOUNTS_PATH", self.mount_dir / "no-such-file"), \
             patch("api.system_health._DISK_PATHS", {"models": self.mount_dir}):
            disks = system_health.get_disk_stats()

        self.assertEqual(disks, [])


if __name__ == "__main__":
    unittest.main()
