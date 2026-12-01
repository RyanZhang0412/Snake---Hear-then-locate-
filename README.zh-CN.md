[English](README.md) | **简体中文**

# Hear, then Locate — Acoustic Snake

这是一个 EECS 452 项目：使用双板麦克风阵列，在由 LiDAR 扫描生成的三维房间中控制贪吃蛇。本分支新增了**两种多人模式**：通过拍手强度向量共同控制一条蛇的合作模式，以及多条独立的蛇在同一房间中竞争的关键词竞技模式。

麦克风阵列提供声音方向和阵列接收到的信号强度；导入的 LiDAR 地图提供房间几何、障碍物和食物物体。新的可玩界面是 [snake3d/multiplayer.html](snake3d/multiplayer.html)，由多人模式程序通过 `/multiplayer` 提供。该界面复用已有的三维游戏引擎；原来的阵列定位与校准页面、原版拍手竞赛页面仍然可用。

本文件是新版项目指南的中文版本。[README-original-main.md](README-original-main.md) 则是原始根目录 README 的完整归档，供查阅原版功能与硬件说明，两者用途不同。

| 想了解什么 | 对应文档 |
| --- | --- |
| 两种新模式的启动方式与玩法 | 本文 |
| 语言版本 | [English](README.md) / 简体中文 |
| 详细算法、API、配置与录音回放 | [MULTIPLAYER.md](MULTIPLAYER.md) |
| 原版双板接线与校准 | [README-original-main.md](README-original-main.md) |
| 已有的 LiDAR 房间与游戏引擎 | [snake3d/README.md](snake3d/README.md) |
| ESP32 固件与麦克风接线 | [firmware/esp32/README.md](firmware/esp32/README.md) |

## 1. 分支内容与来源

本次集成组合了三个已有来源，并增加了少量入口连接代码：

