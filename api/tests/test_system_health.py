import unittest
from unittest.mock import patch

from api import system_health


class HealthSnapshotCachingTests(unittest.TestCase):
    def setUp(self):
        system_health._cache = None
        system_health._cache_at = 0.0

    def tearDown(self):
        system_health._cache = None
        system_health._cache_at = 0.0

    @patch("api.system_health.get_container_status")
    @patch("api.system_health.get_gpu_stats")
    def test_two_calls_within_ttl_only_shell_out_once(self, mock_gpu, mock_containers):
        mock_gpu.return_value = [{"index": 0, "name": "GPU0", "utilization_pct": 10,
                                   "vram_used_mb": 1000, "vram_total_mb": 24000, "temp_c": 40}]
        mock_containers.return_value = [{"name": "ollama", "status": "healthy"}]

        first = system_health.get_health_snapshot()
        second = system_health.get_health_snapshot()

        self.assertEqual(first, second)
        mock_gpu.assert_called_once()
        mock_containers.assert_called_once()

    @patch("api.system_health.time.monotonic")
    @patch("api.system_health.get_container_status")
    @patch("api.system_health.get_gpu_stats")
    def test_a_call_after_ttl_elapses_re_shells(self, mock_gpu, mock_containers, mock_monotonic):
        mock_gpu.return_value = []
        mock_containers.return_value = []
        mock_monotonic.side_effect = [0.0, 10.0]  # first call, then well past the 2s TTL

        system_health.get_health_snapshot()
        system_health.get_health_snapshot()

        self.assertEqual(mock_gpu.call_count, 2)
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


if __name__ == "__main__":
    unittest.main()
