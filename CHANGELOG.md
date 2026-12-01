# 变更记录

本文件是 Release 说明的人工摘要来源。每次发布前在“未发布”下写清楚改了什么、
为什么改、哪些边界还没验证；发布时 CI 会把这一节，加上“上一发布 tag 以来”
的真实提交记录，一起写进 GitHub Release。历史发布的具体差异以 Release 页面
和 git 历史为准。

## 未发布

相较上一正式版 `changxing60-openwrt-25.12.5-r20261129.153207-g9293e794-s5c52136d-k6.18.54`，本次变更如下。

### 1. 进深睡前等待 WCN SDIO 卡移除

- `wifi down` 返回时 WCN 驱动可能仍在拆除 SDIO 卡；现在关热点后确认 sdiohal 设备从 `/sys/bus/sdio/devices` 消失，最多等待 15 秒。
- 读不到状态或等待超时按“热点关闭失败”处理，5 分钟后重试，避免无线子系统半关状态下进入挂起。
- 已补充状态机单测覆盖选择驱动、等待移除、超时拒绝挂起与状态不可读；真机整夜效果待新包刷入后验证。

### 2. 无客户端深睡唤醒后快速重睡

- 深睡被后台中断唤醒且没有客户端或亮屏时，若挂起成功、上次确实睡满 2 分钟、`deep_min>0` 且非测试模式，约 10 秒重新入睡，不再重新等满 `deep_min`。
- 挂起失败、短睡异常仍按原节奏重试；亮屏与客户端接入行为不变。
- 已补充三条状态机单测；真机整夜效果待新包刷入后验证。

### 3. CI 下载 OpenWrt 基础镜像增加 HTTP/1.1 与全错误重试

- 11-30 的 build job 在下载 `openwrt-25.12.5-armsr-armv8-rootfs.tar.gz` 时遇到 `curl: (92) HTTP/2 stream not closed cleanly: PROTOCOL_ERROR`，原有 `--retry 5` 不覆盖该错误，`set -e` 使构建中止。
- 下载改为 `--http1.1 --retry 5 --retry-all-errors --retry-delay 2`；下载后仍按官方 `sha256sums` 校验，不改变镜像内容。

## 历史记录（r20261129）

### 1. 修复畅行60 相机电源域未绑定导致不进深睡

- 新增系统挂起补丁 0007：让相机电源域提供者匹配本机 DT 节点 `sprd,qogirn6pro-camsys-domain`，开机即关断 PD_CAMERA，并在挂起期间保持关闭。
- 真机已验证：`sprd-camsys-pd` 成功绑定，DBG_6=`0x07000000`、DBG_7=`0x00070007`，相机、ISP、DCAM 均关闭；一次 59.5 秒 RTC 挂起完整走完，`AP_DEEP_SLEEP_CNT` 2→3。

### 2. 修复重复“充电器不在线”通知提前唤醒系统

- 新增系统挂起补丁 0008：`sprd_vchg_detect.c` 只在充电在线状态真正变化时持有 `sprd_vchg_wakelock`；重复的“仍不在线”通知继续通知充电管理，但不再拿 1000 ms 唤醒锁。
- 真实插拔充电器的唤醒行为保持不变，PD hard-reset 路径不变；不改射频、热点、轮询或 eMMC 策略。
- 真机已验证修复前的阻断：三次受控挂起均在关闭 secondary CPU 后约 1.65 秒提前恢复，唤醒源记录到 `sprd_vchg_wakelock`。刷入 0008 后，4 次 60 秒 RTC 挂起和 1 次 300 秒 RTC 挂起均完整走完，`sprd_vchg_wakelock` 始终为 0；整夜耗电收益仍待真机 A/B 验证。

### 3. 回归测试

- 新增 `devices/changxing60/test_suspend_patches.py`：验证 0008 可干净应用和反向应用、唤醒锁仅由在线状态变化触发、充电管理通知仍保留，以及补丁在畅行60 准备流程中位于最后。
- CI 测试步已加入该回归测试。

### 4. 省电待机新增按需开关，充电时不再反复进入深睡

