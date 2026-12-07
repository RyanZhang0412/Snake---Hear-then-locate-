Data supporting the report
==========================

two_speaker_eval/
  Evaluation of two people speaking at the same time (report Section 5.2).
  sweep.py       144 simulated trials through the real C++ two-speaker stage
                 (src/algorithms/native/xvf_core --multitest): angle
                 between speakers 15-180 deg, second speaker 0/-6/-12 dB,
                 wall reflection 0.4/0.8. Needs the two test clips 0.wav and
                 1.wav from the sherpa-onnx KWS model package in
                 two_speaker_eval/wavs/.
  sweep.json     raw results, one row per trial (fraction of overlap time
                 with both / one / no speaker detected)
  diag.py        classifies why a speaker was missed (wall reflection vs. no
                 second beam)
  plot_sweep.py  makes fig_two_speaker_detection.png
  All numbers here are SIMULATION on the real array geometry, not live
  measurements.

report_figures/
  Figures used in the report and poster.
  Measured:   fig_latency, fig_calibration, fig_finger_calibration,
              fig_lidar_dynamic_removal, fig_map_preview, fig_game,
              fig_bond_sphere_panel (game screenshot with simulated talkers)
  Simulated:  fig_gcc_phat, fig_srp_map, fig_srp_detections,
              fig_tf_votes_two_talkers, fig_elevation_accuracy
