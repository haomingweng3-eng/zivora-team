import asyncio
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tools import wireless


class TunnelTest(unittest.TestCase):
    def test_extract_assigned_url(self):
        url = "https://blue-sea-42.trycloudflare.com"
        self.assertEqual(wireless.extract_tunnel_url(f"INF |  {url}  |"), url)
        for line in ("no tunnel", "http://a.trycloudflare.com", url + ".evil.org", url + "@evil.org"):
            self.assertIsNone(wireless.extract_tunnel_url(line))

    def test_only_assigned_host_and_same_https_origin(self):
        host = "blue-sea-42.trycloudflare.com"
        url = "https://" + host
        hosts = wireless.build_tunnel_hosts(url)
        check = wireless.validate_host_and_origin
        self.assertTrue(check(host, url, hosts))
        self.assertTrue(check(host, None, hosts))
        self.assertFalse(check("other.trycloudflare.com", None, hosts))
        self.assertFalse(check(host, "http://" + host, hosts))
        self.assertFalse(check(host, "https://other.trycloudflare.com", hosts))
        self.assertFalse(check(host, "", hosts))

    @patch("tools.wireless.shutil.which", return_value=None)
    def test_install_hint(self, which):
        with self.assertRaises(SystemExit) as error:
            wireless.find_cloudflared()
        which.assert_called_once_with("cloudflared")
        self.assertEqual(str(error.exception), "未检测到 cloudflared，请先运行 brew install cloudflared，或改用 --private-network (Tailscale)。")

    def test_loopback_startup_route_and_cleanup(self):
        url = "https://test-123.trycloudflare.com"
        proc = Mock(returncode=None, wait=AsyncMock(return_value=0))

        async def simulate_server(ready):
            proc.stdout = asyncio.StreamReader()
            proc.stdout.feed_data(f"INF | {url} |\n".encode())
            ready(None)
            # Let the monitor consume the line, then simulate aiohttp shutdown.
            await asyncio.sleep(0)
            self.assertEqual(route.read_text(), url)

        def run_app(app, **kwargs):
            self.assertEqual(kwargs["host"], "127.0.0.1")
            self.assertEqual(kwargs["port"], 18900)
            self.assertIsNone(kwargs["ssl_context"])
            asyncio.run(simulate_server(kwargs["print"]))

        with tempfile.TemporaryDirectory() as home, \
                patch.dict(os.environ, HOME=home, ZIVORA_LAN_IP="8.8.8.8", ZIVORA_TUNNEL_PORT="18900"), \
                patch("sys.argv", ["wireless.py", "18876", "--tunnel"]), \
                patch("shutil.which", return_value="/mock/cloudflared"), \
                patch("subprocess.check_output", side_effect=AssertionError("unexpected LAN probe")), \
                patch("aiohttp.web.run_app", run_app), patch("builtins.print") as output, \
                patch("asyncio.create_subprocess_exec", return_value=proc) as launch:
            route = Path(home) / ".zivora/wireless/route-18876-tunnel"
            state = runpy.run_path(wireless.__file__, run_name="__main__")
            self.assertIn(url.removeprefix("https://"), state["hosts"])
            launch.assert_awaited_once_with("/mock/cloudflared", "tunnel", "--no-autoupdate",
                                            "--url", "http://127.0.0.1:18900",
                                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            self.assertIn(url, output.call_args.args[0])
            proc.terminate.assert_called_once()
            proc.wait.assert_awaited_once()
