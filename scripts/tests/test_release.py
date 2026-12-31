import hashlib
import io
import tarfile
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ax3000t_release import FILES


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


updater = load("updater", "update-passwall.py")
verify = load("verify", "verify-ax3000t.py")
collector = load("collector", "collect-ax3000t.py")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / ".github").mkdir()
        self.now = datetime(2026, 10, 22, tzinfo=timezone.utc)
        self.commits = {name: str(index) * 40 for index, name in enumerate(updater.SOURCES, 1)}
        self.lock = self.root / ".github/passwall-upstream.json"
        self.lock.write_text(json.dumps({"checked_at": self.now.isoformat(), "commits": self.commits}))
        (self.root / "feeds.conf.default").write_text("".join(
            f"src-git {name} {updater.SOURCES[name][0]}^{self.commits[name]}\n"
            for name in updater.FEED_SOURCES
        ))
        (self.root / "config").write_text("stock profile\n")
        self.git("init", "-q")
        self.git("config", "user.name", "Release tests")
        self.git("config", "user.email", "tests@example.invalid")
        self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "test state")

    def success(self):
        updater.record_success(self.git("rev-parse", "HEAD"), updater.fingerprint(self.root),
                               "test-release", "https://example.invalid/run", self.root)

    def test_failure_backoff_and_reset(self):
        cache = self.root / 'retry'
        for hours in (1, 3, 6, 12, 12):
            updater.retry_status(cache, 'one', True, self.now)
            due = self.now + timedelta(hours=hours)
            self.assertFalse(updater.retry_status(cache, 'one', now=due - timedelta(seconds=1)))
            self.assertTrue(updater.retry_status(cache, 'one', now=due))
            self.assertTrue(updater.retry_status(cache, 'two', now=self.now))
            self.now = due
        updater.retry_status(cache, 'two', True, self.now)
        self.assertTrue(updater.retry_status(cache, 'two', now=self.now + timedelta(hours=1)))

    def test_recover_only_matching_release(self):
        source = self.git("rev-parse", "HEAD")
        digest = updater.fingerprint(self.root)
        checksums = ''.join(f'{hashlib.sha256(name.encode()).hexdigest()}  {name}\n'
                            for name in sorted(FILES)).encode()
        def asset(name, data):
            return dict(name=name, size=len(data), state='uploaded',
                        digest='sha256:' + hashlib.sha256(data).hexdigest())
        assets = [asset(name, name.encode()) for name in sorted(FILES)]
        assets.append(asset('sha256sums', checksums))
        release = dict(target_commitish=source, tag_name="ax3000t-passwall-123-1",
                       body=f"- Source commit: {source}\n- Build fingerprint: {digest}\n- Build: https://example.invalid",
                       assets=assets)
        self.assertFalse(updater.recover_release(dict(release, draft=True), self.root, checksums))
        for bad in ([], [a for a in assets if '-an8855-' not in a['name']],
                    assets[:-1] + [asset('notsha256sums', checksums)],
                    assets[1:] + [assets[1]], assets[:-1] + [dict(assets[-1], size=0)],
                    [dict(assets[0], digest='sha256:' + '0' * 64)] + assets[1:]):
            self.assertFalse(updater.recover_release(dict(release, assets=bad), self.root, checksums))
        self.assertTrue(updater.needs_build(self.root))
        self.assertTrue(updater.recover_release(release, self.root, checksums))
        self.assertFalse(updater.needs_build(self.root))
        (self.root / "config").write_text("new")
        self.commit()
        self.assertFalse(updater.recover_release(release, self.root))

    def test_unpublished_build_remains_pending_within_gate(self):
        def forbidden(*args):
            self.fail("Must not query upstream within 72 hours")
        self.assertFalse(updater.refresh(self.root, now=self.now + timedelta(hours=1), resolve=forbidden))
        self.assertTrue(updater.needs_build(self.root))

    def test_success_and_state_commits_do_not_rebuild(self):
        self.success()
        self.commit()
        self.assertFalse(updater.needs_build(self.root))
        updater.refresh(self.root, now=self.now + timedelta(hours=73),
                        resolve=lambda url, branch: next(self.commits[name] for name, src in updater.SOURCES.items() if src == (url, branch)))
        self.commit()
        self.assertFalse(updater.needs_build(self.root))

    def test_readme_and_tests_do_not_change_build_inputs(self):
        self.success()
        (self.root / 'README.md').write_text('Updated instructions')
        tests = self.root / 'scripts/tests'
        tests.mkdir(parents=True)
        (tests / 'test_release.py').write_text('# test')
        self.commit()
        self.assertFalse(updater.needs_build(self.root))

    def test_source_changes_require_release(self):
        self.success()
        (self.root / "config").write_text("updated stock profile\n")
        self.commit()
        self.assertTrue(updater.needs_build(self.root))

    def test_new_pins_require_release(self):
        self.success()
        self.assertTrue(updater.refresh(self.root, force=True, now=self.now,
                                        resolve=lambda *args: "a" * 40))
        self.assertTrue(updater.needs_build(self.root))

    def test_failed_upstream_does_not_advance_clock_or_feeds(self):
        before = self.lock.read_bytes(), (self.root / "feeds.conf.default").read_bytes()
        def fail(url, branch):
            if "packages" in url:
                raise RuntimeError("upstream unavailable")
            return "a" * 40
        with self.assertRaises(RuntimeError):
            updater.refresh(self.root, force=True, now=self.now, resolve=fail)
        self.assertEqual(before, (self.lock.read_bytes(), (self.root / "feeds.conf.default").read_bytes()))

    def test_each_base_feed_update_requires_release_and_pins_exact_commit(self):
        for interval, changed_name in enumerate(("packages", "luci", "routing", "telephony"), 1):
            with self.subTest(feed=changed_name):
                self.success()
                current = json.loads(self.lock.read_text())["commits"]
                expected = dict(current, **{changed_name: "a" * 40})
                def resolve(url, branch):
                    return next(expected[name] for name, source in updater.SOURCES.items()
                                if source == (url, branch))
                self.assertTrue(updater.refresh(self.root, now=self.now + timedelta(hours=73 * interval),
                                                resolve=resolve))
                self.assertTrue(updater.needs_build(self.root))
                feeds = (self.root / "feeds.conf.default").read_text().splitlines()
                for name in updater.FEED_SOURCES:
                    self.assertIn(f"src-git {name} {updater.SOURCES[name][0]}^{expected[name]}", feeds)
                self.assertEqual(json.loads(self.lock.read_text())["commits"], expected)

    def test_last_feed_failure_preserves_all_pins_and_check_time(self):
        before = self.lock.read_bytes(), (self.root / "feeds.conf.default").read_bytes()
        def resolve(url, branch):
            if (url, branch) == updater.SOURCES["telephony"]:
                raise RuntimeError("last feed unavailable")
            return "a" * 40
        with self.assertRaises(RuntimeError):
            updater.refresh(self.root, now=self.now + timedelta(hours=73), resolve=resolve)
        self.assertEqual(before, (self.lock.read_bytes(), (self.root / "feeds.conf.default").read_bytes()))

    def test_missing_feed_entry_does_not_partially_write_pins(self):
        feeds = self.root / "feeds.conf.default"
        feeds.write_text("\n".join(line for line in feeds.read_text().splitlines()
                                   if not line.startswith("src-git telephony ")) + "\n")
        before = self.lock.read_bytes(), feeds.read_bytes()
        with self.assertRaises(ValueError):
            updater.refresh(self.root, force=True, now=self.now, resolve=lambda *args: "a" * 40)
        self.assertEqual(before, (self.lock.read_bytes(), feeds.read_bytes()))

    def test_parallel_refresh_at_exact_boundary(self):
        ready = Event()

        def resolve(url, branch):
            if (url, branch) == updater.SOURCES['passwall_luci']:
                self.assertTrue(ready.wait(5), 'resolvers did not overlap')
            else:
                ready.set()
            return 'b' * 40

        deadline = self.now + timedelta(hours=72)
        self.assertFalse(updater.refresh(self.root, now=deadline - timedelta(seconds=1),
                                         resolve=lambda *args: self.fail('early refresh')))
        self.assertTrue(updater.refresh(self.root, now=deadline, resolve=resolve))
        self.assertEqual(list(json.loads(self.lock.read_text())['commits']), list(updater.SOURCES))

    def test_multiblock_image(self):
        target = self.make_assets()
        image = next(target.glob('*factory.bin'))
        image.write_bytes(b'x' * (2 * 1024 * 1024 + 1))
        collector.collect(self.root)
        sums = (self.root / 'firmware/sha256sums').read_text().splitlines()
        self.assertIn(f'{hashlib.sha256(image.read_bytes()).hexdigest()}  {image.name}', sums)

    def test_empty_image(self):
        next(self.make_assets().glob('*factory.bin')).write_bytes(b'')
        with self.assertRaises(ValueError):
            collector.collect(self.root)

    def test_duplicate_upgrade(self):
        target = self.make_assets()
        image = next(target.glob('*-an8855-squashfs-sysupgrade.bin'))
        (target / ('extra-' + image.name)).write_bytes(b'extra')
        with self.assertRaises(ValueError):
            collector.collect(self.root)

    def make_assets(self):
        target = self.root / "bin/targets/mediatek/filogic"
        target.mkdir(parents=True)
        for name in FILES - {'ax3000t.build.config'}:
            (target / name).write_text(name)
        (self.root / "ax3000t.build.config").write_text("CONFIG_TARGET=y\n")
        return target

    def test_flat_assets_and_all_checksums(self):
        self.make_assets()
        collector.collect(self.root)
        output = self.root / "firmware"
        lines = (output / "sha256sums").read_text().splitlines()
        self.assertEqual(len(lines), len(FILES))
        for line in lines:
            digest, name = line.split("  ", 1)
            self.assertEqual(digest, hashlib.sha256((output / name).read_bytes()).hexdigest())
        with self.assertRaises(FileExistsError):
            collector.collect(self.root)

    def test_missing_initramfs_blocks_publication(self):
        target = self.make_assets()
        next(target.glob('*-initramfs-kernel.bin')).unlink()
        with self.assertRaises(ValueError):
            collector.collect(self.root)

    def test_missing_upgrade_image_blocks_publication(self):
        target = self.make_assets()
        next(target.glob("*-an8855-squashfs-sysupgrade.bin")).unlink()
        with self.assertRaises(ValueError):
            collector.collect(self.root)
        self.assertFalse((self.root / "firmware").exists())

    def test_stock_and_ubootmod_images_cannot_replace_mtkuboot(self):
        target = self.make_assets()
        next(target.glob("*-mtkuboot-squashfs-sysupgrade.bin")).unlink()
        for name in ("firmware-xiaomi_mi-router-ax3000t-squashfs-sysupgrade.bin",
                     "firmware-xiaomi_mi-router-ax3000t-ubootmod-sysupgrade.itb"):
            (target / name).write_text(name)
        with self.assertRaises(ValueError):
            collector.collect(self.root)
        self.assertFalse((self.root / "firmware").exists())


