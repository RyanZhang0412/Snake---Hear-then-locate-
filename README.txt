Acoustic Snake: Hear, then Locate
EECS 452, Fall 2026, Team 3

A 3D snake game in a LiDAR scan of a real room. Two stacked XVF3800 microphone
boards form an 8-microphone array. The system recognizes WHAT a player says
(the keyword picks which snake) and WHERE it was said from (the 3D direction
steers the snake). Two players can speak at the same time.

Team members
  Ruiyang Zhang   zhryan@umich.edu
  Yiduo Liu       liuyiduo@umich.edu
  Boyu Jin        boyujin@umich.edu
  Zhebin Jin      zhebin@umich.edu

Contents
  README.txt              this file
  COPYRIGHT.txt           copyright and license
  2026-Team-3-final.pdf   final report
  2026-Team-3-poster.pdf  final poster
  videos/                 demo videos, or VIDEO_LINKS.txt with hidden YouTube links
  src/                    source code
    OVERVIEW.txt          what the source files are and how they work together
    USAGE.txt             how to run and play, what each control does
    INSTALL.txt           how to install, build and deploy
    README.md             quick start, troubleshooting, links to the detailed docs
  data/                   data supporting the report
    single_speaker_noise/ single-speaker localization under noise and room environments
    two_speaker_eval/     two-simultaneous-speaker evaluation: scripts, raw results, figure
    report_figures/       result figures used in the report and poster
  design/                 hardware design: wiring, pinout, system diagrams, part list
