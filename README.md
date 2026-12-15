# 自用OpenWrt

树外设备移植，自用配置编译镜像

## 支持的设备

| 设备 | SoC | 启动类型 | 持有状态 | 移除支持的 commit | 移除支持的前一个 commit |
| --- | --- | --- | --- | --- | --- |
| Nokia XG-040G-MD | Airoha AN7581 | U-Boot | 持有 | x | x |
| CMCC RAX3000M | MediaTek MT7981B | U-Boot | 持有 | x | x |
| SMART AM40 | Rockchip RK3399 | U-Boot | 持有 | x | x |
| NORCO EMB-3531 | Rockchip RK3399 | U-Boot | 持有 | x | x |
| x86_64 QEMU | x | EFI | 持有 | x | x |

# 快速编译

在装有 Git、Make 和 Docker 的 Linux 主机上，从源码根目录执行以下命令。

```sh
make -f custom-build/docker-run.mk image
make -f custom-build/docker-run.mk list
make -f custom-build/docker-run.mk build TARGET=rockchip/armv8
```

`build` 更新并安装 feeds，从官方 snapshot 重新生成 `.config`，运行 `make defconfig` 并校验选项，然后下载、编译和收集产物。可用 `JOBS=8` 指定并行数。其他目标为 `mediatek/filogic`、`airoha/an7581` 和 `x86/64`。

## 分步编译

需要手动修改配置时使用以下流程。`build` 和 `configure` 生成新配置前会清理源码根目录的 `.config*` 文件，配置校验失败时恢复原文件。`compile` 保留手动修改，允许只选目标清单中的部分设备，例如只编译 SMART AM40。`collect` 仍要求清单中所有设备的产物齐全。

```sh
make -f custom-build/docker-run.mk feeds
make -f custom-build/docker-run.mk configure TARGET=x86/64
make -f custom-build/docker-run.mk 'make menuconfig'
make -f custom-build/docker-run.mk compile TARGET=x86/64
make -f custom-build/docker-run.mk collect TARGET=x86/64
```

## 自定义配置

[packages.toml](custom-build/packages.toml) 定义公共分组，[targets.toml](custom-build/targets.toml) 指定设备、分组、目标独立配置和发布文件。`enable`、`module`、`disable` 中填写包名，分别对应 `y`、`m` 和取消。分组和目标的 `config` 表都可填写省略 `CONFIG_` 的普通选项，支持布尔值、整数、字符串和 `{ tristate = "m" }`。

覆盖顺序为官方配置、按顺序引用的分组、目标配置、临时追加的分组、命令行显式选项。临时调整可用下列命令替代分步流程的 `configure`，随后执行 `compile`。

```sh
make -f custom-build/docker-run.mk 'python3 custom-build/configure.py x86/64 --enable uqmi --module kmod-usb-serial-option --disable curl --set TARGET_ROOTFS_PARTSIZE=1024'
```

`--set` 的值采用 TOML 语法。整数和布尔值可直接写，字符串需保留双引号。设置发行版名称时还需要开启 `IMAGEOPT` 和 `VERSIONOPT`。以下命令在宿主机上运行，需要 Python 3.11 或更新版本。

```sh
python3 custom-build/configure.py x86/64 --set IMAGEOPT=true --set VERSIONOPT=true --set 'VERSION_DIST="MyWrt"'
```

例如，`groups = ["base", "drivers", "audio"]` 选用基础系统、网络与存储驱动和音频支持。可用 `--group lxc` 临时增加 LXC 包和配套配置，用 `--baseline <文件路径>` 复用已下载的官方配置。

## 产物与发布

收集结果位于 `output/<target>/<subtarget>/`。其中 `release/` 只包含指定附件，`build-info/` 保存配置、feeds 修订及校验记录，`logs/build.log` 保存总日志，`logs/packages/` 保存分包日志。原始产物仍在 `bin/` 和 `staging_dir/`。发布清单中的 `images` 相对于对应的 `bin/targets/<target>/<subtarget>/`，`files` 相对于源码根目录，每条规则必须匹配一个文件。

在 Actions 中手动运行 **Build and publish firmware**，四个目标依次构建。校验全部通过后发布预发布版本。新增平台时同步调整 [workflow](.github/workflows/firmware-release.yml) 的调度顺序。