- `e5-power-state` 新增三个运行期开关：`keep_radio`（浅待机保留蜂窝与 SIM 轮询，短信来电仍可达）、`keep_bt`（浅待机保留蓝牙）、`deep_usb_off`（深睡前解绑 USB3、唤醒回绑，实测约 10 mA）。畅行60 出厂默认 关/关/开；老配置缺失字段时继承板级默认值。
- 插着充电器时暂缓深睡并在界面显示“充电中，深睡暂停（充电器每 3 秒唤醒）”：`usb/online`、`ac/online` 为 1 或电池状态为 Charging/Full 即判定插电，拔出后按原计时进入。
- 删除无效的 `/etc/e5/usb-autosuspend` 机制：实测写入的是不支持 runtime PM 的 UDC 类设备，dwc3 仍被 `pm_runtime_forbid` 固定，该标记不省电；已刷设备上的旧文件不再被读取。
- LuCI `admin/modem/power` 与手机屏省电页同步增加三个复选框，并提示自动息屏时间在“服务 → 信息屏设置”，屏幕不灭不会进入待机。
- 测试：`devices/test_power_state.py` 覆盖保留蜂窝/蓝牙、充电门、`deep_usb_off` 关闭、板级默认继承与充电检测；未部署真机。

## 历史记录（r20261125）

### 1. 新增“仅连接设备时开启基带”按需联网省电选项（畅行60 默认开启）

- `openwrt/overlay/usr/libexec/e5-power-state`：新增 `wake_on_client` 策略项（畅行60 在 `/usr/share/e5-power/defaults.json` 中默认开启 `true`；老配置升级缺失该字段时自动继承板级默认值，用户手动关闭则严格保留）。
  - 从 `DEEP` 深度休眠唤醒时，若无已认证 Wi-Fi 客户端或 USB 数据设备连接，仅恢复 Wi-Fi 热点等待连接，**保持在 `IDLE` 浅待机，不提前拉起 5G 基带、蓝牙与 SIM 轮询**。
  - 在 `IDLE` 状态下仅按电源键亮屏查看时间/电量时，不唤醒基带联网（同时暂停 `DEEP` 倒计时避免看屏途中息屏挂起）；直到有已认证 Wi-Fi 客户端关联、插上 USB 数据口、或用户手动打开射频/勾选“保持唤醒”时，才立即恢复基带并拨号联网。
- `openwrt/luci-app-t551m/root/usr/libexec/unisoc-modem/power-control` & `devices/common/infoscreen/power/backend.uc`：后端校验与配置合并同步支持 `wake_on_client`。
- `openwrt/luci-app-t551m/htdocs/luci-static/resources/view/mu300/power.js` & `devices/common/infoscreen/power/power.js`：LuCI 网页端（`admin/modem/power`）与手机屏端电源设置页同步增加“仅连接设备时开启基带”开关，保存后即时生效。

### 2. 防未认证 Wi-Fi 设备误唤醒待机

- `openwrt/overlay/usr/libexec/e5-power-state`：`clients()` 改为仅统计 `authorized: true` 的已认证客户端，忽略密码错误或未完成四次握手的临时关联，避免周边旧设备/错误密码重连打断待机倒计时或误唤醒 `IDLE`。

### 3. 仓库文档与安卓端切换器

- `README.md`：重构项目首页说明，明确列出参考项目（`sprd-linux-devs/e5-linux`、`Enceka/linux-lts-e5`、`CharlesGool/e5-sleep-kernel`、`kanoqwq/openwrt-tools`）、本仓库主要改动、刷机与更新步骤、默认管理地址与账密（`root/root`）、双系统切换方式及文档阅读路线。
- 新增 `openwrt系统切换器安卓版.apk`：用于在原厂 Android 系统内切换回 OpenWrt（需 root 权限）。

### 4. 测试覆盖

