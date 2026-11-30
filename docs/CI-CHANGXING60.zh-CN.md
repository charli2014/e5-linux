# 畅行60 GitHub Actions 编译与发布

工作流：`.github/workflows/changxing60-release.yml`。与 E5 的 `release.yml`
完全独立，互不影响；E5 发布流程不做任何改动。

## 流水线结构

| job | 运行器 | 内容 |
|---|---|---|
| `kernel` | ubuntu-24.04-arm | 公开内核源码 `Enceka/linux-lts-e5`（默认提交 `020b970e`，即本机登记的 UMS9620 供体基线）+ 仓库内种子基线 config，跑 `devices/changxing60/build-kernel.py`（含 prepare-kernel 补丁与全部板级测试；补丁含 `devices/common/power/` 的六个挂起补丁，其中 0007 把相机电源域绑定到畅行60 的节点名，见 `docs/SUSPEND-PATCHES-20261121.zh-CN.md`），产出内核交付 tar |
| `build` | ubuntu-24.04-arm | 还原种子与锁定 clean base → `prepare-installers` 下载版本锁定的三平台安装器（sha256 + 源码指纹双校验）→ 导入 OpenWrt 25.12.5 armsr 基础镜像 → 省电/更新保留测试 → 编译 ModemManager/BlueZ/wifi-sae/iwinfo/lpac/原生屏组件（带缓存）与 guarded block-mount → `ci-inputs.py create` 引导门槛自检 → `sudo tools/build-release.py package --profiles changxing60`（唯一发布入口，Android 安装器由 input_check 自动构建）→ 校验 zip、写 SHA256SUMS 与发布说明 |
| `publish` | ubuntu-24.04 | 沿用 E5 的草稿 Release 流程：校验哈希 → 建草稿 → 上传 → 发布；已发布的 tag 拒绝覆盖 |

安装器不在 CI 从源码编译，而是走 `tools/installer-inputs.lock.json` 锁定的
上游已发布构件（`prepare-installers`，LOCAL-BUILD 的标准流程）。原因：
installer 子模块的测试套件在 GitHub 托管运行器上有平台缺陷（Windows
cp1252 编码/反斜杠路径语义，macOS 无 `os.listxattr`、/var 别名解析），
子模块仓库不在本 fork 名下、无法推送修复；锁定下载同样经过哈希与源码
指纹校验，不削弱验证。E5 的 `release.yml` 仍走源码编译，不受影响。

内核源码是公开仓库，**不需要公开任何厂商源码**。流水线自足：不需要
仓库 Variables、不需要设备 SSH、不需要外部构建机，全部输入来自仓库
本身与本 fork 的一个锁定 Release 资产。

## 输入来源（自足设计）

CI 需要而干净 checkout 没有的输入分三类：

1. **小件种子**（提交在 `devices/changxing60/ci-seeds/`，由
   `tools/ci-seeds.py` 还原并自检）：
   - `boot_a.template.gz`、`misc-head.bin`：只保留 Android 头/vbmeta/footer
     与 bootloader_control 的模板（剥离原厂内核与其余内容）；
   - `ums9620-base.config`：UMS9620 基线 config（校验两个登记标记）；
   - `busybox`：静态 ARM64 busybox（校验 ELF 机器号 183）。
   均取自 r20261114 已发布安装包，不含厂商固件、原厂内核或设备凭据。
2. **clean base 与出厂默认配置**（太大不进 git）：从 r20261114 安装包的
   `openwrt.ext4.gz` 提取根文件系统，剔除 `etc/config`、`etc/e5`、
   `lib/modules`、`opt/e5/android`、`lib/firmware/wcnmodem.bin` 与全部
   身份/凭据路径后打成 `base-e5.tar.gz`；20 个出厂默认配置单独打成
   `clean-openwrt-base.tar`。两者合装为 `cx60-ci-base.tar.gz`，以 4 个
   ≤40MB 分片上传到本 fork 的 `ci-inputs-25.12.5` Release（长上传在部分
   网络会被重置，分片更稳）。`tools/ci-base.lock.json` 锁定下载地址、
   整包与每个分片的 SHA-256；`tools/ci-seeds.py` 下载、逐片校验、拼接、
   再校验整包后才解包。base 必须含 `sbin/sysupgrade.openwrt`，不得含
   设备专属内容（`ci-inputs.py create` 门槛复检）。
3. **补丁 APK**（wifi-sae / iwinfo-ap-scan / lpac / ModemManager / BlueZ /
   block-mount / 原生屏组件）：全部由 CI 用仓库内脚本现编，带源码指纹
   缓存；不再随引导包分发，源码改动后自动重编，不会过期。

组装前跑 `tools/ci-inputs.py create --profile changxing60` 作为门槛：
对全部输入逐项 inspect 并打出引导包 SHA-256（写入发布说明）。门槛拒绝
base 里的设备载荷；门槛通过后补建空目录 `base/e5/opt/e5/android`
（prepare-root 要求该挂载点存在且为空）。

更换 base 版本时：重新提取、打包、分片上传到新 Release，更新
`tools/ci-base.lock.json` 的 url 与哈希即可；种子与 APK 无需改动。

## 触发方式

### Agent 自动触发（复用本机已有 Git 凭据）

**main 推送不会自动构建。** 历史正式发布均由 Agent 调用 GitHub Actions 的
`workflow_dispatch` 接口触发；用户不需要在网页点击。前置条件是本机 Git
凭据管理器已经保存了有该仓库 Actions 写权限的凭据，且本次发布已获得用户
明确授权。接口只在内存中取用现有凭据，不把令牌写入项目、环境文件、日志
或临时文件，也不打印凭据内容。

