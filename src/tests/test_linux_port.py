"""Tests for the Linux/Jetson port of stream.py (Wi-Fi credentials, platform paths)."""
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from hardware.transport import stream
class LinuxPortTests(unittest.TestCase):
    def test_explicit_wifi_credentials_override_os_lookup(self):
        with patch.dict(os.environ, {"XVF_WIFI_SSID": "EnvNet", "XVF_WIFI_PASSWORD": "env-pass"}, clear=False):
            self.assertEqual(stream.wifi_credentials("CliNet", "cli-pass"), ("CliNet", "cli-pass"))
            self.assertEqual(stream.wifi_credentials("OpenNet", ""), ("OpenNet", ""))

    def test_env_wifi_credentials_used_when_cli_omitted(self):
        with patch.dict(os.environ, {"XVF_WIFI_SSID": "EnvNet", "XVF_WIFI_PASSWORD": "env-pass"}, clear=False):
            self.assertEqual(stream.wifi_credentials(), ("EnvNet", "env-pass"))

    def test_linux_nmcli_parses_active_wifi_connection(self):
        responses = [
            subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout="yes:802-3-ethernet:Wired connection 1\nyes:802-11-wireless:Lab:2G\n",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout="LabWiFi\nsecret-psk\n",
                stderr="",
            ),
        ]
        with patch.dict(os.environ, {"XVF_WIFI_SSID": "", "XVF_WIFI_PASSWORD": ""}, clear=False), \
             patch.object(sys, "platform", "linux"), \
             patch("hardware.transport.stream.subprocess.run", side_effect=responses):
            self.assertEqual(stream.wifi_credentials(), ("LabWiFi", "secret-psk"))

    def test_linux_wired_only_raises_clear_error_without_override(self):
        active_only_eth = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout="yes:802-3-ethernet:Wired connection 1\n",
            stderr="",
        )
        with patch.dict(os.environ, {"XVF_WIFI_SSID": "", "XVF_WIFI_PASSWORD": ""}, clear=False), \
             patch.object(sys, "platform", "linux"), \
             patch("hardware.transport.stream.subprocess.run", return_value=active_only_eth):
            with self.assertRaises(RuntimeError) as ctx:
                stream.wifi_credentials()
            self.assertIn("--wifi-ssid", str(ctx.exception))
