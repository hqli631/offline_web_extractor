import unittest
from unittest.mock import patch

import paramiko

from tools.realweb20_ssh import EXPECTED_HOST, EXPECTED_PORT, EXPECTED_SHA256, PinnedHostKey


class PinnedHostTests(unittest.TestCase):
    def check_host(self, hostname, fingerprint=EXPECTED_SHA256):
        with patch('tools.realweb20_ssh.base64.b64encode', return_value=fingerprint.encode()):
            PinnedHostKey().missing_host_key(None, hostname, paramiko.RSAKey.generate(1024))

    def test_approved_host_forms(self):
        self.check_host(EXPECTED_HOST)
        self.check_host(f'[{EXPECTED_HOST}]:{EXPECTED_PORT}')

    def test_other_host_or_port_rejected(self):
        for hostname in ('other.example', f'[{EXPECTED_HOST}]:22'):
            with self.assertRaises(paramiko.SSHException):
                self.check_host(hostname)

    def test_wrong_fingerprint_rejected(self):
        with self.assertRaises(paramiko.SSHException):
            self.check_host(EXPECTED_HOST, 'wrong')
