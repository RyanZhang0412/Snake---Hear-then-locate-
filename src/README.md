# Hear, then Locate — Acoustic Snake

EECS 452 项目。两块 XVF3800 四麦板叠成一个 8 麦克风阵列，听出**谁在哪个方向说了什么**，用声音控制一个 LiDAR 扫描出来的 3D 房间里的贪吃蛇。

这份 README 是**从零部署到另一台机器**的完整说明，对应 `main` 分支。代码都在仓库的 `src/` 目录里，下面所有命令都在 `src/` 里执行。更细的内容分别在：

| 想看什么 | 文件 |
| --- | --- |
| C++ 链路、两人分离、校准投票的实现细节 | [native/README.md](native/README.md) |
| 游戏 WebSocket 消息格式 | [docs/ACOUSTIC_PROTOCOL.md](docs/ACOUSTIC_PROTOCOL.md) |
| 拍手合作模式、多人桥接的算法与 API | [docs/MULTIPLAYER.md](docs/MULTIPLAYER.md) |
| ESP32 固件与 I²S 接线 | [firmware/esp32/README.md](firmware/esp32/README.md) |
| 3D 场景是怎么从 LiDAR 做出来的 | [snake3d/README.md](snake3d/README.md) |
| 合并多人模式时的旧说明，已过时 | [docs/README-multiplayer-branch.md](docs/README-multiplayer-branch.md) |
| 最早的接线与校准说明 | [docs/README-original-main.md](docs/README-original-main.md) |

---

## 1. 系统结构

```
 两块 XVF3800 四麦板 ──I²S──▶ ESP32 ──SPI 8 MHz + 握手 GPIO──▶ Jetson Orin Nano
   (8 路麦克风, 16 kHz)        │                                 │
                               └──USB 串口: 启动/配置─────────────┤
                                                                 │  app.py: HTTP :8000 + WebSocket :8765
                                                                 │  ├─ Python 链路: audio/stream.py → audio/localize.py → audio/speech_events.py
                                                                 │  └─ C++ 链路:   native/xvf_core (定位 + 两人分离 + Vosk)
                                                                 ▼
                                             浏览器: http://<jetson>:8000/snake3d/game.html
```

- **定位**：GCC-PHAT + SRP，在 3° 网格的球面上搜方向。两块板上下叠放，需要做一次**垂直角校准**，测出两块板之间的时间偏移，仰角才准。
- **识别**：Vosk 小模型听关键词。C++ 链路用流式部分结果，一般说完 30 到 200ms 就能触发。
- **两人同时说话**：C++ 链路对每个时频点投票找方向，再用最小二乘把两个人分开，每个人一个识别器。详见第 9 节。
- **游戏**：浏览器里的 WebGL，房间、障碍物、食物都来自 LiDAR 点云。

## 2. 选哪种部署

| 方案 | 硬件 | 能用的功能 |
| --- | --- | --- |
| **A. Jetson 盒子**，推荐 | Jetson Orin Nano + ESP32 走 SPI | 全部功能：C++ 链路约 13ms 延迟、Duel 两人同时说话、喊词版 Bond、登记方向 |
| **B. 普通电脑 + Wi-Fi** | Windows/Linux/macOS 电脑 + ESP32 走 Wi-Fi UDP | 只有 Python 链路：单人喊 snake、Duel 轮流喊、拍手版 Bond。**没有** C++ 链路和两人分离，C++ 目前只支持 SPI |
| **C. 无硬件演示** | 任何电脑 | 模拟输入，只看游戏和多人逻辑 |

第 3 到 7 节是方案 A，第 8 节是方案 B 和 C。

---

## 3. 硬件与接线

### 3.1 麦克风阵列