class VerificationTests(unittest.TestCase):
    def test_layout(self):
        layout = 'partition@600000 { label = "ubi"; reg = <0x600000 0x7000000>; };'
        verify.verify_layout(layout)
        with self.assertRaises(ValueError):
            verify.verify_layout(layout.replace('0x7000000', '0x6000000'))

    def test_images(self):
        with tempfile.TemporaryDirectory() as folder:
            board = verify.BOARDS[1]
            factory = Path(folder) / 'factory'
            upgrade = Path(folder) / 'upgrade'
            def block(vol, data):
                header = b'UBI#' + bytes(12) + struct.pack('>II', 2048, 4096)
                vid = b'UBI!' + bytes(4) + struct.pack('>II', vol, 0)
                return (header.ljust(2048) + vid.ljust(2048) + data).ljust(131072, b'\xff')
            root = b'hsqs' + bytes(36) + struct.pack('<Q', 96) + bytes(48)
            factory.write_bytes(block(0, b'kernel') + block(1, root))
            metadata = dict(version=dict(board=board), supported_devices=[board.replace('_', ',')])
            with tarfile.open(upgrade, 'w') as tar:
                for name in ('CONTROL', 'kernel', 'root'):
                    member = tarfile.TarInfo('sysupgrade-' + board + '/' + name)
                    data = dict(CONTROL=('BOARD=' + board).encode(), kernel=b'kernel', root=root)[name]
                    member.size = len(data)
                    tar.addfile(member, io.BytesIO(data))
            with patch('ax3000t_images.verify_tree') as tree:
                verify.verify_images(factory, upgrade, metadata, board)
                tree.assert_called_once_with(b'kernel', board)
                for bad in (block(0, b'other') + block(1, root), block(0, b'kernel') + block(1, b'bad')):
                    factory.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        verify.verify_images(factory, upgrade, metadata, board)
            with self.assertRaises(ValueError):
                generic_metadata = dict(metadata, supported_devices=[verify.BOARD.replace('_', ',')])
                verify.verify_images(factory, upgrade, generic_metadata, board)
            with self.assertRaises(ValueError):
                verify.verify_images(factory, factory, {}, board)
            factory.write_bytes(b'x' * 131072)
            with self.assertRaises(ValueError):
                verify.verify_images(factory, upgrade, metadata, board)

    def test_config_modules_and_conflicts(self):
        lines = ['CONFIG_' + key + '=y' for key in verify.OPTIONS]
        lines += ['CONFIG_PACKAGE_' + name + '=y' for name in verify.REQUIRED]
        lines += ['CONFIG_' + verify.DEVICE + board + '=y' for board in verify.BOARDS]
        verify.verify_config(lines + ['CONFIG_PACKAGE_kmod-mt7915e=m'])
        for conflict in ['FEED_passwall_luci=y', 'FEED_passwall_packages=y', 'PACKAGE_kmod-mt7915e=y', 'PACKAGE_samba4-server=m',
                         'PACKAGE_luci-ssl=y', 'PACKAGE_luci-app-passwall2=y',
                         'TARGET_DEVICE_mediatek_filogic_DEVICE_other=y']:
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                verify.verify_config(lines + ['CONFIG_' + conflict])
        for required in ('CONFIG_PACKAGE_kmod-mediatek_hnat=y', 'CONFIG_PACKAGE_luci-theme-argon=y', lines[-1]):
            with self.subTest(required=required), self.assertRaises(ValueError):
                verify.verify_config([line for line in lines if line != required])

    def test_excluded_addons(self):
        for name in ('luci-app-passwall', 'luci-i18n-passwall-zh-cn', 'xray-core', 'sing-box',
                     'smartdns', 'adblock', 'adblock-fast', 'luci-app-adblock-fast',
                     'luci-i18n-adblock-fast-zh-cn', 'luci-app-upnp', 'luci-i18n-upnp-zh-cn',
                     'miniupnpd-nftables', 'miniupnpd-iptables'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'unexpected packages'):
                verify.verify_packages(set(verify.REQUIRED) | {name})

    def test_manifest_versions_and_tls(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, path in verify.RECIPES.items():
                (root / path).mkdir(parents=True)
                key = 'PKG_UPSTREAM_VERSION' if name == 'dnsmasq-full' else 'PKG_VERSION'
                (root / path / 'Makefile').write_text(key + ':=1\nPKG_RELEASE:=2\n')
            lines = [name + ' - 1-r2' for name in verify.REQUIRED if name != 'dnsmasq-full']
            lines += ['libustream-openssl20201210 - 1-r2', 'dnsmasq-full - 1-r2']
            verify.verify_manifest(lines, root)
            for extra in ['libustream-wolfssl - 1', 'wireguard-tools - 1', 'samba4-server - 1']:
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    verify.verify_manifest(lines + [extra], root)
            with self.assertRaises(ValueError):
                verify.verify_manifest(lines[:-1] + ['dnsmasq-full - 1-r3'], root)


if __name__ == "__main__":
    unittest.main()