在仓库根目录执行：

```sh
slug=$(git remote get-url origin |
       sed -E 's#(git@github.com:|https://github.com/)##; s#\.git$##')
tok=$(printf 'protocol=https\nhost=github.com\n\n' |
      git credential fill | sed -n 's/^password=//p')
[ -n "$tok" ] || { echo 'No stored GitHub credential' >&2; exit 1; }

status=$(curl -sS -o /dev/null -w '%{http_code}' -X POST \
  -H "Authorization: Bearer $tok" \
  -H 'Accept: application/vnd.github+json' \
  "https://api.github.com/repos/$slug/actions/workflows/changxing60-release.yml/dispatches" \
  -d '{"ref":"main","inputs":{"kernel_ref":"020b970e351eee3887e6caaf2d653926e7086e44","publish":true,"prerelease":false}}')
unset tok
printf 'HTTP %s\n' "$status"
[ "$status" = 204 ]
```

- `204` 表示 GitHub 已接受触发请求；`401`/`403` 是凭据缺失或无权限，
  其他错误按 HTTP 状态排查。不要把请求头或令牌内容贴到日志/工单。
- 不要用 `set -x` 执行，不要 `echo "$tok"`，不要新建保存令牌的文件。
  若本机没有可用凭据，改为让用户在 Actions 页面手动点 Run workflow；
  不得把令牌发到聊天或提交进仓库。
- `kernel_ref` 使用文档登记的供体提交；`publish=true` 表示构建校验后发布，
  `prerelease=false` 表示正式版，`true` 表示预发布。
- 触发后从公开接口找最新运行并核对 `head_sha`，确认它构建的是已推送的提交：

```sh
curl -s "https://api.github.com/repos/$slug/actions/workflows/changxing60-release.yml/runs?per_page=3"
```

 返回 JSON 中的 `id`、`html_url`、`status`、`head_sha` 用于汇报和监控。
公开仓库查询不需要令牌；运行期间按需轮询 `actions/runs/<id>`，不要高频循环。

2026-11-30 的 Run #27 即用此方式触发，返回 `HTTP 204`，随后公开接口显示
该运行 `in_progress` 且 `head_sha` 为当次提交 `ad7449b`。

### 网页手动触发

Actions → "Build and publish Changxing 60 OpenWrt" → Run workflow。
可选 `kernel_ref`（默认登记提交）、`publish`（默认开）、`prerelease`（默认开）。

### 标签触发

`git tag changxing60-v<日期> && git push origin changxing60-v<日期>`，
自动构建并发布，tag 即 Release 名。该规则只匹配 `changxing60-v*`，
不会匹配日常的 `changxing60-openwrt-*` 自动发布标签。

网页手动触发时 Release tag 取 zip 文件名（含私有版本号
`r<时间>-g<提交>-s<指纹>`）；同一 tag 已发布会拒绝覆盖，需换新 tag。

## 产物与定位

Release 资产：`changxing60-*.zip`（安装包，含 Windows/macOS/Android 安装器）、
`SHA256SUMS`、`BUILD-RUN.json`（源码提交、指纹、资产哈希）、`release-notes.md`。

畅行60 仍是 bring-up profile（`installation_hardware_verified: false`）：
发布说明固定带"正式刷机/更新未经硬件验证"提示，默认 prerelease。
包内省电待机为 IDLE 30 分钟、DEEP 出厂禁用（`deep_min=0`），
与台账 `docs/POWER-STANDBY-20261117.zh-CN.md` 一致。

## 发布说明：每次写明改了什么

Release 正文不再只有固定模板。Collect 步执行
`tools/release-changes.py`，把两部分合成“本次发布改了什么”：

1. `CHANGELOG.md` 的“未发布”一节（人工摘要：改了什么、为什么、
   已验证/未验证边界、回滚方式）；
2. `git log` 中“上一 `changxing60-*` 标签以来”的提交记录（最多 60 条）
   和提交数。没有上一标签时明确写“无法自动对比上一发布”，不伪造差异。

生成结果写入发布目录的 `release-notes.md`，随后由 publish job 作为 Release
正文；后面的“构建信息”仍保留源码提交、内核 release、引导包与 clean base
的 SHA-256。发布前必须先把本次改动写进 `CHANGELOG.md`，否则 Release 只有
提交标题，没有人工结论。测试入口：`python3 tools/tests/release-changes.py`。

## 已知约束

1. **种子与 base 锁按基线固定。** 补丁 APK 由 CI 现编，源码改动自动重编，
   不会过期；但基线 config、boot/misc 模板、busybox 与 clean base 更换时，
   需更新 `devices/changxing60/ci-seeds/` 或 `tools/ci-base.lock.json`
   （重新上传分片资产），否则门槛会拒绝不匹配的输入。
2. **安装器锁。** `installer` 子模块提交必须与
   `tools/installer-inputs.lock.json` 一致（与 E5 发布同一把锁）；
   `prepare-installers` 按锁下载并校验三平台构件，子模块更新而锁未更新时
   会直接拒绝。
3. **首次运行需要迭代。** 本工作流离线验证了 YAML 与脚本逻辑，
   但 arm 运行器上的完整编译链路以第一次真实运行为准；失败时看
   `cx60-diagnostics-*` 构件（build-logs/build-state/package.log）。
4. 内核 release 固定 `6.18.54-changxing60-bringup4`
   （CONFIG_LOCALVERSION + LOCALVERSION_AUTO=n），重建不变号，
   GUI"更新 OpenWrt"的同内核同版本更新路径保持可用。
5. 离线测试通过不等于真机验证；刷机与更新须按
   `docs/POWER-STANDBY-20261117.zh-CN.md` 的受控流程执行。