- 两块 Seeed reSpeaker **XVF3800** 4 麦板，上下平行叠放，**两块板间距 6.0 cm**，方形麦克风边长 66.6 mm，两块板朝向一致。
- 这些几何参数写在 [config/array.json](config/array.json)。如果你们的支架尺寸不一样，**一定要改这个文件**，否则方向全错。
- 板上的 USB-C 口方向定义为 0°。游戏里默认 USB-C 正对玩家，界面上有 "USB-C faces players" 选项可以改。
- XVF3800 固件：上板用 Seeed I²S master 1.0.9，`inthost-lr48-sqr-i2c`；下板用 XMOS I²S slave 3.2.1，`intdev-lr48-sqr-i2c`。见 [firmware/esp32/README.md](firmware/esp32/README.md)。

### 3.2 XVF3800 → ESP32，I²S

| 信号 | ESP32 | 上板 A | 下板 B |
| --- | --- | --- | --- |
| BCLK | GPIO26 | 输出 | 输入 |
| LRCK | GPIO25 | 输出 | 输入 |
| DATA | GPIO34 | 输出 | |
| DATA | GPIO35 | | 输出 |
| SDA / SCL | GPIO21 / GPIO22 | 控制 | |
| SDA / SCL | GPIO32 / GPIO33 | | 控制 |
| GND | GND | GND | GND |

### 3.3 ESP32 → Jetson，SPI，仅方案 A

ESP32 是 SPI **从机**，Jetson 是主机。ESP32 一侧的引脚定义在 `firmware/esp32/main/main.c` 开头。

| 信号 | ESP32 | Jetson 40-pin 排针 |
| --- | --- | --- |
| MOSI | GPIO23 | pin 19，SPI1_MOSI |
| MISO | GPIO19 | pin 21，SPI1_MISO |
| SCLK | GPIO18 | pin 23，SPI1_SCK |
| CS | GPIO5 | pin 24，SPI1_CS0 |
| 握手，数据就绪 | GPIO27 | pin 29，PQ.05，gpiochip0 line 105 |
| GND | GND | 任一 GND，例如 pin 6 |

ESP32 的 USB 串口也要插到 Jetson 上，通常是 `/dev/ttyUSB0`，CH340 芯片。程序靠它启动和配置 ESP32。

> 排针编号是按 Orin Nano 开发板写的。换了载板请对照载板手册。握手线如果不接 pin 29，启动时用 `--spi-handshake-line` 改 line 号。

---

## 4. 固件

### 4.1 ESP32

装好 ESP-IDF，在 `firmware/esp32` 目录下：

```bash
idf.py set-target esp32
idf.py build
idf.py -p <串口，例如 COM5 或 /dev/ttyUSB0> flash monitor
```

串口波特率 115200。同一个固件同时支持 Wi-Fi UDP 和 SPI 两种传输，由上位机通过串口发命令选择，SPI 是 `SPIAUDIO 16`，不需要为两种方案分别刷固件。

### 4.2 XVF3800

用 Seeed 和 XMOS 官方工具按 3.1 节的版本刷。阵列已经能用的话不用重刷。

---

## 5. Jetson 部署，方案 A

我们用的环境：**Jetson Orin Nano**、JetPack 6、L4T R36.4.4、Ubuntu 22.04、Python 3.10.12、cmake 3.22、g++ 11.4。

### 5.1 打开 SPI 和权限

```bash
sudo /opt/nvidia/jetson-io/jetson-io.py
#   Configure Jetson 40pin Header → Configure header pins manually → 勾选 spi1 → Save and reboot
ls -l /dev/spidev0.0 /dev/gpiochip0 /dev/ttyUSB0   # 重启后三个都要在
sudo usermod -aG dialout,gpio $USER                 # 串口和 GPIO 权限，重新登录后生效
```

服务以普通用户身份运行，不用 sudo，所以这三个设备当前用户都要能读写。如果 `/dev/spidev0.0` 只有 root 能访问，加一条 udev 规则，比如 `KERNEL=="spidev*", GROUP="gpio", MODE="0660"`，然后 `sudo udevadm control --reload && sudo udevadm trigger`。

