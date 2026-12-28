"""Exercise the installed shell functions without touching a device."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
TURBO = ROOT / 'package/mtk/applications/luci-app-turboacc-mtk/root/etc/init.d/turboacc'
NAND = ROOT / 'package/base-files/files/lib/upgrade/nand.sh'
DEFAULTS = ROOT / 'package/emortal/default-settings/files/99-default-settings-chinese'


def shell(script, *args, cwd=None):
    return subprocess.run([os.environ.get('TEST_SH', 'sh'), '-c', script, 'test', *args],
                          cwd=cwd, capture_output=True, timeout=10, text=True)


class RuntimeTests(unittest.TestCase):
    def test_ap_validation(self):
        code = TURBO.read_text().split('start_service()')[0]
        for ip in ('192.168.10.5', '10.0.0.1'):
            self.assertEqual(shell(code + '\nvalid_ap_address "$1"', ip).returncode, 0)
        for ip in ('999.999.999.999', '127.0.0.1', '1..2.3', '1.2.3.4/24', '1.2.3.4.', '224.0.0.1'):
            run = shell(code + '\nuci() { echo unexpected; }; apply_ap "$1"', ip)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(run.stdout, '')
        run = shell(code + '\nuci() { echo 192.168.10.5; }; apply_ap 192.168.10.5')
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_nand_errors_stop_later_writes(self):
        code = 'nand_upgrade_tar()' + NAND.read_text().split('nand_upgrade_tar()')[1].split(
            'nand_verify_if_gzip_file()')[0]
        code += r'''
CI_KERNPART=kernel
CI_ROOTPART=rootfs
board_name() { echo xiaomi,mi-router-ax3000t-mtkuboot; }
find_mtd_index() { :; }
identify_tar() { case "$3" in */root) echo squashfs;; *) echo fit;; esac; }
nand_upgrade_prepare_ubi() { echo prepare; }
nand_find_ubi() { echo ubi0; }
nand_find_volume() { echo "$2"; }
ubiupdatevol() { echo "$1"; [ "$1" != "/dev/$fail" ] || return 8; }
cat() { :; }
grep() { echo sysupgrade-board/; }
tar() { :; }
wc() { echo "$length"; }
fail=$1
length=$2
nand_upgrade_tar /dev/null cat
'''
        for fail, length, result, writes in (
                ('none', '0', 1, []),
                ('rootfs', '100', 1, ['prepare', '/dev/rootfs']),
                ('kernel', '100', 1, ['prepare', '/dev/rootfs', '/dev/kernel']),
                ('none', '100', 0, ['prepare', '/dev/rootfs', '/dev/kernel'])):
            run = shell(code, fail, length)
            self.assertEqual(run.returncode, result, run.stderr)
            self.assertEqual([s for s in run.stdout.splitlines() if s.startswith(('prepare', '/dev/'))],
                             writes, run.stdout)

    @unittest.skipIf(os.name == 'nt', 'use runner sed')
    def test_feed_migration_preserves_custom_urls(self):
        with tempfile.TemporaryDirectory() as folder:
            feeds = Path(folder) / 'distfeeds.conf'
            invalid = [f'src/gz immortalwrt_passwall_{name} https://{host}/releases/'
                       f'24.10-SNAPSHOT/packages/aarch64_cortex-a53/passwall_{name}'
                       for host in ('downloads.immortalwrt.org', 'mirrors.vsean.net/openwrt')
                       for name in ('luci', 'packages')]
            keep = [invalid[0].replace('downloads.immortalwrt.org', 'custom.example'),
                    invalid[1].replace('passwall_packages', 'routing')]
            feeds.write_text('\n'.join(invalid + keep) + '\n')
            sed = next(line for line in DEFAULTS.read_text().splitlines() if line.startswith('sed -i -E'))
            run = shell(sed.replace('/etc/opkg/distfeeds.conf', 'distfeeds.conf'), cwd=folder)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(feeds.read_text().splitlines(), keep)
