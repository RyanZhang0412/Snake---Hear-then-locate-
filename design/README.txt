Hardware design
===============
No custom PCB or CAD parts were made; the hardware is off-the-shelf boards
connected with jumper wires and stacked on standoffs. All design files are
images (PNG) or text, so no native/PDF duplicates are needed.

  wiring.txt                   complete pin-by-pin wiring
  jetson_esp32_spi_pinout.png  ESP32 -> Jetson Orin Nano 40-pin header (SPI + handshake)
  audio_hardware.png           array, ESP32 and Jetson connections
  audio_pipeline.png           audio processing pipeline
  system_overview.png          whole-system diagram (audio, camera, LiDAR, game)
  parts_list.txt               part list with sources

Construction photos (resized to 1600 px):
  photo_1_full_setup.jpg            Jetson, LiDAR and the stacked array on the desk
  photo_2_array_soldered_wires.jpg  wires soldered to the XVF3800 board pads
  photo_3_jetson_header_wiring.jpg  jumper wires on the Jetson 40-pin header
  photo_4_esp32_wiring.jpg          ESP32 board with its SPI and handshake wires
  photo_5_first_assembly.jpg        first wired prototype on the floor
  photo_6_array_stack_side.jpg      two boards stacked on standoffs, side view
  photo_7_array_stack_final.jpg     finished array stack with ESP32