本地在同一提交上依次构建四个目标后，可运行 `python3 custom-build/release.py verify` 进行离线校验。需要发布时使用已登录的 GitHub CLI，执行 `python3 custom-build/release.py publish`。收集产物时发现的未提交改动会记录在 `build.json` 中，校验和发布时会发出警告，发布仍可继续。

# 源码对比

[retro98boy/openwrt:main <- openwrt/openwrt:main](https://github.com/retro98boy/openwrt/compare/main...openwrt:openwrt:main)

[openwrt/openwrt:main <- retro98boy/openwrt:main](https://github.com/openwrt/openwrt/compare/main...retro98boy:openwrt:main)

# Original README

![OpenWrt logo](include/logo.png)

OpenWrt Project is a Linux operating system targeting embedded devices. Instead
of trying to create a single, static firmware, OpenWrt provides a fully
writable filesystem with package management. This frees you from the
application selection and configuration provided by the vendor and allows you
to customize the device through the use of packages to suit any application.
For developers, OpenWrt is the framework to build an application without having
to build a complete firmware around it; for users this means the ability for
full customization, to use the device in ways never envisioned.

Sunshine!

## Download

Built firmware images are available for many architectures and come with a
package selection to be used as WiFi home router. To quickly find a factory
image usable to migrate from a vendor stock firmware to OpenWrt, try the
*Firmware Selector*.

* [OpenWrt Firmware Selector](https://firmware-selector.openwrt.org/)

If your device is supported, please follow the **Info** link to see install
instructions or consult the support resources listed below.

##

An advanced user may require additional or specific package. (Toolchain, SDK, ...) For everything else than simple firmware download, try the wiki download page:

* [OpenWrt Wiki Download](https://openwrt.org/downloads)

## Development

To build your own firmware you need a GNU/Linux, BSD or macOS system (case
sensitive filesystem required). Cygwin is unsupported because of the lack of a
case sensitive file system.

### Requirements

You need the following tools to compile OpenWrt, the package names vary between
distributions. A complete list with distribution specific packages is found in
the [Build System Setup](https://openwrt.org/docs/guide-developer/build-system/install-buildsystem)
documentation.

```
binutils bzip2 diff find flex gawk gcc-6+ getopt grep install libc-dev libz-dev
make4.1+ perl python3.8+ rsync subversion unzip which
```

### Quickstart

1. Run `./scripts/feeds update -a` to obtain all the latest package definitions
   defined in feeds.conf / feeds.conf.default

2. Run `./scripts/feeds install -a` to install symlinks for all obtained
   packages into package/feeds/

3. Run `make menuconfig` to select your preferred configuration for the
   toolchain, target system & firmware packages.

4. Run `make` to build your firmware. This will download all sources, build the
   cross-compile toolchain and then cross-compile the GNU/Linux kernel & all chosen
   applications for your target system.

### Related Repositories

The main repository uses multiple sub-repositories to manage packages of
different categories. All packages are installed via the OpenWrt package
manager called `opkg`. If you're looking to develop the web interface or port
packages to OpenWrt, please find the fitting repository below.

* [LuCI Web Interface](https://github.com/openwrt/luci): Modern and modular
  interface to control the device via a web browser.

* [OpenWrt Packages](https://github.com/openwrt/packages): Community repository
  of ported packages.

* [OpenWrt Routing](https://github.com/openwrt/routing): Packages specifically
  focused on (mesh) routing.

* [OpenWrt Video](https://github.com/openwrt/video): Packages specifically
  focused on display servers and clients (Xorg and Wayland).

## Support Information

For a list of supported devices see the [OpenWrt Hardware Database](https://openwrt.org/supported_devices)

### Documentation

* [Quick Start Guide](https://openwrt.org/docs/guide-quick-start/start)
* [User Guide](https://openwrt.org/docs/guide-user/start)
* [Developer Documentation](https://openwrt.org/docs/guide-developer/start)
* [Technical Reference](https://openwrt.org/docs/techref/start)

### Support Community

* [Forum](https://forum.openwrt.org): For usage, projects, discussions and hardware advise.
* [Support Chat](https://webchat.oftc.net/#openwrt): Channel `#openwrt` on **oftc.net**.

### Developer Community

* [Bug Reports](https://bugs.openwrt.org): Report bugs in OpenWrt
* [Dev Mailing List](https://lists.openwrt.org/mailman/listinfo/openwrt-devel): Send patches
* [Dev Chat](https://webchat.oftc.net/#openwrt-devel): Channel `#openwrt-devel` on **oftc.net**.

## License

OpenWrt is licensed under GPL-2.0