| 来源 | 内容与归属 |
| --- | --- |
| Ryan 的 `main`，`b2d109b77cf7ad5765ec19eb6c50e36a2bda72ea` | 基础阵列采集、定位、校准界面，以及原版多人争夺一条蛇控制权的拍手竞赛。 |
| Ryan 的 `lidar-snake-3d`，`4eb2776f30641d5b62f3a3a0b2a96a335ca2b7ac` | 完整导入原有 `snake3d/` 子目录的 50 个文件，保持内容不变，包括游戏引擎、关卡资源、工具和原有文档。这些属于团队已有成果，不计为本次多人扩展新编写的代码。 |
| Boyu 的多人扩展，`1d2837f` | 26 个扩展文件，涵盖多人 DSP、控制、WebGL 界面、测试、启动脚本，以及可选的录音回放。完整列表见[第 7 节](#file-and-code-changes)。 |
| 本次集成 | 增加可选的 `app.py --multiplayer` 分发入口、根据服务能力显示的校准页链接，统一启动脚本和模式名称，并更新文档。 |

这些改动位于 **multiplayer 分支**，无需更新作为来源的 `main` 或 `lidar-snake-3d` 分支。原始根目录 README 按字节原样保存在 [README-original-main.md](README-original-main.md)。[BRANCH_CHANGES.md](BRANCH_CHANGES.md) 提供完整、准确的集成文件清单。

### Yiduo 视觉整合

多人页面采用 Yiduo 的棕金配色卡片菜单、浮动控制面板和风格化三维画面。视觉来源为 `YiduoL/Acoustic-Snake` 已发布的 `game.html`，对应提交 `b03da67a961ee16cec85731a83d50ca03dd84542`。[Yiduo 原始页面代码](https://github.com/YiduoL/Acoustic-Snake/blob/b03da67a961ee16cec85731a83d50ca03dd84542/game.html)

页面入口为 `snake3d/multiplayer.html`。在卡片菜单选择 **Cooperative** 或 **Keyword competition** 后进入游戏。打开菜单会暂停移动，浮动控制面板可以折叠。`multiplayer.js` 继续通过已有 HTTP 接口读取状态和事件、注册玩家及切换模式。新增的 `multiplayer_renderer.js` 通过 `reset()` 和 `render()` 实现视觉渲染。

现有 Python DSP 算法、原始 LiDAR 地图和基础游戏引擎按原样复用。合作模式支持最多十个已注册玩家方向，通过拍手向量合成控制一条共享蛇。关键词竞技默认四条独立的蛇，共用一个房间和食物，房间不按玩家分区。蛇撞到自身会结束该玩家的本轮游戏，不同蛇可以相互穿过。本次视觉整合未引入 Yiduo Duel 的咬尾和吞蛇规则。

| 在仓库根目录运行 | 命令 |
| --- | --- |
| 模拟演示 | `python app.py --multiplayer` |
| 实机合作模式 | `python app.py --multiplayer --live --mode cooperative` |

在线演示需要账户访问，使用明确标注的模拟输入。实机麦克风采集和 DSP 在连接硬件的本机运行。[打开在线模拟演示](https://acoustic-snake-multiplayer-boyu.boyujin747348.chatgpt.site)

Yiduo 现有的 GitHub Pages 网站有独立的发布步骤。更新 Ryan 的这个 `multiplayer` 分支不会自动更新该网站。

本次视觉整合已通过原有游戏引擎与多人规则检查，以及 9 项 HTTP 测试和 8 项录音回放测试。浏览器中已验证 Python 演示接口、单个玩家拍手转向、相反拍手抵消、关键词归属、模式切换、暂停与控制面板折叠。这些检查使用模拟输入；实体阵列精度和树莓派性能仍需实机测试。

## 2. 快速开始

### 无需硬件的演示

在仓库根目录中运行，使用 Python 3.10 或更新版本：

```bash
python -m pip install numpy
python app.py --multiplayer
```

浏览器会打开新的三维多人游戏页面。默认地址是 `http://127.0.0.1:8000/multiplayer`，终端也会打印完整页面地址。如果端口 8000 已被占用，添加 `--port 0`，然后打开终端打印的地址。Windows 用户可以双击 [Multiplayer-Demo.cmd](Multiplayer-Demo.cmd)。

演示界面标有 **DEMO · SIMULATED**，不需要麦克风或语音模型。合作模式演示提供十个间隔为 36° 的模拟玩家方向：选择玩家、调整强度滑块，再发送一组拍手。可以先让两个相反方向的强度相等，观察蛇停止；然后增大其中一侧的强度，观察蛇朝该侧运动。切换到 **Keyword competition** 可模拟一个关键词及其声音方向。

演示会经过控制桥接、游戏规则和渲染流程，但跳过音频分类和声源估计。因此，演示正常运行不能证明实机麦克风的性能。导入的 `snake3d/levels/hall_0807/` 关卡资源必须存在。

### 实机合作模式

```bash
python -m pip install -r requirements-multiplayer.txt
python app.py --multiplayer --live --mode cooperative
```

如果需要指定设备，添加 `--serial COM5` 或 `--host 192.168.1.100`，二选一，并将示例值替换为实际设备信息。使用 `--host` 时，设备应当已经开始采集。Windows 快捷入口是 [Multiplayer-Live.cmd](Multiplayer-Live.cmd)。开始游戏前，请完成阵列校准和逐个玩家的方向注册，具体见[第 5 节](#live-setup)。

### 实机关键词竞技模式

先安装上述实机依赖，再提供已解压的本地 Vosk 模型目录：

```bash
python app.py --multiplayer --live --mode competitive --speech-model models/vosk-model-small-en-us-0.15
```

如果该默认路径中存在模型，程序会自动检测到。安装 Python 包不会同时安装模型。缺少模型或依赖时，终端和界面都会显示相应提示。

仍然支持直接运行多人模式程序：

```bash
python multiplayer_app.py
python multiplayer_app.py --live --mode cooperative
python app.py --multiplayer --help
```

### 原有入口

```bash
python app.py
python app.py --live
python app.py --game
python app.py --live --game
```

不添加 `--multiplayer` 时，`app.py` 保留原来的采集、校准和游戏执行路径，以及原有命令行参数。`/snake` 是**原版共享蛇拍手竞赛**，新页面中也有通往它的链接。只有正在运行的服务提供 `multiplayer_url: "/multiplayer"` 时，校准页才显示 Multiplayer 链接。原有独立应用 `snake3d/index.html` 按原样导入；新的“麦克风输入 → 多人游戏”连接实现在 `snake3d/multiplayer.html` 中。

## 3. 两种新增模式

| 规则 | 合作模式（Cooperative） | 关键词竞技模式（Keyword competition） |
| --- | --- | --- |
| CLI／配置中的模式值 | `cooperative` | `competitive` |
| 玩家 | 最多 10 个已注册方向 | 默认 4 人 |
| 蛇 | 所有人共用一条蛇 | 每名玩家各有一条独立的蛇 |
| 确定玩家归属 | 已注册的声源方向 | 说出的关键词：Dragon、Rocket、Banana 或 Tiger |
| 运动方向 | 将已注册方向向量按估计的接收拍手 RMS 加权后求和 | 包含该关键词的同一次发声的方向 |
| 速度 | 由合向量长度决定，默认上限为 1.8 m/s | 默认固定为 0.7 m/s |
| 房间 | 共用一个 LiDAR 房间 | 共用一个 LiDAR 房间，争夺同一批食物和小颗粒 |
| 同时输入 | 将 350 ms 内的拍手组成一组；重叠声源估计需要满足条件 | 一次处理一段发声，不分离同时重叠的人声 |

### 合作模式：将玩家的贡献合成一个向量

1. 先校准阵列，再让每名玩家单独拍手，注册其方向。
2. 保持阵列和玩家处于注册时的位置。不到十人也可以游戏。
3. 玩家在 350 ms 的分组时间内拍手。每名玩家在这一组中只贡献一次，采用其最强的一次估计拍手强度。
4. 共享的蛇沿合向量方向移动。阵列接收到的拍手越强，贡献越大；相反方向的贡献可以部分或完全抵消。
5. 通过协调转向、上下运动和速度来收集食物。一次有效指令会持续生效，直到下一组拍手、向量抵消、重置或连接中断；安静下来本身不是停止指令。

例如，正前方与右侧的贡献相等时，蛇会朝斜前方移动；正前方与正后方的贡献相等时，蛇会停止；正前方贡献是正后方两倍时，合向量指向前方。同一玩家在一组内重复拍手，只有更强的拍手才会替换其先前贡献，不会把多次拍手叠加成额外的力。

### 关键词竞技：一个关键词对应一条蛇

默认分配如下：

| 玩家 | 说出的关键词 | 控制的蛇 |
| --- | --- | --- |
| p1 | **Dragon** 或 **Hey Dragon** | Dragon |
| p2 | **Rocket** 或 **Hey Rocket** | Rocket |
| p3 | **Banana** 或 **Hey Banana** | Banana |
| p4 | **Tiger** 或 **Hey Tiger** | Tiger |

站在希望蛇前进的方向上，说出分配给自己的关键词。识别到的关键词决定控制哪条蛇，同一次发声的声学方向决定朝哪里转向。玩家可以绕着阵列移动，关键词对应的蛇不会改变。**房间没有按玩家划分扇区。** 这里通过关键词选择控制对象，不进行说话者身份认证：任何人说 Dragon，都可以控制 Dragon 这条蛇。

所有蛇争夺同一房间中的食物和小颗粒。蛇可以穿过其他玩家的蛇，但撞到自己的身体仍会结束该玩家本局的运行。每条蛇分别保留自己的方向、速度和分数。当达到房间食物物体的完成条件时，最高分获胜；平局会显示出来。请轮流说话：识别器一次只处理一段发声，并拒绝有歧义的关键词或不稳定的方向。

## 4. 与原版拍手竞赛的区别

原来的 `/snake` 游戏比较接收到的拍手电平，再选择一个方向。合作模式将所有被接受的玩家贡献合成一个向量。关键词竞技则让不同玩家各自控制独立的蛇。

| 行为 | 原版共享蛇拍手竞赛 | 新合作模式 |
| --- | --- | --- |
| 方向组数 | 每轮最多 4 组 | 最多 10 名已注册玩家 |
| 短时分组间隔 | 约 340 ms | 350 ms，依据音频采样点索引分组 |
| 多人参与时 | 降速到 0.2 倍，进行 1.8 s 的竞赛 | 将这一组的贡献合成为一个加权向量 |
| 强度规则 | 对每个方向组的起声 RMS 取平均，平均值最高的方向胜出 | 保留每名玩家最强的估计 RMS，再将各玩家方向向量加权求和 |
| 相反方向强度相等时 | 原版电平接近时的平局规则会保持之前的方向 | 合向量接近零时，停止共享的蛇 |
| 运动强度 | 使用原版竞赛的速度规则 | 合向量长度决定速度，并设置速度上限和不确定性停止条件 |

两个系统中，**RMS 衡量的都是阵列接收到的音频幅度**。GCC-PHAT 定位分数表示某个方向获得的支持程度，不能当作玩家的音量。软件电平表的显示增益也不决定玩家贡献的大小。

### 合作模式的 DSP 与控制

[multiplayer_core.py](multiplayer_core.py) 中的 `RegisteredClapEstimator.estimate()` 分析原有流程中经过分类的八通道起声帧。它为已注册方向构造阵列导向响应，估计每名玩家的信号电平，再将这些电平交给 `combine_vectors()`：

```text
u_i = [cos(elevation_i) cos(azimuth_i),
       cos(elevation_i) sin(azimuth_i),
       sin(elevation_i)]
a_i = player_gain_i * received_RMS_i / rms_reference
v   = sum(a_i * u_i)
heading = v / length(v)
speed   = min(max_speed, length(v))
```

其中，`u_i` 是玩家已注册的单位方向向量，`a_i` 是按接收 RMS 计算的贡献大小，`v` 是合向量。默认参考 RMS 为 0.02，玩家增益为 1，最大速度为 1.8 m/s。在限速之前，一名玩家的接收 RMS 为 0.02 时，贡献对应 1 m/s。程序不会按所有玩家的贡献总量进行归一化。接收到的数字 RMS 也不是在玩家手部经过校准的声压值；距离和房间声学都会影响它。

对于较稀疏、能够较好解释的混合信号，程序使用带正则化的复振幅拟合。对于较密集的重叠，程序在 1–6.5 kHz 范围内的四个频带上，通过空间协方差进行非负功率拟合，并加入弥散噪声分量。密集重叠估计器基于独立宽带声源模型估计各声源功率，并不是从八个麦克风中重建任意十路声源波形。

[mp_bridge.py](mp_bridge.py) 中的 `MultiplayerBridge.receive_claps()` 和 `advance_audio()` 按采样时间对起声事件分组，并等待分类进度标记，确认相应时间范围内的事件已经处理完。合向量接近抵消或其不确定性过大时，`combine_vectors()` 会停止运动；明确无法可靠判断玩家归属时也会停止。这些保守处理属于控制规则，不代表已经保证在实际房间中分离十名玩家。

<a id="live-setup"></a>

## 5. 实机硬件、校准与坐标约定

多人扩展复用当前双板采集硬件和固件，不增加新的硬件要求。现有装置以每通道 16 kHz 向电脑传输八路麦克风音频：USB 串口负责启动和配置 ESP32，Wi-Fi UDP 负责传输音频。三维游戏使用已导入的 LiDAR 房间资源；这条多人游戏流程不要求在游戏过程中实时接收 LiDAR 数据。

当前 [array.json](array.json) 指定两个麦克风平面的**竖直间距为 6.0 cm**，麦克风方阵边长为 66.6 mm，两块板的朝向对齐。请确认这些值与实际装配和通道映射一致。已有硬件的操作方法见[原版设置说明](README-original-main.md)和[固件接线指南](firmware/esp32/README.md)。

1. 启动实机多人模式，从多人页面打开 **Array calibration**。
2. 等待两块板在线并持续收到新的音频，让背景声估计稳定下来。
3. 将宽带声源放在两块板的中间高度，运行原有的俯仰零点校准，持续约五秒。
4. 检查正前方中间高度、上方和下方的方向。在进行可靠的三维控制演示前，需要完成校准。
5. 合作模式中，回到多人页面，为一名玩家选择 **Register**，等监听开始后，仅由该玩家拍手，再为其他玩家重复操作。
6. 注册后保持玩家和阵列的位置不变；移动后重新注册。方向之间小于配置中的最小间隔时，注册会被拒绝。

除非配置文件中明确提供方向，否则实机玩家初始状态都是未注册，不会自动套用演示中的模拟位置。校准提供跨板的时间校正。校准前，估计器使用两块平面阵列各自的信息，并标记俯仰角尚未校准。定位流程在校准前使用 12 组板内麦克风对，校准后加入 16 组跨板麦克风对，总计 28 组。即使两块板已经物理连接，也仍然需要校准和可靠的音频流对齐。

在同一次服务器会话中，选择 **New round** 会保留已注册方向。重新开始采集后需要再次检查校准；重启服务器会开始新的注册会话，除非配置文件中明确保存了方向。

| 约定 | 内容 |
| --- | --- |
| 阵列／DSP 向量 | `[front, right, up]`，即［前、右、上］ |
| 浏览器／游戏控制向量 | `[right, front, up]`，即［右、前、上］ |
| 方位角 | 0° 为前，90° 为右，180° 为后，−90° 为左；从上方俯视时顺时针增加 |
| 俯仰角 | 向上为正，向下为负 |
| 坐标转换 | `MultiplayerBridge._combine()` 和 `receive_keyword()` 交换前两个分量 |

## 6. 能力边界与验证状态

**最多十名已注册玩家是程序支持的名额上限，不是经过实测、能够始终正确归属十次完全重叠拍手的保证。** 估计器依赖可区分的注册方向、足够的空间和频率差异、宽带事件以及可用的信噪比。强反射、相干信号、相邻方向、较大的强弱差异，或错误的几何参数与校准，都可能导致结果不可靠。界面会显示诊断信息，以及因不确定性过大而停止的提示。

关键词竞技一次只处理一段发声，不分离重叠的说话声，也不通过声音识别个人身份。演示输入和单声道／立体声录音回放都不能验证八通道定位能力。

本次集成通过了 **93 项 Python 测试**，运行命令为 `python -m unittest discover -s tests -q`，耗时 5.953 s。下方列出的三个 Node 测试套件全部通过，`ui.js` 与 `snake3d/multiplayer.js` 的语法检查也已通过。对原版应用、原版 `--game`、新增合作模式入口和新增关键词竞技入口进行了实际 CLI／HTTP 基本运行检查，均通过。这些检查覆盖控制逻辑、声源拟合模型、时间处理、玩家注册、关键词路由、HTTP 兼容性、录音回放和游戏规则。

本次集成时没有可运行的浏览器，因此 WebGL 渲染和浏览器交互行为仍未验证。尚未进行实体八通道麦克风阵列测试，也未使用本地 Vosk 模型进行实测。通过语法、单元测试和 HTTP 检查，不等于已经验证真实房间中的声学表现。

可复现的检查命令：

```bash
python -m unittest discover -s tests -v
node snake3d/tests/test_snake3d.mjs
node snake3d/tests/test_hand_direction.mjs
node snake3d/tests/test_multiplayer_rules.mjs
node --check ui.js
node --check snake3d/multiplayer.js
```

实机验收应检查方向注册、单次拍手电平与速度的关系、相反方向玩家的抵消效果、两个声源的归属、背景噪声与反射，以及音频流中断后能否停止。先测量人数较少的情况，再逐步增加同时参与人数。关键词部分应分别检查每个词、同一个词从不同方向发声、歧义短句是否被拒绝，以及是否只有对应的蛇转向。

<a id="file-and-code-changes"></a>

## 7. 文件与代码变更一览

### 本次集成修改的四个原有根目录文件

| 文件 | 修改的代码或内容 | 作用 |
| --- | --- | --- |
| [app.py](app.py) | `main()` 识别可选参数 `--multiplayer`，并将其余参数交给 `multiplayer_app.main(argv)` | 提供统一、熟悉的启动入口；默认仍执行原有流程。 |
| [index.html](index.html) | 新增一个初始隐藏的 Multiplayer 链接 | 当服务支持多人模式时，可以从校准页进入。 |
| [ui.js](ui.js) | 读取 `snapshot.multiplayer_url`，仅当其值为 `/multiplayer` 时显示链接 | 原版程序运行时不会显示无法访问的多人模式链接。 |
| [README.md](README.md) | 更新为项目与集成的英文指南，本文件为对应中文版 | 明确模式规则、代码来源、启动命令、文件清单和能力边界。 |

[README-original-main.md](README-original-main.md) 是新增的原始根目录 README 完整归档。已有固件、采集与定位模块、原版 `snake.js` 竞赛，以及导入的 50 个 `snake3d/` 文件均继续复用。扩展通过独立的适配代码和界面文件连接已有功能，不重写导入的游戏引擎。

### 导入的全部 26 个扩展文件

以下文件来源于 Boyu 的多人扩展。集成时，新的运行程序增加了接收转发 CLI 参数和发布多人页面地址的能力；新的 Windows 启动脚本改用 `app.py --multiplayer`；界面模式标签和文档统一使用能说明玩法的名称。

| # | 文件 | 关键代码／用途 |
| --- | --- | --- |
| 1 | [multiplayer_app.py](multiplayer_app.py) | `MultiplayerEngine.on_window()`、`_clap()`、`multiplayer_state()` 和 `snapshot()` 接入采集流程；`multiplayer_handler_for()` 提供本地 API；`main(argv=None)` 启动演示、实机或回放。 |
| 2 | [multiplayer_core.py](multiplayer_core.py) | `RegisteredClapEstimator.estimate()`、`_sparse()` 和 `_power()` 估计已注册声源的电平；`direction_vector()` 和 `combine_vectors()` 实现合作控制规则。 |
| 3 | [mp_bridge.py](mp_bridge.py) | `MultiplayerBridge` 管理注册、`receive_claps()`、`advance_audio()`、`receive_keyword()`、重置与会话代次，以及事件发布。 |
| 4 | [multiplayer_speech.py](multiplayer_speech.py) | `KeywordRouter.match_result()`、`KeywordRecognizer.recognize()` 和 `MultiplayerSpeechTrigger.recognize()` 将完整关键词与该次发声的方向关联起来。 |
| 5 | [mp_demo_sender.py](mp_demo_sender.py) | `post()` 和 `main()` 向正在运行的演示服务器发送模拟拍手或关键词指令。 |
| 6 | [mp_audio_file.py](mp_audio_file.py) | `decode_audio()`、`detect_transients()`、`build_replay_plan()` 和 `write_pcm16_wav()` 为可选的本地录音回放准备输入。 |
| 7 | [mp_replay.py](mp_replay.py) | `replay_config()`、`compile_controls()`、`AudioReplay` 和 `byte_range()` 同步录音播放与合作模式控制。 |
| 8 | [multiplayer_config.json](multiplayer_config.json) | 默认选择合作模式；包含两种模式的玩家列表、分组、增益、速度上限、注册与识别阈值。 |
| 9 | [multiplayer_config_competitive.json](multiplayer_config_competitive.json) | 配置结构相同，初始选择关键词竞技模式。 |
| 10 | [requirements-multiplayer.txt](requirements-multiplayer.txt) | 包含原有实机依赖和 Vosk；演示只需要 NumPy。 |
| 11 | [Multiplayer-Demo.cmd](Multiplayer-Demo.cmd) | Windows 启动脚本，运行 `python app.py --multiplayer`。 |
| 12 | [Multiplayer-Live.cmd](Multiplayer-Live.cmd) | Windows 启动脚本，运行 `python app.py --multiplayer --live`。 |
| 13 | [Multiplayer-Replay.cmd](Multiplayer-Replay.cmd) | Windows 录音回放启动脚本，接收拖入的音频文件路径并指定回放方向。 |
| 14 | [MULTIPLAYER.md](MULTIPLAYER.md) | 详细的操作、算法、API、配置和回放参考。 |
| 15 | [snake3d/multiplayer.html](snake3d/multiplayer.html) | 可玩页面，包含棕金卡片菜单、浮动控制面板、玩家列表、注册、分数、诊断、演示和回放控件。 |
| 16 | [snake3d/multiplayer.css](snake3d/multiplayer.css) | 棕金视觉样式、卡片菜单、浮动面板、响应式布局和控制面板折叠状态。 |
| 17 | [snake3d/multiplayer.js](snake3d/multiplayer.js) | `updateState()`、`poll()` 和 `frame()` 连接已有 HTTP／模式接口与游戏控制，管理菜单暂停移动和面板折叠，并调用独立渲染模块。 |
| 18 | [snake3d/multiplayer_rules.mjs](snake3d/multiplayer_rules.mjs) | `findStarts()`、`makeMultiplayerWorld()`、`applyControl()`、`ControlCursor` 和 `winners()` 为保持不变的三维引擎提供多人适配。 |
| 19 | [tests/test_multiplayer_core.py](tests/test_multiplayer_core.py) | 测试向量运算、振幅拟合、不确定性、噪声、校准和合成混合信号。 |
| 20 | [tests/test_multiplayer_bridge.py](tests/test_multiplayer_bridge.py) | 测试注册、分组、归属、模式、重置和事件行为。 |
| 21 | [tests/test_multiplayer_timing.py](tests/test_multiplayer_timing.py) | 测试按采集时间分组、分类延迟，以及注册／会话切换中的竞争条件。 |
| 22 | [tests/test_multiplayer_speech.py](tests/test_multiplayer_speech.py) | 测试完整关键词匹配、低置信度拒绝、短句歧义和发声方向。 |
| 23 | [tests/test_multiplayer_http.py](tests/test_multiplayer_http.py) | 测试端点、请求校验、原有路由兼容性，以及原版三维 HTML 内容与 CSP 兼容性。静态资源检查覆盖游戏引擎、控制器、多人规则和新增渲染模块，校验文件字节与 JavaScript MIME。 |
| 24 | [tests/test_audio_file.py](tests/test_audio_file.py) | 测试音频解码、瞬态候选检测、电平保留和回放计划生成。 |
| 25 | [tests/test_audio_replay.py](tests/test_audio_replay.py) | 测试录音与控制的时序、暂停／重启，以及媒体字节范围请求。 |
| 26 | [snake3d/tests/test_multiplayer_rules.mjs](snake3d/tests/test_multiplayer_rules.mjs) | 测试多蛇世界规则、控制、事件游标、停止行为和诊断。 |

### 视觉整合新增文件

| 文件 | 用途 |
| --- | --- |
| [snake3d/multiplayer_renderer.js](snake3d/multiplayer_renderer.js) | `createRenderer()`、`reset()` 和 `render()` 为现有游戏世界绘制 LiDAR 房间、风格化蛇、食物及视觉效果。物理运动与输入处理由控制器和游戏引擎负责。 |

在新的运行程序中，`MultiplayerHandler.send_content()` 为保持原样的 `/snake3d/index.html` 和 `hand3d.html` 内联脚本及样式计算准确的 SHA-256 内容安全策略（CSP）许可，并考虑浏览器对换行符的规范化处理。它还允许这些原版页面使用本地 WebSocket 音频连接。其他页面保留默认策略。如果安装了原版可选的 MediaPipe 资源，静态文件处理程序会为 `.wasm` 和 `.task` 文件提供适当的 MIME 类型。这样可以在不改写内容的情况下提供导入的原版 HTML；这不表示原版独立音频页面已经接入新的多人控制流程。

### 扩展复用的原有代码

`MultiplayerEngine` 继承 [app.py](app.py) 中的 `Engine`。扩展复用 [stream.py](stream.py) 进行采集，使用 [localize.py](localize.py) 处理阵列几何与定位，使用 [sound_events.py](sound_events.py) 提供拍手事件，并使用 [speech_events.py](speech_events.py) 处理发声片段。[snake3d/multiplayer_rules.mjs](snake3d/multiplayer_rules.mjs) 调用导入的 [snake3d/snake3d.js](snake3d/snake3d.js) 中的 `createWorld()`、`addSnake()`、`setTarget()` 和 `setSpeed()`。

已有三维房间与游戏文件，以及相关资源和工具，仍归属于其原始来源。地图构建方式和独立游戏流程见 [snake3d/README.md](snake3d/README.md)。

## 8. 可选的录音回放

回放是**合作模式的一种输入与测试方式**，不是第三种新增游戏模式。它可以演示本地录音中的瞬态强度如何影响蛇的运动，但单声道或立体声录音不包含实机方向估计所需的八路同步阵列信号。

```bash
python app.py --multiplayer --audio-file "recording.wav" --replay-azimuth 90
```

回放页面会同步启动声音和游戏，并提供 Play、Pause、Restart 控件。它检测瞬态候选，将其分配给一个配置好的方向，然后使用普通合作模式的分组与向量规则。方向是指定的，不是从录音中测出来的；该流程不使用实机拍手分类器。回放默认参考 RMS 为 0.12，实机默认值则为 0.02。

PCM WAV 回放需要 NumPy。压缩格式还要求 PATH 中可找到 FFmpeg／FFprobe，并需要浏览器支持相应格式；PCM WAV 是可移植性最好的测试输入。需要转换或进行数值分析时，可以运行：

```bash
python mp_audio_file.py "recording.m4a" --analyze
python mp_audio_file.py "recording.m4a" --output replay_plan.json --write-wav recording.wav
```

请只使用一个保持可见的回放标签页。静音期间保留上一条运动指令，录音结束时蛇会停止。即使请求的速度不为零，障碍物也可能使蛇的实际运动停止。连接中断后，请重新启动回放，使声音与游戏重新同步。完整回放说明和本地 API 见 [MULTIPLAYER.md](MULTIPLAYER.md)。