Python 链路读握手 GPIO 用的是系统的 libgpiod v1 绑定：

```bash
sudo apt install python3-libgpiod python3-venv cmake g++
```

### 5.2 代码和 Python 环境

```bash
mkdir -p ~/projects && cd ~/projects
git clone https://github.com/RyanZhang0412/Snake---Hear-then-locate-.git
cd Snake---Hear-then-locate-/src

python3 -m venv --system-site-packages .venv      # --system-site-packages 才能用到 apt 装的 gpiod
.venv/bin/pip install -r requirements-multiplayer.txt spidev sherpa-onnx==2.0.3
```

我们 Jetson 上实际的版本：numpy 2.2.6、pyserial 3.5、ai-edge-litert 2.4.1、vosk 0.3.45、sherpa-onnx 2.0.3、spidev 3.8。`audio/yamnet.tflite` 是拍手分类模型，已经在仓库里。

**Jetson 不能上网怎么办**：在能上网的电脑上执行 `pip download --platform manylinux2014_aarch64 --python-version 3.10 --only-binary=:all: -d wheels <包名>`，把 `wheels/` 拷过去，再执行 `pip install --no-index --find-links wheels <包名>`。

### 5.3 模型，不在 git 里

放在 `src/models/` 下，目录名不能改：

```
models/vosk-model-small-en-us-0.15/                              约 68 MB，必需
models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01/     约 20 MB，可选，C++ 的备用识别引擎和 Python 关键词检测用
```

- Vosk：<https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip>
- sherpa：<https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2>

在电脑上下载解压后 `scp -r models jetson@<ip>:~/projects/Snake---Hear-then-locate-/src/`。

### 5.4 编译 C++ 链路

```bash
cd native
V=$PWD/../.venv/lib/python3.10/site-packages
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DSHERPA_LIB_DIR=$V/sherpa_onnx/lib -DVOSK_LIB_DIR=$V/vosk
cmake --build build -j4 --clean-first
../.venv/bin/python parity_check.py build/xvf_core     # 7 行都应该是 same
cd ..
```

> **一定要加 `--clean-first`。** Jetson 没有电池时钟，也不联网，重启后系统时间可能比编译产物还旧，这时候 `cmake --build` 会**悄悄跳过**改过的 `xvf_core.cpp`，跑的还是旧程序。我们真的踩过这个坑。

`native/third_party/c-api.h` 是 sherpa-onnx 2.0.3 的头文件，必须和装的 sherpa 版本一致。换版本的话要同时换这个头文件。

### 5.5 先手动跑一次

```bash
.venv/bin/python app.py --multiplayer --live --spi --bind 0.0.0.0 --port 8000 --ws-port 8765 --no-browser
```

看到 `双板接收中` 就说明两块板都在出数据。用浏览器打开 `http://<jetson-ip>:8000/snake3d/game.html`。

### 5.6 开机自启和固定 IP

```bash
sudo bash scripts/setup_jetson_appliance.sh 192.168.50.10/24 192.168.137.234/24 192.168.137.1
```

这个脚本会：

1. 给有线网卡配**两个固定 IP**。`192.168.50.10` 是 LiDAR 那个网段；`192.168.137.234` 给笔记本连，网关 `192.168.137.1`。网卡名默认 `enP8p1s0`，不一样的话设环境变量 `JETSON_ETH_IFACE`。仓库路径和用户名可以用 `JETSON_REPO_DIR` 和 `JETSON_USER` 改。
2. 装好并启动 systemd 服务 `hear-then-locate.service`，也就是 5.5 那条命令，`Restart=always`。

服务相关的常用命令：

```bash
systemctl status hear-then-locate
sudo systemctl restart hear-then-locate
# 没有 sudo 密码时：杀掉主进程，systemd 大约 3 秒后自动拉起来
kill $(systemctl show -p MainPID --value hear-then-locate)
# 看日志。时钟会乱跳，别用 --since，用开机以来的单调时间
journalctl -b -u hear-then-locate -o short-monotonic --no-pager | tail -50
```

