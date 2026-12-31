# 小米 AX3000T MTK U-Boot 112M 大分区固件编译

本仓库基于 [padavanonly/immortalwrt-mt798x-6.6](https://github.com/padavanonly/immortalwrt-mt798x-6.6)，仅维护小米 AX3000T MTK U-Boot（`mtkuboot`）112M 大分区布局的编译配置。

本分支（`clean`）只在本地编译。保留原有工作流文件，构建时不运行 PassWall 更新和发布脚本。原工作流依赖已移除的专用源，不适用于此分支。

## 本地编译

在已安装构建依赖的 Linux 环境中，从干净的源码目录运行以下命令。依赖列表可参考[原编译工作流](.github/workflows/build-ax3000t.yml)。

```bash
git clone --branch clean https://github.com/Geckoops/237.git ax3000t
cd ax3000t
bash scripts/prepare-passwall.sh
cp defconfig/mt7981-ax3000t.config .config
make defconfig
python3 scripts/verify-ax3000t.py config
make download -j8
make -j8
python3 scripts/verify-ax3000t.py firmware
```

准备脚本沿用原文件名，只安装 `feeds.conf.default` 固定的四个基础软件源。固件和软件包清单输出到 `bin/targets/mediatek/filogic/`。

## 编译配置

- 唯一预设：[`defconfig/mt7981-ax3000t.config`](defconfig/mt7981-ax3000t.config)。
- 平台：MediaTek Filogic / MT7981，Linux 6.6 系列内核。
- 设备：通用版 `xiaomi_mi-router-ax3000t-mtkuboot` 和 AN8855 专用版 `xiaomi_mi-router-ax3000t-mtkuboot-an8855`，都使用 MTK U-Boot 112M 大分区布局。
- 分区：UBI 从 `0x600000` 开始，大小为 `0x7000000`（112 MiB）；内核与根文件系统位于同一个 UBI 分区，112M 并非刷入后的剩余可用空间。
- 无线：联发科 `mt_wifi` 厂商驱动及 `mtwifi-cfg` 管理组件。
- LuCI HTTPS：统一使用 OpenSSL 后端。
- LuCI 内置 Argon 与 Bootstrap。首次安装默认使用 Argon，可在 **系统 → 系统 → 语言和样式** 中切换。
- 保留 MTK HNAT、WARP、TurboACC、dnsmasq-full、TUN、nftables TProxy 和 socket 模块，以及 Bash 和 curl。
- 不预装 PassWall、Xray、Sing-box、SmartDNS、adblock、UPnP IGD & PCP（miniupnpd）或 ShellCrash。
- 不包含 Samba4 文件共享、网络唤醒和 WireGuard。
- 保留 initramfs，同时生成 MTK U-Boot 布局的 `factory.bin` 刷入镜像和 `sysupgrade.bin` 升级镜像。

其他机型的预设配置已删除。保留上游的构建系统、软件包和底层平台源码，实际编译仅选择 AX3000T。

## 升级与网络设置

- TurboACC 的 AP 地址仅接受不带掩码的 IPv4 地址。应用切换前，系统会在 `/etc/turboacc-ap-backup.*` 备份网络、DHCP、TurboACC 及已有无线配置。备份可能包含密码，请妥善保管。切换后原 WAN 口加入 LAN，LAN DHCP 关闭，请用新地址管理设备。
- 若需恢复路由模式，请先在 TurboACC 中清空 AP 地址，使用切换前备份中的 network、dhcp 及已有的 wireless 文件恢复对应配置，然后重启。保留配置升级前请另行保存备份。

## 镜像选择

- `*xiaomi_mi-router-ax3000t-mtkuboot-squashfs-{factory,sysupgrade}.bin`：通用版，设备树包含 MT7531 和 AN8855。
- `*xiaomi_mi-router-ax3000t-mtkuboot-an8855-squashfs-{factory,sysupgrade}.bin`：AN8855 专用版，仅用于确认采用 AN8855 交换芯片的设备。

这些镜像仅适用于 MTK U-Boot（`mtkuboot`）112M 大分区布局，不适用于原厂布局或 OpenWrt U-Boot（`ubootmod`）布局。原厂设备需要先按对应教程完成引导与布局迁移，不能直接把此固件当作原厂布局升级包；`factory.bin` 也不是小米官方网页升级包。

每个版本使用各自的 `sysupgrade.bin`。通用版如需切到 AN8855 专用版，确认交换芯片后通过 MTK U-Boot 刷入专用版 `factory.bin`。识别不了交换芯片时，选择通用版。

## 上游与许可

- [ImmortalWrt](https://github.com/immortalwrt/immortalwrt)
- [padavanonly/immortalwrt-mt798x-6.6](https://github.com/padavanonly/immortalwrt-mt798x-6.6)
- 保留上游许可证与版权声明，详见 [COPYING](COPYING) 和 [LICENSES](LICENSES)。