- `devices/test_power_state.py`：新增未认证客户端过滤、板级默认值继承、DEEP 唤醒停留 `IDLE`、亮屏不拉基带、Wi-Fi/USB 连入立即唤醒联网等单测；省电、AT 路由、SIM 射频、Release 说明与屏幕默认值共 74 项测试全部通过。
- 畅行60 真机受控验证（`pm_test`，不实际挂起）：断开热点且无 USB 数据设备时，深睡唤醒分支保持 `IDLE`，SIM 射频读取为 `[false, false]`，未恢复拨号；测试后自动恢复原配置。屏端“仅连接设备时开启基带”开关经实际页面关闭、保存、再开启、保存验证通过，最终保持开启。

## 历史记录（r20261123）

### 1. 修复畅行60 开机 90 秒锁网重放超时与 AT 通道分流遗漏

- `rootfs/overlay/opt/e5/e5-at`：补齐 `changxing60` 与 `y60` 到 `t551m-at`（`nr2/nr6/nr7` 独立 AT 通道）分流白名单（短信相关命令仍保持由 ModemManager 独占）。
- 解决了开机时 `ModemManager-wrapper` 等待 `boot-replay early`、而 `e5-at` 又回退等待 `ModemManager` 导致的 90 秒死锁超时，以及进入后台首次提示 `Lock state unavailable; refresh to read the modem` 的问题。
- 真机实测：`boot-replay early` 从 90 秒超时降至 0.81 秒完成，`ModemManager` 开机 3 秒启动，5G `wan` 约 15 秒拨通，锁网缓存 `/tmp/unisoc-modem/sim0/lock.json` 开机自动生成。

### 2. 修复单卡休眠唤醒后基带复位与循环掉网

- `openwrt/luci-app-t551m/root/usr/libexec/unisoc-modem/data-sim`：在向指定卡槽发送 `AT+SPACTCARD=<slot>;+SFUN=4/5` 之前，先执行只读探测 `AT+SPACTCARD=<slot>;+CPIN?`（与 ModemManager 冷启动补丁对齐）。若明确返回 `+CME ERROR: 10`（无卡），则跳过该空槽的 `SFUN` 操作，避免对空 SIM 槽启动协议栈触发展锐 CP 复位（`modem@2/modem@3` 重启及 `nr2` AT 通道进入 `quarantined`）。
- `openwrt/overlay/usr/libexec/e5-power-state`：`restore_radio()` 仅在全部待恢复卡槽均成功开启后才删除 `/etc/e5/power-radio-restore.json`；若部分失败，逐槽记录已完成进度并保留标记，每 15 秒自动重试未恢复的卡槽，成功后自动拉起 WAN。
- 真机实测：畅行60 单卡（SIM1 在位、SIM2 空槽）连续完成 4 次真实 DEEP 深度休眠与唤醒（`suspend_stats/success=4, fail=0`），每次唤醒后 5–7 秒自动恢复 5G 联网，无基带复位与 AT 隔离报错。

### 3. 修复 BusyBox 下 TTL 规则应用失败

- `openwrt/luci-app-t551m/root/usr/libexec/unisoc-modem/ttl-engine`：将 BusyBox `flock` 不支持的 `flock -w 10 -x 9` 改为兼容的 `flock -n -x 9` 重试循环，消除开机 `S97unisoc-ttl` 与 `ifup wan` 时的 `flock: unrecognized option: w` 及 `Failed to apply saved TTL` 报错。

### 4. 测试与已知边界

- 补充单元测试：`devices/t551m/test_at_routing.py`、`devices/test_power_state.py`、`openwrt/tests/sim-radio.py` 全部通过（60/60）。
- 已知现象：插着充电器进入 DEEP 时，展锐充电管理驱动的 `Charger Manager wakeup timer`（约 6 秒）会周期唤醒系统；纯电池待机未做整夜长睡耗时统计。

## 历史记录（r20261122）

### 1. 项目主页与开发文档

- `README.md` 改为畅行60 当前项目说明（中文）：硬件、已验证功能、安装/更新、
  构建与发布、仓库结构、省电待机、开发约定、已知限制和安全注意事项。
  `README.zh-CN.md` 保留为入口指针，避免两份内容再次分叉。
- 新增 `docs/README.zh-CN.md` 文档索引，按“入门/安装、构建/CI/发布、
  电源/屏幕、蜂窝/网络、存储/UFS、音频/通话、其它机型”分类，说明哪些是
  当前结论、哪些是按日期的取证台账。