### 5.7 测试

```bash
.venv/bin/python -m pytest -q tests                  # 114 个
for f in snake3d/tests/*.mjs; do node $f; done       # 3 个游戏规则测试，需要 Node
```

两人分离的离线仿真，不需要阵列：

```bash
W=models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01/test_wavs
.venv/bin/python native/multi_sim.py $W/0.wav 45,10 $W/1.wav 200,0 --start-b 0.3 --offset 0.66 -o /tmp/m.raw
native/build/xvf_core --multitest /tmp/m.raw --offset 0.66 --vosk-model models/vosk-model-small-en-us-0.15 --words light,child
```

结果里 BEAM0 和 BEAM1 应该各是一个人的句子。

---

## 6. 笔记本连到 Jetson

用网线把笔记本和 Jetson 直连，或者接 USB 网卡。笔记本那块网卡需要一个 `192.168.137.x` 的地址，任选一种：

- **Windows 网络共享**：控制面板 → 网络连接 → 能上网的那块网卡，比如 WLAN，右键属性 → 共享 → 勾选允许其他网络用户连接，下拉框选连 Jetson 的那块网卡。Windows 会把它设成 `192.168.137.1`。
- **手动加地址**，不用共享上网：在**管理员** PowerShell 里

  ```powershell
  Get-NetAdapter | ft ifIndex,Name,InterfaceDescription     # 找连 Jetson 的那块网卡的 ifIndex
  New-NetIPAddress -InterfaceIndex <ifIndex> -IPAddress 192.168.137.1 -PrefixLength 24
  ```

然后 `ping 192.168.137.234`，通了就能 `ssh jetson@192.168.137.234`，浏览器打开游戏。

- 换了 USB 口，Windows 会当成一块新网卡，地址要重新设。
- 开着 Cisco AnyConnect 之类的 VPN 时，本地网段可能被拦，先断开。
- 网卡只拿到 `169.254.x.x` 的地址，就说明上面两步都没生效。

---

## 7. 每次开局

1. 打开 `http://192.168.137.234:8000/snake3d/game.html`。
2. 菜单选人数、模式、输入方式。用声音玩就选 **Microphones**。
3. 右侧面板 **Device pipeline** 点 **C++**。Bond 加麦克风模式会自动切过去。延迟一栏 `audio→out` 应该在 10 到 20ms。
4. **垂直角校准**：换了场地、挪过阵列、或者仰角明显不对时做一次。
   1. 把声源放在**两块板中间那条缝的高度**，比如手机放音乐，或者人蹲下来对着缝说话。
   2. 点 **Calibrate vertical angle**，持续发声 5 秒，面板上能看到票数在涨。
   3. 完成后会显示新旧两个偏移值。如果是误操作，**1 分钟内**点 **Undo** 恢复。
   4. 结果保存在 `config/calibration.json`，不在 git 里，服务重启后还在。
   5. 注意：没把声源放在中间高度就点了校准，会用环境声算出一个错的值，仰角就全乱了。
5. 喊一声试试，看球上的方向点是不是指向你。

---

## 8. 方案 B 和 C：普通电脑

### B. 电脑 + ESP32 走 Wi-Fi

