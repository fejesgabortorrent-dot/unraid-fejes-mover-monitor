import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import qbit_seed_transport as transport


class GluetunAuthTests(unittest.TestCase):
    def command(self, container):
        return ["docker", "exec", container, "curl", "--max-time", "2",
                "http://127.0.0.1:8080/api/v2/torrents/info"]

    def test_binhex_does_not_read_key_or_change_request(self):
        runner = Mock()
        argv = self.command(transport.BINHEX_CONTAINER)
        with patch.object(transport, "gluetun_key_header") as load:
            transport.run_local_qbit(argv, runner, text=True)
        load.assert_not_called()
        runner.assert_called_once_with(argv, text=True)

    def test_gluetun_key_is_only_sent_on_stdin(self):
        runner = Mock()
        fake_header = 'header = "Authorization: Bearer qbt_' + 'X' * 28 + '"\n'
        with patch.object(transport, "gluetun_key_header", return_value=fake_header):
            transport.run_local_qbit(self.command(transport.GLUETUN_CONTAINER),
                                     runner, text=True)
        (cmd,), kwargs = runner.call_args
        self.assertEqual(cmd[:5], ["docker", "exec", "-i", transport.GLUETUN_CONTAINER, "curl"])
        self.assertIn("--noproxy", cmd)
        self.assertNotIn("qbt_", " ".join(cmd))
        self.assertEqual(kwargs["input"], fake_header)

    def test_missing_key_fails_before_network(self):
        runner = Mock()
        with patch.object(transport, "gluetun_key_header",
                          side_effect=transport.QbitKeyUnavailable("missing")):
            with self.assertRaises(transport.TorrentTransportError):
                transport.DockerQbitTransport(transport.GLUETUN_CONTAINER, runner=runner).stop(["a" * 40])
        runner.assert_not_called()

    def test_key_rejects_bad_permissions_links_and_invalid_text(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "key"
            p.write_text("invalid")
            p.chmod(0o644)
            with self.assertRaises(transport.QbitKeyUnavailable):
                transport.gluetun_key_header(p)
            p.chmod(0o600)
            with self.assertRaises(transport.QbitKeyUnavailable):
                transport.gluetun_key_header(p)
            link = Path(root) / "link"
            link.symlink_to(p)
            with self.assertRaises(transport.QbitKeyUnavailable):
                transport.gluetun_key_header(link)
            folder = Path(root) / "alias"
            folder.symlink_to(root, target_is_directory=True)
            with self.assertRaises(transport.QbitKeyUnavailable):
                transport.gluetun_key_header(folder / "key")

    @unittest.skipUnless(os.geteuid() == 0, "root ownership is required by design")
    def test_correct_key_can_be_loaded(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "key"
            fake_key = 'qbt_' + 'A' * 28
            p.write_text(fake_key + '\n')
            p.chmod(0o600)
            self.assertEqual(transport.gluetun_key_header(p),
                             'header = "Authorization: Bearer ' + fake_key + '"\n')