- 新增 `docs/POWER-AUDIT-20261122.zh-CN.md`：5G SA 与高速 Wi-Fi 不变的
  前提下，内核/驱动省电审计的实测数据、可行项、不建议项和验证顺序。
- 仓库 About 描述改为当前畅行60 项目说明（中文），不再显示旧的荣悦 E5 文案。

### 2. 发布说明改为“逐次写明改动”

- 新增 `tools/release-changes.py`：从 `CHANGELOG.md` 的“未发布”一节取人工
  摘要，再用 `git log` 汇总上一发布 tag（`changxing60-*`）以来的提交，
  生成 Release 的“本次发布改了什么”。没有上一标签时明确写出，不假装有对比。
- `.github/workflows/changxing60-release.yml` 的 Collect 步调用该工具，
  把结果写入 `release-notes.md`；保留源码提交、内核 release、引导包
  SHA-256、clean base SHA-256 等既有构建元数据。
- 新增 `tools/tests/release-changes.py`，并在 CI 测试步执行。

### 3. 电源：USB3/dwc3 运行时挂起（仅畅行60）

- 实测：dwc3 控制器 `power/control=on`，gadget 为 `not attached` 时仍保持
  active（约 1.26e6 ms active、0 ms suspended）；写 `auto` 后进入
  `suspended`，恢复 `on` 后 active 且累计 29.8 s 挂起时间。USB3 父 glue
  本来就是 `auto`，不能改，它是 5G 数据路径的一部分。
- `e5-power-state` 启动时读取 `/etc/e5/usb-autosuspend`；内容为 `dwc3` 时
  只把 UDC 自己的 `power/control` 从 `on` 改为 `auto`，不碰父 glue。
- 该标记只由 `devices/changxing60/stage.py` 写入，其它机型镜像没有该文件，
  守护进程不做任何修改。IDLE/DEEP 策略、热点和 5G 数据路径不变。
- 未验证边界：插拔数据线能否从 runtime suspend 正常唤醒并重新枚举。
  设备仍有 Wi-Fi/LuCI/SSH 管理通道；若串口控制台异常，先删除
  `/etc/e5/usb-autosuspend` 或把 `power/control` 写回 `on` 复现对照。

### 4. 省电待机现状（本次未改默认值）

- ONLINE → IDLE（关中射频/蓝牙、停 SIM 轮询、保留热点）→ DEEP（关热点 +
  系统挂起）状态机不变；出厂仍是 `idle_min=30`、`deep_min=0`（深睡禁用）。
- 五个系统挂起补丁已在内核准备流程中；畅行60 真机挂起存活、唤醒时延和
  电量收益仍待受控试验。试验步骤见
  `docs/SUSPEND-PATCHES-20261121.zh-CN.md`。
- `clk_summary` 在本机读取会触发 SError 并导致内核 panic；不要用它做省电
  对比，详见 `docs/POWER-AUDIT-20261122.zh-CN.md` 附录。

### 5. 未验证 / 不在本次范围

- 正式刷机、更新、重装、卸载仍标注为 bring-up（`installation_hardware_verified: false`），
  首次更新须有人在场并保持供电。
- dwc3 自动挂起后的数据线热插拔、USB 串口控制台、OTG/扩展坞未在本轮实测。
- VBC/AGDSP、UFS 运行时挂起只记录审计结论，没有改代码：前者缺少安全的
  卸载/空闲路径，后者原厂省电参数已是厂商配置但仍不进入 runtime suspend。
- 蓝牙配对/音频、通话麦克风、最高音量、长期续航等沿用设备台账中的未验收项。

## 2026-11-21

- 系统挂起补丁栈接入（看门狗、DPU、GPU、相机域、原厂时序）；DEEP 的
  看门狗硬阻断解除，`deep_min` 仍为 0。
- 屏幕 pipeline 升级配置迁移；AT 截止时间改用 owner 时钟。

## 2026-11-17

- 分级省电待机 ONLINE → IDLE → DEEP、LuCI/屏幕电源页、更新保留。
- 畅行60 GitHub Actions 内核编译、安装包组装和 Release 流水线。