ESP32 插电脑 USB，电脑和 ESP32 连同一个 **2.4 GHz** Wi-Fi，音频走 UDP 54322 端口。

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-multiplayer.txt sherpa-onnx==2.0.3
# 按 5.3 下载模型放到 models/
export XVF_WIFI_SSID=<2.4G 热点名> XVF_WIFI_PASSWORD=<密码>     # Windows 用 set
python app.py --multiplayer --live --port 8000                  # 可加 --serial COM5；不加会自动找 CH340
```

Windows 下也可以双击 `windows/Start-Live.cmd` 或 `windows/Multiplayer-Live.cmd`。这个方案**只有 Python 链路**：Windows 上没有 xvf_core，C++ 按钮是灰的；Linux 上就算编译了，点 C++ 也会因为没有 SPI 启动失败，然后自动退回 Python。Duel 需要轮流喊，Bond 是拍手版，见 [docs/MULTIPLAYER.md](docs/MULTIPLAYER.md)。

### C. 无硬件演示

```bash
pip install numpy
python app.py --multiplayer          # 打开 /multiplayer，界面标 DEMO · SIMULATED，可以模拟拍手和关键词
```

---

## 9. 游戏模式

菜单上：**Solo** 或 **Two Players**，模式 **Duel** 或 **Bond**，输入 **Camera**、**Microphones** 或 **Keyboard**。下面只说麦克风输入。

| 模式 | 喊什么 | 怎么动 | 需要 |
| --- | --- | --- | --- |
| **Solo** | `snake` | 蛇转向喊话的人；不喊就沿原方向走，撞墙会反弹 | 两条链路都行 |
| **Duel**，两条蛇 | P1 喊 `snake`，P2 喊 `rocket` | 关键词决定是哪条蛇，喊话方向决定往哪走。**两个人可以同时喊** | 同时喊需要 C++ 并打开分离；Python 只能轮流 |
| **Bond**，一条蛇 | 两个人**一起喊** `snake` | 每个人的声音是一个指向自己的力，按音量加权做矢量合成：1 秒内喊的都算，蛇往两人之间、偏向声音大的一方走；方向相反、音量差不多就抵消，不转弯 | C++，会自动切换 |
| Bond，拍手版 | 拍手 | 原来的登记方向加拍手强度合成 | Python 链路，在 `/multiplayer` 页面 |

- 顶部会直接写要喊的词，比如 `say "SNAKE"`，旁观的人也知道该喊什么。
- **Duel 和 Bond 的两人分离**：面板上 "separate two talkers" 默认勾选。球上的淡色小点就是正在跟踪的人。关掉就退回原来的单方向版本。
- **Bond 的方向登记，可选**：面板上 `Register P1 … P4`。
  1. 点 P1，P1 一个人喊一声 snake，8 秒内有效。依次登记，最多 4 个人，两两至少隔 35°。
  2. 登记后只在这几个方向上分离，不再盲找。可以同时分开 3 到 4 个人，墙面反射也抢不走波束。
  3. 登记完不要挪位置。点 Clear 回到盲找。
- 关键词在 [config/multiplayer_config.json](config/multiplayer_config.json) 的 `competitive.players` 里改，C++ 链路和游戏顶部都会自动跟着变。Bond 用的词写死在两处：`app.py` 的 `BOND_WORD` 和 `snake3d/game.html` 的 `BOND_WORD`，要改得两边一起改。

---

## 10. 配置文件和端口

| 文件 | 内容 | 在不在 git 里 |
| --- | --- | --- |
| `config/array.json` | 阵列几何：板间距、方形边长、通道顺序 | 在 |
| `config/calibration.json` | 垂直角校准的偏移，单位是采样点 | **不在**，每台机器自己校准 |
| `config/multiplayer_config.json` | 多人名单和关键词、拍手模式参数 | 在 |
| `models/` | Vosk 和 sherpa 模型 | **不在**，按 5.3 下载 |
| `snake3d/levels/hall_0807/` | LiDAR 房间：体素、点云、物体 | 在 |

端口：HTTP 8000，WebSocket 8765，ESP32 Wi-Fi UDP 54322。C++ 进程和 app.py 之间走本机随机 UDP 端口，不用管。

## 11. 代码地图

| 文件 | 作用 |
| --- | --- |
| `app.py` | 主程序：采集线程、Python 定位、HTTP 和 WebSocket、校准、切换链路、Duel/Bond 的关键词路由和矢量合成 |
| `multiplayer_app.py`、`multiplayer/mp_bridge.py`、`multiplayer/multiplayer_core.py` | 多人模式：名单、拍手版合作、`/multiplayer` 页面的 API |
| `native/xvf_core.cpp` | C++ 链路：SPI 读取、GCC-PHAT/SRP、两人分离 `MultiSource`、Vosk 识别线程、校准投票 |
| `audio/native_pipeline.py` | 启动 xvf_core，把它的 UDP 输出转给 app.py |
| `audio/stream.py`、`audio/localize.py`、`audio/tracking.py`、`audio/speech_events.py`、`audio/sound_events.py` | Python 链路：串口/SPI/Wi-Fi 采集、定位、方向跟踪、关键词、拍手 |
| `snake3d/game.html`、`snake3d/snake3d.js`、`web/sphere.js` | 游戏页面、游戏引擎、方向球 |
| `web/index.html`、`web/ui.js` | 原来的阵列校准页，在 `/` |

## 12. 故障排查

| 现象 | 原因和处理 |
| --- | --- |
| ping 不通 Jetson | 笔记本网卡不是 192.168.137.x，看第 6 节；或者 VPN 在拦 |
| 两块板都不出读数，`windows` 不涨、gaps 一直增加，或者提示"麦克风路由设置失败" | ESP32 卡住了。**一键重启麦克风**：游戏面板的 **↻ Mic** 按钮，或在 Jetson 上运行 `bash scripts/restart_mic.sh`，也可以发 WebSocket 命令 `{"type":"restart_mic"}` 或 `POST /api/restart_mic`（请求头带 `X-Array-UI: local`）。它会停止采集、复位 ESP32、重新初始化两块板，再用原来的链路继续跑，设置都保留。还不行就拔插 ESP32 的 USB |
| 方向左右或前后反了 | 面板上的 "USB-C faces players" 和实际摆放不一致 |
| 仰角明显不对 | 重新做垂直角校准，见第 7 节第 4 步；还要确认 `config/array.json` 和支架尺寸一致 |
| 延迟显示几百 ms 以上 | 确认用的是 C++。如果 C++ 也高，看 `journalctl` 里有没有报错 |
| 改了 C++ 代码但行为没变 | 编译被跳过了，用 `--clean-first` 重新编译，见 5.4 |
| C++ 按钮是灰的 | `native/build/xvf_core` 不存在，没编译，或者没用 `--live` 启动 |
| C++ 刚切过去又退回 Python | xvf_core 启动失败：串口或 SPI 被占用、ESP32 没响应。日志里有 `Native pipeline:` 开头的原因 |
| 页面样式错乱或者部分元素不显示 | 服务器的 CSP 不允许 HTML 里写行内 `style="..."`，要用 class，或者在 JS 里设置 |

## 13. 验证状态

- **实测过**：
  - Jetson 上 C++ 链路的设备延迟，中位数约 13ms，三种模式最大都不到 20ms。
  - 安静房间里没有误触发。
  - Python 和 C++ 的定位结果、校准投票完全一致，parity_check 7 组都相同。
  - 浏览器里的面板、切换链路、校准加撤销流程。
- **只在仿真里验证过**：
  - 两人或三人同时说话的分离效果，用的是 LibriSpeech 录音按阵列几何合成，加墙面反射和噪声。
  - Bond 的矢量合成。
- **还没有用真人现场测过**：Duel 两人同时喊、Bond 两人一起喊、Bond 登记。

已知限制：

- 阵列只有约 9.4cm 宽：
  - 两个人方位角相差不到约 35° 就分不开。
  - 两人音量差超过约 3 倍，小声的人会被当成串音。
  - 强反射可能抢走盲找模式的第二个波束，登记方向可以避免。
- Duel 和 Bond 的 CPU 占用：xvf_core 每个识别器一个线程，两人时总共约 140%。
