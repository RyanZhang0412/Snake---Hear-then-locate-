# ESP32 capture firmware

The ESP32 reads the raw microphones of both XVF3800 boards with two I2S receivers (the upper board drives the
shared BCLK and LRCK) and streams them to the Jetson over SPI, or to a laptop over Wi-Fi UDP port 54322.
The host configures it over USB serial at 115200 baud.

| Signal | ESP32 | Upper board A | Lower board B |
| --- | --- | --- | --- |
| BCLK | GPIO26 | out | in |
| LRCK | GPIO25 | out | in |
| DATA | GPIO34 | out | |
| DATA | GPIO35 | | out |
| SDA / SCL | GPIO21 / GPIO22 | control | |
| SDA / SCL | GPIO32 / GPIO33 | | control |
| GND | GND | GND | GND |

SPI to the Jetson: see `../../../INSTALL.txt`. XVF3800 firmware: upper board Seeed I2S master 1.0.9
(`inthost-lr48-sqr-i2c`), lower board XMOS I2S slave 3.2.1 (`intdev-lr48-sqr-i2c`), from
[Seeed](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/tree/master/xmos_firmwares/i2s).

Build with ESP-IDF in this folder:

```bash
idf.py set-target esp32
idf.py build flash
```
